"""Automatic discoveries (REPORT §2.7): week-over-week geographic changes and hotspot trajectories.

Both are activity-normalised: a cell is judged on its *share of national drops*, so a quieter or busier
fleet (Ramadan, holidays, summer) is never mistaken for a change of the network.

weekly_changes
    Every pair of consecutive Sunday-Saturday weeks that both have >= 5 usable logging days, at H3 r4,
    r5 and r6. For each cell, an exact two-sided binomial test of its count in the later week against
    the national split of the two weeks (H0: the cell keeps its share). Benjamini-Hochberg over all tests
    of a resolution. A finding needs q < 1e-3, a share ratio >= 1.5x (or <= 1/1.5) and >= 60 drops in the
    two weeks. Findings are ranked by the standardised excess z and de-duplicated across scales (one per
    week, r4 region and direction); each is drilled down to the r6 child that carries most of the excess.

trajectories
    Monthly status of every cell at r5, r6 and r7 over the 11 months with >= 15 usable days: 'hot' when the
    cell is reliable that month (>= 30 drops) and in the top 10 % of drop rates. Over the months:
      persistent  hot in >= 75 % of months
      emerging    hot in >= 2 of the last 3 months, never in the first 3, rising share (Mann-Kendall tau > 0)
      fading      hot in >= 2 of the first 3 months, never in the last 3, falling share (tau < 0)
      recurring   hot in >= 3 months, on and off
      sporadic    hot in 1-2 months
"""
from __future__ import annotations

import math
from datetime import timedelta

import h3
import numpy as np
import polars as pl
from scipy import stats

from .zones import nearest_city

WEEK_MIN_DAYS = 5
MIN_TOTAL = 60
Q_MAX = 1e-3
MIN_FOLD = 1.5
MONTH_MIN_DAYS = 15
HOT_Q = 0.90
TRAJ_RES = (5, 6, 7)
TRAJECTORY = ["persistent", "emerging", "fading", "recurring", "sporadic"]
TRAJECTORY_LABEL = {
    "persistent": "Persistent hotspot: hot in most months",
    "emerging": "Emerging hotspot: hot only recently, share rising",
    "fading": "Fading hotspot: hot early, not any more",
    "recurring": "Recurring hotspot: on and off",
    "sporadic": "Sporadic: hot in 1-2 months only",
}


def _bh(p: np.ndarray) -> np.ndarray:
    order = np.argsort(p)
    ranked = p[order] * len(p) / (np.arange(len(p)) + 1)
    q = np.empty_like(p)
    q[order] = np.minimum.accumulate(ranked[::-1])[::-1]
    return np.minimum(q, 1.0)


def _usable_days(days: pl.DataFrame) -> pl.DataFrame:
    return days.filter(pl.col("logging").is_in(["ok", "partial"])).select("day")


