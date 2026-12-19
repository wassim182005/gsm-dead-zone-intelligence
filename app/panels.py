"""Side-panel content: legends, inspector, comparison, AI, data quality, method."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import h3
import numpy as np
import plotly.graph_objects as go
import polars as pl
from dash import dcc, html

from gsm.classify import EVIDENCE_LABEL, RELIABLE_N, SPARSE_N, TYPOLOGY_LABEL
from gsm.clean import FLAGS
from gsm.zones import nearest_city
from gsm.config import REPORTS_DIR

from . import figures as F
from . import palette as P
from .data import Store, Window

CFG = {"displaylogo": False, "displayModeBar": False}
UNOBSERVED = html.Div(className="lg-note lg-blank", children=[
    html.Span(className="sw sw-blank"), " Blank = no data here: unknown, ", html.B("not"), " good coverage"])


def _sw(color: str, label: str = "", cls: str = "sw") -> html.Span:
    return html.Span(className="lg-item", children=[html.Span(className=cls, style={"background": color}), label])


def _num(x: float) -> str:
    return f"{x:.2g}" if x < 10 else f"{x:,.0f}"


# ============================================================================ legend
def legend(spec: dict, view: str) -> html.Div:
    t = spec.get("type")
    title = {"bivariate": "Problem areas: how often × how long the signal is weak", "persistence": "Persistence: share of usable days with >= 1 drop",
             "frequency": "Drops per usable day", "duration": "Mean drop duration", "typology": "Dead-zone type",
             "evidence": "What the fleet tells us about each place", "change": "Change of the cell's share of national drops (A vs B)",
             "forecast": "Forecast: drops expected in the next 7 days", "anomaly": "Telemetry anomaly score",
             "backtest": "Backtest: what actually happened vs the forecast", "trajectory": "Hotspot trajectory, Mar 2023 - Mar 2024"}.get(view, "")
    body = []
    if t == "bivariate":
        xb, yb = spec["x_breaks"], spec["y_breaks"]
        grid, counts, iso = [], spec.get("counts") or [0] * 10, spec.get("isolate")
        fx, fy = ["Rare", "Moderate", "Frequent"], ["short", "medium", "long"]
        for j in (2, 1, 0):
            grid.append(html.Div(className="biv-row", children=[
                html.Button(f"{counts[j * 3 + i]:,}", id={"type": "biv", "index": j * 3 + i},
                            className="biv-cell biv-btn" + (" sel" if iso == j * 3 + i else "") + (" dim" if iso is not None and iso != j * 3 + i else ""),
                            style={"background": P.BIVARIATE[j][i], "color": "#fff" if (i + j) >= 3 else P.INK},
                            title=f"{fx[i]} and {fy[j]} drops: {counts[j * 3 + i]:,} cells in view. Click to show only these; click again to show all.")
                for i in range(3)]))
        body = [html.Div(className="biv", children=[
            html.Div(className="biv-y", children=["longer drops →"]),
            html.Div(children=grid + [html.Div("more frequent →", className="biv-x")]),
            html.Div(className="biv-txt", children=[
                html.Div([html.B("Darkest = frequent AND long"), ": the worst areas."], className="lg-lead"),
                html.Div([html.B("How often"), f" (events per day): < {_num(xb[0])} | {_num(xb[0])}-{_num(xb[1])} | > {_num(xb[1])}"]),
                html.Div([html.B("How long"), f" (average event): < {yb[0]/60:.1f} | {yb[0]/60:.1f}-{yb[1]/60:.1f} | > {yb[1]/60:.1f} min"]),
                html.Div("Click a square to isolate it." if iso is None else "One class shown: click it again for all.",
                         className="lg-small lg-hint"),
            ]),
        ]), html.Div(className="lg-item lg-unc", children=[
            html.Span(className="sw", style={"background": P.BIVARIATE[2][2], "opacity": 0.45}), " faded = few events (less certain) · ",
            html.Span(className="sw", style={"background": P.SPARSE}), " too few to tell"]),
            html.Details(className="how lg-how", children=[html.Summary("How to read the map"), html.Div([
                html.P("Each hexagon crosses how often the signal drops below 30 % (blue axis) with how long a drop lasts (orange axis). "
                       + ("Classes are fixed to whole-history terciles while playing, so weeks compare." if spec.get("fixed")
                          else "Classes are terciles of the cells in view, so the colours re-balance as you zoom."), className="lg-small"),
                html.P("The numbers in the squares count the cells of each class in view; a click on a square keeps only that class.",
                       className="lg-small")])])]
    elif t == "vsup":
        b = spec["breaks"]
        if spec["view"] == "persistence":
            def fmt(v):
                return f"{v*100:.0f}%"
        elif spec["view"] == "duration":
            def fmt(v):
                return f"{v/60:.1f} min"
        else:
            fmt = _num
        labels = [f"< {fmt(b[0])}", f"{fmt(b[0])}-{fmt(b[1])}", f"{fmt(b[1])}-{fmt(b[2])}", f"> {fmt(b[2])}"]
        c = spec["colors"]
        rows = (["narrow 80 % interval (< 1x the forecast)", "medium (1-2.5x)", "wide (>= 2.5x)"] if spec["view"] == "forecast"
                else ["reliable (>= 30 drops)", "uncertain (5-29)", "sparse (< 5)"])
        body = [html.Div(className="vsup", children=[
            html.Div(className="vsup-row", children=[html.Span(rows[0], className="vsup-k")] + [_sw(c[0][i], labels[i]) for i in range(4)]),
            html.Div(className="vsup-row", children=[html.Span(rows[1], className="vsup-k")] + [_sw(c[1][0], "lower half"), _sw(c[1][1], "upper half")]),
            html.Div(className="vsup-row", children=[html.Span(rows[2], className="vsup-k")] + [_sw(c[2][0], "value withheld")]),
        ])]
        how = [html.P("Value-suppressing palette: the less certain a cell's value, the fewer colour steps it may use." if spec["view"] == "forecast"
                      else "Value-suppressing palette: the less evidence a cell has, the fewer colour steps it may use.", className="lg-small")]
        if spec["view"] == "forecast":
            body.append(html.Div([html.Span("◉", className="ring-key"), " ring = expected to rise next week: ", html.B("dark"),
                                  " = plan a field check, ", html.B("blue", style={"color": "#1b64be"}), " = watch"], className="lg-small"))
            how += [html.P("Forecast cells: every cell with >= 1 drop on the usable days of the 28 days up to the forecast origin, "
                           "whatever the time window (the forecast is for next week).", className="lg-small"),
                    html.P("Ring = an r7 cell whose forecast is >= 1.25x its recent level and >= 5 drops above it; blue when its interval "
                           "held in fewer than 3 of its 4 test weeks. Hover a ring for the drivers, click it to open the cell.", className="lg-small")]
        body.append(html.Details(className="how lg-how", children=[html.Summary("How to read the map"), html.Div(how)]))
    elif t == "cat":
        body = [html.Div(className="cat", children=[_sw(c, " " + l) for c, l in spec["items"]])]
    elif t == "diverging":
        labels = ["share halved or less", "share down 20-50 %", "no significant change", "share up 25-100 %", "share doubled or more"]
        body = [html.Div(className="cat", children=[_sw(c, " " + l) for c, l in zip(P.DIVERGING, labels)]),
                html.Div("Share of national drops, so a quieter fleet in one period is not mistaken for a better network.", className="lg-small")]
    elif t == "backtest":
        labels = ["actual far below the 80 % interval", "actual below it", "actual within the interval", "actual above it",
                  "actual far above it (> 1.5x the upper bound)"]
        body = [html.Div(className="cat", children=[_sw(c, " " + l) for c, l in zip(P.DIVERGING, labels)])]
        if spec.get("summary"):
            body.append(html.Div(spec["summary"], className="lg-small"))
    elif t == "seq":
        b = spec["breaks"]
        lab = [f"< {b[0]*100:.0f}%"] + [f"{b[i]*100:.0f}-{b[i+1]*100:.0f}%" for i in range(len(b) - 1)] + [f"> {b[-1]*100:.0f}%"]
        body = [html.Div(className="cat", children=[_sw(c, " " + l) for c, l in zip(spec["colors"], lab)] + [_sw(P.SPARSE, " sparse")])]
    if view == "trajectory":
        body.append(html.Div("● dots = the emerging (orange) and fading (blue) r7 cells (~5 km2) of the headline, drawn at any zoom "
                             "on top of the hexagons; click one to open it.", className="lg-small"))
    if view == "anomaly":
        body.append(html.Div("What the score means: the share of a cell's drops whose telemetry is unusual (an odd duration for the place, an impossible speed or displacement, an odd hour). It mixes GPS errors and genuine outliers, so it is a data-quality screen, not a measure of network quality. GPS jumps have no trusted start, so they are scored at the cell of their end fix.", className="lg-small"))
    if spec.get("note"):
        body = [html.Div(spec["note"], className="lg-small lg-warn"), *body]
    return html.Div([html.Div(title, className="lg-title"), *body, UNOBSERVED])


# ============================================================================ inspector
def _r(x: float) -> str:
    """A rate with the precision it deserves: 449, 44.9, 4.49, 0.449."""
    x = float(x or 0)
    return f"{x:,.0f}" if x >= 100 else f"{x:.1f}" if x >= 10 else f"{x:.2f}" if x >= 0.1 else f"{x:.3f}"


def _stat(label: str, value: str, sub: str = "") -> html.Div:
    return html.Div(className="st", children=[html.Div(label, className="st-k"), html.Div(value, className="st-v"), html.Div(sub, className="st-s")])


def insight(m: dict) -> list:
    typ, ev = m["typology"], m["evidence"]
    out = []
    persist = m["persist"] * 100
    if typ == "stationary":
        out.append(f"Vehicles stop here and the signal keeps dropping ({m['sh_stat']*100:.0f}% of drops are stationary, degraded on {persist:.0f}% of usable days): "
                   "a depot / parking / dense-urban spot with weak coverage. Action: indoor/outdoor coverage check, small cell or repeater.")
    elif typ == "brief":
        out.append(f"Mostly brief drops while moving ({m['sh_brief']*100:.0f}% under 2 min): a shadow zone crossed by traffic (tunnel, cutting, terrain mask). "
                   "Action: drive-test the road segment, check sector tilt / tunnel coverage.")
    elif typ == "route":
        out.append(f"Long drops while moving on {persist:.0f}% of usable days: a persistent coverage hole along a route. Action: candidate for a new site or sector extension.")
    elif typ == "occasional":
        out.append(f"Sporadic degradation (degraded on {persist:.0f}% of usable days), no persistent pattern. Action: monitor.")
    else:
        out.append("Not enough evidence to name a dead-zone type here (fewer than 30 drops, or a window shorter than 7 usable days): "
                   "persistence cannot be judged from a few drops or days. Widen the window; absence of drops is not evidence of good coverage.")
    if ev == "core":
        out.append("Signal dies here and recovers elsewhere (few recoveries end in this cell).")
    elif ev == "recovery":
        out.append("Signal mostly comes back here: this is positive evidence of usable coverage next to a dead stretch.")
    elif ev == "edge":
        out.append("Drops and recoveries both happen here: a coverage edge.")
    return out


FLAG_TEXT = {
    "NO_START_GPS": "no start position: drawn at its end point",
    "NO_GPS": "no position at all",
    "OUT_OF_AREA": "position outside Algeria: discarded",
    "GPS_JUMP": "GPS jump (> 200 km/h over > 1 km): counted in national totals, never placed on a hexagon, a zone or the moving/stationary split",
    "SPEED_SUSPECT": "suspicious speed (140-200 km/h over > 1 km): kept, flagged",
    "DUR_ZERO": "zero duration",
    "DUR_GT_6H": "very long drop (> 6 h)",
    "DUR_GT_24H": "never closed (> 24 h): left out of duration statistics",
    "TIME_INVALID": "invalid timestamps",
    "FIXED_POINT": "same exact coordinate on >= 30 days (depot, parking or frozen GPS)",
}


def segment_card(seg: dict) -> html.Div:
    """Everything known about one isolated drop (StartLongLat -> EndLongLat)."""
    flags = [FLAG_TEXT[k] for k, bit in FLAGS.items() if int(seg.get("flags") or 0) & bit and k in FLAG_TEXT]
    kind = {0: "position or movement unknown", 1: "stationary (moved < 100 m)", 2: "moving"}.get(seg.get("mob"), "")

    def ll(a, b):
        return "-" if a is None or b is None else f"{a:.5f} N, {b:.5f} E"
    rows = [("When", f"{seg['start']} → {seg['end']}"), ("Duration", f"{seg['dur_min']:.1f} min"),
            ("Movement", f"{kind} · {seg['dist_km']:.2f} km" + (f" · implied {seg['kmh']:,.0f} km/h" if seg.get("kmh") is not None else "")),
            ("Signal lost at", ll(seg["slat"], seg["slon"])), ("Signal back at", ll(seg["elat"], seg["elon"])),
            ("Logged signal", f"{seg['value']}"), ("Quality flags", "; ".join(flags) if flags else "none")]
    return html.Div(className="segcard", children=[
        html.Div("Isolated drop (bold on the map)", className="mini-t"),
        html.Table(className="tbl", children=[html.Tr([html.Th(k), html.Td(v)]) for k, v in rows]),
        html.Div("Click another start point to switch drops; 'Clear selection' resets the map.", className="lg-small"),
    ])


def forecast_context(store: Store, cell: int, res: int) -> list:
    """The cell's last 12 usable weeks and next week's forecast with its 80 % interval (models exist at r5-r7)."""
    fc = store.models.get("hotspot_forecast")
    if fc is None or res not in (5, 6, 7):
        return []
    r = fc.filter((pl.col("res") == res) & (pl.col("cell") == cell))
    if r.is_empty():
        return []
    ws = store.weekly_share(cell, res).filter(pl.col("ud") >= 5).tail(12)
    hz = (store.models.get("model_card") or {}).get("hotspot", {}).get("horizon", "next week")
    p, lo, hi = float(r["pred"][0]), float(r["lo"][0]), float(r["hi"][0])
    rd = r.row(0, named=True)
    cov = (store.models.get("model_card") or {}).get("hotspot", {}).get("results", {}).get("LightGBM Poisson (+conformal 80 %)", {}).get("PI80_coverage")
    rec = track_record(store, cell, res)
    out = [html.Div(f"Forecast in context · last 12 usable weeks, the 4 test weeks and {hz}", className="mini-t"),
           dcc.Graph(figure=F.forecast_context_figure(ws, p, lo, hi, rec), config=CFG),
           html.Div(f"LightGBM forecast {p:,.0f} drops, 80 % interval {lo:,.0f}-{hi:,.0f}"
                    + (f" ({cov * 100:.0f} % of all cell-weeks fell inside their interval on the March 2024 test weeks: a rate over "
                       "all cells, not a promise for this one)." if cov else "."), className="lg-small")]
    if rec:
        out.append(html.Div([html.B("This cell's own track record: "), _record_text(rec)], className="lg-small"))
    if rd.get("naive") is not None:
        out.append(html.Div(f"Its recent level (28-day rate x 7) is {rd['naive']:,.0f} drops"
                            + (": the model expects a rise (on the list 'Expected to rise next week' in the AI tab)." if rd.get("worsen") else "."),
                            className="lg-small"))
    if rd.get("why"):
        out.append(html.Div([html.B("Why this forecast: "), f"{rd['why']} (SHAP contributions of the two strongest features: "
                             "each multiplies the forecast relative to an average cell)."], className="lg-small"))
    act = decision(rd, rec)
    if act:
        out.append(html.Div([html.B(act[0] + " "), act[1]], className="lg-small decision " + act[2]))
    return out


def track_record(store: Store, cell: int, res: int) -> list[dict]:
    """The cell's forecasts on the March 2024 test weeks (made one week ahead) against what happened."""
    bt = store.models.get("hotspot_backtest")
    if bt is None or res not in (5, 6, 7):
        return []
    rows = bt.filter((pl.col("res") == res) & (pl.col("cell") == cell)).sort("origin").to_dicts()
    return [{"week": r["origin"] + timedelta(days=1), "actual": float(r["actual"]), "pred": float(r["pred"]),
             "lo": float(r["lo"]), "hi": float(r["hi"])} for r in rows]


