"""End-to-end reproducible pipeline.

    python -m gsm.pipeline            # all stages
    python -m gsm.pipeline typed      # one stage

Stages (each reads the previous stage's parquet, so any stage can be re-run):
  typed     raw CSV (3 schema variants) -> data/interim/typed/YYYY-MM.parquet
  clean     typing checks, interval repair, GPS/telemetry flags, mobility class, H3 cells
  aggregate cubes for the dashboard (cell x day, national hour, calendar, evidence)
  models    anomaly scoring + hotspot / duration forecasting with backtests
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict

import polars as pl

from .config import INTERIM_DIR, PROCESSED_DIR, REPORTS_DIR  # noqa: F401
from .ingest import parse_events, read_raw_file
from .io import discover_raw_files

TYPED_DIR = INTERIM_DIR / "typed"


def stage_typed() -> None:
    TYPED_DIR.mkdir(parents=True, exist_ok=True)
    by_month: dict[str, list] = defaultdict(list)
    for day, path in discover_raw_files():
        by_month[f"{day:%Y-%m}"].append((day, path))
    for month, items in by_month.items():
        frames = [parse_events(read_raw_file(p, d)).collect() for d, p in items]
        df = pl.concat(frames, how="vertical_relaxed").sort("start", nulls_last=True, maintain_order=True)
        df.write_parquet(TYPED_DIR / f"{month}.parquet", compression="zstd", statistics=True)
        print(f"  typed {month}: {len(items)} files, {df.height:,} rows")


EVENTS_DIR = PROCESSED_DIR / "events"


def stage_clean() -> None:
    from .clean import FLAGS, clean_events, fixed_points

    EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    fixed = fixed_points(pl.scan_parquet(TYPED_DIR / "*.parquet")).collect()
    print(f"  fixed points (exact coord on >=30 days): {fixed.height:,}")
    report = {"rows_in": 0, "rows_out": 0, "flags": {k: 0 for k in FLAGS}, "mob": {0: 0, 1: 0, 2: 0}}
    for path in sorted(TYPED_DIR.glob("*.parquet")):
        typed = pl.scan_parquet(path)
        n_in = typed.select(pl.len()).collect().item()
        ev = clean_events(typed, fixed.lazy()).collect().sort("start", maintain_order=True)
        ev.write_parquet(EVENTS_DIR / path.name, compression="zstd", statistics=True, row_group_size=131_072)
        report["rows_in"] += n_in
        report["rows_out"] += ev.height
        for k, bit in FLAGS.items():
            report["flags"][k] += int(((ev["flags"] & bit) > 0).sum())
        for m, c in ev.group_by("mob").len().iter_rows():
            report["mob"][m] += c
        print(f"  clean {path.stem}: {n_in:,} -> {ev.height:,}")
    report["duplicates_removed"] = report["rows_in"] - report["rows_out"]
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "clean_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))


def stage_aggregate() -> None:
    import polars_h3 as plh3

    from . import aggregate as ag
    from .clean import ANOMALY_MASK, FLAGS, MOB_MOBILE, MOB_STATIONARY
    from .config import RAMADAN

    out = PROCESSED_DIR
    months = sorted(EVENTS_DIR.glob("*.parquet"))
    file_days = [d for d, _ in discover_raw_files()]

    # -- hourly, overlap-split: national + per r4 region (month by month, re-summed)
    nat, reg = [], []
    for m in months:
        ev = pl.scan_parquet(m).with_columns(
            pl.when(pl.col("h8").is_not_null()).then(plh3.cell_to_parent("h8", 4)).alias("r4"))
        nat.append(ag.hourly_overlap(ev).collect())
        reg.append(ag.hourly_overlap(ev.filter(pl.col("r4").is_not_null()), by=["r4"]).collect())
    s = [pl.col(c).sum() for c in ("started", "active", "outage_s")]
    hours = pl.concat(nat).group_by("hour").agg(s).sort("hour")
    hour_r4 = pl.concat(reg).group_by(["r4", "hour"]).agg(s).sort(["r4", "hour"])
    hours, days_log = ag.logging_health(hours, file_days)
    hours.write_parquet(out / "hours.parquet")
    hour_r4.write_parquet(out / "hour_r4.parquet")
    print(f"  hours: {hours.height:,}  hour_r4: {hour_r4.height:,}")

    # -- daily national series + activity / exposure proxies
    ev_all = pl.scan_parquet(EVENTS_DIR / "*.parquet")
    daily = ev_all.group_by("day").agg(
        pl.len().alias("n"),
        pl.col("h8").is_not_null().sum().alias("n_loc"),
        (pl.col("dur_s").cast(pl.Float64).sum() / 3600).alias("outage_h"),
        pl.col("dur_s").median().alias("dur_med"),
        (pl.col("mob") == MOB_STATIONARY).mean().alias("sh_stat"),
        (pl.col("mob") == MOB_MOBILE).mean().alias("sh_mob"),
        ((pl.col("flags") & ANOMALY_MASK) > 0).sum().alias("n_anom"),
        ((pl.col("flags") & FLAGS["GPS_JUMP"]) > 0).sum().alias("n_jump"),
        ((pl.col("flags") & FLAGS["NO_START_GPS"]) > 0).mean().alias("sh_no_start_gps"),
        plh3.cell_to_parent("h8", 7).n_unique().alias("active_r7"),
    ).collect()
    days = days_log.join(daily, on="day", how="left").with_columns(
        pl.col("day").dt.weekday().alias("wd"),
        pl.any_horizontal([pl.col("day").is_between(a, b) for a, b in RAMADAN]).alias("ramadan"),
    )
    exp = days.filter(pl.col("logging") == "ok").group_by("wd").agg(pl.col("n").median().alias("n_expected_wd"))
    days = days.join(exp, on="wd", how="left").with_columns((pl.col("n") / pl.col("n_expected_wd")).alias("activity_ratio"))
    days = days.with_columns(
        pl.when(pl.col("logging").is_in(["missing", "outage"])).then(pl.lit("no_data"))
          .when(pl.col("activity_ratio") < 0.35).then(pl.lit("holiday_like"))
          .when(pl.col("wd").is_in([5, 6])).then(pl.lit("weekend"))
          .otherwise(pl.lit("workday")).alias("day_type"),
        (pl.col("n") / pl.col("active_r7")).alias("events_per_active_cell"),
    ).sort("day")
    days.write_parquet(out / "days.parquet")
    usable = days.filter(pl.col("logging").is_in(["ok", "partial"]))["day"].to_list()
    ok_days = len(usable)
    print(f"  days: {days.height} ({ok_days} usable)  logging: {days.group_by('logging').len().sort('logging').rows()}")

    # -- path evidence (res 7), month by month
    paths7 = pl.concat([ag.path_cells(pl.scan_parquet(m)).collect() for m in months]).group_by(["cell", "day"]).agg(pl.col("n_path").sum())
    paths7.write_parquet(out / "paths_r7.parquet")
    print(f"  path evidence rows (cell x day, r7): {paths7.height:,}")

    # -- cell x day cubes
    for res in ag.RES_CUBES:
        cube = pl.concat([ag.cell_day_cube(pl.scan_parquet(m), res).collect() for m in months])
        cube = cube.group_by(["cell", "day"]).agg(pl.all().sum())
        p = paths7.with_columns(plh3.cell_to_parent("cell", res).alias("cell") if res < 7 else pl.col("cell")) \
                  .group_by(["cell", "day"]).agg(pl.col("n_path").sum())
        cube = cube.join(p, on=["cell", "day"], how="full", coalesce=True).with_columns(pl.all().exclude("cell", "day").fill_null(0))
        cube.sort(["day", "cell"]).write_parquet(out / f"cell_day_r{res}.parquet", compression="zstd")
        print(f"  cell_day_r{res}: {cube.height:,} rows, {cube['cell'].n_unique():,} cells")

    # -- whole-history cell statistics
    for res in ag.RES_STATIC:
        st = ag.cell_static(ev_all, res, usable, paths7)
        st.write_parquet(out / f"cells_r{res}.parquet", compression="zstd")
        print(f"  cells_r{res}: {st.height:,} cells | evidence {dict(st.group_by('evidence').len().rows())} | typology {dict(st.group_by('typology').len().rows())}")


def stage_models() -> None:
    from .models import run_all

    run_all()


def stage_insights() -> None:
    """Automatic discoveries: week-over-week significant changes (r4-r6) and monthly hotspot trajectories (r5-r7)."""
    from .config import MODELS_DIR
    from .insights import trajectories, weekly_changes
    cubes = {r: pl.read_parquet(PROCESSED_DIR / f"cell_day_r{r}.parquet") for r in (4, 5, 6, 7)}
    days = pl.read_parquet(PROCESSED_DIR / "days.parquet")
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    ch = weekly_changes(cubes, days)
    ch.write_parquet(MODELS_DIR / "changes.parquet")
    tr = trajectories(cubes, days)
    tr.write_parquet(MODELS_DIR / "trajectories.parquet")
    counts = tr.group_by(["res", "trajectory"]).len().sort(["res", "trajectory"])
    print(f"  changes: {ch.height} findings ({(ch['direction'] == 'up').sum() if ch.height else 0} increases)")
    print(f"  trajectories: {dict(zip([f'r{r}:{t}' for r, t in zip(counts['res'], counts['trajectory'])], counts['len']))}")


STAGES = {"typed": stage_typed, "clean": stage_clean, "aggregate": stage_aggregate, "models": stage_models, "insights": stage_insights}


def main(argv: list[str]) -> None:
    names = argv or list(STAGES)
    for name in names:
        t0 = time.time()
        print(f"[stage] {name}")
        STAGES[name]()
        print(f"[stage] {name} done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