def weekly_changes(cubes: dict[int, pl.DataFrame], days: pl.DataFrame, res_list=(4, 5, 6)) -> pl.DataFrame:
    wk = _usable_days(days).with_columns((pl.col("day") - pl.duration(days=pl.col("day").dt.weekday() % 7)).alias("week"))
    ud = wk.group_by("week").agg(pl.len().alias("ud"))
    good = set(ud.filter(pl.col("ud") >= WEEK_MIN_DAYS)["week"].to_list())
    now_weeks = sorted(w for w in good if w - timedelta(days=7) in good)
    out, share_maps = [], {}
    for res in res_list:
        c = (cubes[res].join(wk, on="day", how="inner").group_by(["cell", "week"])
             .agg(pl.col("n").sum().cast(pl.Int64), pl.col("dur_sum").sum().cast(pl.Float64)))
        tot = c.group_by("week").agg(pl.col("n").sum().alias("N"), pl.col("dur_sum").sum().alias("D"))
        sh = c.join(tot.select("week", "N"), on="week").with_columns((pl.col("n") / pl.col("N")).alias("share"))
        share_maps[res] = dict(zip(zip(sh["cell"].to_list(), sh["week"].to_list()), sh["share"].to_list()))
        cur = c.rename({"n": "n_now", "dur_sum": "d_now"})
        prev = c.with_columns((pl.col("week") + pl.duration(days=7)).alias("week")).rename({"n": "n_prev", "dur_sum": "d_prev"})
        j = (cur.join(prev, on=["cell", "week"], how="full", coalesce=True)
             .filter(pl.col("week").is_in(now_weeks)).fill_null(0)
             .join(tot.rename({"N": "N_now", "D": "D_now"}), on="week", how="left")
             .join(tot.with_columns((pl.col("week") + pl.duration(days=7)).alias("week")).rename({"N": "N_prev", "D": "D_prev"}),
                   on="week", how="left")
             .filter((pl.col("n_now") + pl.col("n_prev")) >= MIN_TOTAL))
        if j.is_empty():
            continue
        n1, n2 = j["n_prev"].to_numpy().astype(float), j["n_now"].to_numpy().astype(float)
        N1, N2 = j["N_prev"].to_numpy().astype(float), j["N_now"].to_numpy().astype(float)
        m, p0 = n1 + n2, N2 / (N1 + N2)
        pv = np.minimum(1.0, 2 * np.minimum(stats.binom.cdf(n2, m, p0), stats.binom.sf(n2 - 1, m, p0)))
        e2 = m * p0
        z = (n2 - e2) / np.sqrt(np.maximum(e2 * (1 - p0), 1e-9))
        fold = ((n2 + 0.5) / N2) / ((n1 + 0.5) / N1)
        j = j.with_columns(pl.Series("p", pv), pl.Series("q", _bh(pv)), pl.Series("z", z), pl.Series("fold", fold),
                           pl.Series("excess", n2 - e2), pl.lit(res).cast(pl.Int8).alias("res"))
        out.append(j)
    if not out:
        return pl.DataFrame()
    allr = pl.concat(out, how="vertical_relaxed")
    sig = allr.filter((pl.col("q") < Q_MAX) & ((pl.col("fold") >= MIN_FOLD) | (pl.col("fold") <= 1 / MIN_FOLD)))
    if sig.is_empty():
        return sig
    sig = sig.with_columns(
        pl.when(pl.col("z") > 0).then(pl.lit("up")).otherwise(pl.lit("down")).alias("direction"),
        pl.Series("r4", [h3.str_to_int(h3.cell_to_parent(h3.int_to_str(c), 4)) if r > 4 else c
                         for c, r in zip(sig["cell"].to_list(), sig["res"].to_list())], dtype=pl.UInt64))
    # one finding per week, r4 region and direction: the strongest one, at whatever scale it is strongest
    # deterministic order: |z|, then week, resolution and cell break exact ties
    best = (sig.sort([pl.col("z").abs(), "week", "res", "cell"], descending=[True, False, False, False])
            .unique(subset=["week", "r4", "direction"], keep="first", maintain_order=True))
    # how did it evolve? the fraction of the jump still present over the next 3 usable weeks:
    #   retained = (share_after - share_before) / (share_now - share_before)   (0 = fully back, 1 = fully held)
    # lasting >= 0.5, one-week spike/dip <= 0.2, partly reverted in between; safe when the share before is 0
    eps, after_ratio, retained = [], [], []
    for r, cc, ww, d, n1, N1, n2, N2 in zip(best["res"].to_list(), best["cell"].to_list(), best["week"].to_list(), best["direction"].to_list(),
                                            best["n_prev"].to_list(), best["N_prev"].to_list(), best["n_now"].to_list(), best["N_now"].to_list()):
        m, sp, sn = share_maps[r], n1 / N1, n2 / N2
        nxt = [m.get((cc, ww + timedelta(days=7 * k)), 0.0) for k in (1, 2, 3) if ww + timedelta(days=7 * k) in good]
        if not nxt:
            eps.append("no data after")
            after_ratio.append(None)
            retained.append(None)
            continue
        a = sum(nxt) / len(nxt)
        ret = (a - sp) / (sn - sp) if sn != sp else 1.0
        retained.append(ret)
        after_ratio.append(a / sp if sp > 0 else None)
        kind = "spike" if d == "up" else "dip"
        eps.append("lasting" if ret >= 0.5 else (f"one-week {kind}" if ret <= 0.2 else "partly reverted"))
    best = best.with_columns(pl.Series("episode", eps), pl.Series("after_ratio", after_ratio, dtype=pl.Float64),
                             pl.Series("retained", retained, dtype=pl.Float64))
    # the reversal of a one-week spike (or dip) is the same episode: keep only its first week
    spikes = {(r, cc, ww + timedelta(days=7)) for r, cc, ww, e in zip(best["res"].to_list(), best["cell"].to_list(),
                                                                    best["week"].to_list(), best["episode"].to_list())
              if e in ("one-week spike", "one-week dip")}
    best = best.filter(~pl.Series([(r, cc, ww) in spikes for r, cc, ww in zip(best["res"].to_list(), best["cell"].to_list(),
                                                                              best["week"].to_list())]))
    # drill down: the r6 descendant that carries most of the excess (same week, same direction)
    r6 = allr.filter(pl.col("res") == 6).select("week", "cell", "excess", "n_prev", "n_now")
    kids, kid_share = [], []
    for wk_, c, r, ex in zip(best["week"].to_list(), best["cell"].to_list(), best["res"].to_list(), best["excess"].to_list()):
        if r >= 6:
            kids.append(None)
            kid_share.append(None)
            continue
        lo, hi = _child_range(c, r, 6)
        sub = r6.filter((pl.col("week") == wk_) & pl.col("cell").is_between(lo, hi))
        sub = sub.sort("excess", descending=ex > 0)
        if sub.is_empty():
            kids.append(None)
            kid_share.append(None)
            continue
        kids.append(h3.int_to_str(sub["cell"][0]))
        kid_share.append(float(sub["excess"][0] / ex) if ex else None)
    lat_lon = [h3.cell_to_latlng(h3.int_to_str(c)) for c in best["cell"].to_list()]
    best = best.with_columns(
        pl.Series("child", kids, dtype=pl.String), pl.Series("child_share", kid_share, dtype=pl.Float64),
        pl.Series("cell_s", [h3.int_to_str(c) for c in best["cell"].to_list()]),
        pl.Series("lat", [a for a, _ in lat_lon]), pl.Series("lon", [b for _, b in lat_lon]),
        pl.Series("place", [nearest_city(a, b) for a, b in lat_lon]),
        (pl.col("week") - pl.duration(days=7)).alias("prev"),
        ((pl.col("N_now") / pl.col("N_prev") - 1) * 100).alias("nat_pct"),
        # no percentage from a zero baseline: those are reported as 'new' (0 -> n) in the dashboard
        pl.when(pl.col("n_prev") > 0).then((pl.col("n_now") / pl.col("n_prev") - 1) * 100).otherwise(None).alias("cell_pct"),
        pl.when(pl.col("d_prev") > 0).then((pl.col("d_now") / pl.col("d_prev") - 1) * 100).otherwise(None).alias("dur_pct"),
        (pl.col("d_prev") / 3600).alias("dur_prev_h"), (pl.col("d_now") / 3600).alias("dur_now_h"),
    ).sort([pl.col("z").abs(), "week", "res", "cell"], descending=[True, False, False, False]).with_row_index("rank", offset=1)
    return best.select("rank", "week", "prev", "res", "cell", "cell_s", "place", "lat", "lon", "direction", "n_prev", "n_now",
                       "N_prev", "N_now", "nat_pct", "cell_pct", "fold", "dur_prev_h", "dur_now_h", "dur_pct", "z", "q", "child", "child_share",
                       "episode", "after_ratio", "retained")