def _record_text(rec: list[dict]) -> str:
    inside = sum(r["lo"] <= r["actual"] <= r["hi"] for r in rec)
    below = sum(r["actual"] < r["lo"] for r in rec)
    above = sum(r["actual"] > r["hi"] for r in rec)
    lean = (" - the model over-forecast it" if below > above else " - the model under-forecast it" if above > below else "") if inside < len(rec) else ""
    miss = ", ".join(x for x in (f"{below} below" if below else "", f"{above} above" if above else "") if x)
    return (f"{inside} of {len(rec)} test weeks inside their 80 % interval" + (f" ({miss}{lean})" if miss else "")
            + ". Bars of the test weeks: grey = inside, blue = below, red = above.")


def decision(rd: dict, rec: list[dict]) -> tuple[str, str, str] | None:
    """A transparent decision rule (not a model): the early-warning flag, read through this cell's own track record."""
    if not rd.get("worsen"):
        return None
    inside = sum(r["lo"] <= r["actual"] <= r["hi"] for r in rec)
    hi = rd["hi"]
    if len(rec) == 4 and inside >= 3:            # a complete record of the 4 test weeks is required to act
        return ("Suggested action: plan a field check.", f"It is flagged to rise and its interval held in {inside} of its 4 test weeks "
                                                          f"here. Rule: flagged + interval held in >= 3 of 4 test weeks.", "act")
    why = (f"its interval held in only {inside} of {len(rec)} test weeks here" if len(rec) == 4
           else f"it has only {len(rec)} of the 4 test weeks on record" if rec else "it has no test-week record")
    return ("Suggested action: watch, do not dispatch yet.", f"It is flagged to rise, but {why}. Escalate if next week's count exceeds "
                                                             f"{hi:,.0f} (the top of its 80 % interval). Rule: flagged + fewer than 3 of 4 "
                                                             "test weeks inside (or an incomplete record).", "watch")


def place_findings(store: Store, cell: int, res: int) -> list:
    """The automatic discoveries that concern this place: the cell itself, its parents (r4-r6) or its children."""
    ch = store.models.get("changes")
    if ch is None or ch.is_empty():
        return []
    cs = h3.int_to_str(cell)
    family = {cs} | {h3.cell_to_parent(cs, r) for r in (4, 5, 6) if r < res}
    near = ch.filter(pl.col("cell_s").is_in(list(family)))
    if res < 6:
        kids = ch.filter(pl.col("res") > res)
        kids = kids.filter(pl.Series([h3.cell_to_parent(c, res) == cs for c in kids["cell_s"].to_list()]))
        near = pl.concat([near, kids])
    near = near.unique(subset=["rank"]).sort("rank")
    if near.is_empty():
        return [html.Div("Discoveries here: no significant week-over-week change of this place's share was found.", className="lg-small")]
    rows = []
    for f in near.head(4).iter_rows(named=True):
        up = f["direction"] == "up"
        rows.append(html.Div(className="pf", children=[
            html.Span(("▲ " if up else "▼ ") + _pct(f["cell_pct"], f["n_prev"]), className="pf-v " + ("tr-up" if up else "tr-down")),
            html.Span(f" week of {f['week']:%d %b %Y} · r{f['res']} · {f['n_prev']:,} → {f['n_now']:,} · {f['episode']}", className="lg-small"),
            html.Button("Investigate", id={"type": "cell-disc", "index": int(f["rank"])}, className="btn small pf-go")]))
    return [html.Div(f"Discoveries here ({near.height})", className="mini-t"), *rows]


def inspector(store: Store, cell: int, res: int, w: Window, seg: dict | None = None, finding: dict | None = None,
              model_first: bool = False) -> html.Div:
    ev = store.cell_events(cell, res, w)
    metrics = store.cell_metrics(res, w).filter(pl.col("cell") == cell)
    lat, lon = h3.cell_to_latlng(h3.int_to_str(cell))
    head = html.Div(className="ins-head", children=[
        html.Button("← Back to the three questions", className="btn small ex-back"),
        html.Div(f"H3 r{res} · {h3.int_to_str(cell)}", className="ins-id"),
        html.Div(f"{nearest_city(lat, lon)} · centre {lat:.4f} N, {lon:.4f} E", className="ins-sub")])
    if seg:
        head = html.Div([head, segment_card(seg)])
    if finding:
        note = []
        if not (w.simple and len(set(w.day_types)) == 3):      # the card states the test; the stats below follow the filters
            note = [html.Div("Filters are on: this card shows the discovery as tested (all hours, day types and drop types); the map "
                             "and the cell statistics below follow your filters. Reset or Investigate again to see them agree.",
                             className="lg-small lg-warn")]
        head = html.Div([*note, finding_card(store, finding), head])
    if metrics.is_empty() or ev.is_empty():
        m0 = metrics.to_dicts()[0] if metrics.height else {}
        if store.usable_days(w).len() == 0:
            msg = ("This window has no logging data (missing file or logging outage): nothing was recorded anywhere, so nothing can be "
                   "said about this cell for these days - blank here is not good coverage.")
        elif (m0.get("n_rec") or 0) > 0:
            msg = (f"No drop started in this cell in this window and filters, but {m0['n_rec']:,} drop(s) that started elsewhere ended "
                   "here: the signal was seen coming back in this cell (recovery evidence, the only positive sign of coverage).")
        else:
            msg = ("No drop in this cell for the current window and filters. With event-triggered logging that is not proof of good "
                   "coverage: the fleet may simply not have passed here.")
        fc = forecast_context(store, cell, res)          # the forecast is for next week: it does not depend on the window
        return html.Div([head, *(fc if model_first else []), html.P(msg, className="muted"), *([] if model_first else fc)])
    m = metrics.to_dicts()[0]
    dur = ev["dur_s"].drop_nulls()
    med = float(dur.median() or 0)
    p90 = float(dur.quantile(0.9) or 0)
    unc = ("reliable", "uncertain", "sparse")[m["unc"]]
    badges = html.Div(className="badges", children=[
        html.Span(TYPOLOGY_LABEL[m["typology"]].split(":")[0], className="badge", style={"borderColor": P.TYPOLOGY_COLORS[m["typology"]]}),
        html.Span(EVIDENCE_LABEL[m["evidence"]].split(":")[0], className="badge", style={"borderColor": P.EVIDENCE_COLORS[m["evidence"]]}),
        html.Span(f"evidence: {unc}", className="badge")])
    from_end = float((ev["loc_src"] == 2).mean() or 0) * 100
    grid = html.Div(className="stats", children=[
        _stat("Drops in window", f"{m['n']:,}", f"{_r(m['rate'])} / usable day (90 % CI {_r(m['rate_lo'])}-{_r(m['rate_hi'])})"),
        _stat("Degraded days", f"{m['persist']*100:.0f}%", f"of usable days (CI {m['persist_lo']*100:.0f}-{m['persist_hi']*100:.0f}%)"),
        _stat("Drop duration", f"{med/60:.1f} min", f"median · p90 {p90/60:.1f} min"),
        _stat("Moving / stationary", f"{m['sh_mob']*100:.0f}% / {m['sh_stat']*100:.0f}%", f"brief moving (< 2 min): {m['sh_brief']*100:.0f}%"),
        _stat("Recoveries here", f"{m['n_rec']:,}", "drops that ended in this cell"),
        _stat("Location quality", f"{from_end:.0f}%", "placed by end point (start GPS missing)"),
    ])
    if res <= 7:
        daily = store.cubes[res].filter(pl.col("cell") == cell).select("day", "n").sort("day")
    else:
        daily = store.cell_events(cell, res, store.full_window()).group_by("day").agg(pl.len().alias("n")).sort("day")
    fc = forecast_context(store, cell, res)
    return html.Div([
        head, *(fc if model_first else []), badges,      # on a model view the forecast, its record and the action come first
        html.Ul([html.Li(s) for s in insight(m)], className="insight"),
        grid,
        *place_findings(store, cell, res),
        *([] if model_first else fc),
        html.Div("Drops per day, whole history (window shaded)", className="mini-t"),
        dcc.Graph(figure=F.cell_daily_figure(daily, w.start, w.end), config=CFG),
        html.Div("When: weekday x hour of drop start (window)", className="mini-t"),
        dcc.Graph(figure=F.cell_week_heat(ev), config=CFG),
        html.Div("How long: moving vs stationary drops (window)", className="mini-t"),
        dcc.Graph(figure=F.duration_hist(ev), config=CFG),
    ])


