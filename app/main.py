"""GSM Dead-Zone Intelligence (GSM < 30 % drops).

    python -m app.main            -> http://127.0.0.1:8050
"""
from __future__ import annotations

import math
import os
from datetime import date, datetime, time, timedelta

import h3
import numpy as np
import plotly.graph_objects as go
import polars as pl
from dash import ALL, Dash, Input, Output, Patch, State, ctx, dcc, html, no_update
from scipy import stats

from gsm.classify import EVIDENCE_LABEL, TYPOLOGY_LABEL
from gsm.config import RAMADAN
from gsm.insights import TRAJECTORY_LABEL

from . import figures as F
from . import palette as P
from . import panels
from .data import DAY_TYPES, Store, Window
from .layout import CVD_MODES, WINDOW_PRESETS, build

STORE = Store()
app = Dash(__name__, title="GSM Dead-Zone Intelligence", update_title=None, suppress_callback_exceptions=True)
server = app.server
app.layout = build(STORE)

DEFAULT_CENTER, DEFAULT_ZOOM = {"lat": 31.0, "lon": 2.6}, 4.6
MAP_W_PX, MAP_H_PX = 1100, 560
MAX_CELLS = 15_000


# ============================================================================ helpers
def parse_ts(s) -> datetime:
    s = str(s).replace("T", " ").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:26], fmt)
        except ValueError:
            continue
    return datetime.fromisoformat(s)


def snap(s: datetime, e: datetime) -> tuple[datetime, datetime]:
    s, e = max(s, STORE.t0), min(e, STORE.t1)
    if e <= s:
        e = s + timedelta(hours=1)
    if e - s >= timedelta(days=2):
        s = datetime.combine(s.date(), time())
        e = datetime.combine(e.date(), time()) + (timedelta(days=1) if e.time() != time() else timedelta())
    else:
        s = s.replace(minute=0, second=0, microsecond=0)
        e = e.replace(minute=0, second=0, microsecond=0) + (timedelta(hours=1) if (e.minute or e.second) else timedelta())
    return max(s, STORE.t0), min(e, STORE.t1)


def preset_range(name: str) -> tuple[datetime, datetime]:
    d = lambda y, m, dd, h=0: datetime(y, m, dd, h)  # noqa: E731
    return {
        "all": (STORE.t0, STORE.t1),
        "last4w": (STORE.t1 - timedelta(days=28), STORE.t1),
        "ramadan23": (d(2023, 3, 23), d(2023, 4, 21)),
        "summer23": (d(2023, 6, 1), d(2023, 9, 1)),
        "winter": (d(2023, 12, 18), d(2024, 3, 1)),
        "dec_outage": (d(2023, 12, 1), d(2023, 12, 26)),
        "week": (d(2024, 2, 11), d(2024, 2, 18)),
        "day": (d(2024, 2, 14), d(2024, 2, 15)),
        "hour": (d(2024, 2, 14, 8), d(2024, 2, 14, 9)),
    }[name]


def hours_excluded(w: Window) -> bool:
    """A window shorter than a day whose clock hours all fall outside the hour filter: every view would be empty by filter."""
    if w.span_hours >= 24 or w.hours == (0, 24):
        return False
    t, hrs = w.start, set()
    while t < w.end:
        hrs.add(t.hour)
        t += timedelta(hours=1)
    return not any(w.hours[0] <= h < w.hours[1] for h in hrs)


def window_of(wd: dict, hours, daytypes, mob) -> Window:
    return Window(parse_ts(wd["start"]), parse_ts(wd["end"]), tuple(hours or (0, 24)),
                  tuple(sorted(daytypes)) if daytypes else DAY_TYPES, mob or "all")


def window_b(name: str, a: Window) -> tuple[list[Window], str]:
    """Period B as the parts that lie inside the log and outside A (a period is never compared with itself).

    'yoy' = 52 weeks earlier: same weekdays, and no 29-February problem. When A is shorter than a day,
    B keeps only A's clock hours, so an hour is never compared with a whole day."""
    if name == "prev":
        s, e = a.start - (a.end - a.start), a.start
    elif name == "yoy":
        s, e = a.start - timedelta(days=364), a.end - timedelta(days=364)
    else:
        s, e = preset_range(name)
    hours = a.hours
    # a sub-day A against a LONG period B: keep only A's clock hours in B (an hour is never compared with a day).
    # An adjacent hour ('prev') or the same hour 52 weeks earlier ('yoy') keeps its own clock hours.
    if a.span_hours < 24 and (e - s) >= timedelta(days=1) and a.start.date() == (a.end - timedelta(microseconds=1)).date():
        h1 = a.end.hour if a.end.date() == a.start.date() else 24
        hours = (max(a.hours[0], a.start.hour), min(a.hours[1], h1 or 24))
    raw = (s, e)
    s, e = max(s, STORE.t0), min(e, STORE.t1)
    spans = [(s, min(e, a.start)), (max(s, a.end), e)]
    parts = [Window(ps, pe, hours, a.day_types, a.mob) for ps, pe in spans if ps < pe]
    if not parts:
        why = ("lies outside the 13-month log" if raw[1] <= STORE.t0 or raw[0] >= STORE.t1 else "lies inside A")
        return [], f"{fmt_window(Window(*raw))} {why}"
    label = fmt_window(Window(s, e)) + ("" if len(parts) == 1 and (parts[0].start, parts[0].end) == (s, e) else " excluding A")
    if hours != a.hours:
        label += f", {hours[0]:02d}:00-{hours[1]:02d}:00 only"
    return parts, label


def res_for_zoom(z: float) -> int:
    for lim, r in [(5.3, 4), (6.7, 5), (8.1, 6), (9.5, 7)]:
        if z < lim:
            return r
    return 8


def view_bounds(center: dict, zoom: float, margin: float = 0.0) -> tuple[float, float, float, float]:
    dpp = 360.0 / (512 * 2 ** zoom)  # MapLibre tiles are 512 px
    half_w = MAP_W_PX / 2 * dpp * (1 + margin)
    half_h = MAP_H_PX / 2 * dpp * math.cos(math.radians(center["lat"])) * (1 + margin)
    return center["lon"] - half_w, center["lat"] - half_h, center["lon"] + half_w, center["lat"] + half_h


def fmt_window(w: Window) -> str:
    span = w.end - w.start
    if span >= timedelta(days=2):
        return f"{w.start:%d %b %Y} - {(w.end - timedelta(days=1)):%d %b %Y} ({span.days} days)"
    if span >= timedelta(days=1):
        return f"{w.start:%a %d %b %Y}"
    return f"{w.start:%a %d %b %Y %H:%M} - {w.end:%H:%M}"


def fmt_n(x: float) -> str:
    return f"{x/1e6:.2f} M" if x >= 1e6 else (f"{x/1e3:.1f} k" if x >= 1e4 else f"{x:,.0f}")


# ============================================================================ window & filters
@app.callback(Output("preset", "value", allow_duplicate=True), Input("window", "data"), State("preset", "value"),
              State("player", "disabled"), prevent_initial_call=True)
def sync_preset(wd, cur, paused):
    """The time-window menu always tells the truth: the matching preset, or 'Custom window' (always while playing,
    so a played week that happens to equal a preset is not mistaken for a user's choice)."""
    s, e = parse_ts(wd["start"]), parse_ts(wd["end"])
    match = "custom" if paused is False else next(
        (o["value"] for o in WINDOW_PRESETS if o["value"] != "custom" and preset_range(o["value"]) == (s, e)), "custom")
    return no_update if match == cur else match


def next_week(wd: dict) -> tuple[datetime, datetime]:
    """Animation step. A window of one day or less plays step by step at its own length (hour by hour, day by day,
    wrapping at the end of that week); anything longer plays Sunday-aligned weeks (the Algerian work week) over the log."""
    s, e = parse_ts(wd["start"]), parse_ts(wd["end"])
    span = e - s
    if span <= timedelta(days=1):
        n_s, n_e = s + span, e + span
        if n_e > STORE.t1 or (span < timedelta(days=1) and n_s.date() != s.date()):
            day0 = datetime.combine(s.date(), time())      # an hour replay loops over its day; a day replay stops at the log end
            return (day0, day0 + span) if span < timedelta(days=1) else (s, e)
        return n_s, n_e
    first = datetime.combine(STORE.t0.date() + timedelta(days=(6 - STORE.t0.weekday()) % 7), time())
    if e - s == timedelta(days=7) and s.weekday() == 6 and s.time() == time():
        s = s + timedelta(days=7)                      # already playing: next week
    else:
        s = datetime.combine(s.date() - timedelta(days=(s.weekday() + 1) % 7), time())   # week containing the window start
    if s < first or s + timedelta(days=7) > STORE.t1:
        s = first
    return s, s + timedelta(days=7)


@app.callback(Output("player", "disabled"), Output("play", "children"),
              Input("play", "n_clicks"), Input("preset", "value"), Input("reset", "n_clicks"), Input("calendar", "clickData"),
              Input("overview", "relayoutData"), Input("step-prev", "n_clicks"), Input("step-next", "n_clicks"), Input("zoom-out", "n_clicks"),
              Input("ribbon", "clickData"), Input("ribbon", "selectedData"), State("player", "disabled"), prevent_initial_call=True)
def player_ctl(_n, preset, _r, _c, _rl, _sp, _sn, _zo, rb_click, rb_sel, disabled):
    if ctx.triggered_id == "ribbon" and not (rb_click or rb_sel):
        return no_update, no_update                     # the ribbon was only re-drawn
    if ctx.triggered_id == "preset" and preset == "custom":
        return no_update, no_update                     # the menu only mirrors the window: not a user choice
    if ctx.triggered_id == "play" and disabled:
        return False, "⏸ Pause"
    return True, "▶ Play"                              # pause button, or any manual choice of window


@app.callback(Output("window", "data"),
              Input("overview", "relayoutData"), Input("preset", "value"), Input("reset", "n_clicks"), Input("calendar", "clickData"),
              Input("player", "n_intervals"), Input("step-prev", "n_clicks"), Input("step-next", "n_clicks"), Input("zoom-out", "n_clicks"),
              Input("ribbon", "clickData"), Input("ribbon", "selectedData"), Input("play", "n_clicks"),
              State("window", "data"), State("player", "disabled"), prevent_initial_call=True)
