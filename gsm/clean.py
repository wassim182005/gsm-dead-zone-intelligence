"""Typed events -> clean, flagged, located, classified events.

Every rule below is a documented, auditable threshold (see REPORT.md §2).
Rows are *flagged*, not silently dropped; the only rows removed are exact
duplicates (identical in every field), which carry no information.
"""
from __future__ import annotations

import polars as pl
import polars_h3 as plh3

from .config import ALGERIA_BBOX as B

# ---- thresholds -------------------------------------------------------------
STATIONARY_M = 100.0        # start->end displacement below this = vehicle did not move (GPS noise ~10-30 m at 5 dp)
BRIEF_S = 120               # a mobile drop shorter than this = "brief" shadow-zone crossing
JUMP_KMH, JUMP_M = 200.0, 1_000.0     # implied speed + distance impossible for road vehicles -> GPS jump
SUSPECT_KMH = 140.0                    # 140-200 km/h over > 1 km -> suspicious speed
LONG_S, STUCK_S = 6 * 3600, 24 * 3600  # > 6 h very long; > 24 h = session never closed (telemetry anomaly)
FIXED_POINT_DAYS = 30                  # exact same coordinate on >= 30 distinct days = depot / parking / frozen GPS
H3_RES = 8                             # finest stored resolution; coarser ones derived with cell_to_parent

# ---- flag bits --------------------------------------------------------------
FLAGS = {
    "NO_START_GPS": 1, "NO_GPS": 2, "OUT_OF_AREA": 4, "GPS_JUMP": 8, "SPEED_SUSPECT": 16,
    "DUR_ZERO": 32, "DUR_GT_6H": 64, "DUR_GT_24H": 128, "TIME_INVALID": 256, "FIXED_POINT": 512,
}
# flags that make an event unreliable for location / duration statistics
ANOMALY_MASK = FLAGS["OUT_OF_AREA"] | FLAGS["GPS_JUMP"] | FLAGS["DUR_GT_24H"] | FLAGS["TIME_INVALID"]
MOB_UNKNOWN, MOB_STATIONARY, MOB_MOBILE = 0, 1, 2


def _inside(lon: pl.Expr, lat: pl.Expr) -> pl.Expr:
    return lon.is_between(B["lon_min"], B["lon_max"]) & lat.is_between(B["lat_min"], B["lat_max"])


def haversine_m(lat1: pl.Expr, lon1: pl.Expr, lat2: pl.Expr, lon2: pl.Expr) -> pl.Expr:
    p1, p2 = lat1.radians(), lat2.radians()
    a = ((p2 - p1) / 2).sin() ** 2 + p1.cos() * p2.cos() * ((lon2.radians() - lon1.radians()) / 2).sin() ** 2
    return 2 * 6_371_008.8 * a.sqrt().arcsin()


def fixed_points(typed: pl.LazyFrame) -> pl.LazyFrame:
    """Exact anchor coordinates seen on >= FIXED_POINT_DAYS distinct days."""
    lon = pl.coalesce("slon", "elon").alias("lon")
    lat = pl.coalesce("slat", "elat").alias("lat")
    return (typed.select(lon, lat, "file_day").drop_nulls(["lon", "lat"])
            .group_by(["lon", "lat"]).agg(pl.col("file_day").n_unique().alias("fp_days"))
            .filter(pl.col("fp_days") >= FIXED_POINT_DAYS))