ALGERIA_KM2 = 2_381_741


def spark_svg(vals: list, hi: list[int] | None = None, color: str = "#257de0", w: int = 150, h: int = 30) -> html.Img:
    """A tiny inline SVG bar sparkline (no extra package, no graph to boot); bars in `hi` are drawn in orange."""
    v = [float(x or 0) for x in vals] or [0.0]
    top = max(v) or 1.0
    bw = w / len(v)
    bars = "".join(f"<rect x='{i * bw:.1f}' y='{h - max(1.0, x / top * (h - 2)):.1f}' width='{max(bw - 0.8, 0.6):.1f}' "
                   f"height='{max(1.0, x / top * (h - 2)):.1f}' fill='{P.ORANGE if hi and i in hi else color}' rx='0.6'/>"
                   for i, x in enumerate(v))
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}' viewBox='0 0 {w} {h}'>{bars}</svg>"
    from urllib.parse import quote
    return html.Img(src="data:image/svg+xml;utf8," + quote(svg), className="spark", alt="weekly sparkline")


def headlines(store: Store) -> html.Div:
    """Executive summary: six findings in plain words - the number, what it means, the impact and the recommended action -
    each one click away from its evidence. Same numbers as the analytical version, computed the same way."""
    if "hl" in _CACHE:
        return _CACHE["hl"]
    w = store.full_window()
    z, k = store.zones(w), store.kpis(w)
    nat = k["dur_started_h"] / max(k["usable_days"], 1)
    items = []          # (button id, button label, hero, hero class, finding, impact, action, optional visual)
    if not z.is_empty():
        a, top5 = z.row(0, named=True), z.head(5)["deg_h_day"].sum() / nat * 100
        items.append(("hl-zone", "See the zone", f"{a['deg_h_day'] / nat * 100:.0f} %", "",
                      "of all weak-signal time is in one zone near Algiers",
                      f"{a['area_km2']:,.0f} km², only {a['area_km2'] / ALGERIA_KM2 * 100:.2f} % of the country; the 5 worst zones hold {top5:.0f} %",
                      "Prioritise network investment here: the biggest gain per km².", None))
    hs = (store.models.get("model_card") or {}).get("hotspot", {})
    fc = store.models.get("hotspot_forecast")
    chk = (hs.get("by_resolution") or {}).get("r7", {}).get("rise") or {}
    if fc is not None and "worsen" in fc.columns and chk.get("flagged"):
        n_rise = int(fc.filter((pl.col("res") == 7) & pl.col("worsen")).height)
        sp = rise_split(store)
        items.append(("hl-rise", "See the list", f"{n_rise}", " ai", "small areas likely to get worse next week",
                      f"{sp['act']} with a reliable forecast record, {sp['watch']} to watch; in past weeks, flagged areas worsened "
                      f"{chk['rose'] * 100:.0f} % of the time, vs {chk['base_rose'] * 100:.0f} % for similar areas",
                      f"Plan field checks for the {sp['act']} reliable ones; the list downloads as a spreadsheet.", None))
    ch = store.models.get("changes")
    if ch is not None and ch.height:
        f = ch.row(0, named=True)
        ws = store.weekly_share(h3.str_to_int(f["cell_s"]), int(f["res"])).filter(pl.col("ud") >= 5)
        wk = ws["week"].to_list()
        hi = [i for i, d in enumerate(wk) if d == f["week"]]
        vis = spark_svg(ws["n"].to_list(), hi) if ws.height else None
        items.append(("hl-disc", "Open the case", f"×{f['n_now'] / max(f['n_prev'], 1):.1f}", " up", "a hidden incident near Oran",
                      f"week of {f['week']:%d %b %Y}: weak-signal events {f['n_prev']:,} → {f['n_now']:,} while the national total moved "
                      f"{f['nat_pct']:+.1f} %; found automatically among {ch.height:,} local changes",
                      "Ask the network operator what happened that week; the case file is ready to export.", vis))
    tr = store.models.get("trajectories")
    if tr is not None:
        c = dict(tr.filter(pl.col("res") == 7).group_by("trajectory").len().iter_rows())
        items.append(("hl-traj", "See them", f"{c.get('emerging', 0)}↑ {c.get('fading', 0)}↓", "",
                      "areas getting worse vs improving over the year",
                      f"and {c.get('persistent', 0)} small areas are problems all year round",
                      "Act on the worsening areas before they become permanent.", None))
    g = gps_jump_stats(store)
    if g["total"] and g["week_share"] > 0.5:
        items.append(("hl-gps", "See the evidence", f"{g['week_share'] * 100:.0f} %", " bad",
                      "of GPS errors come from one 8-day data-collection fault",
                      "17-24 Dec 2023, right after the collector restarted: a data problem, not a network one",
                      "No network action needed; these positions are kept off the map.", None))
    res = hs.get("results", {})
    lg, nv = res.get("LightGBM Poisson (+conformal 80 %)"), res.get("Naive: 28-day rate x 7")
    if lg and nv:
        items.append(("hl-bt", "How we know", f"{lg['PI80_coverage'] * 100:.0f} %", " ai", "of past forecasts fell inside their predicted range",
                      f"tested on 4 weeks the model never trained on; {(1 - lg['MAE'] / nv['MAE']) * 100:.0f} % more accurate than a simple rule of thumb",
                      "Use the forecast to plan; each area also shows its own track record.", None))
    out = html.Div(className="headlines exec", children=[html.Div("Executive summary · what 13 months of data say", className="mini-t")] + [
        html.Div(className="hl", children=[
            html.Div(hero, className="hl-n" + cls),
            html.Div([html.Div(title, className="hl-h"), html.Div(sub, className="hl-s", title=sub),
                      html.Div(["→ ", act], className="hl-act"), *([vis] if vis is not None else [])], className="hl-t"),
            html.Button(lab + " →", id=i, className="btn small")])
        for i, lab, hero, cls, title, sub, act, vis in items])
    _CACHE["hl"] = out
    return out


def _track_record(store) -> str:
    """The forecast's own record, in plain words: how often flagged areas really got worse, against similar areas."""
    chk = (((store.models.get("model_card") or {}).get("hotspot", {}).get("by_resolution") or {}).get("r7", {}).get("rise") or {})
    if chk.get("rose") is None or chk.get("base_rose") is None:
        return ""
    return (f". In the backtest, {chk['rose'] * 100:.0f} % of flagged areas rose above their recent level the next week, vs "
            f"{chk['base_rose'] * 100:.0f} % of unflagged areas of similar size: a lead, not a certainty")


def _lift_bars(store):
    """The forecast's backtest in two bars: how often flagged areas rose the next week, against similar unflagged areas."""
    chk = (((store.models.get("model_card") or {}).get("hotspot", {}).get("by_resolution") or {}).get("r7", {}).get("rise") or {})
    if chk.get("rose") is None or chk.get("base_rose") is None:
        return html.Span()
    row = lambda lab, v, cls: html.Div(className="lift-row", children=[
        html.Span(lab, className="lift-k"), html.Span(className="lift-bar", children=html.Span(className=f"lift-fill {cls}", style={"width": f"{v * 100:.0f}%"})),
        html.Span(f"{v * 100:.0f} %", className="lift-v")])
    return html.Div(className="ex-lift", children=[row("Flagged by the forecast", chk["rose"], "on"),
                                                    row("Similar areas, not flagged", chk["base_rose"], "off")])


def _fleet_ratio(store) -> float:
    u = store.days.filter(pl.col("logging").is_in(["ok", "partial"]))
    m = {r["day_type"]: r["n"] for r in u.group_by("day_type").agg(pl.col("n").mean()).iter_rows(named=True)}
    return m.get("workday", 0) / max(m.get("weekend", 1), 1)


def exec_panel(store: Store, w: Window | None = None) -> html.Div:
    """Executive view: the three questions a decision-maker asks, answered with the same numbers as the analysis - for the
    whole 13 months, or for the period selected on the timelines (then the zones and the daily hours are those of the period)."""
    full = w is None or store.is_full(w)
    w = store.full_window() if full else w
    key = ("exec", w.start, w.end, w.hours, w.day_types, w.mob)
    if key in _CACHE:
        return _CACHE[key]
    z, k = store.zones(w), store.kpis(w)
    nat = k["dur_started_h"] / max(k["usable_days"], 1)
    per_day = k["degraded_h"] / max(k["usable_days"], 1)
    blocks = []
    if not full:
        k0 = store.kpis(store.full_window())
        avg = k0["degraded_h"] / max(k0["usable_days"], 1)
        d1 = w.end - timedelta(microseconds=1)
        span = f"{w.start:%a %d %b %Y}" if w.start.date() == d1.date() else f"{w.start:%d %b %Y} - {d1:%d %b %Y}"
        blocks.append(html.Div(className="ex-period", children=[
            html.Span("Selected period", className="ex-pk"), html.B(span),
            html.Span(f"{k['usable_days']} day{'s' if k['usable_days'] != 1 else ''} with data", className="ex-pd")]))
    # 1. where
    rows = []
    for r in z.head(5).iter_rows(named=True):
        share = r["deg_h_day"] / nat * 100
        rows.append(html.Div(className="ex-zone", children=[
            html.Span(f"{int(r['prio'])}", className="ex-rank"),
            html.Div([html.Div(r["place"], className="ex-place"),
                      html.Div(className="ex-bar", children=html.Span(style={"width": f"{min(share / 25 * 100, 100):.0f}%"}))], className="ex-zmid"),
            html.Span(f"{share:.0f} %", className="ex-share"),
            html.Button("Show", id={"type": "ex-zone", "index": int(r["prio"])}, className="btn small")]))
    top5 = z.head(5)["deg_h_day"].sum() / nat * 100 if not z.is_empty() else 0
    blocks.append(html.Div(className="ex-block", children=[
        html.Div([html.Span("1", className="ex-qn"), html.Span("Where are the biggest problems?")], className="ex-q"),
        html.Div([html.B(f"{top5:.0f} %"), " of all weak-signal time" + ("" if full else " in this period") + " sits in just 5 zones."],
                 className="ex-lead") if rows else html.Div("No zone stands out in this period.", className="ex-lead"),
        *rows]))
    # 2. how serious
    tr = store.models.get("trajectories")
    c = dict(tr.filter(pl.col("res") == 7).group_by("trajectory").len().iter_rows()) if tr is not None else {}
    ch = store.models.get("changes")
    f = ch.row(0, named=True) if ch is not None and ch.height else None
    if full:
        facts = [html.Div(className="ex-fact", children=[html.Span(f"{per_day:,.0f} h", className="ex-num"),
                                                          html.Span("of weak signal every day, across the fleet's routes")])]
    else:
        rel = (per_day / avg - 1) * 100 if avg else 0
        facts = [html.Div(className="ex-fact", children=[html.Span(f"{per_day:,.0f} h", className="ex-num" + (" up" if rel >= 10 else "")),
                                                          html.Span(f"of weak signal per day in this period, {rel:+.0f} % vs the 13-month "
                                                                    f"average ({avg:,.0f} h)")])]
    if c and full:
        facts.append(html.Div(className="ex-fact", children=[html.Span(f"{c.get('emerging', 0)} ↑", className="ex-num up"),
                                                             html.Span(f"small areas getting worse, {c.get('fading', 0)} improving, "
                                                                       f"{c.get('persistent', 0)} affected all year")]))
    if f and full:
        facts.append(html.Div(className="ex-fact", children=[html.Span(f"×{f['n_now'] / max(f['n_prev'], 1):.1f}", className="ex-num up"),
                                                             html.Span(f"a hidden incident near Oran (week of {f['week']:%d %b %Y}), "
                                                                       "invisible in national figures")]))
    blocks.append(html.Div(className="ex-block", children=[html.Div([html.Span("2", className="ex-qn"), html.Span("How serious is it?")], className="ex-q"), *facts]))
    # 3. what next
    sp = rise_split(store)
    first = z.row(0, named=True) if not z.is_empty() else None
    acts = []
    if first:
        acts.append(html.Div(className="ex-act", children=[html.Span("A", className="ex-step"), html.Div([
            html.B(f"Fix the {first['place']} zone first:"), f" {first['deg_h_day'] / nat * 100:.0f} % of all weak-signal time on its own."])]))
    if sp["n"]:
        acts.append(html.Div(className="ex-act", children=[html.Span("B", className="ex-step"), html.Div([
            html.B(f"Check {sp['act']} areas in the field next week."), " The forecast flags them as likely to get worse. In the backtest, "
            "flagged areas did rise above their recent level more often:", _lift_bars(store),
            f"A lead, not a certainty: watch {sp['watch']} more where its record is weaker.", html.Div([html.Button("Show them on the map", id="ex-rise", className="btn small"),
                                    html.Button("↓ Download the list", id="ex-dl", className="btn small")], className="ex-btns")])]))
    if f:
        acts.append(html.Div(className="ex-act", children=[html.Span("C", className="ex-step"), html.Div([
            html.B("Ask the operator about the Oran incident."), " The case file is ready.",
            html.Div(html.Button("Open the case", id="ex-disc", className="btn small"), className="ex-btns")])]))
    blocks.append(html.Div(className="ex-block ex-next", children=[html.Div([html.Span("3", className="ex-qn"), html.Span("What should we do next?")], className="ex-q"), *acts]))
    out = html.Div(className="exec-panel", children=blocks + [
        html.P([html.B("Read with care. "), "These are weak-signal events reported by a vehicle fleet, so they follow where and when "
                f"vehicles drive (a working day logs about {_fleet_ratio(store):.0f}× a Friday or Saturday). Blank map areas are unknown, "
                "not good coverage. " + ("Figures are per day with data, Mar 2023 - Mar 2024." if full else "Actions A-C are for the whole 13 months.")],
               className="ex-foot")])
    _CACHE[key] = out
    return out


