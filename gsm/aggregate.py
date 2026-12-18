"""Clean events -> compact aggregates served to the dashboard.

Products (data/processed/):
  hours.parquet         national hourly series; events split across hour
                        boundaries by true overlap (midnight-safe) + logging health
  days.parquet          national daily series, logging status, activity class, exposure proxy
  hour_r4.parquet       same hourly overlap split per H3-r4 region (region timelines)
  cell_day_r{4..7}.parquet   (cell, day) cubes for any time window >= 1 day
  cells_r{4..8}.parquet whole-history cell statistics, uncertainty, typology, evidence

Evidence semantics (the core of the de-biasing, REPORT.md §1):
  D  drop      - an event *starts* in the cell: signal fell below 30 % here
  R  recovery  - an event *ends* in the cell: signal came back >= 30 % here
  P  pass      - a moving drop's straight start->end path crosses the cell
A cell with none of the three is UNOBSERVED - never "good coverage".
"""
from __future__ import annotations

import numpy as np
import polars as pl
import polars_h3 as plh3
from scipy import stats

from .classify import evidence_expr, typology_expr, uncertainty_expr
from .clean import ANOMALY_MASK, BRIEF_S, FLAGS, MOB_MOBILE, MOB_STATIONARY

RES_CUBES = (4, 5, 6, 7)
RES_STATIC = (4, 5, 6, 7, 8)
PATH_RES = 7          # straight-line path evidence resolution (~1.2 km edge)
PATH_MAX_M = 30_000.0  # longer "paths" are not interpolated (road geometry unknown)
LONG_DROP_S = 30 * 60


def parent(col: str, res: int) -> pl.Expr:
    return plh3.cell_to_parent(col, res) if res < 8 else pl.col(col)


# ----------------------------------------------------------------------------- time
def hourly_overlap(ev: pl.LazyFrame, by: list[str] | None = None) -> pl.LazyFrame:
    """Split every event over the clock hours it overlaps.

    started  events whose start falls in the hour
    active   events overlapping the hour at any moment
    outage_s seconds of degraded signal inside the hour (sum of overlaps)
    """
    by = by or []
    # a drop whose duration is unknown (never closed / > 24 h / invalid time) still STARTED in its hour: it is counted
    # there with zero degraded seconds, so hourly and daily drop counts always agree
    end = pl.when(pl.col("dur_s").is_not_null()).then(pl.col("end")).otherwise(pl.col("start"))
    base = ev.select(
        *by, "start", end.alias("end"),
        pl.col("start").dt.truncate("1h").alias("h0"),
        end.dt.truncate("1h").alias("h1"),
    )
    ex = base.with_columns(pl.datetime_ranges("h0", "h1", "1h").alias("hb")).explode("hb")
    hour = pl.duration(hours=1)
    ex = ex.with_columns(
        (pl.min_horizontal(pl.col("end"), pl.col("hb") + hour) - pl.max_horizontal(pl.col("start"), pl.col("hb")))
        .dt.total_seconds().clip(lower_bound=0).alias("ov"),
        (pl.col("hb") == pl.col("h0")).alias("is_start"),
    )
    # an event ending exactly on hh:00:00 must not count as active in the next hour
    ex = ex.filter((pl.col("ov") > 0) | pl.col("is_start"))
    return ex.group_by([*by, "hb"]).agg(
        pl.col("is_start").sum().cast(pl.Int32).alias("started"),
        pl.len().cast(pl.Int32).alias("active"),
        pl.col("ov").sum().cast(pl.Int64).alias("outage_s"),
    ).rename({"hb": "hour"})


