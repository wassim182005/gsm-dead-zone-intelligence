"""Static page structure."""
from __future__ import annotations

from dash import dcc, html

from .panels import DISC_FILTERS

MAP_VIEWS = [
    {"label": "Problem areas (how often × how long)", "value": "bivariate"},
    {"label": "How persistent (with confidence)", "value": "persistence"},
    {"label": "Type of problem area", "value": "typology"},
    {"label": "What the data can and cannot see", "value": "evidence"},
    {"label": "What changed vs another period", "value": "change"},
    {"label": "Getting worse or better over the year", "value": "trajectory"},
    {"label": "Forecast: next 7 days", "value": "forecast"},
    {"label": "Unusual data (quality check)", "value": "anomaly"},
    {"label": "Forecast check: predicted vs actual (Mar 2024)", "value": "backtest"},
    {"label": "How often only", "value": "frequency"},
    {"label": "How long only", "value": "duration"},
]

WINDOW_PRESETS = [
    {"label": "Whole history (Mar 2023 - Mar 2024)", "value": "all"},
    {"label": "Last 4 weeks of data", "value": "last4w"},
    {"label": "Ramadan 2023", "value": "ramadan23"},
    {"label": "Summer 2023 (Jun-Aug)", "value": "summer23"},
    {"label": "Winter 2023-24 (after outage)", "value": "winter"},
    {"label": "Dec 2023 (logging outage)", "value": "dec_outage"},
    {"label": "One working week (11-18 Feb 2024)", "value": "week"},
    {"label": "One day (Wed 14 Feb 2024)", "value": "day"},
    {"label": "One hour (14 Feb 2024 08:00)", "value": "hour"},
    {"label": "Custom period (picked on the timeline)", "value": "custom", "disabled": True},
]

COMPARE_PRESETS = [
    {"label": "Previous period of equal length", "value": "prev"},
    {"label": "Same weekdays 52 weeks earlier", "value": "yoy"},
    {"label": "Whole history (baseline)", "value": "all"},
    {"label": "Ramadan 2023", "value": "ramadan23"},
    {"label": "Summer 2023 (Jun-Aug)", "value": "summer23"},
    {"label": "Winter 2023-24", "value": "winter"},
]


def kpi(id_: str, label: str) -> html.Div:
    return html.Div(className="kpi", children=[html.Div(label, id=id_ + "-label", className="kpi-label"), html.Div("-", id=id_, className="kpi-value"),
                                                html.Div("", id=id_ + "-sub", className="kpi-sub")])


GRAPH_CFG = {"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d", "toImage"]}


def _time_insights(store) -> dict:
    """One data-driven sentence per time chart of the executive view (whole history, usable days only)."""
    import polars as pl
    d = store.days
    u = d.filter(pl.col("logging").is_in(["ok", "partial"]))
    m = {r["day_type"]: r["n"] for r in u.group_by("day_type").agg(pl.col("n").mean()).iter_rows(named=True)}
    b = u.sort("n", descending=True).row(0, named=True)
    gaps = d.height - u.height
    h = store.hours.filter(pl.col("day").is_in(u["day"].implode())).group_by("hr").agg(pl.col("started").sum()).sort("hr")
    tot = max(int(h["started"].sum()), 1)
    peak = int(h.sort("started", descending=True)["hr"][0])
    work = h.filter(pl.col("hr").is_between(7, 18))["started"].sum() / tot
    night = h.filter(pl.col("hr").is_between(0, 5))["started"].sum() / tot
    return {
        "history": (f"A working day averages {m.get('workday', 0):,.0f} weak-signal events, a Friday-Saturday {m.get('weekend', 0):,.0f} "
                    f"and a public holiday {m.get('holiday_like', 0):,.0f}: the problems follow the fleet's activity. Busiest day: "
                    f"{b['day']:%a %d %b %Y} ({b['n']:,}). Hatched = {gaps} days without data, never 'no problem'."),
        "zoom": ("Pick a day on the strip under the map or in the calendar to see it hour by hour; at 12 hours or less, every single "
                 "event appears as its own bar, from the moment the signal is lost to the moment it comes back."),
        "rhythm": (f"{work * 100:.0f} % of events happen between 07:00 and 19:00, when vehicles are on the road; the peak is at "
                   f"{peak:02d}:00 and nights are almost empty ({night * 100:.1f} %). Pick a day or a period: it is drawn in blue against the 13-month average (grey dashed line)."),
        "calendar": ("One column per day, one row per hour: the dark band is the working day, the pale stripes are Fridays and "
                     "Saturdays, the grey blocks are days without data. Click any day to open it everywhere."),
    }