def priorities(store: Store, w: Window) -> html.Div:
    """Where to act first: dead-zone zones of the window, with trend and a sensitivity check of their rank."""
    if store.usable_days(w).len() == 0:
        return html.Div([html.Div(className="exec-panel", children=html.Div(className="ex-block", children=[
            html.Div("No data for this period", className="ex-q"),
            html.P("The fleet's log has no usable day here (a missing file or the December collector outage): the map is blank "
                   "because nothing was recorded, not because the signal was good. Pick another day on the strip or press Reset.",
                   className="ex-lead")])), top_cells(store, w)])
    z = store.zones(w)
    intro = html.P(["Click a hexagon to inspect it. ", html.B("Where to act first:"), " zones of touching hot cells, ranked by degraded time."],
                   className="muted")
    if z.is_empty():
        return html.Div([intro, html.P("No zone qualifies in this window (it needs reliable hot cells).", className="lg-small"), top_cells(store, w, 6)])
    rows = [html.Tr([html.Th("#"), html.Th("Zone"), html.Th("Degraded h/day"), html.Th("Trend"), html.Th("Rank check"), html.Th("")])]
    for r in z.head(10).iter_rows(named=True):
        t = r.get("trend")
        trend = ("-" if t is None else (html.Span(f"▲ +{(t - 1) * 100:.0f}%", className="tr-up") if t >= 1.25
                 else html.Span(f"▼ {(t - 1) * 100:.0f}%", className="tr-down") if t <= 0.8 else html.Span("stable", className="tr-flat")))
        robust = (html.Span("robust", className="rb-ok", title="the rank by drop time moves by at most 2 places without drops placed by their "
                                                              "end point (no start GPS) or without drops carrying a GPS / session flag")
                  if r["shift"] <= 2 else html.Span(f"±{r['shift']}", className="rb-warn", title="the rank depends on drops with inferred "
                                                                                                    "positions or flags: check the evidence"))
        rows.append(html.Tr([
            html.Td(r["prio"]),
            html.Td([html.B(r["place"]), html.Br(), html.Span(f"{r['cells']} cells · {r['area_km2']:,.0f} km2 · degraded on "
                                                              f"{r['persist'] * 100:.0f}% of days · {r['sh_stat'] * 100:.0f}% stationary",
                                                              className="lg-small")]),
            html.Td(f"{r['deg_h_day']:,.0f}"), html.Td(trend), html.Td(robust),
            html.Td(html.Button("Go", id={"type": "zone-go", "index": int(r["prio"])}, className="btn small"))]))
    return html.Div([
        exec_panel(store, w),
        headlines(store) if store.is_full(w) else None,
        intro,
        html.Table(rows, className="tbl zones"),
        html.Button("↓ Download the action list (CSV)", id="zones-dl", className="btn small"),
        html.P(f"{z.height} zones. A zone = touching r7 cells (~5 km2) that are reliable (>= 30 drops), in the window's top 10 % of drop "
               "rates and degraded on >= 25 % of usable days. Trend = the zone's share of national drops in the window's last 4 weeks vs "
               "the whole window. Rank check = the same drop-time ranking recomputed without drops placed by their end point (no start GPS) "
               "and without drops carrying any GPS or session flag (exact, from the events).", className="lg-small"),
        top_cells(store, w, 6),
    ])


def top_cells(store: Store, w: Window, k: int = 12) -> html.Div:
    if store.usable_days(w).len() == 0:
        return html.Div(html.P("No usable logging day in this window (missing file or logging outage): nothing can be said about "
                               "coverage here, neither good nor bad.", className="lg-small lg-warn"))
    df = store.cell_metrics(6, w).filter(pl.col("unc") == 0).sort("rate", descending=True).head(k)
    rows = [html.Tr([html.Th("#"), html.Th("Cell (r6, ~36 km2)"), html.Th("Drops/day [90% CI]"), html.Th("Degraded days"), html.Th("Type")])]
    for i, r in enumerate(df.iter_rows(named=True), 1):
        rows.append(html.Tr([html.Td(i), html.Td(f"{r['clat']:.3f}, {r['clon']:.3f}"),
                             html.Td(f"{r['rate']:.1f} [{r['rate_lo']:.1f}-{r['rate_hi']:.1f}]"), html.Td(f"{r['persist']*100:.0f}%"),
                             html.Td(html.Span(r["typology"], className="badge", style={"borderColor": P.TYPOLOGY_COLORS[r["typology"]]}))]))
    return html.Div([
        html.P(["Click any hexagon on the map to inspect it: statistics with confidence intervals, rhythm, duration mix and its start-to-end drop segments."], className="muted"),
        html.Div("Hot list for this window: most frequent reliable cells (>= 30 drops)", className="mini-t"),
        html.Table(rows, className="tbl"),
    ])


# ============================================================================ compare
# one-click comparisons (index -> window A + period B, resolved in app.main.cmp_go)
CMP_SUGGEST = ["Ramadan 2023 vs the rest of the year", "Summer 2023 vs winter 2023-24",
               "March 2024 vs the same weekdays of March 2023", "The Oran week (#1 discovery) vs the week before"]


def compare_suggestions() -> html.Div:
    return html.Div(className="cmp-sugg", children=[html.Div("Try a comparison (one click sets A and B):", className="mini-t")] + [
        html.Button(lab + " →", id={"type": "cmp-go", "index": k}, className="btn small cmp-go") for k, lab in enumerate(CMP_SUGGEST)])


def compare(store: Store, a: Window, parts: list[Window], la: str, lb: str, moved: list[dict] | None = None) -> html.Div:
    """A = the current window; B = the chosen period minus any overlap with A (never a period against itself)."""
    head = [html.Div([html.B("A: "), la], className="muted"), html.Div([html.B("B: "), lb], className="muted")]
    stop = None
    if store.usable_days(a).len() == 0:
        stop = "Window A has no usable logging day (missing file or logging outage): there is nothing to compare."
    elif not parts:
        stop = "Period B has no day inside the 13-month log outside window A. Pick another period B."
    elif sum(store.usable_days(p).len() for p in parts) == 0:
        stop = "Period B has no usable logging day (missing files or logging outage). Pick another period B."
    if stop:
        return html.Div(head + [html.P(stop, className="lg-small lg-warn"), compare_suggestions()])
    ka, kb = store.kpis(a), store.kpis_multi(parts)

    def row(label, fa, fb, f=lambda v: f"{v:,.1f}"):
        d = (fa / fb - 1) * 100 if fb else float("nan")
        return html.Tr([html.Td(label), html.Td(f(fa)), html.Td(f(fb)), html.Td("-" if np.isnan(d) else f"{d:+.0f}%")])
    tbl = html.Table(className="tbl", children=[
        html.Tr([html.Th(""), html.Th("A"), html.Th("B"), html.Th("A vs B")]),
        row("Drops started per usable day", ka["per_day"], kb["per_day"], lambda v: f"{v:,.0f}"),
        row("Degraded h per usable day", ka["degraded_h"] / max(ka["usable_days"], 1), kb["degraded_h"] / max(kb["usable_days"], 1)),
        row("Mean drop (min)", ka["mean_dur_s"] / 60, kb["mean_dur_s"] / 60, lambda v: f"{v:.2f}"),
        row("Moving drops (%)", ka["sh_mob"] * 100, kb["sh_mob"] * 100),
        row("Stationary drops (%)", ka["sh_stat"] * 100, kb["sh_stat"] * 100),
        row("Usable logging days", ka["usable_days"], kb["usable_days"], lambda v: f"{v:,.0f}"),
    ])
    ha, hb = store.hour_profile(a), store.hour_profile_multi(parts)
    wa, wb = store.weekday_profile(a), store.weekday_profile_multi(parts)
    return html.Div(head + [
        tbl,
        html.Div("Daily rhythm (drops started per usable day)", className="mini-t"),
        dcc.Graph(figure=F.profile_figure(ha, hb, "A", "B", "hr", "per_day", "per usable day", "line"), config=CFG),
        html.Div("Weekly rhythm (mean drops per usable day)", className="mini-t"),
        dcc.Graph(figure=F.profile_figure(wa, wb, "A", "B", "wd", "per_day", "per usable day", "bar"), config=CFG),
        *_movers(moved),
        html.Button("Show where it changed on the map", id="show-change", className="btn"),
        html.P("Fewer drops can mean fewer vehicles, not a better network: the change map compares each cell's share of national drops, "
               "and colours only changes that pass a binomial test with Benjamini-Hochberg false-discovery control (5 %). "
               "B never includes A's own days.", className="lg-small"),
    ])


def _movers(moved: list[dict] | None) -> list:
    """The places that moved most between A and B (r6, share-tested), each one click from the change map."""
    if moved is None:
        return []
    if not moved:
        return [html.Div("Where it moved most", className="mini-t"),
                html.P("No place's share of national drops changed significantly between A and B (r6, FDR 5 %, >= 30 drops).", className="lg-small")]
    rows = [html.Tr([html.Td(("▲ " if m["excess"] > 0 else "▼ ") + m["place"], className="up" if m["excess"] > 0 else "down"),
                     html.Td(f"{m['n_b']:,} → {m['n']:,}"), html.Td(f"×{m['fold']:.2f}"), html.Td(f"{m['excess']:+,.0f}"),
                     html.Td(html.Button("Go", id={"type": "mover-go", "index": m["cell_s"]}, className="btn small"))]) for m in moved]
    return [html.Div("Where it moved most (B → A, r6 cells, share of national drops)", className="mini-t"),
            html.Table(className="tbl movers", children=[html.Tr([html.Th("place"), html.Th("drops B → A"), html.Th("share"),
                                                                  html.Th("excess"), html.Th("")])] + rows),
            html.P("Significant cells only (binomial test, BH-FDR 5 %, >= 30 drops), ranked by excess drops: the drops above or below "
                   "what the cell's share in B predicts for A's national total. Drops of one session are not independent, so the "
                   "q-values are optimistic: read the ranking by size, not as proof.", className="lg-small")]