def logging_health(hours: pl.DataFrame, file_days: list) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Label each hour/day as ok / gap / missing from the national event rate.

    With thousands of vehicles reporting, a clock hour with *zero* drops in the
    whole country is not good coverage - it is the collector being down.
    """
    full = pl.DataFrame({"hour": pl.datetime_range(hours["hour"].min(), hours["hour"].max(), "1h", eager=True, time_unit="ms")})
    h = full.join(hours, on="hour", how="left").with_columns(
        pl.col("started", "active", "outage_s").fill_null(0),
        pl.col("hour").dt.date().alias("day"),
        pl.col("hour").dt.weekday().alias("wd"),
        pl.col("hour").dt.hour().alias("hr"),
    )
    h = h.with_columns(pl.col("day").is_in(file_days).alias("has_file"))
    expected = (h.filter(pl.col("has_file") & (pl.col("started") > 0))
                .group_by(["wd", "hr"]).agg(pl.col("started").median().alias("expected")))
    h = h.join(expected, on=["wd", "hr"], how="left")
    zero_hours = h.filter(pl.col("has_file")).group_by("day").agg((pl.col("started") == 0).sum().alias("zero_h"))
    h = h.join(zero_hours, on="day", how="left").with_columns(pl.col("zero_h").fill_null(24))
    outage_day = pl.col("zero_h") >= 6
    gap = (pl.col("started") == 0) & ((pl.col("expected") >= 100) | outage_day) | (
        outage_day & (pl.col("started") < 0.05 * pl.col("expected")))
    h = h.with_columns(
        pl.when(~pl.col("has_file")).then(pl.lit("missing")).when(gap).then(pl.lit("gap")).otherwise(pl.lit("ok")).alias("logging")
    )
    days = h.group_by("day").agg(
        pl.col("has_file").first(),
        (pl.col("logging") == "gap").sum().alias("gap_hours"),
        pl.col("started").sum().alias("n_started_hourly"),
        pl.col("outage_s").sum().alias("outage_s_overlap"),
    ).with_columns(
        pl.when(~pl.col("has_file")).then(pl.lit("missing"))
          .when(pl.col("gap_hours") >= 6).then(pl.lit("outage"))
          .when(pl.col("gap_hours") >= 1).then(pl.lit("partial"))
          .otherwise(pl.lit("ok")).alias("logging")
    ).sort("day")
    return h.drop("zero_h").sort("hour"), days


# ----------------------------------------------------------------------------- space
def cell_day_cube(ev: pl.LazyFrame, res: int) -> pl.LazyFrame:
    located = ev.filter(pl.col("h8").is_not_null()).with_columns(parent("h8", res).alias("cell"))
    drops = located.group_by(["cell", "day"]).agg(
        pl.len().cast(pl.Int32).alias("n"),
        pl.col("dur_s").cast(pl.Int64).sum().alias("dur_sum"),
        pl.col("dur_s").count().cast(pl.Int32).alias("n_dur"),
        (pl.col("mob") == MOB_STATIONARY).sum().cast(pl.Int32).alias("n_stat"),
        (pl.col("mob") == MOB_MOBILE).sum().cast(pl.Int32).alias("n_mob"),
        ((pl.col("mob") == MOB_MOBILE) & (pl.col("dur_s") <= BRIEF_S)).sum().cast(pl.Int32).alias("n_brief"),
        (pl.col("dur_s") >= LONG_DROP_S).sum().cast(pl.Int32).alias("n_long"),
        ((pl.col("flags") & ANOMALY_MASK) > 0).sum().cast(pl.Int32).alias("n_anom"),
        ((pl.col("flags") & FLAGS["FIXED_POINT"]) > 0).sum().cast(pl.Int32).alias("n_fixed"),
    )
    recov = (ev.filter(pl.col("e8").is_not_null()).with_columns(parent("e8", res).alias("cell"))
             .group_by(["cell", "day"]).agg(pl.len().cast(pl.Int32).alias("n_rec")))
    return drops.join(recov, on=["cell", "day"], how="full", coalesce=True).with_columns(
        pl.col(c).fill_null(0) for c in ["n", "dur_sum", "n_dur", "n_stat", "n_mob", "n_brief", "n_long", "n_anom", "n_fixed", "n_rec"]
    )


def path_cells(ev: pl.LazyFrame) -> pl.LazyFrame:
    """Res-7 cells crossed by moving drops, excluding their own start/end cells."""
    mov = ev.filter(
        (pl.col("mob") == MOB_MOBILE) & pl.col("e8").is_not_null() & (pl.col("dist_m") <= PATH_MAX_M)
    ).select(
        "day",
        plh3.cell_to_parent("h8", PATH_RES).alias("a"),
        plh3.cell_to_parent("e8", PATH_RES).alias("b"),
    ).filter(pl.col("a") != pl.col("b"))
    return (mov.with_columns(plh3.grid_path_cells("a", "b").alias("p"))
            .explode("p").filter((pl.col("p") != pl.col("a")) & (pl.col("p") != pl.col("b")) & pl.col("p").is_not_null())
            .group_by(["p", "day"]).agg(pl.len().cast(pl.Int32).alias("n_path")).rename({"p": "cell"}))


def jeffreys(k: np.ndarray, n: np.ndarray, level: float = 0.9) -> tuple[np.ndarray, np.ndarray]:
    a = (1 - level) / 2
    lo = np.where(k > 0, stats.beta.ppf(a, k + 0.5, n - k + 0.5), 0.0)
    hi = np.where(k < n, stats.beta.ppf(1 - a, k + 0.5, n - k + 0.5), 1.0)
    return lo, hi


def garwood(k: np.ndarray, level: float = 0.9) -> tuple[np.ndarray, np.ndarray]:
    """Exact Poisson CI for a count."""
    a = (1 - level) / 2
    lo = np.where(k > 0, stats.gamma.ppf(a, k), 0.0)
    hi = stats.gamma.ppf(1 - a, k + 1)
    return lo, hi


def cell_static(ev: pl.LazyFrame, res: int, usable: list, paths7: pl.DataFrame | None) -> pl.DataFrame:
    """Whole-history statistics over *usable* logging days only (outage days excluded)."""
    ok_days = len(usable)
    ev = ev.filter(pl.col("day").is_in(usable))
    if paths7 is not None:
        paths7 = paths7.filter(pl.col("day").is_in(usable))
    located = ev.filter(pl.col("h8").is_not_null()).with_columns(parent("h8", res).alias("cell"))
    st = located.group_by("cell").agg(
        pl.len().alias("n"),
        pl.col("day").n_unique().alias("days_deg"),
        pl.col("day").min().alias("first_day"), pl.col("day").max().alias("last_day"),
        pl.col("dur_s").median().alias("dur_med"),
        pl.col("dur_s").quantile(0.9).alias("dur_p90"),
        pl.col("dur_s").mean().alias("dur_mean"),
        pl.col("dur_s").cast(pl.Int64).sum().alias("dur_sum"),   # cast first: Int32 sums wrap
        (pl.col("mob") == MOB_STATIONARY).mean().alias("sh_stat"),
        (pl.col("mob") == MOB_MOBILE).mean().alias("sh_mob"),
        ((pl.col("mob") == MOB_MOBILE) & (pl.col("dur_s") <= BRIEF_S)).mean().alias("sh_brief"),
        (pl.col("dur_s") >= LONG_DROP_S).mean().alias("sh_long"),
        ((pl.col("flags") & ANOMALY_MASK) > 0).sum().alias("n_anom"),
        ((pl.col("flags") & FLAGS["FIXED_POINT"]) > 0).mean().alias("sh_fixed"),
        (pl.col("loc_src") == 2).mean().alias("sh_loc_from_end"),
        pl.col("value").mean().alias("value_mean"),
    )
    rec = (ev.filter(pl.col("e8").is_not_null()).with_columns(parent("e8", res).alias("cell"))
           .group_by("cell").agg(pl.len().alias("n_rec"), pl.col("day").n_unique().alias("days_rec")))
    df = st.join(rec, on="cell", how="full", coalesce=True).collect()
    if paths7 is not None and res <= PATH_RES:
        p = (paths7.lazy().with_columns(parent("cell", res).alias("cell") if res < PATH_RES else pl.col("cell"))
             .group_by("cell").agg(pl.col("n_path").sum().alias("n_path"), pl.col("day").n_unique().alias("days_path")).collect())
        df = df.join(p, on="cell", how="full", coalesce=True)
    else:
        df = df.with_columns(pl.lit(0).alias("n_path"), pl.lit(0).alias("days_path"))
    df = df.with_columns(pl.col(c).fill_null(0) for c in ["n", "days_deg", "n_rec", "days_rec", "n_path", "days_path", "n_anom"])

    n = df["n"].to_numpy().astype(float)
    lo, hi = garwood(n)
    p_lo, p_hi = jeffreys(df["days_deg"].to_numpy().astype(float), np.full(len(df), float(ok_days)))
    rate = n / ok_days
    rel_w = np.where(n > 0, (hi - lo) / np.maximum(n, 1), np.inf)
    df = df.with_columns(
        pl.Series("rate", rate), pl.Series("rate_lo", lo / ok_days), pl.Series("rate_hi", hi / ok_days),
        pl.Series("rel_ci", np.where(np.isfinite(rel_w), rel_w, 99.0)),
        (pl.col("days_deg") / ok_days).alias("persist"),
        pl.Series("persist_lo", p_lo), pl.Series("persist_hi", p_hi),
    )
    df = df.with_columns(pl.col(c).fill_null(0.0) for c in ["sh_stat", "sh_mob", "sh_brief", "sh_long", "sh_fixed"])
    df = df.with_columns(evidence_expr(), typology_expr(int(ok_days)), uncertainty_expr())
    centers = df.select("cell").with_columns(plh3.cell_to_lat("cell").alias("clat"), plh3.cell_to_lng("cell").alias("clon"))
    return df.join(centers, on="cell", how="left").sort("n", descending=True)