def clean_events(typed: pl.LazyFrame, fixed: pl.LazyFrame) -> pl.LazyFrame:
    calc = (pl.col("end") - pl.col("start")).dt.total_seconds()
    lf = (
        typed.unique(subset=["start", "end", "dur_rep_s", "value", "slon", "slat", "elon", "elat"], keep="first", maintain_order=True)
        .with_columns(
            pl.coalesce("slon", "elon").alias("lon"),
            pl.coalesce("slat", "elat").alias("lat"),
            pl.when(pl.col("slat").is_not_null()).then(1).when(pl.col("elat").is_not_null()).then(2).otherwise(0)
              .cast(pl.UInt8).alias("loc_src"),
            haversine_m(pl.col("slat"), pl.col("slon"), pl.col("elat"), pl.col("elon")).alias("dist_m"),
            calc.alias("_calc"),
        )
        .with_columns((pl.col("dist_m") / pl.col("dur_rep_s").clip(lower_bound=1) * 3.6).alias("kmh"))
        .join(fixed, on=["lon", "lat"], how="left", maintain_order="left")  # deterministic row order
    )
    f = FLAGS
    bits = [
        (pl.col("slat").is_null(), f["NO_START_GPS"]),
        (pl.col("lat").is_null(), f["NO_GPS"]),
        ((pl.col("slat").is_not_null() & ~_inside(pl.col("slon"), pl.col("slat")))
         | (pl.col("elat").is_not_null() & ~_inside(pl.col("elon"), pl.col("elat"))), f["OUT_OF_AREA"]),
        ((pl.col("kmh") > JUMP_KMH) & (pl.col("dist_m") > JUMP_M), f["GPS_JUMP"]),
        ((pl.col("kmh") > SUSPECT_KMH) & (pl.col("kmh") <= JUMP_KMH) & (pl.col("dist_m") > JUMP_M), f["SPEED_SUSPECT"]),
        (pl.col("dur_rep_s") == 0, f["DUR_ZERO"]),
        ((pl.col("dur_rep_s") > LONG_S) & (pl.col("dur_rep_s") <= STUCK_S), f["DUR_GT_6H"]),
        (pl.col("dur_rep_s") > STUCK_S, f["DUR_GT_24H"]),
        (pl.col("end").is_null() | pl.col("dur_rep_s").is_null() | (pl.col("_calc") < 0), f["TIME_INVALID"]),
        (pl.col("fp_days").is_not_null(), f["FIXED_POINT"]),
    ]
    flags = pl.sum_horizontal([pl.when(c.fill_null(False)).then(v).otherwise(0) for c, v in bits]).cast(pl.UInt16)
    lf = lf.with_columns(flags.alias("flags"))
    bad_loc = (pl.col("flags") & (f["OUT_OF_AREA"] | f["GPS_JUMP"])) > 0
    lf = lf.with_columns(
        pl.when(pl.col("slat").is_null() | pl.col("elat").is_null() | bad_loc).then(MOB_UNKNOWN)
          .when(pl.col("dist_m") < STATIONARY_M).then(MOB_STATIONARY)
          .otherwise(MOB_MOBILE).cast(pl.UInt8).alias("mob"),
        # duration used in every duration statistic: unknown / never-closed sessions excluded
        pl.when((pl.col("flags") & (f["DUR_GT_24H"] | f["TIME_INVALID"])) > 0).then(None)
          .otherwise(pl.col("dur_rep_s")).cast(pl.Int32).alias("dur_s"),
        pl.when(pl.col("end").is_null()).then(pl.col("start") + pl.duration(seconds=pl.col("dur_rep_s").fill_null(0)))
          .otherwise(pl.col("end")).alias("end"),
        pl.col("start").dt.date().alias("day"),
    )
    # anchor cell (where the drop is attributed) + end cell (where the signal recovered)
    ok_anchor = pl.col("lat").is_not_null() & ~bad_loc
    ok_end = pl.col("elat").is_not_null() & ~bad_loc
    lf = lf.with_columns(
        pl.when(ok_anchor).then(plh3.latlng_to_cell("lat", "lon", H3_RES)).otherwise(None).alias("h8"),
        pl.when(ok_end).then(plh3.latlng_to_cell("elat", "elon", H3_RES)).otherwise(None).alias("e8"),
    )
    return lf.select(
        "start", "end", "day", "dur_rep_s", "dur_s", pl.col("value").cast(pl.Int8),
        pl.col("lon").cast(pl.Float32), pl.col("lat").cast(pl.Float32),
        pl.col("slon").cast(pl.Float32), pl.col("slat").cast(pl.Float32),
        pl.col("elon").cast(pl.Float32), pl.col("elat").cast(pl.Float32),
        "loc_src", pl.col("dist_m").cast(pl.Float32), pl.col("kmh").cast(pl.Float32),
        "mob", "flags", "h8", "e8", "src_format",
    )