# ============================================================================ discover (signature feature)
DISC_FILTERS = [{"label": " All", "value": "all"}, {"label": " Lasting rises", "value": "up"},
                {"label": " Lasting falls", "value": "down"}, {"label": " One-week spikes", "value": "spike"}]
EPISODE_TEXT = {
    "lasting": "the new level held over the next usable weeks",
    "partly reverted": "partly reverted in the following weeks",
    "one-week spike": "one-week spike: back near its earlier level the week after",
    "one-week dip": "one-week dip: back near its earlier level the week after",
    "no data after": "no usable data in the following weeks",
}


def _pct(p, base) -> str:
    """A change in percent - or 'new' when the baseline is zero (a percentage from zero means nothing)."""
    return "new" if p is None or not base else f"{p:+.0f} %"


def _q(q: float) -> str:
    return "q < 1e-300" if q <= 1e-300 else f"q = {q:.0e}".replace("e-0", "e-")


def national_trend(store: Store) -> str:
    """Is the network getting better or worse overall? Monthly medians of workday drops per active r7 cell (exposure-normalised)
    and of drop duration, with a Mann-Kendall trend test."""
    if "nat_trend" in _CACHE:
        return _CACHE["nat_trend"]
    from scipy import stats as _st
    d = store.days.filter((pl.col("logging") == "ok") & (pl.col("day_type") == "workday")).with_columns(pl.col("day").dt.truncate("1mo").alias("m"))
    m = d.group_by("m").agg(pl.col("events_per_active_cell").median().alias("epc"), pl.col("dur_med").median().alias("dur")).sort("m")
    if m.height < 6:
        return ""
    t1, t2 = (_st.kendalltau(np.arange(m.height), m[c].to_numpy()) for c in ("epc", "dur"))
    verdict = "no detectable national trend" if min(t1.pvalue, t2.pvalue) >= 0.05 else "a significant national trend"
    out = (f"Over the {m.height} months with data there is {verdict}: workday drops per active r7 cell went "
           f"{m['epc'][0]:.1f} → {m['epc'][-1]:.1f} (Mann-Kendall p = {t1.pvalue:.2f}), median drop {m['dur'][0]:.0f} s → "
           f"{m['dur'][-1]:.0f} s (p = {t2.pvalue:.2f}). Eleven monthly points cannot rule out a small trend; the findings below "
           f"do not depend on it, since each is tested on the cell's share of national drops.")
    _CACHE["nat_trend"] = out
    return out


def _finding_spark(store: Store, f: dict):
    """The finding's whole story at a glance: its share of national drops, week by week, the change week in orange."""
    ws = store.weekly_share(h3.str_to_int(f["cell_s"]), int(f["res"]))
    if ws.is_empty():
        return None
    wk = ws["week"].to_list()
    return spark_svg([x or 0 for x in ws["share"].to_list()], [i for i, d in enumerate(wk) if d == f["week"]], w=230, h=26)


def discover_panel(store: Store, flt: str) -> html.Div:
    ch = store.models.get("changes")
    if ch is None or ch.is_empty():
        return html.Div(html.P("No discoveries yet: run `python -m gsm.pipeline insights`.", className="muted"))
    pick = {"all": ch,
            "up": ch.filter((pl.col("direction") == "up") & pl.col("episode").is_in(["lasting", "partly reverted"])),
            "down": ch.filter((pl.col("direction") == "down") & pl.col("episode").is_in(["lasting", "partly reverted"])),
            "spike": ch.filter(pl.col("episode").is_in(["one-week spike", "one-week dip"]))}.get(flt, ch)
    rows = []
    for f in pick.head(10).iter_rows(named=True):
        up = f["direction"] == "up"
        rows.append(html.Div(className="finding " + f["direction"], children=[
            html.Div([html.Span("▲ " if up else "▼ ", className="f-arrow"), html.B(_pct(f["cell_pct"], f["n_prev"])), f" · {f['place']}",
                      html.Span(f" r{f['res']}", className="f-res")], className="f-h"),
            html.Div(f"week of {f['week']:%d %b %Y} vs {f['prev']:%d %b}: {f['n_prev']:,} → {f['n_now']:,} drops; "
                     f"national {f['nat_pct']:+.1f} %", className="f-l"),
            html.Div(f"drop time {_pct(f['dur_pct'], f['dur_prev_h'])} · z = {f['z']:.1f} · {_q(f['q'])} · {f['episode']}", className="f-s"),
            _finding_spark(store, f),
            html.Button("Investigate →", id={"type": "disc-go", "index": int(f["rank"])}, className="btn small f-go"),
        ]))
    return html.Div([
        html.P("Where did the network change, hiding under stable national totals? Every pair of consecutive weeks, every hexagon "
               "(r4-r6), tested on its share of national drops, so fleet-activity swings are not mistaken for network change. "
               "Drops are correlated, so q-values are nominal: the list ranks leads to investigate, not verified changes.",
               className="muted"),
        html.P(national_trend(store), className="lg-small lg-hint"),
        html.Div(f"{ch.height:,} significant changes · showing the strongest {min(10, pick.height)} of {pick.height:,}", className="mini-t"),
        *rows,
        html.P("Exact binomial test per cell and week pair, Benjamini-Hochberg FDR (q < 0.001), share change >= 1.5x, >= 60 drops; "
               "one finding per week and r4 region; ranked by the standardised excess z.", className="lg-small"),
    ])


def _ai_context(store: Store, cell: int, res: int) -> str:
    """Next-week forecast and anomaly share of the same cell (models exist at r5-r7)."""
    bits = []
    fc = store.models.get("hotspot_forecast")
    hz = (store.models.get("model_card") or {}).get("hotspot", {}).get("horizon", "next week")
    if fc is not None:
        r = fc.filter((pl.col("res") == res) & (pl.col("cell") == cell))
        if r.height:
            bits.append(f"forecast for {hz}: {r['pred'][0]:,.0f} drops (80 % interval {r['lo'][0]:,.0f}-{r['hi'][0]:,.0f})")
    an = store.models.get("anomaly_cells")
    if an is not None:
        r = an.filter((pl.col("res") == res) & (pl.col("cell") == cell))
        if r.height:
            bits.append(f"{r['anom_share'][0] * 100:.1f} % of its drops scored as telemetry anomalies")
    return ("; ".join(bits) + ".") if bits else "the models cover H3 r5-r7 only; open the r6 sub-cell for their view."


_SKIP = ("Graph", "Button", "Img", "Download", "Store")


def _inline(n) -> str:
    """Text of a component as one Markdown line (bold kept, charts and buttons dropped)."""
    if n is None:
        return ""
    if isinstance(n, str):
        return n
    if isinstance(n, (int, float)):
        return str(n)
    if isinstance(n, (list, tuple)):
        return "".join(_inline(x) for x in n)
    if type(n).__name__ in _SKIP:
        return ""
    t = _inline(getattr(n, "children", None))
    return f"**{t.strip()}** " if type(n).__name__ == "B" and t.strip() else t


def _md(n) -> list[str]:
    """A component tree as Markdown blocks: section titles become headings, the verdict a checks line, the rest paragraphs."""
    if n is None or isinstance(n, (str, int, float)):
        return [str(n)] if n not in (None, "") else []
    if isinstance(n, (list, tuple)):
        return [b for x in n for b in _md(x)]
    if type(n).__name__ in _SKIP:
        return []
    cls = getattr(n, "className", "") or ""
    kids = getattr(n, "children", None)
    if "mini-t" in cls:
        return ["", "### " + _inline(kids).strip()]
    if "verdict" in cls:
        return ["**Checks:** " + " · ".join(_inline(k).strip() for k in kids)]
    blocks = [k for k in (kids if isinstance(kids, list) else [kids]) if type(k).__name__ in ("Div", "P", "Ul", "Graph", "Table")]
    if blocks and isinstance(kids, list):
        return _md(kids)
    t = _inline(kids).strip()
    return [t] if t else []


def case_markdown(store: Store, f: dict) -> str:
    """The investigation card, exactly as shown, as a Markdown brief an engineer can file or forward."""
    import re as _re
    body = [b for b in _md(finding_card(store, f).children) if not b.startswith("### Investigation ·")]   # title is the H1
    body = [_re.sub(r" \((click|the two weeks)[^)]*\)|, change week shaded", "", b) for b in body]          # UI hints, not content
    blocks, i = [], 0
    while i < len(body):                       # a heading kept only when text follows it (chart-only sections dropped)
        b = body[i]
        if b.startswith("### "):
            nxt = next((x for x in body[i + 1:] if x.strip()), "")
            if not nxt or nxt.startswith("### "):
                i += 1
                continue
        blocks.append(b)
        i += 1
    head = [f"# Investigation #{f['rank']}: {f['place']}",
            f"GSM Dead-Zone Intelligence · cell `{f['cell_s']}` (H3 r{f['res']}) · week of {f['week']} vs {f['prev']} · "
            f"source: fleet log of drops below 30 % (Mar 2023 - Mar 2024)."]
    foot = ["---", "Method: exact binomial test of the cell's share of national drops, Benjamini-Hochberg FDR; robust drops = exact "
            "position and no GPS or session flag. This log records drops only: it cannot prove a network cause, and a fall can mean "
            "fewer vehicles. Charts are in the dashboard."]
    return "\n\n".join(x for x in head + blocks + foot if x.strip()) + "\n"


def _verdict(f: dict, ce: dict, up: bool) -> html.Div:
    """The case at a glance: one chip per check the finding passed (✔) or that calls for caution (!)."""
    chips = []
    chips.append(("ok" if f["q"] < 1e-3 else "warn", f"significant · z = {f['z']:.0f}"))
    chips.append(("ok" if abs(f["nat_pct"]) < 15 else "warn",
                  f"national total {f['nat_pct']:+.1f} %" if abs(f["nat_pct"]) < 15 else f"national total {f['nat_pct']:+.0f} %: share-tested"))
    rp, rn = (ce.get("r_w") or [0, 0])[:2]
    if rp or rn:
        ratio = (rn / rp) if rp else float("inf")
        robust = ratio >= 1.5 if up else ratio <= 1 / 1.5
        chips.append(("ok" if robust else "warn", f"robust drops {rp:,} → {rn:,}" + ("" if robust else " · weakens")))
    ep = f["episode"]
    chips.append(("info", {"lasting": "lasting", "one-week spike": "one-week spike", "one-week dip": "one-week dip"}.get(ep, ep)))
    if ce.get("peak_day"):
        nm, ns = ce.get("n_mov", 0), ce.get("n_stat", 0)
        if ns >= nm and ce["positions"] < 40:
            chips.append(("info", "stopped-fleet signature"))
        elif ce["n_hours"] >= 8 and ce["positions"] >= 40 and nm > ns:
            chips.append(("info", "area-wide signature"))
        else:
            chips.append(("info", "mixed signature"))
    icon = {"ok": "✔ ", "warn": "! ", "info": "• "}
    return html.Div([html.Span(icon[k] + t, className="vchip " + k) for k, t in chips], className="verdict")