def _child_range(cell: int, res: int, fine: int) -> tuple[int, int]:
    kids = [h3.str_to_int(c) for c in h3.cell_to_children(h3.int_to_str(cell), fine)]
    return min(kids), max(kids)


def _mann_kendall(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Row-wise Mann-Kendall trend test (no tie correction): returns (tau, two-sided p)."""
    n = x.shape[1]
    s = np.zeros(x.shape[0])
    for i in range(n - 1):
        s += np.sign(x[:, i + 1:] - x[:, i:i + 1]).sum(axis=1)
    var = n * (n - 1) * (2 * n + 5) / 18
    z = np.where(s > 0, (s - 1) / math.sqrt(var), np.where(s < 0, (s + 1) / math.sqrt(var), 0.0))
    return s / (n * (n - 1) / 2), 2 * stats.norm.sf(np.abs(z))


def trajectories(cubes: dict[int, pl.DataFrame], days: pl.DataFrame) -> pl.DataFrame:
    ok = _usable_days(days).with_columns(pl.col("day").dt.truncate("1mo").alias("month"))
    ud = ok.group_by("month").agg(pl.len().alias("ud")).filter(pl.col("ud") >= MONTH_MIN_DAYS).sort("month")
    months, udays = ud["month"].to_list(), ud["ud"].to_numpy().astype(float)
    k = len(months)
    out = []
    for res in TRAJ_RES:
        c = (cubes[res].join(ok, on="day", how="inner").filter(pl.col("month").is_in(months))
             .group_by(["cell", "month"]).agg(pl.col("n").sum().cast(pl.Float64)))
        cells = c["cell"].unique().sort()
        idx = {m: i for i, m in enumerate(months)}
        pos = {cc: i for i, cc in enumerate(cells.to_list())}
        mat = np.zeros((len(cells), k))
        mat[[pos[x] for x in c["cell"].to_list()], [idx[m] for m in c["month"].to_list()]] = c["n"].to_numpy()
        rate = mat / udays
        share = mat / np.maximum(mat.sum(axis=0), 1)
        hot = np.zeros_like(mat, dtype=bool)
        for j in range(k):
            rel = mat[:, j] >= 30
            if rel.sum() >= 20:
                hot[:, j] = rel & (rate[:, j] >= np.quantile(rate[rel, j], HOT_Q))
        nh = hot.sum(axis=1)
        keep = nh > 0
        tau, p = _mann_kendall(share[keep])
        h, n_hot = hot[keep], nh[keep]
        early, late = h[:, :3].sum(axis=1), h[:, -3:].sum(axis=1)
        cat = np.where(n_hot >= 0.75 * k, "persistent",
              np.where((late >= 2) & (early == 0) & (tau > 0), "emerging",
              np.where((early >= 2) & (late == 0) & (tau < 0), "fading",
              np.where(n_hot >= 3, "recurring", "sporadic"))))
        pattern = ["".join("●" if b else "○" for b in row) for row in h]
        out.append(pl.DataFrame({"cell": cells.to_numpy()[keep], "res": np.full(keep.sum(), res, dtype=np.int8), "trajectory": cat,
                                 "n_hot": n_hot.astype(np.int16), "pattern": pattern, "tau": np.round(tau, 3), "p_trend": np.round(p, 4),
                                 "drops": mat[keep].sum(axis=1).astype(np.int64)}))
    traj = pl.concat(out)
    labels = " ".join(f"{m:%b}"[0] for m in months)
    return traj.with_columns(pl.lit(labels).alias("months"))
