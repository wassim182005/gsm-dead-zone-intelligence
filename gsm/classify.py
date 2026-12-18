"""Cell classification rules shared by the pipeline and the dashboard.

Input columns (any time window): n (drops started in the cell), n_rec
(recoveries ending in the cell), n_path (moving drops crossing it), persist
(share of usable days with >= 1 drop), sh_stat / sh_mob / sh_brief.
"""
from __future__ import annotations

import polars as pl

SPARSE_N = 5        # < 5 events: not classified, shown as sparse
RELIABLE_N = 30     # >= 30 events: Poisson 90 % CI narrower than ~ +-30 %
STATIONARY_SHARE = 0.25
STATIONARY_PERSIST = 0.10
MOBILE_SHARE = 0.5
BRIEF_SHARE = 0.5
ROUTE_PERSIST = 0.25
MIN_TYPE_DAYS = 7   # a dead-zone *type* (persistence, recurrence) needs >= 7 usable days and >= RELIABLE_N drops

EVIDENCE = ["core", "edge", "recovery", "pass", "sparse"]
EVIDENCE_LABEL = {
    "core": "Dead-zone core: signal drops here, recovers elsewhere",
    "edge": "Coverage edge: drops and recoveries both happen here",
    "recovery": "Recovery zone: signal comes back here (coverage evidence)",
    "pass": "Crossed while degraded (inferred from straight start-to-end path)",
    "sparse": "Too little evidence (< 5 observations)",
}
TYPOLOGY = ["stationary", "brief", "route", "occasional", "sparse"]
TYPOLOGY_LABEL = {
    "stationary": "Stationary dead zone: vehicles stopped, drops recur",
    "brief": "Brief mobility drops: shadow zone or tunnel crossed in < 2 min",
    "route": "Persistent dead zone along a route: long drops on most days",
    "occasional": "Occasional or mixed degradation",
    "sparse": "Not enough evidence to type (< 30 drops or < 7 usable days)",
}


def evidence_expr() -> pl.Expr:
    D, R, P = pl.col("n"), pl.col("n_rec"), pl.col("n_path")
    return (
        pl.when(D + R + P < SPARSE_N).then(pl.lit("sparse"))
        .when((D == 0) & (R == 0)).then(pl.lit("pass"))
        .when(R > 2 * D).then(pl.lit("recovery"))
        .when(R < 0.5 * D).then(pl.lit("core"))
        .otherwise(pl.lit("edge"))
        .alias("evidence")
    )


def typology_expr(usable_days: int | None = None) -> pl.Expr:
    """Dead-zone type. Persistence and recurrence cannot be judged from a few drops or a few days, so
    cells with < RELIABLE_N drops, or any window with < MIN_TYPE_DAYS usable days, stay untyped ('sparse')."""
    short = usable_days is not None and usable_days < MIN_TYPE_DAYS
    return (
        pl.when((pl.col("n") < RELIABLE_N) | pl.lit(short)).then(pl.lit("sparse"))
        .when((pl.col("sh_stat") >= STATIONARY_SHARE) & (pl.col("persist") >= STATIONARY_PERSIST)).then(pl.lit("stationary"))
        .when((pl.col("sh_mob") >= MOBILE_SHARE) & (pl.col("sh_brief") >= BRIEF_SHARE)).then(pl.lit("brief"))
        .when((pl.col("sh_mob") >= MOBILE_SHARE) & (pl.col("persist") >= ROUTE_PERSIST)).then(pl.lit("route"))
        .otherwise(pl.lit("occasional"))
        .alias("typology")
    )


def uncertainty_expr() -> pl.Expr:
    """0 = reliable (n >= 30), 1 = uncertain (5..29), 2 = sparse (< 5)."""
    return (pl.when(pl.col("n") < SPARSE_N).then(2).when(pl.col("n") < RELIABLE_N).then(1).otherwise(0)
            .cast(pl.Int8).alias("unc"))
