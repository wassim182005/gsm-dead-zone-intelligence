"""Check that every discovery's r7 drill-down adds up to the totals the change test used.

    python scripts/verify_drill.py

For each of the discoveries (r4-r6), the r7 sub-cells' drops in the two compared weeks, counted on the
test's own usable days, must sum to the tested n_prev / n_now, and their excesses over the national
trend to the tested excess. Prints the mismatches (none expected) and how many findings have offsetting
sub-cells. Reads the processed data; writes nothing.
"""
from __future__ import annotations

import sys
from pathlib import Path

import h3
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.data import Store  # noqa: E402
from gsm.config import MODELS_DIR  # noqa: E402


def main() -> int:
    store = Store()
    ch = pl.read_parquet(MODELS_DIR / "changes.parquet").filter(pl.col("res") < 7)
    bad, offset = [], 0
    for f in ch.iter_rows(named=True):
        d = store.drill(h3.str_to_int(f["cell_s"]), int(f["res"]), f["prev"], f["week"])
        if (int(d["n_prev"].sum()), int(d["n_now"].sum())) != (f["n_prev"], f["n_now"]):
            bad.append(int(f["rank"]))
            continue
        ex = d["n_now"] - d["n_prev"] * (f["N_now"] / f["N_prev"])
        same, opp = (ex.filter(ex > 0).sum(), ex.filter(ex < 0).sum()) if f["direction"] == "up" else (ex.filter(ex < 0).sum(), ex.filter(ex > 0).sum())
        offset += bool(same) and abs(opp) >= 0.1 * abs(same)
    print(f"{ch.height:,} discoveries: {len(bad)} drill-downs not adding up to the tested totals {bad[:20]}; "
          f"{offset:,} with sub-cells offsetting >= 10 % of the change")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
