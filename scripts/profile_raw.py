"""Data-quality profile of the typed events (run after `python -m gsm.pipeline typed`).

Output: reports/profile_typed.json - aggregate numbers only, no raw rows.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gsm.config import ALGERIA_BBOX as B, REPORTS_DIR  # noqa: E402
from gsm.pipeline import TYPED_DIR  # noqa: E402


def inside(lon: str, lat: str) -> pl.Expr:
    return pl.col(lon).is_between(B["lon_min"], B["lon_max"]) & pl.col(lat).is_between(B["lat_min"], B["lat_max"])


def main() -> None:
    t0 = time.time()
    df = pl.read_parquet(TYPED_DIR / "*.parquet")
    calc = (pl.col("end") - pl.col("start")).dt.total_seconds()
    diff = pl.col("dur_rep_s") - calc
    q = [0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99, 0.999]
    stats = df.select(
        pl.len().alias("rows"),
        pl.col("other_description").sum().alias("other_description"),
        pl.col("start").is_null().sum().alias("start_unparsed"),
        pl.col("end").is_null().sum().alias("end_unparsed"),
        pl.col("dur_rep_s").is_null().sum().alias("dur_unparsed"),
        pl.col("slat").is_null().sum().alias("start_coord_missing"),
        pl.col("elat").is_null().sum().alias("end_coord_missing"),
        (pl.col("slat").is_null() & pl.col("elat").is_null()).sum().alias("both_coord_missing"),
        ((pl.col("slon") == 0) & (pl.col("slat") == 0)).sum().alias("start_zero_zero"),
        ((pl.col("elon") == 0) & (pl.col("elat") == 0)).sum().alias("end_zero_zero"),
        (pl.col("slat").is_not_null() & ~inside("slon", "slat")).sum().alias("start_outside_bbox"),
        (pl.col("elat").is_not_null() & ~inside("elon", "elat")).sum().alias("end_outside_bbox"),
        (pl.col("slat").is_between(B["lon_min"], B["lon_max"]) & pl.col("slon").is_between(B["lat_min"], B["lat_max"])
         & ~inside("slon", "slat")).sum().alias("start_looks_swapped"),
        pl.col("value").is_null().sum().alias("value_null"),
        pl.col("value").min().alias("value_min"), pl.col("value").max().alias("value_max"),
        (pl.col("start").dt.date() != pl.col("file_day")).sum().alias("start_not_on_file_day"),
        (pl.col("end").dt.date() > pl.col("start").dt.date()).sum().alias("crosses_midnight"),
        ((pl.col("end").dt.date() - pl.col("start").dt.date()).dt.total_days() >= 2).sum().alias("spans_ge_2_midnights"),
        (pl.col("end").dt.truncate("1h") > pl.col("start").dt.truncate("1h")).sum().alias("crosses_hour"),
        (calc < 0).sum().alias("end_before_start"),
        (calc == 0).sum().alias("zero_duration_calc"),
        (pl.col("dur_rep_s") == 0).sum().alias("zero_duration_reported"),
        (diff == 0).sum().alias("dur_exact_match"),
        (diff.abs() <= 2).sum().alias("dur_match_2s"),
        (diff.abs() > 60).sum().alias("dur_mismatch_gt_60s"),
        (pl.col("dur_rep_s") > 6 * 3600).sum().alias("dur_gt_6h"),
        (pl.col("dur_rep_s") > 24 * 3600).sum().alias("dur_gt_24h"),
        pl.col("dur_rep_s").max().alias("dur_max_s"),
        *[pl.col("dur_rep_s").quantile(x).alias(f"dur_q{x}") for x in q],
        pl.col("start").min().alias("start_min"), pl.col("start").max().alias("start_max"),
    ).to_dicts()[0]

    key = ["start", "end", "dur_rep_s", "value", "slon", "slat", "elon", "elat"]
    dup_exact = df.height - df.select(key).unique().height
    dup_cross_file = df.select(key + ["file_day"]).unique().group_by(key).len().filter(pl.col("len") > 1).height
    same_start_coord = df.filter(pl.col("slat").is_not_null()).group_by(["start", "slon", "slat"]).len().filter(pl.col("len") > 1).height

    days = df.group_by("file_day").agg(pl.len().alias("rows")).sort("file_day")
    full = pl.date_range(days["file_day"].min(), days["file_day"].max(), "1d", eager=True)
    missing_days = sorted(set(full.to_list()) - set(days["file_day"].to_list()))
    value_hist = df.group_by("value").len().sort("value").to_dicts()
    by_format = df.group_by("src_format").agg(
        pl.len().alias("rows"),
        pl.col("slat").is_null().mean().alias("start_missing_rate"),
        pl.col("elat").is_null().mean().alias("end_missing_rate"),
        pl.col("dur_rep_s").median().alias("dur_median"),
    ).to_dicts()
    # coordinate precision: decimals present in the text are lost, estimate from values
    prec = df.select(((pl.col("slon") * 1e5).round(0) == (pl.col("slon") * 1e5)).mean().alias("slon_5dp_exact")).to_dicts()[0]
    # repeated exact coordinates on many distinct days (parking / depot / stuck GPS)
    rep = (df.filter(pl.col("slat").is_not_null()).group_by(["slon", "slat"])
             .agg(pl.len().alias("n"), pl.col("file_day").n_unique().alias("days"))
             .filter(pl.col("days") >= 30).sort("n", descending=True))
    out = {
        "stats": stats,
        "exact_duplicates_same_key": dup_exact,
        "keys_in_more_than_one_file": dup_cross_file,
        "same_start_and_coord_groups": same_start_coord,
        "days_present": days.height,
        "missing_days": [str(d) for d in missing_days],
        "rows_per_day": {"min": days["rows"].min(), "p10": days["rows"].quantile(0.1), "median": days["rows"].median(), "max": days["rows"].max()},
        "lowest_days": [{"day": str(r["file_day"]), "rows": r["rows"]} for r in days.sort("rows").head(8).to_dicts()],
        "value_hist": value_hist,
        "by_format": by_format,
        "coord_precision": prec,
        "exact_coords_seen_on_30plus_days": {"n_coords": rep.height, "events_at_them": int(rep["n"].sum()) if rep.height else 0},
        "seconds": round(time.time() - t0, 1),
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "profile_typed.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