def drill_info(store: Store, f: dict) -> dict | None:
    """The r7 cell (~5 km2) that carries most of a discovery, with its forecast, track record and suggested action.

    The test is on the cell's share of national drops, so the drill-down splits the same quantity: each sub-cell's excess
    over the national trend, n_now - n_prev x (N_now / N_prev), on the test's own usable days. Sub-cells moving the other
    way can make one sub-cell exceed 100 % of the net excess; the headline share is therefore taken over the sub-cells
    moving in the finding's direction (never above 100 %), and the offset is reported beside it."""
    from datetime import date as _d
    res = int(f["res"])
    if res >= 7 or not f.get("N_prev"):
        return None
    dr = store.drill(h3.str_to_int(f["cell_s"]), res, _d.fromisoformat(f["prev"]), _d.fromisoformat(f["week"]))
    if dr.is_empty():
        return None
    up = f["direction"] == "up"
    e = dr.with_columns((pl.col("n_now") - pl.col("n_prev") * (f["N_now"] / f["N_prev"])).alias("ex"))
    same = e.filter(pl.col("ex") > 0 if up else pl.col("ex") < 0).sort("ex", descending=up)
    if same.is_empty():
        return None
    gross, net = float(same["ex"].sum()), float(e["ex"].sum())
    opp = float(e.filter(pl.col("ex") < 0 if up else pl.col("ex") > 0)["ex"].sum())
    top = same.row(0, named=True)
    part = float(top["ex"] / gross)
    if part < 0.4:
        return None
    c7 = int(top["cell"])
    out = {"cell": c7, "cell_s": h3.int_to_str(c7), "n_prev": int(top["n_prev"]), "n_now": int(top["n_now"]), "part": part,
           "ex": float(top["ex"]), "gross": gross, "net": net, "opp": opp, "part_net": float(top["ex"] / net) if net else None,
           "offset": abs(opp) >= 0.1 * abs(gross), "n_cells": dr.height, "fc": None, "rec": track_record(store, c7, 7), "act": None}
    fc = store.models.get("hotspot_forecast")
    if fc is not None:
        r = fc.filter((pl.col("res") == 7) & (pl.col("cell") == c7))
        if r.height:
            out["fc"] = r.row(0, named=True)
            out["act"] = decision(out["fc"], out["rec"])
    return out


def drill_text(d: dict, up: bool) -> str:
    what = "extra drops" if up else "missing drops"
    txt = (f"one of its {d['n_cells']} r7 cells carries {d['part'] * 100:.0f} % of the {what} beyond the national trend (the week "
           f"before scaled by the national change) among the "
           f"sub-cells that {'rose' if up else 'fell'} ({d['ex']:+,.0f} of {d['gross']:+,.0f}; {d['n_prev']:,} → {d['n_now']:,} drops).")
    if d["offset"]:
        txt += (f" Neighbouring sub-cells moved the other way ({d['opp']:+,.0f}), so part of the change is a shift inside the cell: "
                f"this one sub-cell is {d['part_net'] * 100:.0f} % of the net excess ({d['net']:+,.0f})." if d["part_net"] is not None else "")
    return txt


def drill_block(store: Store, f: dict) -> list:
    d = drill_info(store, f)
    if not d:
        return []
    up = f["direction"] == "up"
    kids = [html.Div([html.B("Where exactly (r7, ~5 km2): "), drill_text(d, up)], className="lg-small")]
    fc = d["fc"]
    if fc is not None:
        bits = [f"next week's forecast {fc['pred']:,.0f} drops (80 % {fc['lo']:,.0f}-{fc['hi']:,.0f}) vs a recent level of {fc['naive']:,.0f}"
                + (", on the list of cells expected to rise" if fc.get("worsen") else "")]
        if d["rec"]:
            bits.append("its own test-week record: " + _record_text(d["rec"]).split(". Bars")[0])
        kids.append(html.Div([html.B("Then what? "), "; ".join(bits) + ". ",
                              html.Button("Open it in the forecast →", id={"type": "drill-go", "index": d["cell_s"]}, className="btn small")],
                             className="lg-small"))
        if d["act"]:
            kids.append(html.Div([html.B(d["act"][0] + " "), d["act"][1]], className="lg-small decision " + d["act"][2]))
    return kids


def finding_card(store: Store, f: dict) -> html.Div:
    """The investigation of one discovery: what changed, how unusual, where exactly, what happened next, how far to trust it."""
    from datetime import date as _d
    week, prev = _d.fromisoformat(f["week"]), _d.fromisoformat(f["prev"])
    res, cell = int(f["res"]), h3.str_to_int(f["cell_s"])
    ws = store.weekly_share(cell, res)
    wstart = datetime.combine(week, datetime.min.time())
    q = store.evidence_quality(cell, res, Window(wstart, wstart + timedelta(days=7)))
    up = f["direction"] == "up"
    blocks = [
        ("What changed", f"{f['n_prev']:,} → {f['n_now']:,} drops ({_pct(f['cell_pct'], f['n_prev'])}) between the weeks of {prev:%d %b} and "
                         f"{week:%d %b %Y}, while national drops changed {f['nat_pct']:+.1f} %: its share of national drops changed "
                         f"x{f['fold']:.2f}. Drop time {f['dur_prev_h']:,.0f} h → {f['dur_now_h']:,.0f} h ({_pct(f['dur_pct'], f['dur_prev_h'])})."),
        ("How unusual", f"Exact binomial test against the national split of the two weeks: z = {f['z']:.1f}, {_q(f['q'])} after "
                        f"Benjamini-Hochberg over every cell and week pair tested at r{res}."),
        ("What happened next", EPISODE_TEXT.get(f["episode"], f["episode"]).capitalize()
         + (f" (over the next 3 usable weeks it kept {max(f['retained'], 0) * 100:.0f} % of the jump)." if f.get("retained") is not None else ".")),
        ("What the models say", _ai_context(store, cell, res)),
        ("How far to trust it", f"{q['n']:,} drops in the change week: {q['inferred'] * 100:.0f} % placed by their end point (no start GPS), "
                                f"{q['flagged'] * 100:.0f} % with a GPS or session flag, {q['stationary'] * 100:.0f} % stationary."
         + ("" if up else " A fall can also mean fewer vehicles went there: this log records only drops, so it is not proof of better coverage.")),
    ]
    ce = store.case_evidence(cell, res, prev)
    forensic = []
    if ce.get("peak_day"):
        rp, rn = ce["r_w"][0], ce["r_w"][1]
        nm, ns, nu = ce["n_mov"], ce["n_stat"], ce["n_unk"]
        sig = (f"spread over {ce['n_hours']} hours ({ce['h_first']:02d}:00-{ce['h_last'] + 1:02d}:00) and {ce['positions']:,} distinct positions; "
               f"{nm:,} drops while moving, {ns:,} stationary and {nu:,} of unknown mobility (a start or end position missing); "
               f"median {ce['med_min']:.1f} min")
        if ns >= nm and ce["positions"] < 40:
            reading = "this fits vehicles stopped in a few places (a depot, a queue, a gathering)."
        elif ce["n_hours"] >= 8 and ce["positions"] >= 40 and nm > ns:
            reading = (f"this fits an area-wide degradation better than a parked fleet (moving drops outnumber stationary ones "
                       f"{nm / max(ns, 1):.1f} to 1 where mobility is known). The log records drops only, so it cannot prove a network "
                       f"cause: unusually heavy local traffic that day would look similar.")
        else:
            reading = "a mixed signature: neither clearly area-wide nor clearly a stopped fleet."
        mult = ce["peak_n"] / ce["base_day"] if ce["base_day"] else None
        forensic = [
            html.Div("When exactly · the cell's drops over three weeks, change week shaded (click a day to open it)", className="mini-t"),
            dcc.Graph(id="case-days", figure=F.case_days_figure(ce["daily"], prev, ce["peak_day"]), config=CFG),
            html.Div([html.B("The day: "), f"{ce['peak_day']:%A %d %B %Y}, {ce['peak_n']:,} drops"
                      + (f" - {mult:.0f}x a usual day of the week before" if mult else "") + f"; {sig}: {reading}"], className="lg-small"),
            dcc.Graph(figure=F.case_hours_figure(ce["peak_hours"], ce["usual_hours"], ce["peak_day"]), config=CFG),
            html.Div([html.B("Robust to data quality: "), f"counting only drops with an exact position and no GPS or session flag, "
                      f"{rp:,} → {rn:,} ({_pct((rn / rp - 1) * 100 if rp else None, rp)}), and {ce['r_w'][2]:,} the week after."],
                     className="lg-small"),
        ]
    kids = []
    if f.get("child"):
        kids = [html.Div([html.B("Where exactly: "), f"{(f.get('child_share') or 0) * 100:.0f} % of the excess comes from one r6 cell (~36 km2). ",
                          html.Button("Go to it", id={"type": "disc-child", "index": int(f["rank"])}, className="btn small")],
                         className="lg-small")]
    kids += drill_block(store, f)
    return html.Div(className="finding-card " + f["direction"], children=[
        html.Div([html.Span(f"Investigation · discovery #{f['rank']} · {f['place']}"),
                  html.Button("↓ Export case", id={"type": "case-export", "index": 0}, className="btn small case-export",
                              title="Download this investigation as a Markdown brief")], className="mini-t case-head"),
        _verdict(f, ce, up),
        *[html.Div([html.B(k + ": "), v], className="lg-small") for k, v in blocks],
        *kids,
        *forensic,
        html.Div("Its share of national drops, week by week (the two weeks compared are highlighted)", className="mini-t"),
        dcc.Graph(figure=F.share_figure(ws, prev, week), config=CFG),
    ])


# ============================================================================ AI
def _metric_table(rows: list[dict], cols: list[tuple[str, str]]) -> html.Table:
    """Backtest table; the model the dashboard uses is the highlighted row."""
    win = lambda r: str(r.get("model", "")).startswith(("LightGBM", "median3_holiday"))  # noqa: E731
    lab = {"seasonal_naive": "Same weekday last week", "median3": "Median of the last 3 same weekdays",
           "median3_holiday": "+ holiday factor (past holidays only)"}
    cell = lambda r, k: lab.get(r.get(k), r.get(k, "")) if k == "model" else r.get(k, "")  # noqa: E731
    return html.Table(className="tbl", children=[html.Tr([html.Th(h) for _, h in cols])] + [
        html.Tr([html.Td(cell(r, k)) for k, _ in cols], className="win" if win(r) else None) for r in rows])


_CACHE: dict = {}


def rise_list(store: Store, k: int = 10) -> list[dict]:
    """r7 cells whose forecast for next week is clearly above their recent level, largest expected rise first."""
    fc = store.models.get("hotspot_forecast")
    if fc is None or "worsen" not in fc.columns:
        return []
    w = fc.filter((pl.col("res") == 7) & pl.col("worsen")).with_columns((pl.col("pred") - pl.col("naive")).alias("rise")) \
          .sort(["rise", "cell"], descending=[True, False]).head(k)
    out = []
    for i, d in enumerate(w.to_dicts()):
        lat, lon = h3.cell_to_latlng(h3.int_to_str(int(d["cell"])))
        rec = track_record(store, int(d["cell"]), 7)
        act = decision(d, rec)
        out.append({**d, "i": i, "cell_s": h3.int_to_str(int(d["cell"])), "lat": lat, "lon": lon, "place": nearest_city(lat, lon),
                    "action": act[2] if act else None, "inside": sum(r["lo"] <= r["actual"] <= r["hi"] for r in rec), "n_rec": len(rec),
                    "over": sum(r["actual"] < r["lo"] for r in rec) > sum(r["actual"] > r["hi"] for r in rec)})
    return out


def rise_split(store: Store) -> dict:
    """The early-warning list read through each cell's own record: how many to check, how many to watch (and why)."""
    if "rise_split" not in _CACHE:
        rows = rise_list(store, k=10_000)
        watch = [r for r in rows if r["action"] == "watch"]
        _CACHE["rise_split"] = {"n": len(rows), "act": sum(r["action"] == "act" for r in rows), "watch": len(watch),
                                "watch_over": sum(r["over"] for r in watch)}
    return _CACHE["rise_split"]


