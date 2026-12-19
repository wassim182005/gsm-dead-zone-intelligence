"""Data access for the dashboard - every query answered from the cheapest source.

  whole history, no filter        -> cells_r{res}.parquet (pre-computed, exact medians)
  day-aligned window, res <= 7    -> cell_day_r{res} cube (~70 ms for 3 months at r7)
  hour-of-day / mobility filter,
  sub-day window or res 8         -> scan of the clean events (polars, predicate push-down)

Rates are always divided by *usable* days (healthy logging, selected day types),
never by calendar days: a logging outage must not look like good coverage.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache

import h3
import numpy as np
import polars as pl
import polars_h3 as plh3

from gsm.aggregate import garwood, jeffreys
from gsm.classify import evidence_expr, typology_expr, uncertainty_expr
from gsm.clean import ANOMALY_MASK, BRIEF_S, FLAGS, MOB_MOBILE, MOB_STATIONARY, MOB_UNKNOWN
from gsm.config import MODELS_DIR, PROCESSED_DIR

DAY_TYPES = ("workday", "weekend", "holiday_like")
MOB_CODE = {"stationary": MOB_STATIONARY, "mobile": MOB_MOBILE}


@dataclass(frozen=True)
class Window:
    start: datetime                 # inclusive
    end: datetime                   # exclusive
    hours: tuple[int, int] = (0, 24)  # hour-of-day filter [lo, hi)
    day_types: tuple[str, ...] = DAY_TYPES
    mob: str = "all"                # all | stationary | mobile

    @property
    def day_aligned(self) -> bool:
        return self.start.time() == time(0) and self.end.time() == time(0)

    @property
    def simple(self) -> bool:
        """No hour-of-day / mobility filter."""
        return self.hours == (0, 24) and self.mob == "all"

    @property
    def span_hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600


def child_range(cell: int, res: int, fine: int = 8) -> tuple[int, int]:
    """H3 children of a cell occupy one contiguous integer range -> cheap range filter."""
    if res >= fine:
        return cell, cell
    kids = [h3.str_to_int(c) for c in h3.cell_to_children(h3.int_to_str(cell), fine)]
    return min(kids), max(kids)


@lru_cache(maxsize=400_000)
def ring(cell: int) -> tuple:
    pts = [(round(lng, 5), round(lat, 5)) for lat, lng in h3.cell_to_boundary(h3.int_to_str(cell))]
    return tuple(pts + [pts[0]])


def geojson(cells) -> dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": h3.int_to_str(int(c)), "geometry": {"type": "Polygon", "coordinates": [list(map(list, ring(int(c))))]}}
        for c in cells
    ]}


def _finish(df: pl.DataFrame, usable: int) -> pl.DataFrame:
    """Rates, CIs, persistence and classes for a per-cell aggregate (full schema even when empty: no-data windows)."""
    u = max(usable, 1)
    n = df["n"].to_numpy().astype(float)
    lo, hi = garwood(n)
    k = np.minimum(df["days_deg"].to_numpy().astype(float), u)
    p_lo, p_hi = jeffreys(k, np.full(len(df), float(u)))
    df = df.with_columns(
        pl.Series("rate", n / u), pl.Series("rate_lo", lo / u), pl.Series("rate_hi", hi / u),
        (pl.col("days_deg").clip(upper_bound=u) / u).alias("persist"),
        pl.Series("persist_lo", p_lo), pl.Series("persist_hi", p_hi),
    ).with_columns(pl.col(c).fill_null(0.0).fill_nan(0.0) for c in ["sh_stat", "sh_mob", "sh_brief", "sh_long"])
    df = df.with_columns(evidence_expr(), typology_expr(int(usable)), uncertainty_expr())
    return df.with_columns(plh3.cell_to_lat("cell").alias("clat"), plh3.cell_to_lng("cell").alias("clon"))


class Store:
    def __init__(self, root=PROCESSED_DIR):
        self.root = root
        self.days = pl.read_parquet(root / "days.parquet")
        self.hours = pl.read_parquet(root / "hours.parquet")
        self.hour_r4 = pl.read_parquet(root / "hour_r4.parquet")
        self.cubes = {r: pl.read_parquet(root / f"cell_day_r{r}.parquet") for r in (4, 5, 6, 7)}
        self.static = {r: pl.read_parquet(root / f"cells_r{r}.parquet") for r in (4, 5, 6, 7, 8)}
        self.events = pl.scan_parquet(str(root / "events" / "*.parquet"))
        # GPS jumps have no cell (their position is discarded); ~39 k rows kept in memory so the map can
        # show the ones touching a selected cell - in red, as excluded evidence
        self.jumps = self.events.filter((pl.col("flags") & FLAGS["GPS_JUMP"]) > 0).select(
            "start", "end", "day", "dur_s", "dur_rep_s", "value", "slon", "slat", "elon", "elat", "dist_m", "kmh", "mob", "flags").collect()
        self.first_day: date = self.days["day"].min()
        self.last_day: date = self.days["day"].max()
        self.t0 = datetime.combine(self.first_day, time())
        self.t1 = datetime.combine(self.last_day, time()) + timedelta(days=1)
        self.models = self._load_models()

    def _load_models(self) -> dict:
        out = {}
        for name in ["hotspot_forecast", "hotspot_backtest", "national_forecast", "national_backtest",
                     "incidents", "anomaly_top", "anomaly_cells", "model_card", "changes", "trajectories"]:
            for ext in ("parquet", "json"):
                p = MODELS_DIR / f"{name}.{ext}"
                if p.exists():
                    # read into memory (no memory map): the models stage can then rewrite the files while the app runs
                    out[name] = (pl.read_parquet(p, memory_map=False) if ext == "parquet"
                                 else __import__("json").loads(p.read_text(encoding="utf-8")))
        return out

    # ------------------------------------------------------------------ days
    def full_window(self) -> Window:
        return Window(self.t0, self.t1)

    def is_full(self, w: Window) -> bool:
        return w.start <= self.t0 and w.end >= self.t1 and w.simple and set(w.day_types) == set(DAY_TYPES)

    def usable_days(self, w: Window) -> pl.Series:
        d0 = w.start.date()
        d1 = (w.end - timedelta(microseconds=1)).date()
        return self.days.filter(
            pl.col("day").is_between(d0, d1) & pl.col("logging").is_in(["ok", "partial"]) & pl.col("day_type").is_in(list(w.day_types))
        )["day"]

    def coverage(self, w: Window) -> dict:
        d0, d1 = w.start.date(), (w.end - timedelta(microseconds=1)).date()
        cal = self.days.filter(pl.col("day").is_between(d0, d1))
        h = self.hours.filter(pl.col("hour").is_between(w.start, w.end, closed="left"))
        return {
            "calendar_days": cal.height,
            "usable_days": int(cal.filter(pl.col("logging").is_in(["ok", "partial"])).height),
            "missing_days": int(cal.filter(pl.col("logging") == "missing").height),
            "outage_days": int(cal.filter(pl.col("logging") == "outage").height),
            "gap_hours": int(h.filter(pl.col("logging") != "ok").height),
            "hours": h.height,
        }

    # ------------------------------------------------------------------ events
    def _events(self, w: Window) -> pl.LazyFrame:
        days = self.usable_days(w)
        lf = self.events.filter(pl.col("start").is_between(w.start, w.end, closed="left") & pl.col("day").is_in(days.implode()))
        if w.hours != (0, 24):
            lf = lf.filter(pl.col("start").dt.hour().is_between(w.hours[0], w.hours[1] - 1))
        if w.mob in MOB_CODE:
            lf = lf.filter(pl.col("mob") == MOB_CODE[w.mob])
        return lf

    # ------------------------------------------------------------------ cells
    def cell_metrics(self, res: int, w: Window) -> pl.DataFrame:
        return self._cell_metrics_cached(res, w)

    @lru_cache(maxsize=64)
    def _cell_metrics_cached(self, res: int, w: Window) -> pl.DataFrame:
        if self.is_full(w):
            return self.static[res]
        usable = self.usable_days(w)
        if res in self.cubes and w.day_aligned and w.simple:
            cube = self.cubes[res].filter(pl.col("day").is_in(usable.implode()))
            df = cube.group_by("cell").agg(
                pl.col("n").sum(), pl.col("n_rec").sum(), pl.col("n_path").sum(), pl.col("n_anom").sum(),
                (pl.col("dur_sum").sum() / pl.col("n_dur").sum()).alias("dur_mean"),
                (pl.col("n_stat").sum() / pl.col("n").sum()).alias("sh_stat"),
                (pl.col("n_mob").sum() / pl.col("n").sum()).alias("sh_mob"),
                (pl.col("n_brief").sum() / pl.col("n").sum()).alias("sh_brief"),
                (pl.col("n_long").sum() / pl.col("n").sum()).alias("sh_long"),
                (pl.col("n") > 0).sum().alias("days_deg"),
            )
            return _finish(df, usable.len())
        lf = self._events(w)
        cell = plh3.cell_to_parent("h8", res) if res < 8 else pl.col("h8")
        ecell = plh3.cell_to_parent("e8", res) if res < 8 else pl.col("e8")
        drops = lf.filter(pl.col("h8").is_not_null()).group_by(cell.alias("cell")).agg(
            pl.len().alias("n"),
            pl.col("dur_s").mean().alias("dur_mean"),
            (pl.col("mob") == MOB_STATIONARY).mean().alias("sh_stat"),
            (pl.col("mob") == MOB_MOBILE).mean().alias("sh_mob"),
            ((pl.col("mob") == MOB_MOBILE) & (pl.col("dur_s") <= BRIEF_S)).mean().alias("sh_brief"),
            (pl.col("dur_s") >= 1800).mean().alias("sh_long"),
            pl.col("day").n_unique().alias("days_deg"),
            ((pl.col("flags") & ANOMALY_MASK) > 0).sum().alias("n_anom"),
        )
        rec = lf.filter(pl.col("e8").is_not_null()).group_by(ecell.alias("cell")).agg(pl.len().alias("n_rec"))
        df = drops.join(rec, on="cell", how="full", coalesce=True).collect().with_columns(
            pl.col("n", "n_rec", "days_deg", "n_anom").fill_null(0), pl.lit(0).alias("n_path"))
        return _finish(df, usable.len())

    def cell_events(self, cell: int, res: int, w: Window, limit: int | None = None) -> pl.DataFrame:
        lo, hi = child_range(cell, res)
        lf = self._events(w).filter(pl.col("h8").is_between(lo, hi))
        df = lf.select("start", "end", "dur_s", "dur_rep_s", "value", "slon", "slat", "elon", "elat", "lon", "lat", "dist_m", "kmh", "mob",
                       "flags", "loc_src", "day").collect()
        if limit and df.height > limit:
            df = df.sample(limit, seed=7)
        return df

    def running_at(self, w: Window, cell: int | None = None, res: int | None = None, limit: int | None = None) -> tuple[pl.DataFrame, int]:
        """Drops that started up to 24 h before the window and were still running when it opened (the longest `limit`)."""
        w0 = Window(w.start - timedelta(hours=24), w.start, (0, 24), w.day_types, w.mob)
        lf = self._events(w0).filter(pl.col("end") > w.start)
        if cell is not None:
            lo, hi = child_range(cell, res)
            lf = lf.filter(pl.col("h8").is_between(lo, hi))
        df = lf.select("start", "end", "dur_s", "mob").collect()
        n = df.height
        if limit and n > limit:
            df = df.sort("dur_s", descending=True, nulls_last=True).head(limit)
        return df, n

    def cell_jumps(self, cell: int, res: int, w: Window, limit: int = 300) -> pl.DataFrame:
        """GPS jumps (impossible implied speed) starting or ending in the cell, for the window's usable days."""
        j = self.jumps.filter(pl.col("start").is_between(w.start, w.end, closed="left")
                              & pl.col("day").is_in(self.usable_days(w).implode()))
        if w.hours != (0, 24):
            j = j.filter(pl.col("start").dt.hour().is_between(w.hours[0], w.hours[1] - 1))
        if j.is_empty():
            return j
        j = j.filter((plh3.latlng_to_cell("slat", "slon", res) == cell) | (plh3.latlng_to_cell("elat", "elon", res) == cell))
        return j.sample(limit, seed=7) if j.height > limit else j

    def cell_recoveries(self, cell: int, res: int, w: Window) -> int:
        lo, hi = child_range(cell, res)
        return self._events(w).filter(pl.col("e8").is_between(lo, hi)).select(pl.len()).collect().item()

    # ------------------------------------------------------------------ national / regional time
    def _window_hours(self, w: Window) -> pl.DataFrame:
        """National hourly rows inside the window, on usable days, within the hour-of-day filter."""
        return self.hours.filter(pl.col("day").is_in(self.usable_days(w).implode()) & pl.col("hour").is_between(w.start, w.end, closed="left")
                                 & pl.col("hr").is_between(w.hours[0], w.hours[1] - 1))

    def kpis(self, w: Window) -> dict:
        """Three time quantities, never mixed (REPORT §3.5):
             n            drops that START in the window
             degraded_h   degraded time ACCUMULATED inside the window (drops split at hour boundaries)
             mean_dur_s   full duration of the drops that start in the window
        """
        cov = self.coverage(w)
        if w.day_aligned and w.simple:
            d = self.days.filter(pl.col("day").is_in(self.usable_days(w).implode()))
            n = int(d["n"].sum() or 0)
            out = {
                "n": n,
                "dur_started_h": float(d["outage_h"].sum() or 0),
                "sh_stat": float((d["sh_stat"] * d["n"]).sum() / max(n, 1)),
                "sh_mob": float((d["sh_mob"] * d["n"]).sum() / max(n, 1)),
                "n_jump": int(d["n_jump"].sum() or 0),
            }
        else:
            agg = self._events(w).select(
                pl.len().alias("n"), (pl.col("dur_s").cast(pl.Float64).sum() / 3600).alias("dur_started_h"),   # Int32 would overflow
                (pl.col("mob") == MOB_STATIONARY).mean().alias("sh_stat"),
                (pl.col("mob") == MOB_MOBILE).mean().alias("sh_mob"),
                ((pl.col("flags") & FLAGS["GPS_JUMP"]) > 0).sum().alias("n_jump"),
            ).collect().to_dicts()[0]
            out = {k: (v or 0) for k, v in agg.items()}
        hrs = self._window_hours(w)
        if w.mob == "all":                       # exact: the hourly table already splits every drop at hour boundaries
            out["degraded_h"], out["degraded_exact"] = float(hrs["outage_s"].sum() or 0) / 3600, True
            first = hrs.sort("hour").head(1)
            out["carried"] = int((first["active"] - first["started"]).sum() or 0) if first.height else 0
        else:                                    # no hourly table per mobility class: full durations of started drops
            out["degraded_h"], out["degraded_exact"], out["carried"] = out["dur_started_h"], False, None
        out["mean_dur_s"] = out["dur_started_h"] * 3600 / max(out["n"], 1)
        out["usable_hours"] = int(hrs.height)
        out["per_day"] = out["n"] / max(self.usable_days(w).len(), 1)
        out.update(cov)
        return out

    def same_hours_expected(self, w: Window) -> tuple[float, str] | None:
        """For a sub-day window: drops usually started in the same clock hours on usable days of the same day type."""
        if w.mob != "all" or w.span_hours >= 24:
            return None
        day = self.days.filter(pl.col("day") == w.start.date())
        if day.is_empty() or day["day_type"][0] == "no_data":
            return None
        dtype = day["day_type"][0]
        hrs = sorted({(w.start + timedelta(hours=k)).hour for k in range(int(round(w.span_hours)))})
        hrs = [h for h in hrs if w.hours[0] <= h < w.hours[1]]
        ok = self.days.filter(pl.col("logging").is_in(["ok", "partial"]) & (pl.col("day_type") == dtype))["day"]
        per_day = (self.hours.filter(pl.col("day").is_in(ok.implode()) & pl.col("hr").is_in(hrs))
                   .group_by("day").agg(pl.col("started").sum())["started"])
        return (float(per_day.mean() or 0), dtype) if per_day.len() else None

    def hourly(self, w: Window, r4: int | None = None) -> pl.DataFrame:
        """Hourly national (or r4-region) series of the window, honouring the hour-of-day and day-type filters (rows outside
        them are left out; no-data days are kept so they stay hatched). The hourly tables carry no drop-type split."""
        base = self.hours.filter(pl.col("hour").is_between(w.start, w.end, closed="left"))
        # an hour of an outage day can be logged (9 Dec 2023 05-08 h, 17 Dec after 10 h): every total of the dashboard
        # leaves those days out, so here too they are 'no data' (hatched), never counted
        bad_days = self.days.filter(~pl.col("logging").is_in(["ok", "partial"]))["day"].implode()
        base = base.with_columns(
            pl.when(pl.col("day").is_in(bad_days)).then(pl.lit("outage")).otherwise(pl.col("logging")).alias("logging"),
            *[pl.when(pl.col("day").is_in(bad_days)).then(0).otherwise(pl.col(c)).alias(c) for c in ("started", "active", "outage_s")])
        if w.hours != (0, 24):
            base = base.filter(pl.col("hr").is_between(w.hours[0], w.hours[1] - 1))
        if set(w.day_types) != set(DAY_TYPES):
            keep = self.days.filter(pl.col("day_type").is_in(list(w.day_types)) | (pl.col("day_type") == "no_data"))["day"]
            base = base.filter(pl.col("day").is_in(keep.implode()))
        if r4 is None:
            return base
        reg = self.hour_r4.filter((pl.col("r4") == r4) & pl.col("hour").is_between(w.start, w.end, closed="left"))
        # same columns as the national series (incl. 'day': long windows aggregate the region daily too)
        out = base.select("hour", "day", "logging", "expected").join(reg.drop("r4"), on="hour", how="left", maintain_order="left").with_columns(
            pl.col("started", "active", "outage_s").fill_null(0))
        return out.with_columns(*[pl.when(pl.col("logging") == "outage").then(0).otherwise(pl.col(c)).alias(c)
                                  for c in ("started", "active", "outage_s")])      # outage days: no data in the region too

    @lru_cache(maxsize=8)
    def month_rhythm(self, day_types: tuple) -> pl.DataFrame:
        """Small multiples of the daily rhythm: for each month, the share of its drops started in each clock hour
        (usable days of the chosen day types only), so the SHAPE of the day is compared, not the volume."""
        ok = self.days.filter(pl.col("logging").is_in(["ok", "partial"]) & pl.col("day_type").is_in(list(day_types))).select("day")
        mon = pl.col("day").dt.truncate("1mo").alias("month")
        ud = ok.with_columns(mon).group_by("month").agg(pl.len().alias("ud"))
        p = self.hours.join(ok, on="day").with_columns(mon).group_by(["month", "hr"]).agg(pl.col("started").sum()).join(ud, on="month")
        tot = p.group_by("month").agg(pl.col("started").sum().alias("tot"))
        return (p.join(tot, on="month").with_columns((pl.col("started") / pl.col("tot") * 100).alias("share"),
                                                      (pl.col("started") / pl.col("ud")).alias("per_day")).sort(["month", "hr"]))

    def hour_profile(self, w: Window) -> pl.DataFrame:
        """Mean drops started per clock hour, per usable day (activity-normalised); honours the drop-type filter."""
        if w.mob != "all":
            return self._hour_profile_mob(w)
        days = self.usable_days(w)
        h = self.hours.filter(pl.col("day").is_in(days.implode()) & pl.col("hour").is_between(w.start, w.end, closed="left"))
        return h.group_by("hr").agg((pl.col("started").sum() / max(days.len(), 1)).alias("per_day"),
                                    (pl.col("outage_s").sum() / 60 / max(days.len(), 1)).alias("outage_min_per_day")).sort("hr")

    @lru_cache(maxsize=32)
    def _hour_profile_mob(self, w: Window) -> pl.DataFrame:
        days = self.usable_days(w)
        h = (self._events(Window(w.start, w.end, (0, 24), w.day_types, w.mob)).group_by(pl.col("start").dt.hour().alias("hr"))
             .agg(pl.len().alias("n")).collect())
        return h.with_columns((pl.col("n") / max(days.len(), 1)).alias("per_day"), pl.lit(None, dtype=pl.Float64).alias("outage_min_per_day")) \
                .select("hr", "per_day", "outage_min_per_day").sort("hr")

    # ------------------------------------------------------------------ priorities: dead-zone zones (gsm/zones.py)
    @lru_cache(maxsize=32)
    def _deg_by_cell7(self, w: Window) -> pl.DataFrame:
        """Drop time (h, full durations of drops started in the window) per r7 cell: all drops, without inferred
        positions (no start GPS), without any GPS / session flag."""
        bad = FLAGS["GPS_JUMP"] | FLAGS["OUT_OF_AREA"] | FLAGS["SPEED_SUSPECT"] | FLAGS["FIXED_POINT"] | FLAGS["DUR_GT_24H"] | FLAGS["TIME_INVALID"]
        return (self._events(w).filter(pl.col("h8").is_not_null())
                .with_columns(plh3.cell_to_parent("h8", 7).alias("cell"), (pl.col("dur_s").fill_null(0) / 3600).alias("h"))
                .group_by("cell").agg(pl.col("h").sum().alias("deg_all"), pl.col("h").filter(pl.col("loc_src") != 2).sum().alias("deg_gps"),
                                      pl.col("h").filter((pl.col("flags") & bad) == 0).sum().alias("deg_clean")).collect())

    @lru_cache(maxsize=32)
    def zones(self, w: Window) -> pl.DataFrame:
        """Connected clusters of hot r7 cells for the window, ranked by degraded time, with a recent trend and
        a sensitivity check: the rank again without inferred positions, without flagged drops, moving drops only."""
        from gsm.zones import find_zones
        m = self.cell_metrics(7, w)
        zones, members = find_zones(m)
        if zones.is_empty():
            return zones
        # exact drop time per member cell from the events, three ways (same metric for the ranking and its check)
        deg = self._deg_by_cell7(w)
        mm = (members.join(m.select("cell", "n", "sh_stat", "persist"), on="cell", how="left")
              .join(deg, on="cell", how="left").fill_null(0))
        days = self.usable_days(w)
        nd = max(days.len(), 1)
        agg = mm.group_by("rank").agg(pl.col("deg_all").sum().alias("deg_h"), pl.col("deg_gps").sum().alias("s_gps"),
                                      pl.col("deg_clean").sum().alias("s_clean"), (pl.col("n") * pl.col("sh_stat")).sum().alias("n_stat"))
        z = zones.join(agg, on="rank", how="left")
        # recent trend: the zone's share of national drops in the window's last 28 days vs the whole window
        trend = None
        if nd >= 56:
            last = days.filter(days >= days.max() - timedelta(days=27))
            cube = self.cubes[7].filter(pl.col("day").is_in(days.implode()))
            nat_all, nat_last = cube["n"].sum(), cube.filter(pl.col("day").is_in(last.implode()))["n"].sum()
            zc = cube.join(members, on="cell", how="inner")
            za = zc.group_by("rank").agg(pl.col("n").sum().alias("za"),
                                          pl.col("n").filter(pl.col("day").is_in(last.implode())).sum().alias("zl"))
            trend = za.with_columns(((pl.col("zl") / max(nat_last, 1)) / (pl.col("za") / max(nat_all, 1))).alias("trend")).select("rank", "trend")
        z = z.join(trend, on="rank", how="left") if trend is not None else z.with_columns(pl.lit(None, dtype=pl.Float64).alias("trend"))
        z = z.with_columns((pl.col("deg_h") / nd).alias("deg_h_day"), (pl.col("drops") / nd).alias("drops_day"),
                           (pl.col("n_stat") / pl.col("drops").clip(lower_bound=1)).alias("sh_stat"))
        z = z.sort("deg_h", descending=True).with_row_index("prio", offset=1)
        # sensitivity on the SAME metric as the priority (drop time): rank again without drops whose position was
        # inferred from their end point, and without drops carrying any GPS or session flag
        z = z.with_columns(pl.col("prio").cast(pl.Int64).alias("r_all"))
        for col, name in (("s_gps", "r_gps"), ("s_clean", "r_clean")):
            z = z.with_columns(pl.col(col).rank("ordinal", descending=True).cast(pl.Int64).alias(name))
        z = z.with_columns(pl.max_horizontal((pl.col(c) - pl.col("r_all")).abs() for c in ("r_gps", "r_clean")).alias("shift"))
        return z

    # ------------------------------------------------------------------ discoveries
    @lru_cache(maxsize=8)
    def _weeks(self, res: int) -> tuple[pl.DataFrame, pl.DataFrame]:
        wk = (self.days.filter(pl.col("logging").is_in(["ok", "partial"])).select("day")
              .with_columns((pl.col("day") - pl.duration(days=pl.col("day").dt.weekday() % 7)).alias("week")))
        ud = wk.group_by("week").agg(pl.len().alias("ud"))
        nat = self.cubes[res].join(wk, on="day", how="inner").group_by("week").agg(pl.col("n").sum().alias("N"))
        return wk, ud.join(nat, on="week", how="left").sort("week")

    @lru_cache(maxsize=32)
    def drill(self, cell: int, res: int, prev: date, week: date, to: int = 7) -> pl.DataFrame:
        """Where inside a cell a weekly change happened: its r`to` descendants' drops in week `prev` and week `week`,
        sorted by their part of the cell's net change (the r7 cube, so the sums are those of the change test)."""
        if to <= res or to not in self.cubes:
            return pl.DataFrame()
        p0, w0 = prev, week
        usable = self.days.filter(pl.col("logging").is_in(["ok", "partial"]))["day"].implode()   # the change test's own days
        cube = self.cubes[to].filter(pl.col("day").is_between(p0, w0 + timedelta(days=6)) & pl.col("day").is_in(usable))
        cube = cube.filter(plh3.cell_to_parent("cell", res) == cell) if res < to else cube
        g = cube.group_by("cell").agg(pl.col("n").filter(pl.col("day") < w0).sum().alias("n_prev"),
                                      pl.col("n").filter(pl.col("day") >= w0).sum().alias("n_now"))
        net = float(g["n_now"].sum() - g["n_prev"].sum()) if g.height else 0.0
        return (g.with_columns((pl.col("n_now") - pl.col("n_prev")).alias("delta"))
                .with_columns((pl.col("delta") / net if net else pl.lit(None, pl.Float64)).alias("part"))
                .sort(pl.col("delta").abs(), descending=True))

    def weekly_share(self, cell: int, res: int) -> pl.DataFrame:
        """Weekly drops of a cell and its share of national drops (weeks with < 5 usable days left as gaps)."""
        wk, nat = self._weeks(res)
        c = self.cubes[res].filter(pl.col("cell") == cell).join(wk, on="day", how="inner").group_by("week").agg(pl.col("n").sum())
        out = nat.join(c, on="week", how="left").with_columns(pl.col("n").fill_null(0))
        return out.with_columns(pl.when(pl.col("ud") >= 5).then(pl.col("n") / pl.col("N") * 100).otherwise(None).alias("share"))

    @lru_cache(maxsize=32)
    def case_evidence(self, cell: int, res: int, prev: date) -> dict:
        """Forensics of one discovery: the cell's drops over the week before, the change week and the week after."""
        t0 = datetime.combine(prev, time())
        ev = self.cell_events(cell, res, Window(t0, t0 + timedelta(days=21)))
        bad = FLAGS["GPS_JUMP"] | FLAGS["OUT_OF_AREA"] | FLAGS["SPEED_SUSPECT"] | FLAGS["FIXED_POINT"] | FLAGS["DUR_GT_24H"] | FLAGS["TIME_INVALID"]
        ev = ev.with_columns(((pl.col("loc_src") != 2) & ((pl.col("flags") & bad) == 0)).alias("robust"), pl.col("start").dt.date().alias("d"))
        days = pl.DataFrame({"d": [prev + timedelta(days=k) for k in range(21)]})
        daily = days.join(ev.group_by("d").agg(pl.len().alias("n"), pl.col("robust").sum().alias("r")), on="d", how="left").fill_null(0)
        usable = set(self.days.filter(pl.col("logging").is_in(["ok", "partial"]))["day"].to_list())
        daily = daily.with_columns(pl.Series("usable", [d in usable for d in daily["d"].to_list()]))
        wk = [daily.slice(7 * i, 7) for i in range(3)]
        out = {"daily": daily, "n_w": [int(x["n"].sum()) for x in wk], "r_w": [int(x["r"].sum()) for x in wk]}
        chg = daily.slice(7, 7)
        if chg["n"].sum() == 0:
            return out
        pk = chg.sort("n", descending=True).row(0, named=True)
        before = daily.slice(0, 7).filter(pl.col("usable"))
        base = float(before["n"].mean()) if before.height else 0.0
        pe = ev.filter(pl.col("d") == pk["d"])
        hrs = pe.group_by(pl.col("start").dt.hour().alias("h")).agg(pl.len().alias("n"))
        usual = (ev.filter(pl.col("d").is_in(before["d"].implode())).group_by(pl.col("start").dt.hour().alias("h"))
                 .agg((pl.len() / max(before.height, 1)).alias("n")))
        active = hrs.filter(pl.col("n") >= max(5, 0.02 * pk["n"]))["h"]
        out.update(peak_day=pk["d"], peak_n=int(pk["n"]), peak_r=int(pk["r"]), base_day=base,
                   peak_hours=hrs.sort("h"), usual_hours=usual.sort("h"),
                   h_first=int(active.min()) if active.len() else None, h_last=int(active.max()) if active.len() else None,
                   n_hours=int(active.len()), positions=int(pe.select(pl.col("lat").round(3), pl.col("lon").round(3)).unique().height),
                   sh_stat=float((pe["mob"] == MOB_STATIONARY).mean()), med_min=float((pe["dur_s"].median() or 0) / 60),
                   # three classes, never two: 'unknown' (a start or end position missing) is not 'moving'
                   n_mov=int((pe["mob"] == MOB_MOBILE).sum()), n_stat=int((pe["mob"] == MOB_STATIONARY).sum()),
                   n_unk=int((pe["mob"] == MOB_UNKNOWN).sum()))
        return out

    def evidence_quality(self, cell: int, res: int, w: Window) -> dict:
        ev = self.cell_events(cell, res, w)
        if ev.is_empty():
            return {"n": 0, "inferred": 0.0, "flagged": 0.0, "stationary": 0.0}
        susp = FLAGS["SPEED_SUSPECT"] | FLAGS["FIXED_POINT"] | FLAGS["DUR_GT_24H"]
        return {"n": ev.height, "inferred": float((ev["loc_src"] == 2).mean()), "flagged": float(((ev["flags"] & susp) > 0).mean()),
                "stationary": float((ev["mob"] == MOB_STATIONARY).mean())}

    # ------------------------------------------------------------------ a period made of several windows (B minus A)
    def kpis_multi(self, parts: list[Window]) -> dict:
        ks = [self.kpis(p) for p in parts]
        n = sum(k["n"] for k in ks)
        out = {c: sum(k[c] for k in ks) for c in ("n", "usable_days", "calendar_days", "missing_days", "outage_days",
                                                   "degraded_h", "dur_started_h", "n_jump", "usable_hours")}
        out.update(sh_stat=sum(k["sh_stat"] * k["n"] for k in ks) / max(n, 1), sh_mob=sum(k["sh_mob"] * k["n"] for k in ks) / max(n, 1),
                   degraded_exact=all(k["degraded_exact"] for k in ks))
        out["per_day"] = n / max(out["usable_days"], 1)
        out["mean_dur_s"] = out["dur_started_h"] * 3600 / max(n, 1)
        return out

    def hour_profile_multi(self, parts: list[Window]) -> pl.DataFrame:
        us = [self.usable_days(p).len() for p in parts]
        if not parts or sum(us) == 0:
            return pl.DataFrame(schema={"hr": pl.Int8, "per_day": pl.Float64})
        f = pl.concat([self.hour_profile(p).select(pl.col("hr").cast(pl.Int8), (pl.col("per_day") * u).alias("tot")) for p, u in zip(parts, us)])
        return f.group_by("hr").agg((pl.col("tot").sum() / sum(us)).alias("per_day")).sort("hr")

    def weekday_profile_multi(self, parts: list[Window]) -> pl.DataFrame:
        f = pl.concat([self.weekday_profile(p) for p in parts]) if parts else self.weekday_profile(Window(self.t0, self.t0))
        return f.group_by("wd").agg(((pl.col("per_day") * pl.col("days")).sum() / pl.col("days").sum()).alias("per_day"),
                                    pl.col("days").sum()).sort("wd")

    def weekday_profile(self, w: Window) -> pl.DataFrame:
        """Mean drops started per usable day, by weekday; honours the drop-type and hour-of-day filters."""
        usable = self.usable_days(w)
        if w.mob == "all" and w.hours == (0, 24) and w.day_aligned:
            d = self.days.filter(pl.col("day").is_in(usable.implode()))
            return d.group_by("wd").agg(pl.col("n").mean().cast(pl.Float64).alias("per_day"), pl.len().alias("days")).sort("wd")
        if w.mob == "all":         # part of a day (an hour window) or an hour filter: the national hourly table, exactly those hours
            h0, h1 = w.hours
            cnt = (self.hours.filter(pl.col("day").is_in(usable.implode()) & pl.col("hour").is_between(w.start, w.end, closed="left")
                                     & pl.col("hr").is_between(h0, h1 - 1))
                   .group_by("day").agg(pl.col("started").sum().alias("n")))
        else:
            cnt = self._events(w).group_by("day").agg(pl.len().alias("n")).collect()
        d = (pl.DataFrame({"day": usable}).join(cnt, on="day", how="left")
             .join(self.days.select("day", "wd"), on="day", how="left").with_columns(pl.col("n").fill_null(0)))
        return d.group_by("wd").agg(pl.col("n").mean().cast(pl.Float64).alias("per_day"), pl.len().alias("days")).sort("wd")