def _fleet_bias(store):
    import polars as pl
    from . import figures as F
    u = store.days.filter(pl.col("logging").is_in(["ok", "partial"]))
    m = {r["day_type"]: r for r in u.group_by("day_type").agg(pl.col("n").mean(), pl.col("events_per_active_cell").mean()).iter_rows(named=True)}
    w = m.get("workday")
    if not w:
        return None, ""
    rows = [{"label": lab, "raw": m[k]["n"] / w["n"] * 100, "norm": m[k]["events_per_active_cell"] / w["events_per_active_cell"] * 100}
            for k, lab in (("workday", "Working day (Sun-Thu)"), ("weekend", "Friday-Saturday"), ("holiday_like", "Public holiday")) if k in m]
    we = m.get("weekend")
    raw_x = w["n"] / we["n"] if we else 0
    norm_x = w["events_per_active_cell"] / we["events_per_active_cell"] if we else 0
    text = (f"A working day logs {raw_x:.1f}× more weak-signal events than a Friday or Saturday. Count them per active area instead "
            f"(areas with at least one event that day, the closest proxy for where the fleet went) and the gap shrinks to {norm_x:.1f}×: "
            "much of the difference is how much of the country the fleet covered, not network quality. Only events are recorded, so "
            "a blank or quiet area is never proof of good coverage.")
    return F.fleet_bias_figure(rows), text