def _rise_section(store: Store, hs: dict) -> list:
    rows = rise_list(store)
    n_all = 0
    fc = store.models.get("hotspot_forecast")
    if fc is not None and "worsen" in fc.columns:
        n_all = int(fc.filter((pl.col("res") == 7) & pl.col("worsen")).height)
    chk = (hs.get("by_resolution") or {}).get("r7", {}).get("rise") or {}
    head = html.Div(f"Expected to rise next week · {n_all} r7 cells, the {len(rows)} largest rises", className="mini-t")
    if not rows:
        return [head, html.P("No cell meets the rule this week.", className="lg-small")]
    trust = ""
    if chk.get("flagged"):
        wk = chk.get("by_week") or []
        per = (f" It held in each of the {len(wk)} weeks: flagged {min(w['rose'] for w in wk) * 100:.0f}-{max(w['rose'] for w in wk) * 100:.0f} % "
               f"vs unflagged {min(w['base_rose'] for w in wk) * 100:.0f}-{max(w['base_rose'] for w in wk) * 100:.0f} %."
               if wk and all(w["rose"] is not None and w["base_rose"] is not None for w in wk) else "")
        trust = (f"Backtest of this list on the {chk.get('weeks', 4)} March 2024 test weeks ({chk['flagged']} cell-weeks flagged): "
                 f"{chk['rose'] * 100:.0f} % of them rose above their 28-day level ({chk['rose_25'] * 100:.0f} % by 25 % or more), against "
                 f"{chk['base_rose'] * 100:.0f} % ({chk['base_rose_25'] * 100:.0f} %) of unflagged cell-weeks with a similar recent level (size-matched only).{per} "
                 f"Four weeks of one season (incl. Ramadan): a warning list, not a certainty; about "
                 f"{100 - chk['rose'] * 100:.0f} % of flagged cells did not rise.")
    chart = dcc.Graph(id={"type": "rise-chart", "index": 0}, figure=F.rise_figure(rows), config=CFG, className="rise-chart")
    return [head,
            html.P(f"Grey: the drops a normal week at the last 28 days' rate would bring. Blue: the forecast and its 80 % interval. "
                   f"Rule: {hs.get('rise_rule', 'forecast clearly above the recent level')}. Click a row to fly there; the map's "
                   "'AI: forecast' view rings every flagged cell.", className="lg-small"),
            chart, html.P(trust, className="lg-small lg-hint"), *_split_note(store),
            html.Button("↓ Next week's action list (CSV)", id="rise-dl", className="btn small",
                        title="Every flagged cell: place, position, recent level, forecast and 80 % interval, its test-week record, "
                              "the suggested action and the escalation threshold")]


def rise_csv(store: Store) -> str:
    """The early-warning list as a field-team CSV: one row per flagged r7 cell, with the rule's suggested action."""
    rows = rise_list(store, k=10_000)
    hz = (store.models.get("model_card") or {}).get("hotspot", {}).get("horizon", "next week")
    df = pl.DataFrame([{"priority": r["i"] + 1, "place": r["place"], "h3_r7": r["cell_s"], "lat": round(r["lat"], 5), "lon": round(r["lon"], 5),
                        "week": hz, "recent_level_drops": round(r["naive"], 1), "forecast_drops": round(r["pred"], 1),
                        "interval80_low": round(r["lo"], 1), "interval80_high": round(r["hi"], 1),
                        "test_weeks_inside": f"{r['inside']}/{r['n_rec']}",
                        "suggested_action": "plan a field check" if r["action"] == "act" else "watch",
                        "escalate_if_drops_above": round(r["hi"]) if r["action"] == "watch" else None,
                        "drivers": r.get("why") or ""} for r in rows])
    return ("# Suggested actions come from a written rule (flagged to rise + the cell's own test-week record), not from a model. "
            "Drops below 30 % only; a fall in drops can mean fewer vehicles.\n" + df.write_csv())


def _calibration(store: Store, hs: dict) -> list:
    """How honest is the 80 % interval, overall and per cell."""
    by_size = (hs.get("interval") or {}).get("test_coverage_by_forecast_size")
    bt = store.models.get("hotspot_backtest")
    if not by_size or bt is None:
        return []
    r7 = bt.filter(pl.col("res") == 7).with_columns(((pl.col("actual") >= pl.col("lo")) & (pl.col("actual") <= pl.col("hi"))).alias("ins"))
    per = r7.group_by("cell").agg(pl.col("ins").sum().alias("k"), pl.len().alias("w")).filter(pl.col("w") == 4)
    rec = {int(k): int(n) for k, n in per.group_by("k").agg(pl.len().alias("n")).iter_rows()}
    p = float(per["k"].sum() / (4 * per.height)) if per.height else 0.0
    weak = sum(v for k, v in rec.items() if k <= 2) / max(per.height, 1)
    exp_weak = (1 - p) ** 4 + 4 * p * (1 - p) ** 3 + 6 * p ** 2 * (1 - p) ** 2
    rows = rise_list(store, k=10_000)
    fw = sum(r["inside"] <= 2 for r in rows)
    pooled = float(((hs.get("results") or {}).get("LightGBM Poisson (+conformal 80 %)") or {}).get("PI80_coverage") or 0)
    return [html.Div("How honest is the 80 % interval? Overall, by size and per cell (March 2024 test weeks)", className="mini-t"),
            dcc.Graph(figure=F.calibration_figure(by_size, rec, p), config=CFG),
            html.P(f"By size the interval holds {min(by_size.values()) * 100:.1f}-{max(by_size.values()) * 100:.1f} %"
                   + (" (some sizes slightly under 80 %)" if min(by_size.values()) < 0.8 else "") + ". "
                   f"Per cell, the records of the {per.height:,} r7 cells with 4 test weeks are close to chance at their overall rate "
                   f"({p * 100:.1f} %; {pooled * 100:.0f} % over all cell-weeks): "
                   f"{weak * 100:.1f} % held their interval in 2 weeks or fewer, {exp_weak * 100:.1f} % expected; "
                   f"slightly more very poor records than chance ({sum(v for k, v in rec.items() if k <= 1):,} in at most 1 week, "
                   f"{per.height * ((1 - p) ** 4 + 4 * p * (1 - p) ** 3):,.0f} expected), so mild cell-to-cell variation. "
                   + (f"The flagged cells are different: {fw} of the {len(rows)} expected to rise did as badly. The flag picks cells where the "
                      "model departs from the recent level, and that is where it has been wrong more often - so the action rule reads "
                      "each cell's own record." if rows else ""),
                   className="lg-small")]


def _split_note(store: Store) -> list:
    sp = rise_split(store)
    if not sp["n"]:
        return []
    return [html.Div([html.B(f"Read through each cell's own record: {sp['act']} to check, {sp['watch']} to watch. "),
                      f"A cell whose interval held in at least 3 of its 4 test weeks gets 'plan a field check' (dark ring); the others "
                      f"'watch, escalate above the top of the interval' (blue ring). {sp['watch_over']} of the {sp['watch']} were mostly "
                      "over-forecast in the test weeks: their forecasts lean on older, higher levels. A written rule, not a model, and "
                      "descriptive: it reads the same four weeks used to evaluate the forecast, so it has not been validated on later "
                      "weeks. Four weeks are a thin record for one cell (at the overall rate, about 2 % of cells would show 1 of 4 or "
                      "worse by chance alone).", ], className="lg-small decision watch")]


def _how(text: str) -> html.Details:
    """Method text folded away: the evidence (charts, backtest tables) comes first, the recipe on demand."""
    return html.Details([html.Summary("How it was built"), html.P(text, className="lg-small")], className="how")


def _build_ai(store: Store) -> html.Div:
    card = store.models.get("model_card")
    if not card:
        return html.Div(html.P("Models not built yet: run `python -m gsm.pipeline models`.", className="muted"))
    parts = [html.P("Four models. The two forecasts were backtested against simple baselines on future data they were not fitted on "
                    "(the row in bold is the one the dashboard uses); the two anomaly screens have no ground truth: they are "
                    "screening aids, not accuracy claims. The March 2024 test weeks were never used to fit or calibrate, but were "
                    "looked at during development (the interval rule for the largest cells; a first rise rule): honest out-of-time "
                    "results, not a pristine hold-out.", className="muted")]
    hs = card.get("hotspot")
    if hs:
        parts += [html.Div(f"1 · Hotspot forecast for {hs.get('horizon', 'the next 7 days')} (map view 'AI: forecast')", className="mini-t"),
                  _how(hs["summary"]),
                  _metric_table(hs["table"], hs["columns"]),
                  html.P("Explore it: map view 'AI: backtest, forecast vs actual' shows every cell of a March 2024 test week "
                         "against its 80 % interval (step the window through March with ◀ ▶).", className="lg-small lg-hint"),
                  *_calibration(store, hs),
                  *_rise_section(store, hs)]
    na = card.get("national")
    if na and "national_forecast" in store.models:
        parts += [html.Div(f"2 · National daily drops for {na.get('horizon', 'the next 7 days')}, with 50 % / 80 % intervals", className="mini-t"),
                  dcc.Graph(figure=national_fan(store), config=CFG),
                  _how(na["summary"]),
                  _metric_table(na["table"], na["columns"])]
        if na.get("holidays"):
            wk = [h for h in na["holidays"] if date.fromisoformat(h["day"]).isoweekday() != 5]
            fr = [h for h in na["holidays"] if date.fromisoformat(h["day"]).isoweekday() == 5]
            lo, hi = (min(h["ratio"] for h in wk), max(h["ratio"] for h in wk)) if wk else (0, 0)
            flo, fhi = (min(h["ratio"] for h in fr), max(h["ratio"] for h in fr)) if fr else (0, 0)
            nxt = na.get("horizon_holidays") or []
            parts += [html.Div("The holiday adjustment, exposed", className="mini-t"),
                      dcc.Graph(figure=F.holiday_figure(na["holidays"], na.get("holiday_factor")), config=CFG),
                      html.P(f"On an official public holiday the fleet barely drives: drops fall to ×{lo:.2f}-{hi:.2f} of a normal same "
                             f"weekday, except on a Friday, already the quiet day (×{flo:.2f}-{fhi:.2f}). The forecast multiplies holidays by "
                             f"the median of past holidays, ×{na['holiday_factor']:.2f}; in the backtest each origin uses only holidays before "
                             f"it. (A separate factor for weekend holidays was tried: not clearly better, so it was not kept.) "
                             + (f"Holidays in the forecast week: {', '.join(nxt)}." if nxt else "No public holiday falls in the forecast week."),
                             className="lg-small")]
    an = card.get("anomaly")
    if an:
        parts += [html.Div("3 · Telemetry / GPS anomaly scoring (map view 'AI: anomaly score')", className="mini-t"),
                  html.P("What the score means: the share of a cell's drops whose telemetry is unusual (an odd duration for the place, an impossible speed or displacement, an odd hour). It mixes GPS errors and genuine outliers, so it is a data-quality screen, not a measure of network quality. GPS jumps have no trusted start, so they are scored at the cell of their end fix.", className="lg-small"),
                  _how(an["summary"])]
        top = store.models.get("anomaly_top")
        if top is not None:
            parts.append(_metric_table(top.head(8).to_dicts(), [("start", "start"), ("dur_min", "min"), ("dist_km", "km"), ("kmh", "km/h"), ("score", "score"), ("why", "why")]))
    inc = store.models.get("incidents")
    if inc is not None and inc.height:
        parts += [html.Div("4 · Unusual days: drops vs fleet activity (screening aid)", className="mini-t"),
                  _how(card.get("incidents", {}).get("summary", "")),
                  _metric_table(inc.head(8).to_dicts(), [("day", "day"), ("n", "drops"), ("expected", "expected"), ("z", "robust z"), ("kind", "kind")])]
    return html.Div(parts)


def ai_panel(store: Store) -> html.Div:
    if "ai" not in _CACHE:
        _CACHE["ai"] = _build_ai(store)
    return _CACHE["ai"]


def national_fan(store: Store) -> go.Figure:
    hist = store.days.filter(pl.col("day") >= store.last_day - timedelta(days=56))
    fc = store.models["national_forecast"]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=list(fc["day"]) + list(fc["day"])[::-1], y=list(fc["q90"]) + list(fc["q10"])[::-1], fill="toself",
                             fillcolor="rgba(244,114,48,0.15)", line=dict(width=0), name="80 % interval", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=list(fc["day"]) + list(fc["day"])[::-1], y=list(fc["q75"]) + list(fc["q25"])[::-1], fill="toself",
                             fillcolor="rgba(244,114,48,0.30)", line=dict(width=0), name="50 % interval", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=fc["day"], y=fc["q50"], mode="lines+markers", line=dict(color=P.ORANGE, width=2), marker=dict(size=5),
                             name="forecast (median)", hovertemplate="%{x|%a %d %b}: %{y:,.0f}<extra>forecast</extra>"))
    fig.add_trace(go.Scatter(x=hist["day"], y=hist["n"], mode="lines", line=dict(color=P.BLUE, width=2), name="observed",
                             hovertemplate="%{x|%a %d %b}: %{y:,.0f}<extra>observed</extra>"))
    F.base_layout(fig, 220)
    fig.update_layout(margin=dict(l=48, r=8, t=26, b=26))
    fig.update_yaxes(title=dict(text="drops per day", font=dict(size=11, color=P.INK_2)), rangemode="tozero")
    return fig