def set_window(relayout, preset, _reset, cal, _tick, _sp, _sn, _zo, rb_click, rb_sel, _play, wd, paused):
    trig = ctx.triggered_id
    if trig == "play":                                 # Play on a long window: the first frame IS the first week (no stale frame)
        if not paused or not wd or parse_ts(wd["end"]) - parse_ts(wd["start"]) <= timedelta(days=7):
            return no_update
        s, e = next_week(wd)
        return {"start": s.isoformat(), "end": e.isoformat()}
    prop = ctx.triggered[0]["prop_id"] if ctx.triggered else ""
    if trig == "ribbon":                               # first-screen history ribbon: a day (click) or a period (drag)
        if prop.endswith("selectedData"):
            xs = ((rb_sel or {}).get("range") or {}).get("x")
            if not xs:
                return no_update
            # a day is in the period when the box covers its bar's centre (noon), exactly the bars Plotly highlights
            a, b = sorted((parse_ts(xs[0]) - timedelta(hours=12), parse_ts(xs[1]) - timedelta(hours=12)))
            s = datetime.combine(a.date(), time()) + (timedelta(days=1) if a.time() != time() else timedelta())
            e = datetime.combine(b.date(), time()) + timedelta(days=1)
            if e <= s:                                  # the box covered no bar centre: the day under its middle
                s = datetime.combine((a + (b - a) / 2 + timedelta(hours=12)).date(), time())
                e = s + timedelta(days=1)
        else:
            if not rb_click or not rb_click.get("points"):
                return no_update
            s = datetime.combine(parse_ts(rb_click["points"][0]["x"]).date(), time())
            e = s + timedelta(days=1)
        s, e = max(s, STORE.t0), min(e, STORE.t1)
        return no_update if e <= s else {"start": s.isoformat(), "end": e.isoformat()}
    if trig == "reset":
        s, e = STORE.t0, STORE.t1
    elif trig in ("step-prev", "step-next"):           # same length, one step back or forward
        s0, e0 = parse_ts(wd["start"]), parse_ts(wd["end"])
        k = -1 if trig == "step-prev" else 1
        s, e = s0 + k * (e0 - s0), e0 + k * (e0 - s0)
        if s < STORE.t0 or e > STORE.t1:
            return no_update
    elif trig == "zoom-out":                           # hour -> day -> week -> month -> whole history
        s0, e0 = parse_ts(wd["start"]), parse_ts(wd["end"])
        span = e0 - s0
        if span <= timedelta(hours=1):
            s = datetime.combine(s0.date(), time())
            e = s + timedelta(days=1)
        elif span <= timedelta(days=1):
            s = datetime.combine(s0.date() - timedelta(days=(s0.weekday() + 1) % 7), time())
            e = s + timedelta(days=7)
        elif span <= timedelta(days=7):
            s = datetime(s0.year, s0.month, 1)
            e = datetime(s0.year + (s0.month == 12), s0.month % 12 + 1, 1)
        else:
            s, e = STORE.t0, STORE.t1
        s, e = max(s, STORE.t0), min(e, STORE.t1)
    elif trig == "player":
        s, e = next_week(wd)
    elif trig == "preset":
        if preset == "custom":
            return no_update
        s, e = preset_range(preset)
        if wd and (s, e) == (parse_ts(wd["start"]), parse_ts(wd["end"])):
            return no_update                             # the menu was only synchronised to the window
    elif trig == "calendar":
        if not cal:
            return no_update
        day = parse_ts(cal["points"][0]["x"]).date()
        s = datetime.combine(day, time())
        e = s + timedelta(days=1)
    else:
        if not relayout:
            return no_update
        if relayout.get("xaxis.autorange"):
            s, e = STORE.t0, STORE.t1
        else:
            r0, r1 = relayout.get("xaxis.range[0]"), relayout.get("xaxis.range[1]")
            if r0 is None and isinstance(relayout.get("xaxis.range"), list):
                r0, r1 = relayout["xaxis.range"]
            if r0 is None:
                return no_update
            s, e = snap(parse_ts(r0), parse_ts(r1))
    return {"start": s.isoformat(), "end": e.isoformat()}


@app.callback(Output("hours", "value"), Output("daytypes", "value"), Output("mob", "value"), Output("view", "value"),
              Output("resmode", "value", allow_duplicate=True), Output("tabs", "value", allow_duplicate=True),
              Output("bpreset", "value", allow_duplicate=True), Output("finding", "data", allow_duplicate=True),
              Output("tour", "data", allow_duplicate=True),
              Output("ov-metric", "value", allow_duplicate=True), Output("zoom-metric", "value", allow_duplicate=True),
              Output("cal-metric", "value", allow_duplicate=True), Output("rhythm-mode", "value", allow_duplicate=True),
              Output("disc-filter", "value", allow_duplicate=True),
              Input("reset", "n_clicks"), prevent_initial_call=True)
def reset_filters(n_reset):
    """Reset = the opening state: every filter, the view, the hexagon size, the tab, period B, the open case and the tour.
    (Its own callback: a Dash callback never fires while one of its inputs is missing from the page, and the Compare
    tab's button is only there while that tab is open - Reset must not depend on it.)"""
    if not n_reset:
        return (no_update,) * 14
    return [0, 24], list(DAY_TYPES), "all", "bivariate", "auto", "inspect", "prev", None, None, "n", "outage", "outage", "window", "all"


@app.callback(Output("view", "value", allow_duplicate=True), Input("show-change", "n_clicks"), prevent_initial_call=True)
def show_change(n):
    return "change" if n else no_update


# unchecking the last day type would select nothing: keep the previous choice instead of silently meaning "all days"
app.clientside_callback(
    """function(v) {
        if (v && v.length) { window._dayTypesLast = v; return window.dash_clientside.no_update; }
        return window._dayTypesLast || ["workday", "weekend", "holiday_like"];
    }""",
    Output("daytypes", "value", allow_duplicate=True), Input("daytypes", "value"), prevent_initial_call=True)


# The header (window label, KPIs) and the history ribbon redraw when the MAP has been drawn, not before it: while playing,
# the badge on the map, the header and the playhead on the ribbon then change together (the map takes ~1 s to draw).
@app.callback(Output("flt-sum", "children"), Output("flt-sum", "className"),
              Input("hours", "value"), Input("daytypes", "value"), Input("mob", "value"))
def filter_summary(hours, daytypes, mob):
    """The Filters chip states what is applied: the controls themselves open on demand."""
    h = tuple(hours or (0, 24))
    dts = set(daytypes or DAY_TYPES)
    names = {"workday": "workdays", "weekend": "Fri-Sat", "holiday_like": "holiday-like"}
    bits = ["all hours" if h == (0, 24) else f"{h[0]:02d}-{h[1]:02d} h",
            "all days" if dts == set(DAY_TYPES) else " + ".join(names[d] for d in DAY_TYPES if d in dts),
            "moving + stationary" if mob == "all" else ("stationary" if mob == "stationary" else "moving") + " drops only"]
    active = h != (0, 24) or dts != set(DAY_TYPES) or mob != "all"
    return ("⚙ " if not active else "● ") + " · ".join(bits).capitalize(), "pop-sum" + (" active" if active else "")


@app.callback(Output("window-label", "children"), Input("drawn", "data"),
              State("window", "data"), State("hours", "value"), State("daytypes", "value"), State("mob", "value"))
def window_label(_drawn, wd, hours, daytypes, mob):
    w = window_of(wd, hours, daytypes, mob)
    bits = [html.Div("Period shown", className="wl-k"), html.Div(fmt_window(w), className="wl-v")]
    extra = []
    if tuple(hours) != (0, 24):
        extra.append(f"{hours[0]:02d}:00-{hours[1]:02d}:00")
    if set(daytypes or []) != set(DAY_TYPES):
        extra.append(", ".join(daytypes) or "no day type")
    if mob != "all":
        extra.append(f"{mob} drops only")
    if extra:
        bits.append(html.Div(" · ".join(extra), className="wl-x"))
    return bits


# ============================================================================ KPIs
KPI_KEYS = ("n", "perday", "outage", "dur", "mob", "cov", "jump")


@app.callback([Output(f"k-{k}", "children") for k in KPI_KEYS] + [Output(f"k-{k}-sub", "children") for k in KPI_KEYS]
              + [Output("k-perday-label", "children"), Output("k-outage-label", "children")],
              Input("drawn", "data"), State("window", "data"), State("hours", "value"), State("daytypes", "value"), State("mob", "value"))
def kpis(_drawn, wd, hours, daytypes, mob):
    w = window_of(wd, hours, daytypes, mob)
    k = STORE.kpis(w)
    cov_txt = f"{k['usable_days']}/{k['calendar_days']}"
    cov_sub = (f"{k['missing_days'] + k['outage_days']} days without data" if (k["missing_days"] or k["outage_days"]) else "no gap in the data")
    if k["usable_days"] == 0:                          # no usable logging day: say so, never "0 drops" or "-100 %"
        nd = "no data"
        return (nd, nd, nd, nd, nd, cov_txt, nd,
                "no usable logging day in this window", "missing file or logging outage", "unknown, not zero", "", "",
                cov_sub, "", "Per day", "Hours of weak signal")
    sub_day = w.span_hours < 24
    if sub_day:                                        # compare with the same clock hours on a typical day of that type
        exp = STORE.same_hours_expected(w)
        hrs = max(k["usable_hours"], 1)
        per_v, per_lab = f"{k['n'] / hrs:,.0f}", "Per hour"
        per_sub = (f"{(k['n'] / exp[0] - 1) * 100:+.0f}% vs the same hours of an average {exp[1].replace('_', '-')}"
                   if exp and exp[0] else "no comparable hours")
    else:
        full = STORE.kpis(Window(STORE.t0, STORE.t1, w.hours, w.day_types, w.mob)) if not STORE.is_full(w) else k
        rel = (k["per_day"] / full["per_day"] - 1) * 100 if full["per_day"] else 0
        per_v, per_lab = f"{k['per_day']:,.0f}", "Per day"
        per_sub = f"{rel:+.0f}% vs the 13-month average" if not STORE.is_full(w) else "13-month average"
    n_sub = "in the period" + (f" · +{k['carried']:,} already running" if sub_day and k.get("carried") else "")
    if k["degraded_exact"]:
        deg_sub = "in the period" + ("" if sub_day else f" · {k['degraded_h'] / max(k['usable_days'], 1):,.0f} h per day")
    else:
        deg_sub = "of the events that started in the period"
    return (
        fmt_n(k["n"]), per_v, f"{k['degraded_h']:,.0f} h", f"{k['mean_dur_s'] / 60:.1f} min",
        f"{k['sh_mob'] * 100:.0f}% / {k['sh_stat'] * 100:.0f}%", cov_txt, f"{k['n_jump']:,}",
        n_sub, per_sub, deg_sub, "average length of one event",
        "the rest: position unknown", cov_sub, "impossible positions on days with data, kept off the map", per_lab, "Hours of weak signal",
    )


# ============================================================================ map
@app.callback(Output("mapstate", "data"), Input("map", "relayoutData"), State("mapstate", "data"), prevent_initial_call=True)
def map_state(rl, st):
    if not rl:
        return no_update
    z, c = rl.get("map.zoom"), rl.get("map.center")
    if z is None and c is None:
        return no_update
    st = dict(st or {})
    if z is not None:
        st["zoom"] = z
    if c:
        st["center"] = c
    return st


def change_frame(res: int, a: Window, parts: list[Window]) -> pl.DataFrame:
    ma = STORE.cell_metrics(res, a)
    ub = sum(STORE.usable_days(p).len() for p in parts)
    mb = (pl.concat([STORE.cell_metrics(res, p).select("cell", pl.col("n").cast(pl.Int64), "clat", "clon") for p in parts])
          .group_by("cell").agg(pl.col("n").sum(), pl.col("clat").first(), pl.col("clon").first())
          .with_columns((pl.col("n") / max(ub, 1)).alias("rate")))
    na_tot, nb_tot = max(int(ma["n"].sum()), 1), max(int(mb["n"].sum()), 1)
    j = ma.join(mb.select("cell", pl.col("n").alias("n_b"), pl.col("rate").alias("rate_b")), on="cell", how="left").with_columns(
        pl.col("n_b").fill_null(0), pl.col("rate_b").fill_null(0.0))
    if ma.height and mb.height:
        # cells with drops in B but none in A: a significant *decrease* must not vanish from the map
        only_b = mb.join(ma.select("cell"), on="cell", how="anti")
        if only_b.height:
            fill = []
            for c, dt in ma.schema.items():
                if c in ("cell", "clat", "clon"):
                    continue
                v = "sparse" if c in ("evidence", "typology") else (2 if c == "unc" else (None if c == "dur_mean" else 0))
                fill.append(pl.lit(v).cast(dt).alias(c))
            add = only_b.select("cell", "clat", "clon", pl.col("n").alias("n_b"), pl.col("rate").alias("rate_b")).with_columns(fill)
            j = pl.concat([j, add.select(j.columns)], how="vertical_relaxed")
    na, nb = j["n"].to_numpy().astype(float), j["n_b"].to_numpy().astype(float)
    m = na + nb
    p0 = na_tot / (na_tot + nb_tot)                 # H0: the cell keeps its share of national drops
    cdf = stats.binom.cdf(na, m, p0)
    sf = stats.binom.sf(na - 1, m, p0)
    p = np.minimum(1.0, 2 * np.minimum(cdf, sf))
    order = np.argsort(p)                            # Benjamini-Hochberg FDR 5 %
    ranked = p[order] * len(p) / (np.arange(len(p)) + 1)
    q = np.empty_like(p)
    q[order] = np.minimum.accumulate(ranked[::-1])[::-1]
    lr = np.log2(((na + 0.5) / na_tot) / ((nb + 0.5) / nb_tot))
    extra = [f"<br>Period B: {int(x):,} drops ({r:.2f}/day) · share change x{2**l:.2f} · q={qq:.3f}" for x, r, l, qq in
             zip(nb, j["rate_b"].to_numpy(), lr, q)]
    return j.with_columns(pl.Series("log2_ratio", lr), pl.Series("significant", (q < 0.05) & (m >= 5)), pl.Series("extra", extra),
                          pl.when(pl.Series(m) < 5).then(2).otherwise(pl.col("unc")).cast(pl.Int8).alias("unc"))


