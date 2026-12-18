"""AI layer (bonus track): anomaly scoring, hotspot + national forecasting, incident detection.

Validation principles (REPORT.md §4):
  * time-ordered splits only - every feature is computed from data <= the forecast
    origin, targets are strictly after it; no random K-fold on time series;
  * both forecasts are compared with simple baselines on future data they were not fitted on
    (hotspot: 4 held-out March 2024 weeks; national: rolling origins); the anomaly screens have no ground truth;
  * hotspot intervals are calibrated (CQR / split-conformal) on Feb 2024, after the training weeks
    (also the early-stopping weeks), and checked on the March test weeks.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

import lightgbm as lgb
import numpy as np
import polars as pl
import polars_h3 as plh3
from scipy import stats
from sklearn.ensemble import IsolationForest
from sklearn.metrics import roc_auc_score

from .clean import FLAGS
from .config import MODELS_DIR, PROCESSED_DIR, PUBLIC_HOLIDAYS, RAMADAN, REPORTS_DIR

SEED = 42
HORIZON = 7
LOOKBACK = 28
BIG_FORECAST = 1000.0   # drops/week above which the 80 % interval uses scaled conformal residuals (see stage_hotspot)


# ============================================================================ helpers
def _usable(days: pl.DataFrame) -> pl.DataFrame:
    return days.with_columns(pl.col("logging").is_in(["ok", "partial"]).alias("usable"))


def _cal_type(d: date) -> str:
    """Day type known *in advance* (official calendar), used by every forecast feature.

    The dashboard's descriptive "holiday-like" class is derived from each day's own
    volume; using it for a target day would leak the answer, so models use this instead.
    """
    if d in PUBLIC_HOLIDAYS:
        return "holiday_like"
    return "weekend" if d.weekday() in (4, 5) else "workday"   # Algerian weekend: Fri-Sat


def poisson_dev(y: np.ndarray, mu: np.ndarray) -> float:
    mu = np.maximum(mu, 1e-6)
    t = np.where(y > 0, y * np.log(np.maximum(y, 1e-12) / mu), 0.0)
    return float(2 * np.mean(t - (y - mu)))


def precision_at_k(y: np.ndarray, p: np.ndarray, k: int) -> float:
    k = min(k, len(y))
    top_true = set(np.argsort(-y, kind="stable")[:k])
    top_pred = set(np.argsort(-p, kind="stable")[:k])
    return len(top_true & top_pred) / k


# ============================================================================ 1. anomaly scoring
ANOM_FEATS = ["f_logdur", "f_logdist", "f_logspeed", "f_value", "f_hsin", "f_hcos", "f_reldur"]


def _anom_frame(lf: pl.LazyFrame, cell_med: pl.DataFrame) -> pl.LazyFrame:
    hour = pl.col("start").dt.hour().cast(pl.Float64) + pl.col("start").dt.minute() / 60
    end7 = plh3.latlng_to_cell(pl.col("elat").cast(pl.Float64), pl.col("elon").cast(pl.Float64), 7)
    return (
        lf.filter(pl.col("slat").is_not_null() & pl.col("elat").is_not_null() & pl.col("dur_s").is_not_null())
        .with_columns(
            # GPS jumps have no trusted anchor: attribute them to their (fresh) end fix
            pl.when(pl.col("h8").is_not_null()).then(plh3.cell_to_parent("h8", 7)).otherwise(end7).alias("c7"),
        )
        .join(cell_med.lazy(), on="c7", how="left", maintain_order="left")   # deterministic sampling
        .with_columns(
            (pl.col("dur_s").cast(pl.Float64) + 1).log().alias("f_logdur"),
            (pl.col("dist_m").cast(pl.Float64) + 1).log().alias("f_logdist"),
            (pl.col("kmh").cast(pl.Float64) + 0.1).log().alias("f_logspeed"),
            pl.col("value").cast(pl.Float64).fill_null(29).alias("f_value"),
            (hour * 2 * np.pi / 24).sin().alias("f_hsin"),
            (hour * 2 * np.pi / 24).cos().alias("f_hcos"),
            ((pl.col("dur_s").cast(pl.Float64) + 1).log() - (pl.col("cell_dur_med").fill_null(110.0) + 1).log()).alias("f_reldur"),
        )
    )


def _score(iso: IsolationForest, X: np.ndarray, n_jobs: int = 8) -> np.ndarray:
    """Anomaly score (higher = more anomalous), scored in parallel chunks."""
    from joblib import Parallel, delayed
    parts = Parallel(n_jobs=n_jobs, prefer="threads")(delayed(iso.score_samples)(c) for c in np.array_split(X, n_jobs))
    return -np.concatenate(parts)


def stage_anomaly() -> dict:
    t0 = time.time()
    events = PROCESSED_DIR / "events"
    cell_med = pl.read_parquet(PROCESSED_DIR / "cells_r7.parquet").select(pl.col("cell").alias("c7"), pl.col("dur_med").alias("cell_dur_med"))
    months = sorted(events.glob("*.parquet"))
    sample = pl.concat([
        _anom_frame(pl.scan_parquet(m), cell_med).select(ANOM_FEATS).collect().sample(fraction=0.03, seed=SEED) for m in months
    ])
    X = sample.to_numpy().astype(np.float32)
    iso = IsolationForest(n_estimators=150, max_samples=512, random_state=SEED, n_jobs=-1).fit(X)
    train_scores = -iso.score_samples(X)
    thr = float(np.quantile(train_scores, 0.99))

    cell_rows, top, auc_y, auc_s = [], [], [], []
    for m in months:
        df = _anom_frame(pl.scan_parquet(m), cell_med).select(
            "start", "dur_s", "dist_m", "kmh", "value", "flags", "c7", *ANOM_FEATS).collect()
        s = _score(iso, df.select(ANOM_FEATS).to_numpy().astype(np.float32))
        df = df.with_columns(pl.Series("score", s), (pl.Series("score", s) > thr).alias("anom"))
        jump = ((df["flags"] & FLAGS["GPS_JUMP"]) > 0).to_numpy()
        rng = np.random.default_rng(SEED)
        pick = rng.random(df.height) < 0.2
        auc_y.append(jump[pick])
        auc_s.append(s[pick])
        cell_rows.append(df.group_by("c7").agg(pl.len().alias("n_scored"), pl.col("anom").sum().alias("n_anom")))
        top.append(df.sort("score", descending=True).head(200))
    auc = float(roc_auc_score(np.concatenate(auc_y), np.concatenate(auc_s)))
    cells7 = pl.concat(cell_rows).group_by("c7").agg(pl.col("n_scored").sum(), pl.col("n_anom").sum())
    out = []
    for res in (5, 6, 7):
        c = cells7.with_columns((plh3.cell_to_parent("c7", res) if res < 7 else pl.col("c7")).alias("cell")) \
                  .group_by("cell").agg(pl.col("n_scored").sum(), pl.col("n_anom").sum())
        out.append(c.with_columns((pl.col("n_anom") / pl.col("n_scored")).alias("anom_share"), pl.lit(res).alias("res")))
    anom_cells = pl.concat(out)
    anom_cells = anom_cells.with_columns(pl.Series("extra", [f"<br>Anomaly model: {a:,} of {b:,} scored drops flagged" for a, b in
                                                             zip(anom_cells["n_anom"].to_list(), anom_cells["n_scored"].to_list())]))
    anom_cells.select("res", "cell", "anom_share", "extra").sort("res", "cell").write_parquet(MODELS_DIR / "anomaly_cells.parquet")   # stable order

    topdf = pl.concat(top).sort("score", descending=True).head(60)
    med = {f: float(np.median(X[:, i])) for i, f in enumerate(ANOM_FEATS)}
    iqr = {f: float(np.subtract(*np.percentile(X[:, i], [75, 25])) or 1.0) for i, f in enumerate(ANOM_FEATS)}

    def why(r: dict) -> str:
        if r["flags"] & FLAGS["GPS_JUMP"]:
            return "GPS jump (impossible speed)"
        names = {"f_logdur": "very long drop", "f_logdist": "unusual displacement", "f_logspeed": "unusual speed",
                 "f_value": "unusual signal value", "f_reldur": "far longer than usual for this place", "f_hsin": "unusual hour", "f_hcos": "unusual hour"}
        f = max(ANOM_FEATS, key=lambda k: abs(r[k] - med[k]) / iqr[k])
        return names[f]
    topdf = topdf.with_columns(pl.Series("why", [why(r) for r in topdf.to_dicts()]))
    topdf.select(
        pl.col("start").dt.strftime("%Y-%m-%d %H:%M").alias("start"), (pl.col("dur_s") / 60).round(1).alias("dur_min"),
        (pl.col("dist_m") / 1000).round(2).alias("dist_km"), pl.col("kmh").round(0).alias("kmh"), pl.col("score").round(3).alias("score"), "why",
    ).write_parquet(MODELS_DIR / "anomaly_top.parquet")
    top_rule = float(np.mean([(f & FLAGS["GPS_JUMP"]) > 0 for f in topdf["flags"].to_list()])) if "flags" in topdf.columns else float("nan")
    card = {
        "summary": (f"Isolation Forest (150 trees) on 7 per-drop features (log duration, displacement, speed, signal value, hour of day, "
                    f"duration relative to the cell's usual). Trained on a 3 % random sample ({len(X):,} drops), scored on all "
                    f"{int(cells7['n_scored'].sum()):,} drops with both positions; top 1 % flagged. Sanity check against the rule "
                    f"'GPS jump > 200 km/h' (weak label): ROC-AUC {auc:.3f} - partly by construction, since speed and displacement are "
                    f"inputs. Only {top_rule*100:.0f} % of the 60 strongest anomalies are rule jumps: the model mainly adds drops the "
                    f"rules miss, e.g. far longer than usual for their place."),
        "auc_vs_gps_jump_rule": auc, "threshold": thr, "top60_share_rule_jumps": top_rule, "seconds": round(time.time() - t0, 1),
    }
    print(f"  anomaly: AUC vs jump rule {auc:.3f}, {time.time()-t0:.0f}s")
    return card


# ============================================================================ 2. hotspot forecast (r7, next 7 days)
def _calendar(days: pl.DataFrame) -> pl.DataFrame:
    d = _usable(days).select("day", "usable", "ramadan")
    return d.with_columns(pl.Series("day_type", [_cal_type(x) for x in d["day"].to_list()]))


def build_panel(min_total: int = 1) -> tuple[np.ndarray, np.ndarray, list[date], pl.DataFrame, np.ndarray]:
    days = pl.read_parquet(PROCESSED_DIR / "days.parquet")
    cal = _calendar(days)
    dlist = cal["day"].to_list()
    didx = {d: i for i, d in enumerate(dlist)}
    usable = cal["usable"].to_numpy()
    cube = pl.read_parquet(PROCESSED_DIR / "cell_day_r7.parquet").select("cell", "day", "n")
    tot = cube.group_by("cell").agg(pl.col("n").sum().alias("tot")).filter(pl.col("tot") >= min_total).sort("cell")
    cells = tot["cell"].to_numpy()
    cidx = {c: i for i, c in enumerate(cells)}
    M = np.zeros((len(cells), len(dlist)), dtype=np.float32)
    sub = cube.filter(pl.col("cell").is_in(tot["cell"].implode()))
    ci = np.array([cidx[c] for c in sub["cell"].to_numpy()])
    di = np.array([didx[d] for d in sub["day"].to_list()])
    M[ci, di] = sub["n"].to_numpy()
    M[:, ~usable] = np.nan
    return M, cells, dlist, cal, usable


def _features(M: np.ndarray, cells: np.ndarray, cal: pl.DataFrame, usable: np.ndarray, t: int, parent5: np.ndarray, latlon: np.ndarray) -> np.ndarray:
    """Features at origin index t: only columns <= t are read."""
    def win(a, b):  # inclusive day indices
        blk = M[:, max(a, 0): b + 1]
        return np.nansum(blk, axis=1), np.sum(usable[max(a, 0): b + 1])
    dtype = cal["day_type"].to_numpy()
    s7, u7 = win(t - 6, t)
    s14, u14 = win(t - 13, t)
    s28, u28 = win(t - 27, t)
    s91, u91 = win(t - 90, t)
    lb = slice(max(t - 27, 0), t + 1)
    blk = M[:, lb]
    wd_mask = (dtype[lb] == "workday")
    we_mask = np.isin(dtype[lb], ["weekend", "holiday_like"])
    s_wd = np.nansum(blk[:, wd_mask], axis=1)
    u_wd = max(int(np.sum(wd_mask & usable[lb])), 1)
    s_we = np.nansum(blk[:, we_mask], axis=1)
    u_we = max(int(np.sum(we_mask & usable[lb])), 1)
    days_with = np.sum(np.nan_to_num(blk) > 0, axis=1)
    seen = np.where(np.nan_to_num(M[:, : t + 1]) > 0, np.arange(t + 1), -1).max(axis=1)
    since = np.where(seen >= 0, t - seen, 365)
    cum_s, cum_u = np.nansum(M[:, : t + 1], axis=1), max(int(np.sum(usable[: t + 1])), 1)
    nat28 = max(float(np.nansum(s28)), 1.0)
    # neighbourhood (r5 parent) 28-day rate, from the same window
    p_sum = {}
    for p, v in zip(parent5, s28):
        p_sum[p] = p_sum.get(p, 0.0) + v
    nb28 = np.array([p_sum[p] for p in parent5]) / max(u28, 1)
    hz = slice(t + 1, t + 1 + HORIZON)
    h_types = dtype[hz]
    h_ram = cal["ramadan"].to_numpy()[hz]
    h_wd = float(np.sum(h_types == "workday")) if len(h_types) else 5.0
    h_hol = float(np.sum(h_types == "holiday_like")) if len(h_types) else 0.0
    h_ramd = float(np.sum(h_ram)) if len(h_ram) else 0.0
    r7_, r28_ = s7 / max(u7, 1), s28 / max(u28, 1)
    calendar_naive = s_wd / u_wd * h_wd + s_we / u_we * (HORIZON - h_wd)
    F = np.column_stack([
        r7_, s14 / max(u14, 1), r28_, s91 / max(u91, 1), cum_s / cum_u, s_wd / u_wd, s_we / u_we,
        days_with / max(u28, 1), since, (r7_ + 0.1) / (r28_ + 0.1), s28 / nat28 * 1e4, nb28,
        np.full(len(cells), h_wd), np.full(len(cells), h_hol), np.full(len(cells), h_ramd),
        np.full(len(cells), float(u7)), latlon[:, 0], latlon[:, 1], calendar_naive,
    ]).astype(np.float32)
    return F


RISE_X, RISE_MIN = 1.25, 5.0
_RISE = (pl.col("pred") >= RISE_X * pl.col("naive")) & (pl.col("pred") - pl.col("naive") >= RISE_MIN)


def _rise_check(g: pl.DataFrame) -> dict:
    """Backtest of the 'expected to rise' list: how often flagged cells really rose above their recent level,
    against unflagged cells of the same size (recent level within the flagged cells' 10th-90th percentile)."""
    f = g.filter(_RISE)
    if f.is_empty():
        return {"flagged": 0}
    lo, hi = float(f["naive"].quantile(0.1)), float(f["naive"].quantile(0.9))
    m = g.filter(~_RISE & pl.col("naive").is_between(lo, hi))
    up = lambda d, k=1.0: float((d["actual"] > k * d["naive"]).mean()) if d.height else None
    # week by week too: cells of one week are correlated, so the pooled rate alone would overstate the evidence
    by_week = [{"origin": str(o), "flagged": f.filter(pl.col("origin") == o).height, "rose": up(f.filter(pl.col("origin") == o)),
                "base_rose": up(m.filter(pl.col("origin") == o))} for o in sorted(f["origin"].unique().to_list())]
    return {"flagged": f.height, "weeks": int(f["origin"].n_unique()), "rose": up(f), "rose_25": up(f, 1.25 - 1e-9),
            "base_n": m.height, "base_rose": up(m), "base_rose_25": up(m, 1.25 - 1e-9),
            "median_actual_over_recent": float((f["actual"] / f["naive"]).median()), "by_week": by_week}


FEAT_TEXT = {"rate7": "last-7-day rate", "rate14": "last-14-day rate", "rate28": "last-28-day rate", "rate91": "last-91-day rate",
             "rate_expanding": "rate since March 2023", "rate_workday28": "workday rate", "rate_weekend28": "weekend rate",
             "persist28": "days degraded (28 d)", "days_since_last": "days since last drop", "trend7_28": "7-vs-28-day trend",
             "share_national_bp": "share of national drops", "neigh_r5_rate28": "neighbourhood rate", "h_workdays": "workdays ahead",
             "h_holidays": "holidays ahead", "h_ramadan_days": "Ramadan days ahead", "usable7": "usable days (7 d)", "lat": "latitude",
             "lon": "longitude", "calendar_naive": "calendar-weighted recent rate"}

FEAT_NAMES = ["rate7", "rate14", "rate28", "rate91", "rate_expanding", "rate_workday28", "rate_weekend28", "persist28", "days_since_last",
              "trend7_28", "share_national_bp", "neigh_r5_rate28", "h_workdays", "h_holidays", "h_ramadan_days", "usable7", "lat", "lon",
              "calendar_naive"]


def stage_hotspot() -> dict:
    t0 = time.time()
    M, cells, dlist, cal, usable = build_panel()
    parent5 = pl.DataFrame({"c": cells}).select(plh3.cell_to_parent("c", 5))["c"].to_numpy()
    ll = pl.DataFrame({"c": cells}).select(plh3.cell_to_lat("c").alias("lat"), plh3.cell_to_lng("c").alias("lon")).to_numpy()
    nday = len(dlist)
    origins = []
    for t in range(LOOKBACK, nday - HORIZON):
        if dlist[t].weekday() != 5:          # Saturday origin -> horizon Sun..Sat (one full week)
            continue
        if np.sum(usable[t - LOOKBACK + 1: t + 1]) < 20 or not np.all(usable[t + 1: t + 1 + HORIZON]):
            continue
        origins.append(t)
    X, Y, O, B = [], [], [], []
    for t in origins:
        F = _features(M, cells, cal, usable, t, parent5, ll)
        y = np.nansum(M[:, t + 1: t + 1 + HORIZON], axis=1)
        active = F[:, 2] > 0                 # cells with at least one drop in the 28-day lookback
        X.append(F[active]); Y.append(y[active]); O.append(np.full(active.sum(), t)); B.append(np.flatnonzero(active))
    X, Y, O, B = np.vstack(X), np.concatenate(Y), np.concatenate(O), np.concatenate(B)
    od = np.array([dlist[t] for t in O])
    cal_start, test_start = date(2024, 2, 3), date(2024, 3, 2)
    tr = od < cal_start - timedelta(days=HORIZON - 1)      # target week ends before calibration origins
    ca = (od >= cal_start) & (od < test_start - timedelta(days=HORIZON - 1))
    te = od >= test_start
    params = dict(objective="poisson", learning_rate=0.05, num_leaves=63, min_data_in_leaf=50, feature_fraction=0.85,
                  bagging_fraction=0.8, bagging_freq=1, lambda_l2=1.0, verbose=-1, seed=SEED, num_threads=8,
                  deterministic=True, force_row_wise=True)
    dtr = lgb.Dataset(X[tr], Y[tr], feature_name=FEAT_NAMES)
    dca = lgb.Dataset(X[ca], Y[ca], reference=dtr)
    mdl = lgb.train(params, dtr, num_boost_round=1500, valid_sets=[dca], callbacks=[lgb.early_stopping(80, verbose=False)])
    best = mdl.best_iteration
    qm = {}
    for a in (0.1, 0.9):
        qp = {**params, "objective": "quantile", "alpha": a}
        qm[a] = lgb.train(qp, dtr, num_boost_round=max(best, 200))
    # split-conformal (CQR) on the calibration weeks
    lo_c, hi_c = qm[0.1].predict(X[ca]), qm[0.9].predict(X[ca])
    E = np.maximum(lo_c - Y[ca], Y[ca] - hi_c)
    Q = float(np.quantile(E, min(1.0, 0.8 * (1 + 1 / len(E)))))
    # Quantile trees cannot extrapolate beyond the largest leaf values they saw: for the busiest cells, and wherever
    # the CQR interval does not bracket the forecast, use split-conformal residuals of the Poisson forecast scaled by
    # (pred + 1) ** (p / 2). Variance power p is fitted on calibration weeks 1-2, the conformal quantiles on weeks 3-4.
    p_ca, oc = mdl.predict(X[ca], num_iteration=best), od[ca]
    first = oc < sorted(set(oc))[2]
    k = first & (p_ca > 30)                     # variance power from the larger cells of calibration weeks 1-2
    pw = float(np.polyfit(np.log(p_ca[k] + 1), np.log((Y[ca][k] - p_ca[k]) ** 2 + 1e-3), 1)[0])
    big_ca = ~first & (p_ca >= BIG_FORECAST / 4)  # Mondrian: quantiles only from large cells (weeks 3-4), where the fallback is used
    s2 = (Y[ca][big_ca] - p_ca[big_ca]) / (p_ca[big_ca] + 1) ** (pw / 2)
    q2_lo = float(np.quantile(s2, 0.1 * (1 - 1 / len(s2))))
    q2_hi = float(np.quantile(s2, min(1.0, 0.9 * (1 + 1 / len(s2)))))

    def intervals(lo_q, hi_q, p):
        sc = (p + 1) ** (pw / 2)
        use = (p >= BIG_FORECAST) | (hi_q < p * 1.05) | (lo_q > p * 0.95)
        lo_s, hi_s = np.maximum(p + q2_lo * sc, 0), p + q2_hi * sc
        # big or non-bracketing cells: the hull of both intervals - never narrower than CQR, never degenerate
        return np.where(use, np.minimum(lo_q, lo_s), lo_q), np.where(use, np.maximum(hi_q, hi_s), hi_q), use

    def evaluate(mask, pred, lo=None, hi=None) -> dict:
        y = Y[mask]
        r = {"MAE": float(np.mean(np.abs(y - pred))), "RMSE": float(np.sqrt(np.mean((y - pred) ** 2))),
             "PoissonDev": poisson_dev(y, pred), "Spearman": float(stats.spearmanr(y, pred).statistic)}
        p100, p500 = [], []
        for t in np.unique(O[mask]):
            k = O[mask] == t
            p100.append(precision_at_k(y[k], pred[k], 100)); p500.append(precision_at_k(y[k], pred[k], 500))
        r["P@100"], r["P@500"] = float(np.mean(p100)), float(np.mean(p500))
        if lo is not None:
            r["PI80_coverage"] = float(np.mean((y >= lo) & (y <= hi)))
            r["PI80_mean_width"] = float(np.mean(hi - lo))
        return r
    Xt = X[te]
    pred = mdl.predict(Xt, num_iteration=best)
    lo_t, hi_t, fb_t = intervals(np.maximum(qm[0.1].predict(Xt) - Q, 0), qm[0.9].predict(Xt) + Q, pred)
    cov_t = (Y[te] >= lo_t) & (Y[te] <= hi_t)
    by_size = {lab: round(float(cov_t[(pred >= a) & (pred < b)].mean()), 3) for lab, a, b in
               (("<10", 0, 10), ("10-100", 10, 100), ("100-1000", 100, 1000), (">=1000", 1000, np.inf))}
    # (a "calendar-aware" 28-day baseline is identical to the 28-day rate x 7 whenever the lookback is
    #  4 full weeks and the horizon one full week, so it is not listed separately)
    fi = {"rate7": 0, "rate28": 2}
    bt = pl.DataFrame({"origin": [dlist[t] for t in O[te]], "cell": cells[B[te]], "actual": Y[te].astype(float), "pred": pred,
                       "lo": lo_t, "hi": hi_t, "naive": Xt[:, 2] * HORIZON}).with_columns(pl.col("cell").cast(pl.UInt64))
    bt_all, by_res = [], {}
    for r in (7, 6, 5):
        g = bt if r == 7 else bt.with_columns(plh3.cell_to_parent("cell", r).alias("cell")).group_by(["origin", "cell"], maintain_order=True).agg(
            pl.col("actual", "pred", "lo", "hi", "naive").sum())
        g = g.sort(["origin", "cell"])                    # fixed order: bit-identical metrics run after run
        g = g.with_columns(pl.lit(r).cast(pl.Int8).alias("res"))
        bt_all.append(g)
        ya, pa = g["actual"].to_numpy(), g["pred"].to_numpy()
        by_res[f"r{r}"] = {"cells_x_weeks": g.height, "MAE": float(np.mean(np.abs(ya - pa))),
                           "MAE_naive28": float(np.mean(np.abs(ya - g["naive"].to_numpy()))),
                           "Spearman": float(stats.spearmanr(ya, pa).statistic),
                           "PI80_coverage": float(np.mean((ya >= g["lo"].to_numpy()) & (ya <= g["hi"].to_numpy()))),
                           "rise": _rise_check(g)}
    pl.concat(bt_all).write_parquet(MODELS_DIR / "hotspot_backtest.parquet")
    results = {
        "Naive: last 7 days": evaluate(te, Xt[:, fi["rate7"]] * HORIZON),
        "Naive: 28-day rate x 7": evaluate(te, Xt[:, fi["rate28"]] * HORIZON),
        "LightGBM Poisson (+conformal 80 %)": evaluate(te, pred, lo_t, hi_t),
    }
    # final model: refit on every labelled origin, forecast the week after the last day
    dall = lgb.Dataset(X, Y, feature_name=FEAT_NAMES)
    final = lgb.train(params, dall, num_boost_round=best)
    qfin = {a: lgb.train({**params, "objective": "quantile", "alpha": a}, dall, num_boost_round=max(best, 200)) for a in (0.1, 0.9)}
    t_last = max(i for i in range(nday) if usable[i])     # last observed day (a Saturday), same design as training
    # future horizon calendar from the official holiday list (none 31 Mar - 6 Apr 2024; Ramadan continues)
    Ff = _features(M, cells, cal, usable, t_last, parent5, ll)
    fut_types = np.array([_cal_type(dlist[t_last] + timedelta(days=k)) for k in range(1, HORIZON + 1)])
    Ff[:, FEAT_NAMES.index("h_workdays")] = float(np.sum(fut_types == "workday"))
    Ff[:, FEAT_NAMES.index("h_holidays")] = float(np.sum(fut_types == "holiday_like"))
    Ff[:, FEAT_NAMES.index("h_ramadan_days")] = float(sum(RAMADAN[1][0] <= dlist[t_last] + timedelta(days=k) <= RAMADAN[1][1] for k in range(1, HORIZON + 1)))
    wd_r, we_r = Ff[:, FEAT_NAMES.index("rate_workday28")], Ff[:, FEAT_NAMES.index("rate_weekend28")]
    Ff[:, FEAT_NAMES.index("calendar_naive")] = wd_r * Ff[:, FEAT_NAMES.index("h_workdays")] + we_r * (HORIZON - Ff[:, FEAT_NAMES.index("h_workdays")])
    act = Ff[:, 2] > 0
    pf = final.predict(Ff[act])
    lof, hif, fb_f = intervals(np.maximum(qfin[0.1].predict(Ff[act]) - Q, 0), qfin[0.9].predict(Ff[act]) + Q, pf)
    hif = np.maximum(hif, pf)        # safety net only: both interval types bracket the forecast
    lof = np.minimum(lof, pf)
    rel = (hif - lof) / np.maximum(pf, 1.0)
    # explanation: SHAP contributions of the Poisson model (log link) -> multiplicative effect of each feature on the
    # forecast relative to the average cell; the two strongest drivers are kept per cell
    contrib = final.predict(Ff[act], pred_contrib=True)[:, :-1]
    top2 = np.argsort(-np.abs(contrib), axis=1)[:, :2]
    why = [" · ".join(f"{FEAT_TEXT[FEAT_NAMES[j]]} x{np.exp(contrib[i, j]):.2f}" for j in top2[i]) for i in range(len(top2))]
    fc7 = pl.DataFrame({"cell": cells[act], "pred": pf, "lo": lof, "hi": hif, "rel_width": rel,
                        "naive": Ff[act, 2].astype(float) * HORIZON, "why": why}).with_columns(pl.col("cell").cast(pl.UInt64))
    frames = []
    for res in (5, 6, 7):
        f = fc7.with_columns((plh3.cell_to_parent("cell", res) if res < 7 else pl.col("cell")).alias("cell")) \
               .group_by("cell").agg(pl.col("pred").sum(), pl.col("lo").sum(), pl.col("hi").sum(), pl.col("naive").sum(),
                                     pl.col("why").first() if res == 7 else pl.lit(None, dtype=pl.String).alias("why")).sort("cell")
        f = f.with_columns(((pl.col("hi") - pl.col("lo")) / pl.col("pred").clip(lower_bound=1.0)).alias("rel_width"))
        frames.append(f.with_columns(pl.lit(res).alias("res")))
    fc = pl.concat(frames).with_columns(
        pl.when(pl.col("rel_width") < 1.0).then(0).when(pl.col("rel_width") < 2.5).then(1).otherwise(2).cast(pl.Int8).alias("unc_fc"),
        pl.format("<br><b>Forecast {}-{}</b>: {} drops (80 % interval {}-{})",
                  pl.lit(f"{dlist[t_last] + timedelta(days=1):%d %b}"), pl.lit(f"{dlist[t_last] + timedelta(days=HORIZON):%d %b %Y}"),
                  pl.col("pred").round(0).cast(pl.Int64), pl.col("lo").round(0).cast(pl.Int64), pl.col("hi").round(0).cast(pl.Int64)).alias("extra"),
    ).with_columns(
        # 'expected to rise': forecast >= 1.25x the cell's recent level (28-day rate x 7) and >= 5 drops above it;
        # the rule is scored on the held-out weeks (by_resolution[..]['rise']) before it is shown
        _RISE.alias("worsen"),
        pl.when(pl.col("why").is_not_null()).then(pl.format("{}<br>main drivers: {}", pl.col("extra"), pl.col("why")))
          .otherwise(pl.col("extra")).alias("extra"),
    )
    fc.write_parquet(MODELS_DIR / "hotspot_forecast.parquet")
    imp = sorted(zip(FEAT_NAMES, final.feature_importance("gain")), key=lambda x: -x[1])[:6]
    cols = [("model", "model"), ("MAE", "MAE"), ("Spearman", "Spearman"), ("P@100", "P@100"), ("PoissonDev", "Poisson dev."), ("PI80_coverage", "80 % PI cover")]
    table = [{"model": k, **{m: (f"{v[m]:.3f}" if m in v else "-") for m, _ in cols[1:]}} for k, v in results.items()]
    card = {
        "origin": f"{dlist[t_last]:%d %b %Y}",
        "horizon": f"{dlist[t_last] + timedelta(days=1):%a %d %b} - {dlist[t_last] + timedelta(days=HORIZON):%a %d %b %Y}",
        "by_resolution": by_res,
        "rise_rule": f"forecast >= {RISE_X}x the cell's recent level (28-day rate x 7) and >= {RISE_MIN:.0f} drops above it",
        "summary": (f"Target: drops per H3 r7 cell (~5 km2) in the next 7 days. LightGBM (Poisson) on 19 leak-free features "
                    f"(recent rates, weekday/weekend rates, persistence, neighbourhood, horizon calendar). Train: {int(tr.sum()):,} "
                    f"cell-weeks (origins to Jan 2024), calibration: Feb 2024 (early stopping + conformal), test: 4 unseen weeks "
                    f"of Mar 2024 incl. Ramadan ({int(te.sum()):,} cell-weeks). Top features: {', '.join(n for n, _ in imp[:4])}. "
                    f"80 % interval: conformalised quantile regression; for forecasts >= {BIG_FORECAST:,.0f} drops, where quantile "
                    f"trees run out of training examples, the hull of that interval and conformal residuals scaled by forecast^{pw / 2:.2f}. Test coverage by "
                    f"forecast size: " + ", ".join(f"{k} {v * 100:.0f} %" for k, v in by_size.items()) + "."),
        "table": table, "columns": cols, "results": results, "conformal_Q": Q, "best_iteration": int(best),
        "interval": {"method": "CQR; for big or non-bracketing cells the hull of CQR and a scaled split-conformal interval (calibrated on large cells)",
                     "big_forecast": BIG_FORECAST, "n_cal_scaled": int(len(s2)),
                     "variance_power": round(pw, 3), "scaled_q10": round(q2_lo, 3), "scaled_q90": round(q2_hi, 3),
                     "test_coverage_by_forecast_size": by_size, "test_share_scaled": round(float(fb_t.mean()), 4),
                     "final_cells_scaled": int(fb_f.sum()), "final_cells": int(act.sum())},
        "n_train": int(tr.sum()), "n_cal": int(ca.sum()), "n_test": int(te.sum()), "n_origins": len(origins),
        "feature_importance_gain": {n: float(v) for n, v in imp}, "seconds": round(time.time() - t0, 1),
    }
    print(f"  hotspot: {len(origins)} origins, train {tr.sum():,} cal {ca.sum():,} test {te.sum():,} | " +
          " | ".join(f"{k}: MAE {v['MAE']:.2f} rho {v['Spearman']:.3f} P@100 {v['P@100']:.2f}" for k, v in results.items()))
    return card


# ============================================================================ 3. national daily forecast
def stage_national() -> dict:
    days = _usable(pl.read_parquet(PROCESSED_DIR / "days.parquet"))
    d = days.filter(pl.col("usable")).select("day", "n", "wd", "day_type", "ramadan").sort("day")
    dl, y, wd = d["day"].to_list(), d["n"].to_numpy().astype(float), d["wd"].to_numpy()
    typ = np.array([_cal_type(x) for x in dl])          # official calendar, never the day's own volume
    # holiday factor: each past public-holiday-like day's drops / the median of its 3 previous same-weekday normal days.
    # A forecast made at origin o only uses holidays observed up to o (strictly past-only, in the backtest too);
    # before the first holiday has been observed there is no adjustment (factor 1).
    hol_ratio: list[tuple[int, float]] = []
    for i in range(len(dl)):
        if typ[i] == "holiday_like":
            same = [j for j in range(i) if wd[j] == wd[i] and typ[j] != "holiday_like"][-3:]
            if same:
                hol_ratio.append((i, float(y[i] / np.median(y[same]))))

    def predict(hist_idx: list[int], target_wd: int, target_type: str, method: str) -> float:
        same = [i for i in hist_idx if wd[i] == target_wd and typ[i] != "holiday_like"]
        if not same:
            return np.nan
        if method == "seasonal_naive":
            base = y[same[-1]]
        else:
            base = float(np.median(y[same[-3:]]))
        if method == "median3_holiday" and target_type == "holiday_like":
            # one factor for every holiday (a workday / weekend split was tried: MAPE 11.1 % but MAE worse, 2,927 vs 2,868,
            # so the simpler model is kept)
            o = max(hist_idx)
            past = [r for i, r in hol_ratio if i <= o]
            base *= float(np.median(past)) if past else 1.0
        return base
    errs: dict = {m: [] for m in ("seasonal_naive", "median3", "median3_holiday")}
    rel: dict = {h: [] for h in range(1, HORIZON + 1)}
    for o in range(21, len(dl) - 1):
        hist = list(range(o + 1))
        for h in range(1, HORIZON + 1):
            tgt = dl[o] + timedelta(days=h)
            if tgt not in dl:
                continue
            j = dl.index(tgt)
            for m in errs:
                p = predict(hist, wd[j], typ[j], m)
                if not np.isnan(p):
                    errs[m].append((y[j], p, dl[j]))
            p = predict(hist, wd[j], typ[j], "median3_holiday")
            if not np.isnan(p) and dl[j] >= date(2023, 5, 1):
                rel[h].append((y[j] / p, dl[j] >= date(2024, 1, 1)))
    table = []
    for m, e in errs.items():
        a = np.array([(t, p) for t, p, dd in e if dd >= date(2023, 5, 1)])
        table.append({"model": m, "MAE": f"{np.mean(np.abs(a[:,0]-a[:,1])):,.0f}", "MAPE": f"{np.mean(np.abs(a[:,0]-a[:,1])/a[:,0])*100:.1f}%",
                      "n": f"{len(a)}"})
    # honest interval check: quantiles fitted on 2023 errors, coverage measured on unseen 2024 forecasts
    q_cal = {h: np.quantile([r for r, late in rel[h] if not late], [0.1, 0.9]) for h in rel}
    test_r = {h: np.array([r for r, late in rel[h] if late]) for h in rel}
    cover = {h: float(np.mean((test_r[h] >= q_cal[h][0]) & (test_r[h] <= q_cal[h][1]))) for h in rel if len(test_r[h])}
    qs = {h: np.quantile([r for r, _ in rel[h]], [0.1, 0.25, 0.5, 0.75, 0.9]) for h in rel}
    last = dl[-1]
    rows = []
    for h in range(1, HORIZON + 1):
        tgt = last + timedelta(days=h)
        t_wd = tgt.isoweekday()
        t_type = _cal_type(tgt)
        base = predict(list(range(len(dl))), t_wd, t_type, "median3_holiday")
        q = qs[h] * base
        rows.append({"day": tgt, "q10": q[0], "q25": q[1], "q50": q[2], "q75": q[3], "q90": q[4]})
    pl.DataFrame(rows).write_parquet(MODELS_DIR / "national_forecast.parquet")
    card = {
        "summary": ("Daily national drops are driven by fleet activity, so the forecast is a same-weekday median of the last 3 usable "
                    "weeks with a public-holiday factor (official calendar) learned at each origin from past holidays only. 80 % / 50 % fan = empirical quantiles of the error ratio "
                    "actual / forecast at each horizon over the whole rolling-origin backtest (May 2023-Mar 2024), so the fan is calibrated "
                    "on that period; the method was also chosen on it. Backtest (all horizons 1-7 days):"),
        "table": table, "columns": [("model", "model"), ("MAE", "MAE"), ("MAPE", "MAPE"), ("n", "n forecasts")],
        "pi80_coverage_2024_by_horizon": {str(h): c for h, c in cover.items()},
        "horizon": f"{last + timedelta(days=1):%a %d %b} - {last + timedelta(days=HORIZON):%a %d %b %Y}",
        # the holiday adjustment, exposed: every past holiday-like day's drops / its normal same-weekday level
        "holidays": [{"day": dl[i].isoformat(), "ratio": round(r, 4)} for i, r in hol_ratio],
        "holiday_factor": round(float(np.median([r for _, r in hol_ratio])), 4) if hol_ratio else None,
        "horizon_holidays": [d.isoformat() for d in (last + timedelta(days=h) for h in range(1, HORIZON + 1)) if _cal_type(d) == "holiday_like"],
    }
    card["summary"] += (f" Honest check: an 80 % interval fitted on 2023 errors covers {np.mean(list(cover.values()))*100:.0f} % of the "
                        f"{max(len(v) for v in test_r.values())} later 2024 days (nominal 80 %).")
    print(f"  national: {table}")
    return card


# ============================================================================ 4. incidents
def stage_incidents() -> dict:
    days = _usable(pl.read_parquet(PROCESSED_DIR / "days.parquet")).filter(pl.col("usable") & (pl.col("n") > 0))
    y = np.log(days["n"].to_numpy().astype(float))
    x = np.log(days["active_r7"].to_numpy().astype(float))
    wd = days["wd"].to_numpy()
    A = np.column_stack([np.ones_like(x), x] + [(wd == k).astype(float) for k in range(2, 8)])
    beta, *_ = np.linalg.lstsq(A, y, rcond=None)
    for _ in range(5):                                   # iteratively re-weighted (Huber-like) robust fit
        r = y - A @ beta
        s = 1.4826 * np.median(np.abs(r - np.median(r)))
        wts = np.minimum(1.0, 1.5 * s / np.maximum(np.abs(r), 1e-9))
        beta, *_ = np.linalg.lstsq(A * wts[:, None], y * wts, rcond=None)
    r = y - A @ beta
    s = 1.4826 * np.median(np.abs(r - np.median(r)))
    z = r / s
    inc = days.with_columns(pl.Series("z", z), pl.Series("expected", np.exp(A @ beta))).filter(pl.col("z").abs() > 3).with_columns(
        pl.when(pl.col("z") > 0).then(pl.lit("more drops than activity explains")).otherwise(pl.lit("fewer drops than activity explains")).alias("kind")
    ).sort(pl.col("z").abs(), descending=True)
    inc.select(pl.col("day").dt.strftime("%a %d %b %Y").alias("day"), pl.col("day").alias("date"), pl.col("n").cast(pl.Int64),
               pl.col("expected").round(0).cast(pl.Int64), pl.col("z").round(1), "kind").write_parquet(MODELS_DIR / "incidents.parquet")
    n_neg, n_pos = int((inc["z"] < 0).sum()), int((inc["z"] > 0).sum())
    pos_fri = int(((inc["z"] > 0) & (inc["wd"] == 5)).sum())
    card = {"summary": (f"Robust regression of log(daily drops) on log(fleet footprint = active r7 cells) + weekday; days with "
                        f"|robust z| > 3 are flagged ({inc.height} days). {n_neg} have far fewer drops than the footprint predicts - "
                        f"public holidays, found without being given the calendar. {n_pos} have more ({pos_fri} of them Fridays, "
                        f"e.g. in Ramadan): weekend activity the simple model does not capture, so they are a screening aid for the "
                        f"Compare tab, not proof of a network incident."), "n": inc.height, "n_fewer": n_neg, "n_more": n_pos,
            "n_more_fridays": pos_fri}
    print(f"  incidents: {inc.height} days flagged")
    return card


def run_all() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    card = {"anomaly": stage_anomaly(), "hotspot": stage_hotspot(), "national": stage_national(), "incidents": stage_incidents()}
    (MODELS_DIR / "model_card.json").write_text(json.dumps(card, indent=1, default=str), encoding="utf-8")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / "model_results.json").write_text(json.dumps(card, indent=1, default=str), encoding="utf-8")