# ============================================================================ data quality
def _build_dq(store: Store) -> html.Div:
    d = store.days
    try:
        clean = json.loads((REPORTS_DIR / "clean_report.json").read_text(encoding="utf-8"))
    except OSError:
        clean = None
    fig = go.Figure()
    status_colors = {"ok": "#9dc8f7", "partial": P.ORANGE, "outage": P.RED, "missing": P.NODATA}
    for st, name in [("ok", "logging ok"), ("partial", "partial"), ("outage", "logging outage"), ("missing", "file missing")]:
        part = d.filter(pl.col("logging") == st)
        if part.height:
            fig.add_trace(go.Bar(x=part["day"], y=[1] * part.height, name=name, marker=dict(color=status_colors[st], line=dict(width=0)),
                                 hovertemplate="%{x|%a %d %b %Y}<extra>" + name + "</extra>"))
    F.base_layout(fig, 120, barmode="stack", bargap=0)
    fig.update_yaxes(visible=False)
    fig.update_layout(margin=dict(l=10, r=8, t=26, b=24))
    fig2 = go.Figure(go.Scatter(x=d["day"], y=d["sh_no_start_gps"] * 100, mode="lines", line=dict(color=P.VIOLET, width=1.5),
                                hovertemplate="%{x|%d %b %Y}: %{y:.1f}%<extra></extra>", connectgaps=False))
    F.base_layout(fig2, 150, showlegend=False)
    fig2.update_layout(margin=dict(l=40, r=8, t=8, b=24))
    fig2.update_yaxes(title=dict(text="% no start GPS", font=dict(size=10, color=P.INK_2)), rangemode="tozero")
    fig3 = go.Figure(go.Scatter(x=d["day"], y=d["active_r7"], mode="lines", line=dict(color=P.BLUE, width=1.5),
                                hovertemplate="%{x|%a %d %b %Y}: %{y:,} cells<extra></extra>", connectgaps=False))
    F.base_layout(fig3, 150, showlegend=False)
    fig3.update_layout(margin=dict(l=40, r=8, t=8, b=24))
    fig3.update_yaxes(title=dict(text="active r7 cells/day", font=dict(size=10, color=P.INK_2)), rangemode="tozero")
    items = [
        "3 export formats: comma (Mar-Aug 2023), semicolon + BOM with unquoted 'lon , lat' (Sep 2023-Mar 2024), and 2 files with an extra EventType column - all normalised.",
        "Oct + Nov 2023, 15 Dec 2023 and 31 Mar 2024 have no file; 9-17 Dec 2023 are logging outages (hours with zero drops nationwide). Shown as hatched 'no data', never as zero.",
        "Weekly cycle: Friday has ~8x fewer drops than a working day - fleet activity, not network quality. Rates are therefore per usable day and comparisons use shares.",
    ]
    if clean:
        f = clean["flags"]
        items += [
            f"{clean['duplicates_removed']:,} exact duplicate rows removed; nothing else is dropped, only flagged.",
            f"{f['NO_START_GPS']:,} drops ({f['NO_START_GPS']/clean['rows_out']*100:.0f}%) have no start position: placed at their end point (flagged); "
            f"{f['NO_GPS']:,} have no position at all (time views only).",
            f"{f['GPS_JUMP']:,} GPS jumps (> 200 km/h over > 1 km) and {f['OUT_OF_AREA']:,} out-of-area points: counted in national totals, "
            "never placed on a hexagon (jumps are drawn in red beside a selected cell, and scored by the anomaly map at their end fix); "
            f"{f['DUR_GT_24H']:,} sessions > 24 h excluded from duration statistics.",
            f"{f['FIXED_POINT']:,} drops sit on exact coordinates repeated on >= 30 days (depots / parking / frozen GPS).",
        ]
    return html.Div([
        *gps_week(store),
        html.Div("Logging health, day by day", className="mini-t"), dcc.Graph(figure=fig, config=CFG),
        *_sensitivity(store),
        html.Ul([html.Li(i) for i in items], className="insight"),
        html.Div("Share of drops without start GPS (daily)", className="mini-t"), dcc.Graph(figure=fig2, config=CFG),
        html.Div("Fleet footprint: distinct r7 cells with a drop each day (exposure proxy)", className="mini-t"), dcc.Graph(figure=fig3, config=CFG),
    ])


JUMP_WEEK = (date(2023, 12, 17), date(2023, 12, 24))      # from the collector's restart (17 Dec ~10:00) to 24 Dec: found in the data


def gps_jump_stats(store: Store) -> dict:
    """Where in time the GPS jumps are: the week after the December collector outage holds almost all of them."""
    wk = store.days.filter(pl.col("day").is_between(*JUMP_WEEK) & pl.col("has_file"))      # 17 Dec is a partial (outage) day
    rest = store.days.filter((pl.col("logging") == "ok") & ~pl.col("day").is_between(*JUMP_WEEK))
    tot = int(store.days["n_jump"].sum() or 0)
    return {"total": tot, "week": int(wk["n_jump"].sum() or 0), "week_share": (wk["n_jump"].sum() or 0) / max(tot, 1),
            "week_rate": (wk["n_jump"].sum() or 0) / max(wk["n"].sum() or 1, 1), "rest_rate": (rest["n_jump"].sum() or 0) / max(rest["n"].sum() or 1, 1),
            "week_drops": int(wk["n"].sum() or 0),
            "week_km": float(store.jumps.filter(pl.col("start").dt.date().is_between(*JUMP_WEEK))["dist_m"].median() or 0) / 1000}


def gps_week(store: Store) -> list:
    """Quality tab: the daily GPS-jump rate (log scale) - one week after the outage stands out by three orders of magnitude."""
    g = gps_jump_stats(store)
    d = store.days.sort("day").with_columns(
        pl.when((pl.col("logging") == "ok") | (pl.col("day").is_between(*JUMP_WEEK) & (pl.col("n") >= 1000)))
          .then(pl.col("n_jump") / pl.col("n") * 1e5).otherwise(None).alias("rate"))
    wk = pl.col("day").is_between(*JUMP_WEEK)
    fig = go.Figure()
    for flag, name, col in ((False, "jumps per 100,000 drops (0 drawn at 0.5)", P.INK_2), (True, "17-24 Dec 2023, from the collector's restart", P.RED)):
        part = d.filter(wk if flag else ~wk)
        fig.add_trace(go.Scatter(x=part["day"], y=part["rate"].clip(lower_bound=0.5), mode="markers", name=name,
                                 marker=dict(size=6 if flag else 4, color=col, opacity=1 if flag else 0.6),
                                 customdata=part.select("n_jump", "n").rows(),
                                 hovertemplate="%{x|%a %d %b %Y}: %{customdata[0]:,} GPS jumps in %{customdata[1]:,} drops<extra></extra>"))
    F.base_layout(fig, 190, showlegend=True)
    fig.update_layout(margin=dict(l=44, r=8, t=8, b=62), legend={**F.BOTTOM_LEGEND, "y": -0.3})
    fig.update_yaxes(type="log", title=dict(text="per 100k drops", font=dict(size=10, color=P.INK_2)), dtick=1)
    return [html.Div("Where the GPS jumps are: 8 days hold almost all of them", className="mini-t"),
            dcc.Graph(figure=fig, config=CFG),
            html.P([html.B(f"{g['week_share'] * 100:.0f} % of all {g['total']:,} GPS jumps"),
                    f" fall in the 8 days from the collector's restart after the December outage (17 Dec, logging back around 10:00) "
                    f"to 24 Dec 2023: {g['week_rate'] * 100:.1f} % of those days' drops jump (median {g['week_km']:,.0f} km between start and end), against {g['rest_rate'] * 1e5:.1f} per 100,000 drops "
                    f"on every other usable day; on 25 Dec the rate is back to normal. A jump is a position error, so this is a measurement artefact around the collector's "
                    f"restart, not a network event; the log cannot say what failed. The other drops of that week look normal (median "
                    f"displacement 0.35 km), so the week stays usable, and the jumps themselves never reach a hexagon."], className="lg-small")]


def _sensitivity(store: Store) -> list:
    """How much the priority ranking depends on doubtful data (whole history, top 20 zones)."""
    from scipy import stats as _st
    z = store.zones(store.full_window())
    if z.height < 10:
        return []
    top = z.head(20)
    rho = {k: float(_st.spearmanr(top["r_all"], top[c]).statistic) for k, c in (("gps", "r_gps"), ("clean", "r_clean"))}
    stay = {k: int(((z.head(10)[c]) <= 10).sum()) for k, c in (("gps", "r_gps"), ("clean", "r_clean"))}
    worst = top.sort("shift", descending=True).row(0, named=True)
    return [html.Div("Sensitivity: does the priority ranking survive removing doubtful drops?", className="mini-t"),
            html.Table(className="tbl", children=[
                html.Tr([html.Th("Drops removed"), html.Th("Spearman ρ, top 20"), html.Th("Top 10 still in top 10")]),
                html.Tr([html.Td("position inferred from the end point (no start GPS)"), html.Td(f"{rho['gps']:.2f}"), html.Td(f"{stay['gps']} / 10")]),
                html.Tr([html.Td("any GPS or session flag (jump, speed, fixed point, > 24 h, invalid time)"), html.Td(f"{rho['clean']:.2f}"),
                         html.Td(f"{stay['clean']} / 10")])]),
            html.P(f"Drop-time ranking of the whole history, recomputed exactly from the events. The largest move in the top 20: "
                   f"{worst['place']} (#{worst['prio']}, shift {worst['shift']}): its rank rests on drops with an inferred position.",
                   className="lg-small")]


def dq_panel(store: Store) -> html.Div:
    if "dq" not in _CACHE:
        _CACHE["dq"] = _build_dq(store)
    return _CACHE["dq"]


def method_panel() -> html.Div:
    return dcc.Markdown("""
**What a record is.** One interval during which a terminal's GSM signal stayed below 30 %, with its start/end time and start/end position. No device id.

**What this data can establish:** where and when vehicles of this fleet lost the signal, how long each loss lasted, where the signal came back, and how that changed over 13 months, with the uncertainty of every rate.

**What it cannot establish:** that a place has *good* coverage (only drops are logged, never the kilometres driven without a drop), which operator or cell tower was involved, or whether a fall in drops means a better network or fewer vehicles. That is why every comparison uses shares of national drops, every blank area is called *unknown*, and every decrease carries a caution.

**Three biases this tool refuses to hide.**
1. *Space*: an empty hexagon is **unobserved**, not healthy. The *Evidence* view separates where the signal dies (**core**), where it comes back (**recovery**, the only positive coverage evidence in the data), and cells only crossed while degraded (**inferred**).
2. *Time*: fleet activity drives the counts (weekends, holidays, logging outages). Rates use **usable logging days**; comparisons use each cell's **share of national drops**; gaps are hatched.
3. *Measurement*: positions can be wrong. 97 % of the year's GPS jumps fall in the 8 days after the collector restarted in December (Quality tab); a jump is counted but never placed on a hexagon, and every ranking is re-checked without doubtful positions.

**Encodings.** H3 hexagons whose size follows the zoom (r4 national to r8 street) stop urban overplotting. Bivariate 3x3 blue (frequency) x orange (duration) palette, checked with a colour-vision-deficiency simulator. Uncertainty uses a value-suppressing palette: cells with fewer events get fewer colour steps.

**Intervals.** Hourly views split every drop by its real overlap with each clock hour, so a drop from 23:57 to 00:03 counts in both days.

**Statistics.** Poisson (Garwood) 90 % CIs on rates, Jeffreys CIs on persistence, binomial tests + Benjamini-Hochberg for change maps.

Full method, thresholds and validation: `REPORT.md` in the repository.
""", className="md")