def model_frame(name: str, value_col: str, res: int, w: Window) -> pl.DataFrame | None:
    mdf = STORE.models.get(name)
    if mdf is None:
        return None
    sub = mdf.filter(pl.col("res") == res)
    if sub.is_empty():
        return None
    # a model value is a property of next week (forecast) or of the whole history (anomaly): never filtered by the window,
    # so the cells drawn are exactly the model's eligible cells
    base = STORE.cell_metrics(res, STORE.full_window())
    out = base.join(sub.drop("res"), on="cell", how="inner")
    if "unc_fc" in out.columns:   # the map fades by forecast certainty; the tooltip keeps the cell's historical evidence label
        lab = pl.col("unc_fc").replace_strict({0: "narrow", 1: "medium", 2: "wide"}, default="?", return_dtype=pl.String)
        out = out.with_columns(pl.format("{}<br>forecast certainty: {} 80 % interval", pl.col("extra"), lab).alias("extra"))
    return out


@app.callback(Output("bivsel", "data"), Input({"type": "biv", "index": ALL}, "n_clicks"), Input("view", "value"),
              Input("reset", "n_clicks"), State("bivsel", "data"), prevent_initial_call=True)
def biv_isolate(clicks, view, _reset, cur):
    """Legend click: isolate one bivariate class; the same square again, another view or Reset shows everything."""
    trig = ctx.triggered_id
    fired = set(ctx.triggered_prop_ids)
    if "reset.n_clicks" in fired or ("view.value" in fired and view != "bivariate"):
        return None
    if trig == "view":                         # the bivariate view re-sent (tour step): keep the class it isolates
        return no_update
    if not isinstance(trig, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        return no_update                       # the legend was only re-drawn
    k = int(trig["index"])
    return None if cur == k else k


def seg_ctx(wd, hours, daytypes, mob) -> str:
    """The window + filters an isolated drop was picked under (a drop belongs to that state only)."""
    wd = wd or {}
    return f"{wd.get('start')}|{wd.get('end')}|{list(hours or [])}|{sorted(daytypes or [])}|{mob}"


@app.callback(Output("seg", "data", allow_duplicate=True), Input("window", "data"), Input("hours", "value"),
              Input("daytypes", "value"), Input("mob", "value"), State("seg", "data"), prevent_initial_call=True)
def clear_seg(wd, hours, daytypes, mob, seg):
    """An isolated drop belongs to one window: drop it as soon as the window or a filter really changes. A callback that
    re-sends the same values (the tour resets every filter at each step) must not wipe the drop it has just isolated."""
    if not seg or seg.get("ctx") == seg_ctx(wd, hours, daytypes, mob):
        return no_update
    return None


@app.callback(Output("map", "figure"), Output("legend", "children"), Output("map-caption", "children"), Output("drawn", "data"),
              Input("window", "data"), Input("hours", "value"), Input("daytypes", "value"), Input("mob", "value"),
              Input("view", "value"), Input("resmode", "value"), Input("basemap", "value"), Input("mapstate", "data"),
              Input("selected", "data"), Input("bpreset", "value"), Input("seg", "data"), Input("player", "disabled"),
              Input("bivsel", "data"), Input("xmode", "data"), Input("gl", "data"), State("drawn", "data"))
def draw_map(wd, hours, daytypes, mob, view, resmode, basemap, ms, sel, bpreset, seg, paused, bivsel, xmode, gl, drawn):
    w = window_of(wd, hours, daytypes, mob)
    zoom, center = ms.get("zoom", DEFAULT_ZOOM), ms.get("center", DEFAULT_CENTER)
    res = res_for_zoom(zoom) if resmode == "auto" else int(resmode)
    vb = view_bounds(center, zoom)
    if (set(ctx.triggered_prop_ids) == {"mapstate.data"} and drawn and drawn.get("res") == res and drawn.get("view") == view
            and drawn.get("fly", 0) == (ms or {}).get("fly", 0)):
        b = drawn.get("bounds")
        if b is None or (vb[0] >= b[0] and vb[1] >= b[1] and vb[2] <= b[2] and vb[3] <= b[3]):
            return no_update, no_update, no_update, no_update
    note, overlay, lg_note, bt_summary = "", None, None, None
    if view == "change":
        parts, lab_b = window_b(bpreset, w)
        if parts and sum(STORE.usable_days(p).len() for p in parts) and STORE.usable_days(w).len():
            full = change_frame(res, w, parts)
            note = f" · A = {fmt_window(w)} vs B = {lab_b}; colour only where the change is significant (binomial test, BH-FDR 5 %), normalised by national activity"
        else:
            full = STORE.cell_metrics(res, w).head(0)
            overlay = f"<b>Nothing to compare</b><br>period B: {lab_b if not parts else 'no usable logging day'}<br>pick another period B in the Compare tab"
    elif view == "backtest":                         # unseen March 2024 weeks: forecast vs what happened
        res = min(max(res, 5), 7)
        bt = STORE.models.get("hotspot_backtest")
        origins = sorted(set(bt["origin"].to_list())) if bt is not None else []
        pick = next((o for o in origins if o + timedelta(days=1) <= w.start.date() <= o + timedelta(days=7)), origins[-1] if origins else None)
        if pick is None:
            full = STORE.cell_metrics(res, w).head(0).with_columns(pl.lit(0.0).alias(c) for c in ("actual", "lo", "hi"))
            overlay = "<b>No backtest saved</b><br>run python -m gsm.pipeline models"
        else:
            sub = bt.filter((pl.col("res") == res) & (pl.col("origin") == pick)).drop("res", "origin")
            a, p_, lo, hi, nv = (sub[c].to_numpy() for c in ("actual", "pred", "lo", "hi", "naive"))
            wk = f"{pick + timedelta(days=1):%a %d %b} - {pick + timedelta(days=7):%a %d %b %Y}"
            verdict = np.select([a < lo, a > hi], ["below the interval", "above the interval"], "within the interval")
            sub = sub.with_columns(pl.Series("extra", [f"<br><b>Backtest week {wk}</b>: forecast {x:,.0f} (80 % interval {l:,.0f}-{h:,.0f})"
                                                       f" · actual {y:,.0f}, {v} · naive 28-day x7: {n:,.0f}"
                                                       for x, l, h, y, v, n in zip(p_, lo, hi, a, verdict, nv)]))
            full = STORE.cell_metrics(res, STORE.full_window()).drop("extra", strict=False).join(sub, on="cell", how="inner")
            cov = float(np.mean((a >= lo) & (a <= hi))) if len(a) else 0.0
            mae, mae_n = float(np.mean(np.abs(a - p_))), float(np.mean(np.abs(a - nv)))
            lg_note = None
            note = (f" · backtest week {wk} (never seen in training): {cov * 100:.0f} % of {len(a):,} cells within their 80 % interval; "
                    f"MAE {mae:.1f} vs naive {mae_n:.1f}" + ("" if any(o + timedelta(days=1) <= w.start.date() <= o + timedelta(days=7) for o in origins)
                                                         else "; set the window to a March 2024 week to change the week"))
            bt_summary = f"{wk}: {cov * 100:.0f} % of {len(a):,} r{res} cells within their 80 % interval · MAE {mae:.1f} (naive {mae_n:.1f})"
    elif view == "trajectory":                       # a whole-history property: independent of the time window
        res = min(max(res, 5), 7)
        base = STORE.cell_metrics(res, STORE.full_window())
        tr = STORE.models.get("trajectories")
        t = tr.filter(pl.col("res") == res).drop("res") if tr is not None else None
        if t is None or t.is_empty():
            full = base.with_columns(pl.lit("never").alias("trajectory"))
        else:
            lab = pl.col("trajectory").replace_strict(TRAJECTORY_LABEL, default="", return_dtype=pl.String)
            full = base.join(t, on="cell", how="left").with_columns(pl.col("trajectory").fill_null("never")).with_columns(
                pl.when(pl.col("trajectory") == "never").then(pl.lit("<br>never in a monthly top 10 %"))
                .otherwise(pl.format("<br><b>{}</b><br>hot months ({}): {}<br>trend of its national share: tau = {} (p = {})",
                                     lab, pl.col("months"), pl.col("pattern"), pl.col("tau"), pl.col("p_trend"))).alias("extra"))
        note = (" · whole history Mar 2023-Mar 2024, independent of the window: a month is 'hot' when the cell is reliable (>= 30 drops) "
                "and in the top 10 % of drop rates")
    elif view in ("forecast", "anomaly"):
        name, col = ("hotspot_forecast", "pred") if view == "forecast" else ("anomaly_cells", "anom_share")
        clamped = resmode == "auto" and res not in (5, 6, 7)
        if clamped:                                    # automatic size: the nearest resolution the models cover (r5-r7)
            res = min(max(res, 5), 7)
        full = model_frame(name, col, res, w)
        if full is None:                               # never fake a scale at a resolution the model does not cover
            full = STORE.cell_metrics(res, w).head(0).with_columns(pl.lit(0.0).alias(col))
            overlay = "<b>AI layer computed for H3 r5-r7</b><br>zoom in, or pick hex size r5, r6 or r7"
            lg_note = "Not available at this hex size: the models are fitted and validated at r5-r7."
        elif view == "forecast":
            fc = STORE.models.get("model_card", {}).get("hotspot", {})
            note = (f" · LightGBM forecast for {fc.get('horizon', 'the next 7 days')} of every cell with >= 1 drop on the usable days of the "
                    "28 days up to the origin, whatever the window; 80 % interval in the tooltip")
        else:
            note = (" · share of a cell's drops scored as telemetry anomalies (Isolation Forest, top 1 %), whole history, whatever the window; "
                    "GPS jumps are scored too, at the cell of their end fix")
        if clamped and full.height:
            note += f" · shown at r{res}, the {'coarsest' if res == 5 else 'finest'} resolution the models are fitted and validated at"
    else:
        full = STORE.cell_metrics(res, w)
    bounds = None
    df = full
    if res >= 6 and full.height:
        bounds = view_bounds(center, zoom, margin=0.6)
        df = full.filter(pl.col("clon").is_between(bounds[0], bounds[2]) & pl.col("clat").is_between(bounds[1], bounds[3]))
    capped = df.height > MAX_CELLS
    if capped:
        df = df.sort("n", descending=True).head(MAX_CELLS)
    segs, jumps, sel_cell = None, None, None
    if sel:
        sel_cell = h3.str_to_int(sel["cell"])
        if view not in ("change", "trajectory", "forecast", "backtest"):   # segments belong to the window's own views, not the model maps
            segs = STORE.cell_events(sel_cell, sel["res"], w, limit=800)
            jumps = STORE.cell_jumps(sel_cell, sel["res"], w) if w.mob == "all" and not xmode else None
    # while playing, colour classes come from the whole history (same filters) so successive weeks are comparable
    fixed = not paused and view in ("bivariate", "frequency", "duration")
    ref = full
    if fixed and w.span_hours < 24:      # hour replay: the day's terciles, scaled to the step length, so every hour compares
        d0 = datetime.combine(w.start.date(), time())
        ref = STORE.cell_metrics(res, Window(d0, d0 + timedelta(days=1), (0, 24), w.day_types, w.mob)).with_columns(
            pl.col("rate") * (w.span_hours / 24))
    elif fixed:
        ref = STORE.cell_metrics(res, Window(STORE.t0, STORE.t1, w.hours, w.day_types, w.mob))
    seg_ok = bool(sel and seg and w.start <= datetime.strptime(seg["start"], "%a %d %b %Y %H:%M:%S") < w.end)
    fig, spec = F.map_figure(df, ref, view, res, center, zoom, basemap, sel_cell, segs, jumps, seg if seg_ok else None,
                             uirev=f"map{(ms or {}).get('fly', 0)}", isolate=bivsel if view == "bivariate" else None,
                             gl=gl is not False)
    if view == "bivariate" and bivsel is not None:
        fx, fy = ["rare", "moderate", "frequent"], ["short", "medium", "long"]
        note += (f" · showing only {fx[bivsel % 3]} and {fy[bivsel // 3]} drops ({(spec.get('counts') or [0] * 10)[bivsel]:,} cells); "
                 "the rest is faded")
    spec["fixed"] = fixed
    if bt_summary:
        spec["summary"] = bt_summary
    if lg_note:
        spec["note"] = lg_note
    if fixed:
        note += (" · replaying the day hour by hour: colour classes fixed to the day's terciles, so hours compare" if w.span_hours < 24
                 else " · playing: colour classes fixed to whole-history terciles, so steps compare")
    if paused is False:                   # playback: the date the map shows, large, on the map itself
        span = w.end - w.start
        if span <= timedelta(hours=1):
            when = f"{w.start:%a %d %b %Y} · {w.start:%H}:00-{w.end:%H}:00"
        elif span <= timedelta(days=1):
            when = f"{w.start:%a %d %b %Y}"
        else:
            when = f"week of {w.start:%d %b %Y}"
        frac = (w.start - STORE.t0) / (STORE.t1 - STORE.t0)
        bar = "▮" * round(frac * 20) + "▯" * (20 - round(frac * 20))
        fig.add_annotation(text=f"<b>▶ {when}</b><br><span style='font-size:11px;letter-spacing:1px'>{bar}</span>", x=0.01, y=0.985,
                           xref="paper", yref="paper", xanchor="left", yanchor="top", showarrow=False, align="left",
                           font=dict(size=20, color=P.INK), bgcolor="rgba(255,255,255,0.88)", bordercolor=P.INK, borderwidth=1, borderpad=6)
    if view == "trajectory":              # the headline's 22 emerging / 12 fading r7 cells, visible at any zoom
        tr7 = STORE.models.get("trajectories")
        if tr7 is not None:
            moving = tr7.filter((pl.col("res") == 7) & pl.col("trajectory").is_in(["emerging", "fading"]))
            if moving.height:
                ll = [h3.cell_to_latlng(h3.int_to_str(int(c))) for c in moving["cell"].to_list()]
                kinds = moving["trajectory"].to_list()
                hov = [f"<b>{'Emerging' if k == 'emerging' else 'Fading'} r7 hotspot</b> (~5 km2) · {panels.nearest_city(a, b)}"
                       f"<br>hot months ({m}): {pt}<br>trend of its national share: tau = {tau} (p = {pv})<br><i>click to open the cell</i>"
                       for (a, b), k, m, pt, tau, pv in zip(ll, kinds, moving["months"].to_list(), moving["pattern"].to_list(),
                                                            moving["tau"].to_list(), moving["p_trend"].to_list())]
                fig.add_trace(go.Scattermap(lat=[a for a, _ in ll], lon=[b for _, b in ll], mode="markers", hoverinfo="skip", showlegend=False,
                                            marker=dict(size=15, color="white"), name="r7 trajectory halo"))
                fig.add_trace(go.Scattermap(lat=[a for a, _ in ll], lon=[b for _, b in ll], mode="markers", showlegend=False,
                                            marker=dict(size=10, color=[P.TRAJECTORY_COLORS[k] for k in kinds]),
                                            customdata=[["cell7", h3.int_to_str(int(c))] for c in moving["cell"].to_list()],
                                            hovertext=hov, hoverinfo="text", name="emerging / fading r7 cells"))
                ne = kinds.count("emerging")
                note += (f" · dots = the {ne} emerging (orange) and {len(kinds) - ne} fading (blue) r7 cells (~5 km2), shown at any zoom; "
                         "click one to open it")
    if view == "forecast":                # the early-warning list on the map itself: rings on the r7 cells expected to rise
        rise = panels.rise_list(STORE, k=1000)
        if rise:
            hov = [f"<b>Expected to rise next week</b> · {r['place']}<br>recent level {r['naive']:,.0f} → forecast {r['pred']:,.0f} "
                   f"(80 %: {r['lo']:,.0f}-{r['hi']:,.0f})<br>why: {r.get('why') or '-'}"
                   f"<br>its record: {r['inside']} of {r['n_rec']} test weeks inside its interval → "
                   + ("<b>plan a field check</b>" if r.get("action") == "act" else "<b>watch</b>, escalate above " + f"{r['hi']:,.0f}")
                   + "<br><i>click to open the cell</i>" for r in rise]
            lat, lon = [r["lat"] for r in rise], [r["lon"] for r in rise]
            ring = [P.INK if r.get("action") == "act" else "#1b64be" for r in rise]   # dark = plan a field check, blue = watch
            fig.add_trace(go.Scattermap(lat=lat, lon=lon, mode="markers", marker=dict(size=17, color=ring), hoverinfo="skip",
                                        name="expected to rise (ring)", showlegend=False))
            fig.add_trace(go.Scattermap(lat=lat, lon=lon, mode="markers", marker=dict(size=10, color="white"),
                                        customdata=[["rise", r["cell_s"]] for r in rise], hovertext=hov, hoverinfo="text",
                                        name=f"expected to rise next week ({len(rise)})", showlegend=False))
            note += (f" · rings = the {len(rise)} r7 cells expected to rise next week (forecast >= 1.25x their recent level and >= 5 drops above it): "
                     "dark = plan a field check, blue = watch (the cell's own test-week record)")
            mine = next((r for r in rise if sel and sel.get("res") == 7 and r["cell_s"] == sel.get("cell")), None)
            if mine:                       # the selected flagged cell: its decision, on the map itself
                act = mine.get("action") == "act"
                fig.add_annotation(
                    text=(f"<b>{'PLAN A FIELD CHECK' if act else 'WATCH · DO NOT DISPATCH YET'}</b> · {mine['place']}<br>"
                          f"forecast {mine['pred']:,.0f} drops next week (80 %: {mine['lo']:,.0f}-{mine['hi']:,.0f}) vs recent {mine['naive']:,.0f}<br>"
                          f"its interval held in {mine['inside']} of {mine['n_rec']} test weeks"
                          + ("" if act else f" → escalate above {mine['hi']:,.0f}")),
                    x=0.99, y=0.985, xref="paper", yref="paper", xanchor="right", yanchor="top", showarrow=False, align="left",
                    font=dict(size=13, color=P.INK), bgcolor="rgba(255,255,255,0.93)", bordercolor="#c4511a" if act else "#1b64be",
                    borderwidth=3, borderpad=7)
    if seg_ok and seg.get("start"):           # the isolated drop, spelled out on the map
        fig.add_annotation(
            text=(f"<b>One event, start to finish</b> · {seg['start'][:15]}<br>● signal lost {seg['start'][16:21]} → ◉ back {str(seg.get('end') or '')[:5]}"
                  f"<br>{seg.get('dist_km') or 0:.1f} km in {seg.get('dur_min') or 0:.1f} min"
                  + (f" · {seg['kmh']:,.0f} km/h" if seg.get("kmh") is not None else "")),
            x=0.99, y=0.985, xref="paper", yref="paper", xanchor="right", yanchor="top", showarrow=False, align="left",
            font=dict(size=13, color=P.INK), bgcolor="rgba(255,255,255,0.93)", bordercolor=P.INK, borderwidth=2, borderpad=7)
    if hours_excluded(w) and view not in ("forecast", "anomaly", "trajectory", "backtest"):
        overlay = (f"<b>The hour filter excludes this whole window</b><br>window {fmt_window(w)} · filter {w.hours[0]:02d}-{w.hours[1]:02d} h"
                   "<br>blank here means filtered out, not 'no drop'")
    elif STORE.usable_days(w).len() == 0 and view not in ("forecast", "anomaly", "trajectory", "backtest"):   # model maps ignore the window
        overlay = "<b>NO DATA in this window</b><br>missing files or logging outage:<br>blank here is not good coverage"
    if overlay:
        fig.add_annotation(text=overlay, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False, font=dict(size=16, color=P.INK),
                           bgcolor="rgba(255,255,255,0.9)", bordercolor=P.NODATA, borderwidth=2, borderpad=10)
    if not sel:
        tail = " · click a hexagon to inspect it and draw its start-to-end drop segments"
    elif view in ("change", "trajectory", "forecast", "backtest"):
        tail = " · selected cell outlined; its start-to-end drop segments are drawn in the window's own views (e.g. Frequency x duration)"
    elif seg_ok:
        tail = " · one drop isolated (bold): click another start point to switch, or Clear selection"
    else:
        tail = (" · segments = start-to-end of each drop in the selected cell (sample of up to 800); hover a start point for "
                "its details, click it to isolate the drop" + ("; red = GPS jumps touching the cell: counted in national totals, but their positions never place a drop on these hexagons or in a moving/stationary class"
                                                              if jumps is not None and jumps.height else ""))
    what = {"forecast": "cells forecast", "anomaly": "cells scored", "backtest": "cells in the test week",
            "trajectory": "cells with history"}.get(view, "cells with evidence in this window")
    cap = (f"H3 r{res} hexagons · {df.height:,} drawn of {full.height:,} {what}"
           + (" (top by drops; zoom in for all)" if capped else "") + note + tail)
    return fig, panels.legend(spec, view), cap, {"res": res, "bounds": bounds, "view": view, "fly": (ms or {}).get("fly", 0)}


@app.callback(Output("selected", "data"), Output("tabs", "value"), Output("seg", "data"),
              Input("map", "clickData"), Input("clear", "n_clicks"), Input("reset", "n_clicks"),
              State("window", "data"), State("hours", "value"), State("daytypes", "value"), State("mob", "value"), prevent_initial_call=True)
def select_cell(click, _c, _r, wd, hours, daytypes, mob):
    if ctx.triggered_id in ("clear", "reset") or not click:
        return None, no_update, None
    pt = click["points"][0]
    cd = pt.get("customdata")
    if isinstance(cd, list) and cd and cd[0] == "seg":          # a drop's start point: isolate that drop
        return no_update, "inspect", {**dict(zip(F.SEG_KEYS, cd)), "ctx": seg_ctx(wd, hours, daytypes, mob)}
    if isinstance(cd, list) and len(cd) > 1 and cd[0] in ("rise", "cell7"):   # a ring / dot of an r7 overlay: open that r7 cell
        return {"cell": cd[1], "res": 7}, "inspect", None
    loc = pt.get("location")
    if not loc and isinstance(cd, list) and cd and isinstance(cd[0], str) and h3.is_valid_cell(cd[0]):
        loc = cd[0]                                  # the SVG map (no WebGL 2): the hexagon's id travels in customdata
    if not loc:
        return no_update, no_update, no_update
    # keep the H3 id as a string: JSON numbers are doubles and would corrupt the 64-bit id
    return {"cell": loc, "res": h3.get_resolution(loc)}, "inspect", None


# ============================================================================ inspector
@app.callback(Output("inspector", "children"), Input("selected", "data"), Input("window", "data"), Input("hours", "value"),
              Input("daytypes", "value"), Input("mob", "value"), Input("seg", "data"), Input("finding", "data"), Input("view", "value"))
def inspector(sel, wd, hours, daytypes, mob, seg, finding, view):
    w = window_of(wd, hours, daytypes, mob)
    if not sel:
        return panels.priorities(STORE, w)
    show = None
    if finding and sel["cell"] in (finding["cell_s"], finding.get("child")):
        f0 = datetime.fromisoformat(finding["prev"])          # the case card belongs to its two weeks
        if w.start < f0 + timedelta(days=14) and w.end > f0:
            show = finding
    return panels.inspector(STORE, h3.str_to_int(sel["cell"]), sel["res"], w, seg, show, model_first=view in ("forecast", "backtest"))


@app.callback(Output("zones-csv", "data"), Input("zones-dl", "n_clicks"), State("window", "data"), State("hours", "value"),
              State("daytypes", "value"), State("mob", "value"), prevent_initial_call=True)
def zones_csv(n, wd, hours, daytypes, mob):
    """The priority list as a CSV a field team can take away (generated locally)."""
    if not n:
        return no_update
    w = window_of(wd, hours, daytypes, mob)
    z = STORE.zones(w)
    if z.is_empty():
        return no_update
    out = z.select(pl.col("prio").alias("priority"), "place", pl.col("lat").round(5), pl.col("lon").round(5), "cells",
                   pl.col("area_km2").round(1), pl.col("deg_h_day").round(1).alias("drop_hours_per_usable_day"),
                   pl.col("drops_day").round(1).alias("drops_per_usable_day"), (pl.col("persist") * 100).round(1).alias("degraded_days_pct"),
                   (pl.col("sh_stat") * 100).round(1).alias("stationary_pct"), pl.col("trend").round(3).alias("recent_share_ratio"),
                   pl.col("shift").alias("rank_shift_without_doubtful_drops"),
                   pl.col("top_cell").map_elements(lambda c: h3.int_to_str(int(c)), return_dtype=pl.String).alias("worst_r7_cell"))
    return dcc.send_string(out.write_csv(), f"dead_zone_priorities_{w.start:%Y%m%d}_{w.end:%Y%m%d}.csv")


@app.callback(Output("mapstate", "data", allow_duplicate=True), Output("selected", "data", allow_duplicate=True),
              Output("tabs", "value", allow_duplicate=True), Output("finding", "data", allow_duplicate=True),
              Input({"type": "zone-go", "index": ALL}, "n_clicks"), Input({"type": "ex-zone", "index": ALL}, "n_clicks"),
              State("mapstate", "data"), State("window", "data"),
              State("hours", "value"), State("daytypes", "value"), State("mob", "value"), prevent_initial_call=True)
def zone_go(clicks, ex_clicks, ms, wd, hours, daytypes, mob):
    """Fly to a priority zone and open its worst cell."""
    trig = ctx.triggered_id
    if not isinstance(trig, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        return (no_update,) * 4
    z = STORE.zones(window_of(wd, hours, daytypes, mob)).filter(pl.col("prio") == trig["index"])
    if z.is_empty():
        return (no_update,) * 4
    r = z.to_dicts()[0]
    ext = max(r["lon1"] - r["lon0"], (r["lat1"] - r["lat0"]) * 1.25) + 0.03
    zoom = float(min(11.5, max(7.5, math.log2(360 * MAP_W_PX / (512 * ext * 2.2)))))
    ms = {**(ms or {}), "center": {"lat": r["lat"], "lon": r["lon"]}, "zoom": zoom, "fly": (ms or {}).get("fly", 0) + 1}
    return ms, {"cell": h3.int_to_str(int(r["top_cell"])), "res": 7}, "inspect", None


@app.callback(Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("tabs", "value", allow_duplicate=True),
              Output("finding", "data", allow_duplicate=True),
              Input({"type": "rise-chart", "index": ALL}, "clickData"), State("mapstate", "data"), prevent_initial_call=True)
def rise_go(clicks, ms):
    """'Expected to rise next week' chart: a click shows the forecast map around the cell (r7 zoom) and opens it in the inspector."""
    click = next((c for c in (clicks or []) if c), None)
    pts = (click or {}).get("points") or []
    if not pts or pts[0].get("customdata") is None:
        return (no_update,) * 5
    rows = [r for r in panels.rise_list(STORE) if r["i"] == int(pts[0]["customdata"])]
    if not rows:
        return (no_update,) * 5
    r = rows[0]
    ms = {**(ms or {}), "center": {"lat": r["lat"], "lon": r["lon"]}, "zoom": 9.0, "fly": (ms or {}).get("fly", 0) + 1}
    return "forecast", ms, {"cell": r["cell_s"], "res": 7}, "inspect", None


@app.callback(Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("player", "disabled", allow_duplicate=True),
              Input("ex-rise", "n_clicks"), State("mapstate", "data"), prevent_initial_call=True)
def ex_rise(n, ms):
    """Executive view: the areas expected to get worse, ringed on the forecast map (dark = check, blue = watch)."""
    if not n:
        return (no_update,) * 4
    return "forecast", {"zoom": 6.1, "center": {"lat": 35.3, "lon": 3.0}, "fly": (ms or {}).get("fly", 0) + 1}, None, True


@app.callback(Output("window", "data", allow_duplicate=True), Output("bpreset", "value", allow_duplicate=True),
              Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("finding", "data", allow_duplicate=True),
              Output("player", "disabled", allow_duplicate=True),
              Input("ex-disc", "n_clicks"), State("mapstate", "data"), prevent_initial_call=True)
def ex_disc(n, ms):
    """Executive view: open the Oran case (the change map of its two weeks, the cell selected, the case file)."""
    if not n:
        return (no_update,) * 7
    f = finding_record(1)
    week = datetime.fromisoformat(f["week"])
    return ({"start": week.isoformat(), "end": (week + timedelta(days=7)).isoformat()}, "prev", "change",
            {"center": {"lat": f["lat"], "lon": f["lon"]}, "zoom": FLY_ZOOM.get(int(f["res"]), 8.0), "fly": (ms or {}).get("fly", 0) + 1},
            {"cell": f["cell_s"], "res": int(f["res"])}, f, True)


@app.callback(Output("rise-csv", "data", allow_duplicate=True), Input("ex-dl", "n_clicks"), prevent_initial_call=True)
def ex_download(n):
    if not n:
        return no_update
    hz = (STORE.models.get("model_card") or {}).get("hotspot", {}).get("origin", "")
    import re as _re
    return dcc.send_string(panels.rise_csv(STORE), f"field_checks_next_week_{_re.sub(r'[^0-9A-Za-z]+', '_', str(hz)).strip('_')}.csv")


@app.callback(Output("rise-csv", "data"), Input("rise-dl", "n_clicks"), prevent_initial_call=True)
def rise_download(n):
    """AI tab: next week's early-warning list with the rule's suggested action, as a CSV a field team can take away."""
    if not n:
        return no_update
    hz = (STORE.models.get("model_card") or {}).get("hotspot", {}).get("origin", "")
    import re as _re
    return dcc.send_string(panels.rise_csv(STORE), f"early_warning_actions_origin_{_re.sub(r'[^0-9A-Za-z]+', '_', str(hz)).strip('_')}.csv")


@app.callback(Output("case-md", "data"), Input({"type": "case-export", "index": ALL}, "n_clicks"), State("finding", "data"),
              prevent_initial_call=True)
def case_export(clicks, f):
    """↓ Export case: the investigation card as a Markdown brief."""
    if not f or not any(clicks or []):
        return no_update
    return dcc.send_string(panels.case_markdown(STORE, f), f"investigation_{f['rank']:03d}_{f['cell_s']}.md")


# ============================================================================ national view fitted to the real map size
app.clientside_callback(
    """function(_fit, _reset) {
        const el = document.querySelector('.map-graph');          // the wrapper is sized by CSS before the graph renders
        const W = (el && el.clientWidth) || 900, H = (el && el.clientHeight) || 400;
        const lat0 = 21.0, lat1 = 37.3, lon0 = -8.6, lon1 = 10.0, pad = 0.94;   // extent of 99.8 % of all drops (drop-weighted)
        const merc = la => Math.log(Math.tan(Math.PI / 4 + la * Math.PI / 360));
        const zx = Math.log2(W * pad * 360 / (512 * (lon1 - lon0)));
        const zy = Math.log2(H * pad * 2 * Math.PI / (512 * (merc(lat1) - merc(lat0))));
        const lat = Math.atan(Math.sinh((merc(lat0) + merc(lat1)) / 2)) * 180 / Math.PI;
        return {zoom: Math.round(Math.min(zx, zy) * 100) / 100, center: {lat: lat, lon: (lon0 + lon1) / 2}, fly: Date.now() % 1000000000};
    }""",
    Output("mapstate", "data", allow_duplicate=True), Input("fitmap", "data"), Input("reset", "n_clicks"),
    prevent_initial_call="initial_duplicate")


# no internet at the venue? the street basemap cannot load: switch to the offline basemap automatically
app.clientside_callback(
    """async function(_fit) {
        try {
            const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 3500);
            const r = await fetch('https://basemaps.cartocdn.com/gl/positron-gl-style/style.json', {signal: ctl.signal});
            clearTimeout(t);
            return r.ok ? window.dash_clientside.no_update : 'none';
        } catch (e) { return 'none'; }
    }""",
    Output("basemap", "value", allow_duplicate=True), Input("fitmap", "data"), prevent_initial_call="initial_duplicate")


# ============================================================================ colour-vision preview
@app.callback(Output("page", "className"), Output("cvd", "children"), Input("cvd", "n_clicks"), prevent_initial_call=True)
def cvd_preview(n):
    """Cycle normal -> deuteranopia -> protanopia -> tritanopia: the 3x3 classes must stay distinct in every mode."""
    mode = CVD_MODES[(n or 0) % len(CVD_MODES)]
    return ("page" if mode == "normal" else f"page cvd-{mode}"), ("👁 Normal vision" if mode == "normal" else f"👁 {mode.capitalize()}")


@app.callback(Output("window", "data", allow_duplicate=True), Input("case-days", "clickData"), prevent_initial_call=True)
def case_day(click):
    """Case card: click a day of the 3-week evidence chart to open that day in every view."""
    if not click or not click.get("points"):
        return no_update
    d = datetime.combine(parse_ts(click["points"][0]["x"]).date(), time())
    return {"start": d.isoformat(), "end": (d + timedelta(days=1)).isoformat()}


# ============================================================================ chart readings (executive view)
from .layout import _time_insights
INS0 = _time_insights(STORE)


def _hp_stats(df: pl.DataFrame):
    if df is None or df.height == 0 or float(df["per_day"].sum() or 0) <= 0:
        return None
    tot = float(df["per_day"].sum())
    return tot, int(df.sort("per_day", descending=True)["hr"][0]), float(df.filter(pl.col("hr").is_between(7, 18))["per_day"].sum()) / tot


@app.callback(Output("ins-history", "children"), Output("ins-zoom", "children"), Output("ins-rhythm", "children"),
              Output("ins-cal", "children"), Input("window", "data"), Input("hours", "value"), Input("daytypes", "value"),
              Input("mob", "value"))
def time_readings(wd, hours, daytypes, mob):
    w = window_of(wd, hours, daytypes, mob)
    wr = window_of(wd, (0, 24), daytypes, mob)              # the rhythm chart always shows the whole day
    full = w.start <= STORE.t0 and w.end >= STORE.t1
    plain = tuple(hours or (0, 24)) == (0, 24) and set(daytypes or DAY_TYPES) == set(DAY_TYPES) and (mob or "all") == "all"
    if full and plain:
        return INS0["history"], INS0["zoom"], INS0["rhythm"], INS0["calendar"]
    label = fmt_window(w) if not full else "the 13 months"
    hist = INS0["history"] + ("" if full else f" The period you picked, {label}, is lit on the trace at the top of the page.")
    cal = INS0["calendar"] + ("" if full else f" {label} is framed in white and ink.")
    a = STORE.hour_profile(wr)
    b = STORE.hour_profile(Window(STORE.t0, STORE.t1, (0, 24), wr.day_types, wr.mob))
    sa, sb = _hp_stats(a), _hp_stats(b)
    if sa is None:
        msg = f"No weak-signal events were recorded in {label} with these settings: missing days are hatched, never drawn as zero."
        return hist, msg, msg, cal
    tot, pk, work = sa
    rhythm = f"{'On' if w.span_hours <= 24 else 'In'} {label}, {work * 100:.0f} % of events fall between 07:00 and 19:00 and most start around {pk:02d}:00."
    if sb and not full:
        r = (tot / sb[0] - 1) * 100
        rhythm += (f" A day here has {abs(r):.0f} % {'more' if r >= 0 else 'fewer'} events than the 13-month average day "
                   f"(peak {sb[1]:02d}:00): blue is this period, the grey dashed line the average.")
    if not plain:
        rhythm += " Filters are on: the curves follow them."
    if w.span_hours <= 12:
        zoom = (f"Each bar is one weak-signal event in {label}, from the moment the signal is lost to the moment it comes back. "
                "Click a zone on the map to keep only its events.")
    elif w.span_hours <= 24 * 31:
        zoom = (f"One bar per hour of {label}; most events start around {pk:02d}:00. Pick 12 hours or less to see every single event.")
    else:
        zoom = (f"One bar per day of {label}, measured in minutes without signal. Pick 31 days or less to see it hour by hour, "
                "or 12 hours or less for single events.")
    return hist, zoom, rhythm, cal


# ============================================================================ guided demo tour
TOUR = [
    ("Where are the biggest problems?",
     "Five zones hold 31 % of all weak-signal time, and the zone near Algiers alone holds 22 %. Darker hexagons fail more "
     "often and for longer; blank means no data, not good coverage."),
    ("How serious is it?",
     "About 2,900 hours of weak signal every day. Over the 13 months, 22 small areas got worse (orange), 12 improved (blue) "
     "and 276 stayed affected all year (black)."),
    ("When does it fail?", "__WHEN__"),
    ("A hidden incident",
     "Near Oran, events jumped ×3.9 in one week while the national total stayed flat. A local problem no national report "
     "would show; the data cannot say what caused it."),
    ("What should we do next?",
     "Fix the Algiers zone first, then check the 16 areas where the forecast has a good record, and watch the others. For Oran: "),
]
TOUR_KEYS = ["year", "traj", "when", "change", "decide"]   # one per TOUR step, in order


def _when_text() -> str:
    """The history step, from the data: the weekly rhythm, the daily rhythm, and the logging outage."""
    u = STORE.days.filter(pl.col("logging").is_in(["ok", "partial"]))
    m = {r["day_type"]: r["n"] for r in u.group_by("day_type").agg(pl.col("n").mean()).iter_rows(named=True)}
    h = STORE.hours.filter(pl.col("day").is_in(u["day"].implode())).group_by("hr").agg(pl.col("started").sum())
    work = float(h.filter(pl.col("hr").is_between(7, 18))["started"].sum()) / max(float(h["started"].sum()), 1.0)
    ratio = m.get("workday", 0) / max(m.get("weekend", 1), 1)
    pc = {r["day_type"]: r["e"] for r in u.group_by("day_type").agg(pl.col("events_per_active_cell").mean().alias("e")).iter_rows(named=True)}
    norm = pc.get("workday", 0) / max(pc.get("weekend", 1), 1e-9)
    return (f"A working day logs {ratio:.0f}× more events than a Friday or Saturday, and {work * 100:.0f} % happen between 07:00 "
            f"and 19:00. Per active area the gap is only {norm:.1f}×: the events follow the fleet. Hatched "
            "weeks are a logging outage, not a calm period.")


TOUR[TOUR_KEYS.index("when")] = ("When does it fail?", _when_text())

# the story scrolls to the history chapter for its 'when' step, and back to the map for the others (the caption is sticky)
app.clientside_callback(
    "function(step){ if (step === null || step === undefined) { return window.dash_clientside.no_update; }"
    f" var el = step === {TOUR_KEYS.index('when')} ? document.getElementById('hist') : null;"
    " setTimeout(function(){ if (el) { var top = document.querySelector('.top'), box = document.getElementById('tour-box');"
    " var off = (top ? top.offsetHeight : 0) + (box ? box.offsetHeight : 0) + 14;"
    " window.scrollTo({top: el.getBoundingClientRect().top + window.scrollY - off, behavior: 'smooth'}); }"
    " else { window.scrollTo({top: 0, behavior: 'smooth'}); } }, 400); return step; }",
    Output("tour-scroll", "data"), Input("tour", "data"), prevent_initial_call=True)


@app.callback(Output("tour", "data"), Input("tour-open", "n_clicks"), Input("tour-next", "n_clicks"), Input("tour-prev", "n_clicks"),
              Input("tour-close", "n_clicks"), Input("story-open", "n_clicks"), State("tour", "data"), prevent_initial_call=True)
def tour_nav(_o, _n, _p, _c, _s, step):
    t = ctx.triggered_id
    if t in ("tour-open", "story-open"):
        return 0
    if t == "tour-close" or step is None:
        return None
    step = step + (1 if t == "tour-next" else -1)
    return None if step >= len(TOUR) else max(step, 0)


def _tour_seg(cell_s: str, res: int, w: Window) -> dict | None:
    ev = STORE.cell_events(h3.str_to_int(cell_s), res, w)
    mv = (ev.filter((pl.col("mob") == 2) & pl.col("slat").is_not_null() & pl.col("elat").is_not_null() & (pl.col("kmh") < 140))
          .sort("dist_m", descending=True, nulls_last=True))      # the longest plausible start -> end path
    return dict(zip(F.SEG_KEYS, F.seg_records(mv.head(1))[0])) if mv.height else None


def _tour_single(f: dict, fly: int) -> tuple[dict, dict, dict | None, str]:
    """Tour step 4: the case's peak day, its longest plausible drop isolated, the map framed on that one segment."""
    prev = datetime.fromisoformat(f["prev"]).date()
    ce = STORE.case_evidence(h3.str_to_int(f["cell_s"]), int(f["res"]), prev)
    d = datetime.combine(ce.get("peak_day") or datetime.fromisoformat(f["week"]).date(), time())
    win = {"start": d.isoformat(), "end": (d + timedelta(days=1)).isoformat()}
    seg = _tour_seg(f["cell_s"], int(f["res"]), window_of(win, (0, 24), DAY_TYPES, "all"))
    if not seg:
        return win, {"center": {"lat": f["lat"], "lon": f["lon"]}, "zoom": 10.2, "fly": fly}, None, ""
    seg["ctx"] = seg_ctx(win, [0, 24], list(DAY_TYPES), "all")
    lat, lon = (seg["slat"] + seg["elat"]) / 2, (seg["slon"] + seg["elon"]) / 2
    ext = max(abs(seg["elon"] - seg["slon"]), abs(seg["elat"] - seg["slat"]) * 1.25) + 0.01
    zoom = float(min(13.0, max(9.0, math.log2(360 * MAP_W_PX / (512 * ext * 2.6)))))
    note = (f" On {seg['start'][:15]}, the signal was lost at {seg['start'][16:21]} and came back {seg['dist_km']:.0f} km further, {seg['dur_min']:.0f} minutes later.")
    return win, {"center": {"lat": lat, "lon": lon}, "zoom": zoom, "fly": fly}, seg, note


@app.callback(Output("window", "data", allow_duplicate=True), Output("view", "value", allow_duplicate=True),
              Output("bpreset", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("tabs", "value", allow_duplicate=True),
              Output("finding", "data", allow_duplicate=True), Output("bivsel", "data", allow_duplicate=True),
              Output("seg", "data", allow_duplicate=True), Output("player", "disabled", allow_duplicate=True),
              Output("tour-text", "children"), Output("tour-box", "style"), Output("fitmap", "data", allow_duplicate=True),
              Output("hours", "value", allow_duplicate=True), Output("daytypes", "value", allow_duplicate=True),
              Output("mob", "value", allow_duplicate=True), Output("resmode", "value", allow_duplicate=True),
              Output("play", "children", allow_duplicate=True),
              Input("tour", "data"), State("mapstate", "data"), State("fitmap", "data"), prevent_initial_call=True)
def tour_apply(step, ms, fit):
    """Each step sets the whole state of the dashboard (window, view, map, selection, tab, legend, and every filter)
    and explains it: a tour started with hour / day-type / drop-type filters on must not narrate unfiltered numbers."""
    keep = no_update
    if step is None:                                 # closing the tour also stops the year-in-motion playback
        return (keep,) * 9 + (True,) + ([], {"display": "none"}, keep) + (keep,) * 4 + ("▶ Play",)
    neutral = ([0, 24], list(DAY_TYPES), "all", "auto")
    fly = (ms or {}).get("fly", 0) + 1
    title, text = TOUR[step]
    full = {"start": STORE.t0.isoformat(), "end": STORE.t1.isoformat()}
    refit = keep                                     # national view: re-fitted to the real map size (client side)
    # every step sets EVERY output (window, view, period B, map, selection, tab, case, legend class, drop, player):
    # stepping backwards must land on exactly the state the step describes, whatever the previous step left behind
    key = TOUR_KEYS[step]
    play = "▶ Play"
    if key in ("year", "worst"):
        out = [full, "bivariate", "prev", keep, None, "inspect", None, None if key == "year" else 8, None, True]
        refit = (fit or 0) + 1
    elif key == "play":                              # the history animated: Sunday-aligned weeks from the first full week
        first = datetime.combine(STORE.t0.date() + timedelta(days=(6 - STORE.t0.weekday()) % 7), time())
        wk = {"start": first.isoformat(), "end": (first + timedelta(days=7)).isoformat()}
        out = [wk, "bivariate", "prev", keep, None, "inspect", None, None, None, False]
        refit, play = (fit or 0) + 1, "⏸ Pause"
    elif key == "change":
        f = finding_record(1)
        week = datetime.fromisoformat(f["week"])
        win = {"start": week.isoformat(), "end": (week + timedelta(days=7)).isoformat()}
        ms2 = {"center": {"lat": f["lat"], "lon": f["lon"]}, "zoom": FLY_ZOOM.get(int(f["res"]), 8.0), "fly": fly}
        out = [win, "change", "prev", ms2, {"cell": f["cell_s"], "res": int(f["res"])}, "inspect", f, None, None, True]
    elif key == "drop":
        f = finding_record(1)
        win, ms2, seg, note = _tour_single(f, fly)
        text += note
        out = [win, "bivariate", "prev", ms2, {"cell": f["cell_s"], "res": int(f["res"])}, "inspect", f, None, seg, True]
    elif key == "when":                              # the 13 months, day by day: the history chapter (scrolled to)
        out = [full, "bivariate", "prev", keep, None, "inspect", None, None, None, True]
        refit = (fit or 0) + 1
    elif key == "traj":
        out = [full, "trajectory", "prev", {"zoom": 7.3, "center": {"lat": 36.3, "lon": 3.6}, "fly": fly}, None, "inspect", None, None, None, True]
    elif key == "cannot":
        out = [full, "evidence", "prev", {"zoom": 9.2, "center": {"lat": 36.72, "lon": 3.08}, "fly": fly}, None, "dq", None, None, None, True]   # street scale: classes separate
    else:
        f = finding_record(1)
        d = panels.drill_info(STORE, f)
        if d is None:                                   # no concentrated r7 cell: the national forecast map
            out = [full, "forecast", "prev", {"zoom": 6.1, "center": {"lat": 35.3, "lon": 3.0}, "fly": fly}, None, "ai", None, None, None, True]
            text += "the forecast map rings the cells expected to rise next week."
        else:
            lat, lon = h3.cell_to_latlng(d["cell_s"])
            out = [full, "forecast", "prev", {"zoom": DRILL_ZOOM, "center": {"lat": lat, "lon": lon}, "fly": fly},
                   {"cell": d["cell_s"], "res": 7}, "inspect", f, None, None, True]
            text += (f"one small area (about 5 km²) carries {d['part'] * 100:.0f} % of the incident's extra events. ")
            fc = d["fc"]
            if fc is not None:
                text += (f"The forecast {'leans towards a rise next week' if fc.get('worsen') else 'does not foresee a rise next week'} "
                         f"(about {fc['pred']:,.0f} events, probably between {fc['lo']:,.0f} and {fc['hi']:,.0f}), ")
            if d["rec"]:
                ins = sum(r["lo"] <= r["actual"] <= r["hi"] for r in d["rec"])
                text += (f"but for this area its past forecasts landed inside their range only {ins} time{'s' if ins != 1 else ''} "
                         f"in {len(d['rec'])}. ")
            if d["act"]:
                text += ("Recommendation: plan a field check." if d["act"][2] == "act"
                         else f"Recommendation: watch it, and send a crew only if next week exceeds {fc['hi']:,.0f} events.")

    lead, sep, rest = text.partition(". ")          # the first sentence is the message: bold, so it reads from the back of a room
    para = [html.B(lead + "."), " " + rest] if sep else [text]
    box = [html.Div(f"Guided tour · {step + 1} / {len(TOUR)}", className="tour-k"), html.Div(title, className="tour-t"), html.P(para)]
    return tuple(out) + (box, {"display": "flex"}, refit) + neutral + (play,)


# ============================================================================ discover -> investigate
@app.callback(Output("discover-body", "children"), Input("disc-filter", "value"))
def discover_body(flt):
    return panels.discover_panel(STORE, flt)


FLY_ZOOM = {4: 5.2, 5: 6.6, 6: 8.0}   # the deepest zoom whose automatic hexagon size is the resolution the change was tested at


def finding_record(rank: int) -> dict | None:
    ch = STORE.models.get("changes")
    rows = ch.filter(pl.col("rank") == rank).to_dicts() if ch is not None else []
    if not rows:
        return None
    rec = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in rows[0].items()}
    rec["cell"] = rec["cell_s"]          # 64-bit H3 ids travel as strings: a JSON number is a double in the browser
    return rec


NEUTRAL_FILTERS = ([0, 24], list(DAY_TYPES), "all", "auto")   # hours, day types, drop type, hexagon size


@app.callback(Output("window", "data", allow_duplicate=True), Output("bpreset", "value", allow_duplicate=True),
              Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("tabs", "value", allow_duplicate=True),
              Output("finding", "data", allow_duplicate=True), Output("player", "disabled", allow_duplicate=True),
              Output("hours", "value", allow_duplicate=True), Output("daytypes", "value", allow_duplicate=True),
              Output("mob", "value", allow_duplicate=True), Output("resmode", "value", allow_duplicate=True),
              Input("hl-zone", "n_clicks"), Input("hl-disc", "n_clicks"), Input("hl-traj", "n_clicks"), Input("hl-bt", "n_clicks"),
              Input("hl-rise", "n_clicks"), Input("hl-gps", "n_clicks"), State("mapstate", "data"), prevent_initial_call=True)
def headline_action(_z, _d, _t, _b, _r, _g, ms):
    """The opening headlines: each one click away from its evidence."""
    trig, keep = ctx.triggered_id, no_update
    if not ctx.triggered or not ctx.triggered[0].get("value"):
        return (keep,) * 12
    fly = (ms or {}).get("fly", 0) + 1
    if trig == "hl-zone":
        r = STORE.zones(STORE.full_window()).row(0, named=True)
        ext = max(r["lon1"] - r["lon0"], (r["lat1"] - r["lat0"]) * 1.25) + 0.03
        zoom = float(min(11.5, max(7.5, math.log2(360 * MAP_W_PX / (512 * ext * 2.2)))))
        return (keep, keep, "bivariate", {"center": {"lat": r["lat"], "lon": r["lon"]}, "zoom": zoom, "fly": fly},
                {"cell": h3.int_to_str(int(r["top_cell"])), "res": 7}, "inspect", None, True) + NEUTRAL_FILTERS
    if trig == "hl-disc":
        f = finding_record(1)
        week = datetime.fromisoformat(f["week"])
        return ({"start": week.isoformat(), "end": (week + timedelta(days=7)).isoformat()}, "prev", "change",
                {"center": {"lat": f["lat"], "lon": f["lon"]}, "zoom": FLY_ZOOM.get(int(f["res"]), 8.0), "fly": fly},
                {"cell": f["cell_s"], "res": int(f["res"])}, "inspect", f, True) + NEUTRAL_FILTERS
    if trig == "hl-traj":
        return (keep, keep, "trajectory", {"zoom": 6.2, "center": {"lat": 35.6, "lon": 3.2}, "fly": fly}, None, "inspect", None, True) + NEUTRAL_FILTERS
    if trig == "hl-gps":            # the outage, the jump week and the weeks around it; the evidence is in the Quality tab
        return ({"start": "2023-12-03T00:00:00", "end": "2023-12-31T00:00:00"}, keep, "bivariate", keep, None, "dq", None, True) + NEUTRAL_FILTERS
    if trig == "hl-rise":           # the forecast map of the north with the rising cells ringed, and the list in the AI tab
        return (keep, keep, "forecast", {"zoom": 6.1, "center": {"lat": 35.3, "lon": 3.0}, "fly": fly}, None, "ai", None, True) + NEUTRAL_FILTERS
    if trig == "hl-bt":
        return ({"start": "2024-03-10T00:00:00", "end": "2024-03-17T00:00:00"}, keep, "backtest",
                {"zoom": 8.4, "center": {"lat": 36.55, "lon": 3.2}, "fly": fly}, None, "ai", None, True) + NEUTRAL_FILTERS
    return (keep,) * 12


@app.callback(Output("window", "data", allow_duplicate=True), Output("bpreset", "value", allow_duplicate=True),
              Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("tabs", "value", allow_duplicate=True),
              Output("finding", "data"), Output("player", "disabled", allow_duplicate=True),
              Output("hours", "value", allow_duplicate=True), Output("daytypes", "value", allow_duplicate=True),
              Output("mob", "value", allow_duplicate=True), Output("resmode", "value", allow_duplicate=True),
              Input({"type": "disc-go", "index": ALL}, "n_clicks"), Input({"type": "disc-child", "index": ALL}, "n_clicks"),
              Input({"type": "cell-disc", "index": ALL}, "n_clicks"), State("mapstate", "data"), prevent_initial_call=True)
def investigate(go_clicks, child_clicks, cell_clicks, ms):
    """One click: the change week as window A, the week before as B, the change map, fly there, select the cell, open the case."""
    trig = ctx.triggered_id
    if not trig or not ctx.triggered or not ctx.triggered[0].get("value"):
        return (no_update,) * 12
    f = finding_record(trig["index"])
    if f is None:
        return (no_update,) * 12
    if trig["type"] == "disc-child" and f.get("child"):
        cell_s, res, zoom = f["child"], 6, 10.3
        lat, lon = h3.cell_to_latlng(cell_s)
    else:
        cell_s, res, zoom, lat, lon = f["cell_s"], int(f["res"]), FLY_ZOOM.get(int(f["res"]), 8.0), f["lat"], f["lon"]
    ms = {**(ms or {}), "center": {"lat": lat, "lon": lon}, "zoom": zoom, "fly": (ms or {}).get("fly", 0) + 1}
    week = datetime.fromisoformat(f["week"])
    win = {"start": week.isoformat(), "end": (week + timedelta(days=7)).isoformat()}
    # the discovery was tested on all hours, day types and drop types: open it in that state, so card and map agree
    return (win, "prev", "change", ms, {"cell": cell_s, "res": res}, "inspect", f, True) + NEUTRAL_FILTERS


# ============================================================================ time views
@app.callback(Output("ribbon", "figure"), Input("drawn", "data"), State("window", "data"))
def ribbon(_drawn, wd):
    return F.ribbon_figure(STORE.days, parse_ts(wd["start"]), parse_ts(wd["end"]))


@app.callback(Output("overview", "figure"), Input("ov-metric", "value"), Input("window", "data"), Input("hours", "value"),
              Input("daytypes", "value"), Input("mob", "value"), Input("xmode", "data"))
def overview(metric, wd, hours, daytypes, mob, xmode):
    if set(ctx.triggered_prop_ids) == {"window.data"}:     # only the window moved (Reset / tour change several inputs)
        p = Patch()
        p["layout"]["xaxis"]["range"] = [wd["start"], wd["end"]]
        return p
    hours = tuple(hours or (0, 24))
    dts = set(daytypes or DAY_TYPES)
    d = STORE.days
    applied, not_applied = [], []
    if hours != (0, 24):
        if metric in ("n", "outage_h"):
            h = (STORE.hours.filter(pl.col("hr").is_between(hours[0], hours[1] - 1)).group_by("day")
                 .agg(pl.col("started").sum().alias("n_h"), (pl.col("outage_s").sum() / 3600).alias("o_h")))
            d = d.join(h, on="day", how="left").with_columns(pl.col("n_h").fill_null(0).alias("n"), pl.col("o_h").fill_null(0.0).alias("outage_h"))
            applied.append(f"hours {hours[0]:02d}-{hours[1]:02d}")
        else:
            not_applied.append("hours")
    if mob != "all":
        if metric == "n" and hours == (0, 24):
            d = d.with_columns((pl.col("n") * pl.col("sh_mob" if mob == "mobile" else "sh_stat")).alias("n"))
            applied.append(f"{mob} drops")
        else:
            not_applied.append("drop type")
    if dts != set(DAY_TYPES):
        applied.append("faded: other day types")
    note = None
    if applied or not_applied:
        note = ("Filters: " + " · ".join(applied) if applied else "") + \
               (("; " if applied else "") + "not applicable here: " + ", ".join(not_applied) + " (national daily data)" if not_applied else "")
    fig = F.overview_figure(d, metric, RAMADAN, STORE.models.get("incidents"), fade=set(DAY_TYPES) - dts, note=note, simple=bool(xmode))
    fig.update_xaxes(range=[wd["start"], wd["end"]])
    return fig


@app.callback(Output("zoom", "figure"), Input("window", "data"), Input("zoom-metric", "value"), Input("selected", "data"),
              Input("hours", "value"), Input("daytypes", "value"), Input("mob", "value"))
def zoom(wd, metric, sel, hours, daytypes, mob):
    w = window_of(wd, hours, daytypes, mob)
    if w.span_hours <= 12:
        cell, cres = (h3.str_to_int(sel["cell"]), sel["res"]) if sel else (None, None)
        ev = (STORE.cell_events(cell, cres, w) if sel else STORE._events(w).select("start", "end", "dur_s", "mob").collect())
        n = ev.height
        where = f"in the selected r{cres} cell" if sel else "nationwide"
        if n > 250:                                    # say exactly what is drawn
            ev = ev.sort("dur_s", descending=True, nulls_last=True).head(250)
            title = f"Event level: the 250 longest of {n:,} drops started {where}"
        else:
            title = f"Event level: all {n:,} drops started {where}"
        carried, n_run = STORE.running_at(w, cell, cres, limit=60)
        if n_run:
            title += f" + {n_run:,} already running" + (" (60 longest drawn)" if n_run > 60 else "")
        if ev.is_empty() and carried.is_empty():
            return F.empty_figure("The hour filter excludes every hour of this window" if hours_excluded(w)
                                  else "No usable logging day in this window" if STORE.usable_days(w).len() == 0 else "No drop in this window", 230)
        return F.gantt_figure(ev, w.start, w.end, f"{title} · {fmt_window(w)}", carried)
    r4 = None
    title = "National, hourly"
    if sel:
        r4 = h3.str_to_int(h3.cell_to_parent(sel["cell"], 4)) if sel["res"] > 4 else h3.str_to_int(sel["cell"])
        title = "Region of the selected cell (H3 r4), hourly"
    h = STORE.hourly(w, r4)
    if h.is_empty():
        return F.empty_figure("No data in this window", 230)
    flt = ([f"hours {w.hours[0]:02d}-{w.hours[1]:02d}"] if w.hours != (0, 24) else []) + \
          ([", ".join(w.day_types).replace("holiday_like", "holiday-like")] if set(w.day_types) != set(DAY_TYPES) else [])
    if flt or w.mob != "all":
        title += " · " + (("only " + " · ".join(flt)) if flt else "") + \
                 ((" · " if flt else "") + "all drop types (no hourly split by drop type)" if w.mob != "all" else "")
    unit = "hour"
    if w.span_hours > 24 * 31:                       # long windows: exact daily totals of the hourly split
        h = h.group_by("day").agg(pl.col("started").sum(), pl.col("active").sum(), pl.col("outage_s").sum(),
                                  (pl.col("logging") != "ok").sum().alias("bad"), pl.len().alias("n_rows")).with_columns(
            pl.col("day").cast(pl.Datetime("ms")).alias("hour"),
            # a day is 'no data' when >= 6 of its hours, or >= a quarter of the hours the filter keeps, were not logged
            # (an 07-09 filter keeps 2 hours: a missing day must stay hatched, never become a zero)
            pl.when((pl.col("bad") >= 6) | (pl.col("bad") * 4 >= pl.col("n_rows"))).then(pl.lit("gap")).otherwise(pl.lit("ok")).alias("logging")).sort("hour")
        title = title.replace("hourly", "daily") + " (hourly at 31 days or less)"
        metric = "started" if metric == "active" else metric   # 'active' is not additive over hours
        unit = "day"
    return F.zoom_figure(h, metric, title, fmt_window(w), unit)


@app.callback(Output("profile-hour", "figure"), Input("window", "data"), Input("daytypes", "value"), Input("mob", "value"),
              Input("rhythm-mode", "value"))
def profile_hour(wd, daytypes, mob, mode):
    w = window_of(wd, (0, 24), daytypes, mob)
    if mode == "month":                                  # seasonality: the shape of the day, month by month
        return F.month_rhythm_figure(STORE.month_rhythm(tuple(sorted(w.day_types))), RAMADAN, STORE.first_day, STORE.last_day)
    a = STORE.hour_profile(w)
    b = STORE.hour_profile(Window(STORE.t0, STORE.t1, (0, 24), w.day_types, w.mob))
    same = w.start <= STORE.t0 and w.end >= STORE.t1
    what = {"all": "drops", "stationary": "stationary drops", "mobile": "moving drops"}[w.mob]
    fig = F.profile_figure(a, None if same else b, "Selected period" if not same else "13-month average", "13-month average", "hr",
                           "per_day", f"{what} per day (days with data)", "line")
    if len(fig.data) > 1:                            # the average is a reference: neutral grey, dashed (orange means holiday days)
        fig.data[1].line.color, fig.data[1].line.dash, fig.data[1].marker.color = "#7d8f99", "dash", "#7d8f99"
    # the story of the day on the chart itself: the working-day band and the peak hour of the selected period
    fig.add_vrect(x0=6.5, x1=18.5, fillcolor=P.BLUE, opacity=0.06, line_width=0, layer="below",
                  annotation_text="working day 07:00-19:00", annotation_position="bottom right",
                  annotation_font=dict(size=10, color=P.INK_2))
    if a.height and float(a["per_day"].max() or 0) > 0:
        pk = a.sort("per_day", descending=True).row(0, named=True)
        txt = f"peak {int(pk['hr']):02d}:00"
        if not same and b.height and float(b["per_day"].sum() or 0) > 0:
            r = float(a["per_day"].sum()) / float(b["per_day"].sum()) - 1
            txt += f"<br>whole day {r * 100:+.0f} % vs average"
        fig.add_annotation(x=pk["hr"], y=pk["per_day"], text=txt, showarrow=True, arrowhead=0, ax=30, ay=-12, xanchor="left", align="left",
                           font=dict(size=11, color=P.INK), bgcolor="rgba(255,255,255,0.85)")
    fig.update_xaxes(tickvals=[0, 3, 6, 9, 12, 15, 18, 21], ticktext=["00:00", "03:00", "06:00", "09:00", "12:00", "15:00", "18:00", "21:00"])
    fig.update_layout(legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font=dict(size=11)))
    return fig


@app.callback(Output("calendar", "figure"), Input("cal-metric", "value"), Input("window", "data"), Input("hours", "value"),
              Input("daytypes", "value"))
def calendar(metric, wd, hours, daytypes):
    s, e = parse_ts(wd["start"]), parse_ts(wd["end"])
    shape, anns = _cal_marks(s, e)
    if set(ctx.triggered_prop_ids) == {"window.data"}:     # only the window moved (Reset / tour change several inputs)
        p = Patch()
        p["layout"]["shapes"] = shape
        p["layout"]["annotations"] = anns
        return p
    dts = set(daytypes or DAY_TYPES)
    fade = set(STORE.days.filter(~pl.col("day_type").is_in(list(dts)) & (pl.col("day_type") != "no_data"))["day"].to_list()) \
        if dts != set(DAY_TYPES) else None
    fig = F.calendar_figure(STORE.hours, metric, tuple(hours or (0, 24)), fade)
    fig.update_layout(shapes=shape, annotations=anns)
    return fig


_GAP = []


def _cal_marks(s: datetime, e: datetime) -> tuple[list, list]:
    """Calendar marks: the longest run of days without data, named in its grey block, and the selected window framed in
    orange (thicker for a day or a week, which would be a hairline on 13 months) with its dates written above it."""
    if not _GAP:
        d = STORE.days.sort("day").with_columns((pl.col("day_type") == "no_data").alias("nd"))
        best, cur = (0, None, None), None
        for day, nd in zip(d["day"].to_list(), d["nd"].to_list()):
            cur = (cur[0] + 1, cur[1], day) if nd and cur else ((1, day, day) if nd else None)
            if cur and cur[0] > best[0]:
                best = cur
        _GAP.append(best)
    n, g0, g1 = _GAP[0]
    anns = []
    if n >= 7:
        mid = datetime.combine(g0, time()) + (datetime.combine(g1, time()) - datetime.combine(g0, time())) / 2
        anns.append(dict(x=mid, y=12, xref="x", yref="y", text=f"no data<br>{n} days<br>(logging outage)", showarrow=False,
                         font=dict(size=11, color=P.INK_2), align="center"))
    if (s, e) == (STORE.t0, STORE.t1):
        return [], anns
    short = e - s <= timedelta(days=7)
    last = e - timedelta(microseconds=1)
    label = f"{s:%a %d %b %Y}" if last.date() == s.date() else f"{s:%d %b %Y} - {last:%d %b %Y}"
    shape = [dict(type="rect", xref="x", yref="paper", x0=s - timedelta(hours=12), x1=e - timedelta(hours=12), y0=0, y1=1,
                  line=dict(color="#ffffff", width=5 if short else 3), fillcolor="rgba(0,0,0,0)"),
             dict(type="rect", xref="x", yref="paper", x0=s - timedelta(hours=12), x1=e - timedelta(hours=12), y0=0, y1=1,
                  line=dict(color=P.INK, width=2 if short else 1.2), fillcolor="rgba(0,0,0,0)")]
    anns.append(dict(x=s + (e - s) / 2 - timedelta(hours=12), y=1, xref="x", yref="paper", yanchor="top", text=label, showarrow=False,
                     font=dict(size=11, color=P.INK), bgcolor="rgba(255,255,255,0.95)", bordercolor=P.INK, borderwidth=1, borderpad=2))
    return shape, anns


# ============================================================================ compare
def movers(a: Window, parts: list[Window], k: int = 6) -> list[dict]:
    """The places that moved most between A and B: r6 cells (~36 km2) whose share of national drops changed significantly
    (same binomial test + BH-FDR as the change map, >= 30 drops in A or B), ranked by their excess drops."""
    if not parts or STORE.usable_days(a).len() == 0:
        return []
    j = change_frame(6, a, parts)
    if j.is_empty():
        return []
    na_tot, nb_tot = int(j["n"].sum()), int(j["n_b"].sum())
    if na_tot < 30 or nb_tot < 30:        # one side (almost) empty: no share to compare, every cell would look 'significant'
        return []
    # excess = drops in A minus what the cell's share of national drops in B predicts for A's national total
    j = j.filter(pl.col("significant") & (pl.max_horizontal("n", "n_b") >= 30)).with_columns(
        (pl.col("n") - pl.col("n_b") * (na_tot / nb_tot)).alias("excess")).with_columns(pl.col("excess").abs().alias("ax"))
    out = []
    for r in j.sort(["ax", "cell"], descending=[True, False]).head(k).iter_rows(named=True):
        out.append({"cell_s": h3.int_to_str(int(r["cell"])), "n": int(r["n"]), "n_b": int(r["n_b"]), "fold": float(2 ** r["log2_ratio"]),
                    "excess": float(r["excess"]), "place": panels.nearest_city(r["clat"], r["clon"])})
    return out


@app.callback(Output("compare-body", "children"), Input("window", "data"), Input("bpreset", "value"), Input("hours", "value"),
              Input("daytypes", "value"), Input("mob", "value"), Input("tabs", "value"))
def compare(wd, bpreset, hours, daytypes, mob, tab):
    if tab != "compare":                 # computed only when visible (it would otherwise run on every Play tick)
        return no_update
    a = window_of(wd, hours, daytypes, mob)
    parts, lab_b = window_b(bpreset, a)
    return panels.compare(STORE, a, parts, fmt_window(a), lab_b, movers(a, parts))


DRILL_ZOOM = 9.3        # the deepest zoom whose automatic hexagon size is r7


@app.callback(Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("tabs", "value", allow_duplicate=True),
              Output("player", "disabled", allow_duplicate=True),
              Input({"type": "drill-go", "index": ALL}, "n_clicks"), State("mapstate", "data"), prevent_initial_call=True)
def drill_go(clicks, ms):
    """Case card -> the r7 cell behind the change, on the forecast map: its ring, forecast, track record and suggested action."""
    trig = ctx.triggered_id
    if not isinstance(trig, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        return (no_update,) * 5
    lat, lon = h3.cell_to_latlng(trig["index"])
    ms = {**(ms or {}), "center": {"lat": lat, "lon": lon}, "zoom": DRILL_ZOOM, "fly": (ms or {}).get("fly", 0) + 1}
    return "forecast", ms, {"cell": trig["index"], "res": 7}, "inspect", True


@app.callback(Output("window", "data", allow_duplicate=True), Output("bpreset", "value", allow_duplicate=True),
              Output("player", "disabled", allow_duplicate=True),
              Input({"type": "cmp-go", "index": ALL}, "n_clicks"), prevent_initial_call=True)
def cmp_go(clicks):
    """Compare tab: a suggested comparison sets window A and period B in one click."""
    trig = ctx.triggered_id
    if not isinstance(trig, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        return (no_update,) * 3
    k = int(trig["index"])
    if k == 3:
        f = finding_record(1)
        s = datetime.fromisoformat(f["week"])
        a, b = (s, s + timedelta(days=7)), "prev"
    else:
        a, b = [(preset_range("ramadan23"), "all"), (preset_range("summer23"), "winter"), (preset_range("last4w"), "yoy")][k]
    return {"start": a[0].isoformat(), "end": a[1].isoformat()}, b, True


@app.callback(Output("view", "value", allow_duplicate=True), Output("mapstate", "data", allow_duplicate=True),
              Output("selected", "data", allow_duplicate=True), Output("player", "disabled", allow_duplicate=True),
              Input({"type": "mover-go", "index": ALL}, "n_clicks"), State("mapstate", "data"), prevent_initial_call=True)
def mover_go(clicks, ms):
    """Compare tab: fly to a place that moved, on the change map, and select it (the tab stays on the comparison)."""
    trig = ctx.triggered_id
    if not isinstance(trig, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        return (no_update,) * 4
    lat, lon = h3.cell_to_latlng(trig["index"])
    ms = {**(ms or {}), "center": {"lat": lat, "lon": lon}, "zoom": FLY_ZOOM[6], "fly": (ms or {}).get("fly", 0) + 1}
    return "change", ms, {"cell": trig["index"], "res": 6}, True


# ============================================================================ static tabs
@app.callback(Output("ai-body", "children"), Output("dq-body", "children"), Output("method-body", "children"), Input("tabs", "value"))
def static_tabs(tab):
    return panels.ai_panel(STORE), panels.dq_panel(STORE), panels.method_panel()


def warm_up() -> None:
    """Build the cached panels before the first visitor: the opening view then loads at its warm speed (~4 s, not ~8 s)."""
    import time as _t
    t = _t.time()
    for build in (panels.headlines, panels.ai_panel, panels.dq_panel, panels.national_trend):
        try:
            build(STORE)
        except Exception as e:  # noqa: BLE001 - a warm-up failure must never stop the server; the callback will report it
            print(f"warm-up: {build.__name__} failed: {e!r}")
    STORE.zones(STORE.full_window())
    try:                                             # the demo's case: its forensics and its r7 drill-down
        f = finding_record(1)
        if f:
            STORE.case_evidence(h3.str_to_int(f["cell_s"]), int(f["res"]), date.fromisoformat(f["prev"]))
            panels.drill_info(STORE, f)
    except Exception as e:  # noqa: BLE001
        print(f"warm-up: case #1 failed: {e!r}")
    print(f"warm-up done in {_t.time() - t:.1f} s")


def main() -> None:
    port = int(os.environ.get("PORT", "8050"))
    warm_up()
    app.run(host="127.0.0.1", port=port, debug=False)


if __name__ == "__main__":
    main()