def build(store) -> html.Div:
    INS = _time_insights(store)
    BIAS_FIG, BIAS_TXT = _fleet_bias(store)
    total = int(store.days["n"].sum() or 0)
    page = html.Div(id="page", className="page", children=[
        dcc.Store(id="window", data={"start": store.t0.isoformat(), "end": store.t1.isoformat()}),
        dcc.Store(id="mapstate", data={"zoom": 4.6, "center": {"lat": 31.0, "lon": 2.6}}),
        dcc.Store(id="selected", data=None),
        dcc.Store(id="tour-scroll", data=None),
        dcc.Store(id="gl", data=True),                  # False: no WebGL 2 here, the map is drawn as SVG
        dcc.Store(id="xmode", data=True),              # the executive view is on (keys.js keeps it in step with the body class)
        dcc.Store(id="seg", data=None),                 # one isolated drop (start -> end) of the selected cell
        dcc.Store(id="finding", data=None),             # the discovery being investigated
        dcc.Store(id="bivsel", data=None),              # bivariate class isolated from the legend (0-8)
        dcc.Store(id="tour", data=None),                # guided demo: current step (None = closed)
        dcc.Store(id="fitmap", data=0),
        dcc.Download(id="zones-csv"), dcc.Download(id="case-md"), dcc.Download(id="rise-csv"),                 # bump to re-fit the map to Algeria in the real map size
        dcc.Store(id="windowb", data=None),
        dcc.Store(id="drawn", data=None),
        dcc.Interval(id="player", interval=3000, disabled=True),       # 3 s a step: the map (~1.2 s to draw) stays on screen
        html.A("Skip to the three questions", href="#inspector", className="skip"),
        # --- slim product header: brand, the seven KPIs, the window
        html.Header(className="top", children=[
            html.Img(src="data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 36'><polygon points='10,1 19,6 19,16 10,21 1,16 1,6' fill='%232a73c6'/><polygon points='30,1 39,6 39,16 30,21 21,16 21,6' fill='%23dc6b24'/><polygon points='20,15 29,20 29,30 20,35 11,30 11,20' fill='%23ffffff' fill-opacity='0.95'/><polygon points='20,17.5 27,21.5 27,29 20,33 13,29 13,21.5' fill='%2327341e'/></svg>", className="brand-mark", alt=""),
            html.Div(className="brand", children=[
                html.H1("GSM Dead-Zone Intelligence", className="brand-t"),
                html.Div(f"{total / 1e6:.1f} million weak-signal events across Algeria, March 2023 to March 2024", className="brand-s"),
            ]),
            html.Div(className="kpis", children=[
                kpi("k-n", "Weak-signal events"), kpi("k-perday", "Per day"), kpi("k-outage", "Hours of weak signal"),
                kpi("k-dur", "Average event"), kpi("k-mob", "On the move / parked"), kpi("k-cov", "Days with data"),
                kpi("k-jump", "GPS errors (flagged)"),
            ]),
            html.Div(className="window-label", id="window-label"),
            html.Div(className="exec-head", children=[
                html.Div("Where the mobile signal fails, how serious it is, and what to do next", className="exec-tagline"),
                html.Button("▶ The story in 5 steps", id="story-open", className="btn exec-story"),
                html.Button("⇄ Explore the full data", id="explore", className="btn exec-explore",
                            title="Switch between this executive view and the complete analytical dashboard"),
            ]),
        ]),
        # --- one control row: time navigation first
        html.Div(className="timebar", children=[
        html.Div(className="controls", children=[
            html.Div(className="ctl", children=[html.Label("Time window"), html.Div(className="timebox", children=[
                html.Button("◀", id="step-prev", className="btn small step", title="Previous period of the same length", **{"aria-label": "Previous period"}),
                dcc.Dropdown(id="preset", options=WINDOW_PRESETS, value="all", clearable=False, searchable=False,
                             maxHeight=330, className="preset-dd"),
                html.Button("▶", id="step-next", className="btn small step", title="Next period of the same length", **{"aria-label": "Next period"}),
                html.Button("⤢", id="zoom-out", className="btn small step", title="Zoom out: hour → day → week → month → whole history", **{"aria-label": "Zoom out in time"}),
                html.Button("▶ Play", id="play", className="btn small play", title="Animate every linked view: week by week over the 13 months, "
                                                                          "or hour by hour / day by day when the window is an hour or a day"),
            ])]),
            html.Div(className="ctl", children=[html.Label("Filters"), html.Details(className="pop flt", id="flt", children=[
                html.Summary(id="flt-sum", className="pop-sum", children="⚙ All hours · all days · moving + stationary"),
                html.Div(className="pop-body", children=[
                    html.Div(className="ctl wide", children=[html.Label("Hour of day"), dcc.RangeSlider(id="hours", min=0, max=24, step=1, value=[0, 24],
                                                                                                         marks={0: "0h", 6: "6h", 12: "12h", 18: "18h", 24: "24h"}, allow_direct_input=False)]),
                    html.Div(className="ctl", children=[html.Label("Day types"), dcc.Checklist(id="daytypes", inline=True, value=["workday", "weekend", "holiday_like"],
                                                                                                options=[{"label": " Workdays", "value": "workday"}, {"label": " Fri-Sat", "value": "weekend"},
                                                                                                         {"label": " Holiday-like", "value": "holiday_like"}])]),
                    html.Div(className="ctl", children=[html.Label("Drop type"), dcc.RadioItems(id="mob", inline=True, value="all",
                                                                                                 options=[{"label": " All", "value": "all"}, {"label": " Stationary", "value": "stationary"},
                                                                                                          {"label": " Moving", "value": "mobile"}])]),
                ])])]),
            html.Button("🎬 Tour", id="tour-open", className="btn tour-btn", title="A guided 8-step demonstration. Keys: T tour (← → steps, Esc closes) · Space play/pause · ← → previous/next period · Z zoom out · R reset"),
            html.Button("Reset", id="reset", className="btn"),
        ]),
        # the masthead's signal trace: the whole 13-month log, one bar per day, the period shown lit; click a day / drag a period
        html.Div(className="ribbon", children=[
            html.Div(className="rb-k", children=[html.B("13 months, day by day"), html.Span("Click a day or drag across a period")]),
            dcc.Graph(id="ribbon", className="rb-g", config={"displayModeBar": False, "doubleClick": False}),
            html.A("See the time story", href="#hist", className="rb-go", title="Jump to the history, the hourly zoom, the daily rhythm and the calendar"),
        ]),
        ]),
        html.Div(className="bias-strip", children=[
            html.Span("i", className="bias-i"), html.B("What the data records: "),
            "weak-signal events (signal below 30 %) from a vehicle fleet. ", html.B("Blank = no data"), ", never good coverage · ",
            html.B("hatched = days without data"), " · figures are per day with data.",
        ]),
        # guided tour: an in-flow bar under the controls - it pushes the page down, it never covers the evidence
        html.Div(id="tour-box", className="tour", style={"display": "none"}, children=[
            html.Div(id="tour-text", className="tour-body"),
            html.Div(className="tour-nav", children=[
                html.Button("◀ Back", id="tour-prev", className="btn small"),
                html.Button("Next ▶", id="tour-next", className="btn small tour-next"),
                html.Button("✕ Close", id="tour-close", className="btn small"),
            ]),
        ]),
        # --- the map dominates; the history brush sits right under it, on the first screen
        html.Div(className="main", children=[
            html.Div(className="leftcol", children=[
                html.Div(className="card map-card", children=[
                    html.Div(className="map-toolbar", children=[
                        html.Div("Where the signal fails", className="plate-t"),
                        dcc.Dropdown(id="view", options=MAP_VIEWS, value="bivariate", clearable=False, searchable=False, className="view-dd",
                                     maxHeight=360),
                        html.Button("Clear selection", id="clear", className="btn small"),
                        html.Button("⛶ Present", id="present", className="btn small present-btn",
                                    title="Presentation mode for a projector: larger type, stronger contrast, small print hidden (key P)"),
                        html.Details(className="pop mapopt", children=[
                            html.Summary("⚙ Map options", className="pop-sum"),
                            html.Div(className="pop-body pop-right", children=[
                                dcc.Dropdown(id="resmode", clearable=False, searchable=False, value="auto", className="res-dd",
                                             options=[{"label": "Hex size: auto by zoom", "value": "auto"}] + [{"label": f"H3 r{r} (~{a})", "value": str(r)} for r, a in
                                                                                                                [(4, "1,770 km2"), (5, "250 km2"), (6, "36 km2"), (7, "5 km2"), (8, "0.7 km2")]]),
                                dcc.RadioItems(id="basemap", value="streets", inline=True, className="basemap",
                                               options=[{"label": " Streets", "value": "streets"}, {"label": " Offline", "value": "none"}]),
                                html.Button("👁 Normal vision", id="cvd", className="btn small cvd-btn",
                                            title="Preview the whole dashboard as seen with deuteranopia, protanopia or tritanopia "
                                                  "(Machado et al. 2009 simulation): the colour classes must stay distinct"),
                            ])]),
                    ]),
                    # the viewport-relative height lives on a wrapper: a responsive dcc.Graph forces its own height to 100 %
                    html.Div(className="map-graph", children=dcc.Graph(id="map", config={**GRAPH_CFG, "scrollZoom": True, "responsive": True},
                                                                         style={"height": "100%"})),
                    html.Div(id="map-caption", className="caption"),
                ]),
                html.Div(className="card hist-card", id="hist", children=[
                    html.H2(className="exec-title", children="When does the signal fail? 13 months, day by day"),
                    html.P(INS["history"], id="ins-history", className="exec-insight"),
                    html.Div(className="row-head", children=[
                        html.H3("History · brush to set the window (every view follows)"),
                        dcc.RadioItems(id="ov-metric", value="n", inline=True, className="seg",
                                       options=[{"label": " Events", "value": "n"}, {"label": " Outage hours", "value": "outage_h"},
                                                {"label": " Mean duration", "value": "dur"}, {"label": " Per active cell", "value": "per_cell"}]),
                    ]),
                    dcc.Graph(id="overview", config=GRAPH_CFG),
                ]),
                html.Div(className="card bias-card", id="bias", children=[
                    html.H2("Fewer events at weekends: better signal, or fewer vehicles?", className="exec-title"),
                    html.P(BIAS_TXT, className="exec-insight"),
                    dcc.Graph(id="bias-chart", figure=BIAS_FIG, config={"displayModeBar": False}),
                ]) if BIAS_FIG is not None else html.Div(),
            ]),
            html.Div(className="card side", children=[
                html.Div(id="legend", className="legend"),
                dcc.Tabs(id="tabs", value="inspect", className="tabs", children=[
                    dcc.Tab(label="Summary", value="inspect", children=html.Div(id="inspector", className="tabbody")),
                    dcc.Tab(label="What changed", value="discover", children=html.Div(className="tabbody", children=[
                        dcc.RadioItems(id="disc-filter", options=DISC_FILTERS, value="all", inline=True, className="seg"),
                        html.Div(id="discover-body"),
                    ])),
                    dcc.Tab(label="Compare", value="compare", children=html.Div(className="tabbody", children=[
                        html.Label("Period B (A = the current window)"),
                        dcc.Dropdown(id="bpreset", options=COMPARE_PRESETS, value="prev", clearable=False, searchable=False),
                        html.Div(id="compare-body"),
                    ])),
                    dcc.Tab(label="Forecast", value="ai", children=html.Div(id="ai-body", className="tabbody")),
                    dcc.Tab(label="Data reliability", value="dq", children=html.Div(id="dq-body", className="tabbody")),
                    dcc.Tab(label="How it works", value="method", children=html.Div(id="method-body", className="tabbody")),
                ]),
            ]),
        ]),
        html.Div(className="row2", children=[
            html.Div(className="card", children=[
                html.H2(className="exec-title", children="Zoom in: hour by hour, down to each event"),
                html.P(INS["zoom"], id="ins-zoom", className="exec-insight"),
                html.Div(className="row-head", children=[
                    html.H3("Zoom · hours to single drops (split at hour & midnight)"),
                    dcc.RadioItems(id="zoom-metric", value="outage", inline=True, className="seg",
                                   options=[{"label": " Outage-min", "value": "outage"}, {"label": " Started", "value": "started"}, {"label": " Active", "value": "active"}]),
                ]),
                dcc.Loading(type="dot", delay_show=400, children=dcc.Graph(id="zoom", config=GRAPH_CFG)),
            ]),
            html.Div(className="card", children=[
                html.H2(className="exec-title", children="What time of day?"),
                html.P(INS["rhythm"], id="ins-rhythm", className="exec-insight"),
                html.Div(className="row-head", children=[
                    html.H3("Daily rhythm"),
                    dcc.RadioItems(id="rhythm-mode", value="window", inline=True, className="seg",
                                   options=[{"label": " Window vs history", "value": "window"},
                                            {"label": " By month (small multiples)", "value": "month"}]),
                ]),
                dcc.Graph(id="profile-hour", config=GRAPH_CFG),
            ]),
        ]),
        html.Div(className="card cal-card", children=[
            html.H2(className="exec-title", children="Every hour of the year at a glance"),
            html.P(INS["calendar"], id="ins-cal", className="exec-insight"),
            html.Div(className="row-head", children=[
                html.H3("Calendar: every hour of the 13-month log (click a day to open it)"),
                dcc.RadioItems(id="cal-metric", value="outage", inline=True, className="seg",
                               options=[{"label": " Outage-min", "value": "outage"}, {"label": " Started", "value": "started"}]),
            ]),
            dcc.Graph(id="calendar", config=GRAPH_CFG),
        ]),
        html.Footer("HAICK 2026, Spatio-Temporal GSM Visualization. Hexagons: Uber H3 (Apache-2.0). Basemap © OpenStreetMap contributors, © CARTO."),
    ])
    # colour-vision preview: Machado et al. (2009) simulation matrices as SVG filters (applied in linear RGB)
    cvd = dcc.Markdown(CVD_SVG, dangerously_allow_html=True, className="cvd-defs")
    return html.Div([page,
                     cvd])


CVD_SVG = """<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
<filter id="cvd-deuteranopia"><feColorMatrix type="matrix" values="0.367322 0.860646 -0.227968 0 0 0.280085 0.672501 0.047413 0 0 -0.011820 0.042940 0.968881 0 0 0 0 0 1 0"/></filter>
<filter id="cvd-protanopia"><feColorMatrix type="matrix" values="0.152286 1.052583 -0.204868 0 0 0.114503 0.786281 0.099216 0 0 -0.003882 -0.048116 1.051998 0 0 0 0 0 1 0"/></filter>
<filter id="cvd-tritanopia"><feColorMatrix type="matrix" values="1.255528 -0.076749 -0.178779 0 0 -0.078411 0.930809 0.147602 0 0 0.004733 0.691367 0.303900 0 0 0 0 0 1 0"/></filter>
</defs></svg>"""
CVD_MODES = ["normal", "deuteranopia", "protanopia", "tritanopia"]
