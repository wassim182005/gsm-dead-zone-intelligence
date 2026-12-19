"""Figure builders (pure functions: data in, plotly figure out)."""
from __future__ import annotations

from datetime import datetime, timedelta

import math

import h3
import numpy as np
import plotly.graph_objects as go
import polars as pl

from gsm.classify import EVIDENCE, EVIDENCE_LABEL, TYPOLOGY, TYPOLOGY_LABEL
from gsm.insights import TRAJECTORY_LABEL

from . import palette as P
from .data import geojson

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def base_layout(fig: go.Figure, height: int, **kw) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=48, r=12, t=28, b=28), paper_bgcolor=P.SURFACE, plot_bgcolor=P.SURFACE,
        font=dict(family=P.FONT, size=13, color=P.INK), hoverlabel=dict(font=dict(family=P.FONT, size=13)),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font=dict(color=P.INK_2)),
        **kw,
    )
    fig.update_xaxes(showgrid=False, linecolor=P.AXIS, tickfont=dict(color=P.INK_2), ticks="outside", tickcolor=P.AXIS)
    fig.update_yaxes(gridcolor=P.GRID, zeroline=False, linecolor=P.AXIS, tickfont=dict(color=P.INK_2))
    return fig


def empty_figure(msg: str, height: int = 200) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False, font=dict(color=P.INK_2, size=13), xref="paper", yref="paper", x=0.5, y=0.5)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return base_layout(fig, height)


# ============================================================================ map encodings
def _quantile_breaks(x: np.ndarray, k: int) -> list[float]:
    x = x[np.isfinite(x)]
    if x.size == 0:
        return [0.0] * (k - 1)
    qs = np.quantile(x, [i / k for i in range(1, k)])
    return [float(q) for q in qs]


def _cls(x: np.ndarray, breaks: list[float]) -> np.ndarray:
    return np.searchsorted(np.asarray(breaks), x, side="right")


def encode(df: pl.DataFrame, view: str, ref: pl.DataFrame | None = None) -> tuple[np.ndarray, list[str], dict]:
    """Return (code per cell, colour per code, legend spec) for a map view.

    `ref` is the full (un-culled) table so class breaks do not jump while panning.
    """
    ref = df if ref is None else ref
    # the forecast view fades by the width of its own interval; every other view by the cell's evidence
    unc = (df["unc_fc"] if view == "forecast" and "unc_fc" in df.columns else df["unc"]).to_numpy()
    if view == "bivariate":
        ok = ref.filter(pl.col("unc") < 2)
        xb = _quantile_breaks(np.log10(ok["rate"].to_numpy() + 1e-9), 3)
        yb = _quantile_breaks(ok["dur_mean"].to_numpy(), 3)
        x = _cls(np.log10(df["rate"].to_numpy() + 1e-9), xb)
        y = _cls(df["dur_mean"].fill_null(0).to_numpy(), yb)
        code = np.where(unc >= 2, 9, y * 3 + x)
        colors = [c for row in P.BIVARIATE for c in row] + [P.SPARSE]
        legend = {"type": "bivariate", "x_breaks": [10 ** b for b in xb], "y_breaks": yb}
        return code, colors, legend
    if view in ("frequency", "duration", "persistence", "forecast"):
        col = {"frequency": "rate", "duration": "dur_mean", "persistence": "persist", "forecast": "pred"}[view]
        ramp = P.VSUP_ORANGE if view in ("duration", "forecast") else P.VSUP_BLUE
        v = df[col].fill_null(0).to_numpy().astype(float)
        if view == "persistence":
            b4 = [0.05, 0.25, 0.60]
        else:
            vals = ref.filter(pl.col("unc") < 2)[col].fill_null(0).to_numpy().astype(float)
            b4 = _quantile_breaks(np.log10(vals + 1e-9), 4) if view != "duration" else _quantile_breaks(vals, 4)
            b4 = [10 ** b for b in b4] if view != "duration" else b4
        c4 = _cls(v, b4)                              # 0..3 at full certainty
        c2 = (c4 >= 2).astype(int)                    # 2 classes when uncertain
        code = np.where(unc == 0, c4, np.where(unc == 1, 4 + c2, 6))
        colors = ramp[0] + ramp[1] + ramp[2]
        legend = {"type": "vsup", "breaks": b4, "view": view, "colors": ramp}
        return code, colors, legend
    if view == "typology":
        idx = {k: i for i, k in enumerate(TYPOLOGY)}
        code = np.array([idx[t] for t in df["typology"].to_list()])
        colors = [P.TYPOLOGY_COLORS[k] for k in TYPOLOGY]
        return code, colors, {"type": "cat", "items": [(P.TYPOLOGY_COLORS[k], TYPOLOGY_LABEL[k]) for k in TYPOLOGY]}
    if view == "evidence":
        idx = {k: i for i, k in enumerate(EVIDENCE)}
        code = np.array([idx[t] for t in df["evidence"].to_list()])
        colors = [P.EVIDENCE_COLORS[k] for k in EVIDENCE]
        return code, colors, {"type": "cat", "items": [(P.EVIDENCE_COLORS[k], EVIDENCE_LABEL[k]) for k in EVIDENCE]}
    if view == "change":
        lr = df["log2_ratio"].fill_null(0).to_numpy()
        sig = df["significant"].fill_null(False).to_numpy()
        c = np.digitize(lr, [-1.0, -0.32, 0.32, 1.0])  # halved / -20 % / +25 % / doubled
        code = np.where(sig, c, 2)
        return code, P.DIVERGING, {"type": "diverging"}
    if view == "backtest":                          # where the actual week fell against the 80 % interval
        a, lo, hi = (df[c].to_numpy().astype(float) for c in ("actual", "lo", "hi"))
        code = np.select([a < lo / 1.5, a < lo, a <= hi, a <= hi * 1.5], [0, 1, 2, 3], 4)
        return code, P.DIVERGING, {"type": "backtest"}
    if view == "trajectory":
        cats = ["persistent", "emerging", "fading", "recurring", "sporadic", "never"]
        idx = {k: i for i, k in enumerate(cats)}
        code = np.array([idx[t] for t in df["trajectory"].to_list()])
        labels = {**TRAJECTORY_LABEL, "never": "Observed, never in a monthly top 10 %"}
        return code, [P.TRAJECTORY_COLORS[k] for k in cats], {"type": "cat", "items": [(P.TRAJECTORY_COLORS[k], labels[k]) for k in cats]}
    if view == "anomaly":
        v = df["anom_share"].fill_null(0).to_numpy()
        b = [0.01, 0.03, 0.08, 0.15]
        code = np.where(unc >= 2, 5, _cls(v, b))
        return code, P.SEQ_VIOLET + [P.SPARSE], {"type": "seq", "breaks": b, "colors": P.SEQ_VIOLET, "label": "share of events scored anomalous"}
    raise ValueError(view)


def map_figure(df: pl.DataFrame, ref: pl.DataFrame, view: str, res: int, center: dict, zoom: float,
               basemap: str, selected: int | None, segs: pl.DataFrame | None,
               jumps: pl.DataFrame | None = None, seg: dict | None = None, uirev: str = "map",
               isolate: int | None = None, gl: bool = True) -> tuple[go.Figure, dict]:
    fig = go.Figure()
    svg = None
    legend: dict = {"type": "none"}
    if df.height:
        code, colors, legend = encode(df, view, ref)
        if view == "bivariate":
            legend["counts"] = np.bincount(code, minlength=10).tolist()
            if isolate is not None:                 # legend click: one class in colour, every other cell faded
                legend["isolate"] = int(isolate)
                colors = colors + ["#efefef"]
                code = np.where(code == isolate, code, len(colors) - 1)
        ids = [h3.int_to_str(int(c)) for c in df["cell"].to_list()]
        dm = df["dur_mean"].fill_null(0).to_numpy() / 60
        cd = list(zip(
            ids, df["n"].to_list(), np.round(df["rate"].to_numpy(), 3).tolist(), np.round(df["rate_lo"].to_numpy(), 3).tolist(),
            np.round(df["rate_hi"].to_numpy(), 3).tolist(), np.round(dm, 2).tolist(),
            np.round(df["persist"].to_numpy() * 100, 1).tolist(), np.round(df["sh_stat"].to_numpy() * 100, 1).tolist(),
            np.round(df["sh_brief"].to_numpy() * 100, 1).tolist(), df["n_rec"].to_list(), df["n_path"].to_list(),
            [EVIDENCE_LABEL[e] for e in df["evidence"].to_list()],
            [TYPOLOGY_LABEL[t] for t in df["typology"].to_list()],
            [("reliable (n >= 30)", "uncertain (5-29 events)", "sparse (< 5 events)")[u] for u in df["unc"].to_list()],
            df["extra"].to_list() if "extra" in df.columns else [""] * df.height,
        ))
        if not gl:
            svg = (df, code, colors, cd, view)
        else:
          fig.add_trace(go.Choroplethmap(
            geojson=geojson(df["cell"].to_list()), locations=ids, z=[int(v) for v in code], featureidkey="id",
            colorscale=P.discrete_scale(colors), zmin=-0.5, zmax=len(colors) - 0.5, showscale=False,
            # uncertainty is part of the picture: in the bivariate view, cells with 5-29 drops are drawn faded
            marker=dict(opacity=(np.where(df["unc"].to_numpy() == 0, 0.9, 0.45).tolist() if view == "bivariate" else 0.86),
                        line=dict(width=0.4, color="rgba(255,255,255,0.7)")),
            customdata=cd,
            hovertemplate=(
                "<b>H3 r%d · %%{customdata[0]}</b><br>"
                "Drops (< 30 %%): %%{customdata[1]:,} · %%{customdata[2]:.2f}/usable day "
                "(90 %% CI %%{customdata[3]:.2f}-%%{customdata[4]:.2f})<br>"
                "Mean drop: %%{customdata[5]:.1f} min · degraded on %%{customdata[6]:.0f}%% of usable days<br>"
                "Stationary %%{customdata[7]:.0f}%% · brief mobile %%{customdata[8]:.0f}%%<br>"
                "Recoveries ending here: %%{customdata[9]:,} · crossed while degraded: %%{customdata[10]:,}<br>"
                "<i>%%{customdata[11]}</i><br><i>%%{customdata[12]}</i><br>Evidence: %%{customdata[13]}%%{customdata[14]}<extra></extra>"
            ) % res,
            name="cells",
        ))
    if not gl:
        return map_figure_svg(svg, res, center, zoom, selected, uirev), legend
    if not df.height:                               # keep a map (basemap + overlays) even when nothing is drawn
        fig.add_trace(go.Scattermap(lat=[], lon=[], mode="markers", showlegend=False, hoverinfo="skip"))
    if selected is not None:
        sid = h3.int_to_str(int(selected))
        for width, color in ((7, "#ffffff"), (3.5, P.INK)):      # white halo under an ink outline: visible on any fill
            fig.add_trace(go.Choroplethmap(
                geojson=geojson([selected]), locations=[sid], z=[0], featureidkey="id",
                colorscale=[[0, "rgba(0,0,0,0)"], [1, "rgba(0,0,0,0)"]], showscale=False,
                marker=dict(line=dict(width=width, color=color)), hoverinfo="skip", name="selected", showlegend=False))
    has_segs = segs is not None and bool(segs.height or (jumps is not None and jumps.height))
    if has_segs:
        _add_segments(fig, segs, jumps, seg)
    style = {"streets": "carto-positron", "none": "white-bg"}.get(basemap, "carto-positron")
    fig.update_layout(
        map=dict(style=style, center=center, zoom=zoom),
        margin=dict(l=0, r=0, t=0, b=0), uirevision=uirev, showlegend=has_segs,
        legend=dict(x=0.01, y=0.99, bgcolor="rgba(255,255,255,0.85)", font=dict(size=11)),
        font=dict(family=P.FONT), hoverlabel=dict(font=dict(family=P.FONT, size=12), bgcolor="white"),
        paper_bgcolor=P.SURFACE,
    )
    return fig, legend


MAP_HOVER_SVG = ("<b>%{customdata[0]}</b><br>Drops (< 30 %%): %{customdata[1]:,} · %{customdata[2]:.2f}/usable day<br>"
                 "Mean drop: %{customdata[5]:.1f} min · degraded on %{customdata[6]:.0f}%% of usable days<br>"
                 "<i>%{customdata[12]}</i><extra></extra>").replace("%%", "%")


def map_figure_svg(svg, res: int, center: dict, zoom: float, selected: int | None, uirev: str) -> go.Figure:
    """The same hexagons, colours, hover and click drawn as plain SVG: for a browser or projector PC without WebGL 2
    (the interactive map then stays blank). No basemap, so it also works offline; a few city names give the bearings."""
    from gsm.zones import CITIES
    fig = go.Figure()
    lat0, lon0 = float(center.get("lat", 31.0)), float(center.get("lon", 2.6))
    k = math.cos(math.radians(lat0))
    half = 0.5 * 980 * 360 / (512 * 2 ** float(zoom))          # half the width of a ~980 px map, in degrees of longitude
    if svg is not None:
        df, code, colors, cd, view = svg
        unc = df["unc"].to_numpy()
        cells = df["cell"].to_list()
        groups: dict = {}
        for i, c in enumerate(cells):
            groups.setdefault((int(code[i]), bool(unc[i] == 0) or view != "bivariate"), []).append(c)
        for (cls, solid), cl in sorted(groups.items()):
            xs, ys = [], []
            for c in cl:
                b = h3.cell_to_boundary(h3.int_to_str(int(c)))
                ys += [p[0] for p in b] + [b[0][0], None]
                xs += [p[1] for p in b] + [b[0][1], None]
            fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", fill="toself", fillcolor=colors[cls], opacity=0.92 if solid else 0.45,
                                     line=dict(width=0.5, color="rgba(255,255,255,0.85)"), hoverinfo="skip", showlegend=False))
        fig.add_trace(go.Scatter(x=df["clon"].to_list(), y=df["clat"].to_list(), mode="markers", showlegend=False,
                                 marker=dict(size=10, opacity=0), customdata=cd, hovertemplate=MAP_HOVER_SVG, name="cells"))
    if selected is not None:
        b = h3.cell_to_boundary(h3.int_to_str(int(selected)))
        for width, color in ((6, "#ffffff"), (3, P.INK)):
            fig.add_trace(go.Scatter(x=[p[1] for p in b] + [b[0][1]], y=[p[0] for p in b] + [b[0][0]], mode="lines",
                                     line=dict(width=width, color=color), hoverinfo="skip", showlegend=False))
    major = {"Algiers", "Oran", "Constantine", "Annaba", "Setif", "Sétif", "Batna", "Bechar", "Béchar", "Ouargla", "Ghardaia",
             "Ghardaïa", "Tamanrasset", "Adrar", "In Salah", "Biskra", "Tlemcen"}
    pool = [c for c in CITIES if c[0] in major] if zoom < 7 else list(CITIES)     # bearings, not clutter, at national scale
    cx = [c for c in pool if abs(c[2] - lon0) < half * 1.1 and abs(c[1] - lat0) < half * 0.75]
    fig.add_trace(go.Scatter(x=[c[2] for c in cx], y=[c[1] for c in cx], mode="markers+text", text=[c[0] for c in cx],
                             textposition="top center", textfont=dict(size=11, color=P.INK_2), hoverinfo="skip", showlegend=False,
                             marker=dict(size=4, color=P.INK_2)))
    fig.add_annotation(text="Simplified map: this browser cannot draw the interactive map (WebGL 2 unavailable). "
                            "Colours, hover and clicks work the same.", x=0.01, y=0.01, xref="paper", yref="paper",
                       xanchor="left", yanchor="bottom", showarrow=False, align="left", font=dict(size=11, color=P.INK),
                       bgcolor="rgba(255,255,255,0.9)", borderpad=4)
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0), uirevision=uirev, plot_bgcolor="#f3f6f7", paper_bgcolor=P.SURFACE,
                      dragmode="pan", font=dict(family=P.FONT), hoverlabel=dict(font=dict(family=P.FONT, size=12), bgcolor="white"),
                      xaxis=dict(visible=False, range=[lon0 - half, lon0 + half]),
                      yaxis=dict(visible=False, range=[lat0 - half * 0.62, lat0 + half * 0.62], scaleanchor="x", scaleratio=1 / k))
    return fig


# one record per drop, shared by the map hover, the click-to-isolate store and the inspector card
SEG_KEYS = ["kind", "start", "end", "dur_min", "dist_km", "kmh", "value", "flags", "slat", "slon", "elat", "elon", "note", "mob"]
SEG_HOVER = ("<b>%{customdata[1]} → %{customdata[2]}</b> · %{customdata[3]:.1f} min<br>"
             "moved %{customdata[4]:.2f} km · implied %{customdata[5]:,.0f} km/h · logged signal %{customdata[6]}<br>"
             "start %{customdata[8]:.4f}, %{customdata[9]:.4f} → end %{customdata[10]:.4f}, %{customdata[11]:.4f}"
             "%{customdata[12]}<br><i>click to isolate this drop</i><extra></extra>")


def seg_records(part: pl.DataFrame, note: str = "") -> list:
    dur = part.select(pl.coalesce(pl.col("dur_s").cast(pl.Float64), pl.col("dur_rep_s").cast(pl.Float64), pl.lit(0.0))).to_series().to_numpy() / 60

    def r(c: str, d: int) -> list:            # rounded floats, missing -> None (JSON has no NaN)
        return [None if v is None else round(float(v), d) for v in part[c].to_list()]
    return [list(x) for x in zip(
        ["seg"] * part.height, part["start"].dt.strftime("%a %d %b %Y %H:%M:%S").to_list(), part["end"].dt.strftime("%H:%M:%S").to_list(),
        np.round(dur, 1).tolist(), np.round(part["dist_m"].fill_null(0).to_numpy() / 1000, 2).tolist(), r("kmh", 0),
        part["value"].fill_null(0).cast(pl.Int32).to_list(), part["flags"].cast(pl.Int32).to_list(),
        r("slat", 5), r("slon", 5), r("elat", 5), r("elon", 5), [note] * part.height, part["mob"].cast(pl.Int32).to_list())]


def _lines(part: pl.DataFrame) -> tuple[list, list]:
    lon: list = [None] * (part.height * 3)
    lat: list = [None] * (part.height * 3)
    lon[0::3], lon[1::3] = part["slon"].round(5).to_list(), part["elon"].round(5).to_list()
    lat[0::3], lat[1::3] = part["slat"].round(5).to_list(), part["elat"].round(5).to_list()
    return lon, lat


def _add_segments(fig: go.Figure, segs: pl.DataFrame, jumps: pl.DataFrame | None = None, seg: dict | None = None) -> None:
    """Start->end segment of every drop in the selected cell; each start point is hoverable and click-to-isolate."""
    dim = 0.14 if seg else 1.0          # an isolated drop: everything else steps far back
    mob = segs.filter((pl.col("mob") == 2) & pl.col("slat").is_not_null() & pl.col("elat").is_not_null())
    for label, lo, hi, width, color in [("moving drop < 2 min", 0, 120, 1.5, "#b9abf3"),
                                        ("moving drop 2-10 min", 120, 600, 2.2, "#8a74ea"),
                                        ("moving drop > 10 min", 600, 10**9, 3.2, "#3f2aa0")]:
        part = mob.filter(pl.col("dur_s").fill_null(10**8).is_between(lo, hi, closed="left"))
        if part.height == 0:
            continue
        lon, lat = _lines(part)
        fig.add_trace(go.Scattermap(lon=lon, lat=lat, mode="lines", line=dict(width=width, color=color), opacity=dim,
                                    name=f"{label} ({part.height})", legendgroup=label, hoverinfo="skip"))
        fig.add_trace(go.Scattermap(lon=part["slon"].to_list(), lat=part["slat"].to_list(), mode="markers", opacity=dim,
                                    marker=dict(size=7, color=color), legendgroup=label, showlegend=False,
                                    customdata=seg_records(part), hovertemplate=SEG_HOVER))
    if mob.height:
        fig.add_trace(go.Scattermap(lon=mob["elon"].to_list(), lat=mob["elat"].to_list(), mode="markers", opacity=dim,
                                    marker=dict(size=6, color=P.INK), name="recovery point (end)",
                                    hovertemplate="signal back >= 30 % here<extra></extra>"))
    st = segs.filter((pl.col("mob") == 1) & pl.col("lat").is_not_null())
    if st.height:
        fig.add_trace(go.Scattermap(lon=st["lon"].to_list(), lat=st["lat"].to_list(), mode="markers", opacity=dim * 0.85,
                                    marker=dict(size=8, color=P.AQUA), name=f"stationary drop ({st.height})",
                                    customdata=seg_records(st, "<br>stationary: moved < 100 m"), hovertemplate=SEG_HOVER))
    if jumps is not None and jumps.height:
        lon, lat = _lines(jumps)
        fig.add_trace(go.Scattermap(lon=lon, lat=lat, mode="lines", line=dict(width=1.6, color=P.RED), opacity=dim,
                                    name=f"GPS jump: never on a hexagon ({jumps.height})", legendgroup="jump", hoverinfo="skip"))
        fig.add_trace(go.Scattermap(lon=jumps["slon"].to_list(), lat=jumps["slat"].to_list(), mode="markers", opacity=dim,
                                    marker=dict(size=7, color=P.RED), legendgroup="jump", showlegend=False,
                                    customdata=seg_records(jumps, "<br><b>GPS jump</b> (> 200 km/h over > 1 km): never placed on a hexagon; the drop still counts in national totals"),
                                    hovertemplate=SEG_HOVER))
    if seg:
        same = abs((seg["slat"] or 0) - (seg["elat"] or 0)) < 1e-6 and abs((seg["slon"] or 0) - (seg["elon"] or 0)) < 1e-6
        if not same and seg["elat"] is not None and seg["slat"] is not None:
            fig.add_trace(go.Scattermap(lon=[seg["slon"], seg["elon"]], lat=[seg["slat"], seg["elat"]], mode="lines",
                                        line=dict(width=5, color=P.INK), name="isolated drop: start → end", hoverinfo="skip"))
        if seg["elat"] is not None:
            fig.add_trace(go.Scattermap(lon=[seg["elon"]] * 2, lat=[seg["elat"]] * 2, mode="markers", showlegend=False,
                                        marker=dict(size=[17, 9], color=[P.INK, "#ffffff"]), hovertemplate="end: signal back<extra></extra>"))
        if seg["slat"] is not None:
            fig.add_trace(go.Scattermap(lon=[seg["slon"]], lat=[seg["slat"]], mode="markers", showlegend=False,
                                        marker=dict(size=14, color=P.INK), hovertemplate="start: signal lost<extra></extra>"))


# ============================================================================ time
def overview_figure(days: pl.DataFrame, metric: str, ramadan: list, incidents: pl.DataFrame | None = None,
                    fade: set | None = None, note: str | None = None, simple: bool = False) -> go.Figure:
    col, title, fmt = {
        "n": ("n", "Drop events per day", ",.0f"),
        "outage_h": ("outage_h", "Outage hours per day", ",.0f"),
        "dur": ("mean_dur_min", "Mean drop duration (min)", ".2f"),
        "per_cell": ("events_per_active_cell", "Events per active r7 cell (fleet-activity normalised)", ".2f"),
    }[metric]
    d = days.with_columns((pl.col("outage_h") * 60 / pl.col("n")).alias("mean_dur_min"), _noon("day"))
    fig = go.Figure()
    ymax = float(d.filter(pl.col("day_type") != "no_data")[col].max() or 1)
    for dt, name in [("workday", "Workday (Sun-Thu)"), ("weekend", "Weekend (Fri-Sat)"), ("holiday_like", "Holiday-like day")]:
        part = d.filter(pl.col("day_type") == dt)
        fig.add_trace(go.Bar(x=part["xc"], y=part[col], name=name + (" (filtered out)" if fade and dt in fade else ""),
                             marker=dict(color=P.DAYTYPE_COLORS[dt], line=dict(width=0), opacity=0.18 if fade and dt in fade else 1.0),
                             hovertemplate=f"%{{x|%a %d %b %Y}}<br>{title}: %{{y:{fmt}}}<extra>{name}</extra>"))
    nd = d.filter(pl.col("day_type") == "no_data")
    if nd.height:
        fig.add_trace(go.Bar(
            x=nd["xc"], y=[ymax] * nd.height, name="No data (missing file / outage)",
            marker=dict(color="rgba(0,0,0,0)", line=dict(width=0), pattern=dict(shape="/", fgcolor=P.NODATA, bgcolor="rgba(0,0,0,0)", size=6, solidity=0.35)),
            customdata=nd["logging"], hovertemplate="%{x|%a %d %b %Y}<br><b>NO DATA</b> (%{customdata}) - not zero outages<extra></extra>"))
    if incidents is not None and incidents.height and not simple:
        # screening aid, not proof: neutral ink markers, direction by shape; one legend entry for both shapes
        first = True
        for sign, sym, color, what in ((1, "triangle-up", P.INK, "more"), (-1, "triangle-down", P.INK_2, "fewer")):
            inc = incidents.filter(pl.col("z") * sign > 0).with_columns(_noon("date"))
            if inc.height:
                fig.add_trace(go.Scatter(x=inc["xc"], y=[ymax * 1.06] * inc.height, mode="markers",
                                         name="Unusual day: ▲ more / ▼ fewer drops than activity predicts",
                                         legendgroup="unusual", showlegend=first,
                                         marker=dict(symbol=sym, size=9, color=color, line=dict(width=1, color="white")),
                                         customdata=list(zip(inc["z"].to_list(), inc["expected"].to_list())),
                                         hovertemplate=f"%{{x|%a %d %b %Y}}<br><b>Unusual day: {what} drops than fleet activity predicts</b>"
                                                       "<br>robust z = %{customdata[0]:.1f} (flag: |z| > 3) · "
                                                       "expected ~%{customdata[1]:,.0f} drops<extra></extra>"))
                first = False
    for a, b in ramadan:
        fig.add_vrect(x0=a, x1=b + timedelta(days=1), fillcolor="#f2a600", opacity=0.08, line_width=0,
                      annotation_text="Ramadan", annotation_position="top left", annotation_font=dict(size=10, color=P.INK_2))
    # the GPS-jump week (Quality tab): 97 % of all jumps, from the collector's restart on 17 Dec to 24 Dec 2023
    if not simple:
        fig.add_vrect(x0=datetime(2023, 12, 17), x1=datetime(2023, 12, 25), fillcolor=P.RED, opacity=0.10, line_width=0,
                      annotation_text="GPS jumps", annotation_position="top right", annotation_font=dict(size=10, color=P.RED))
    base_layout(fig, 170, barmode="overlay", bargap=0.05)
    # compact right-aligned legend: it must clear the range buttons on the left at laptop widths
    fig.update_layout(margin=dict(l=52, r=12, t=30, b=10), dragmode="zoom", uirevision="overview",
                      legend=dict(font=dict(size=11, color=P.INK_2)))
    fig.update_yaxes(title=dict(text=title, font=dict(size=11, color=P.INK_2)))
    if note:                       # which filters this national chart follows, and which it cannot
        fig.add_annotation(text=note, x=0.005, y=0.97, xref="paper", yref="paper", xanchor="left", yanchor="top", showarrow=False,
                           align="left", font=dict(size=10.5, color=P.INK), bgcolor="rgba(255,255,255,0.85)", borderpad=3)
    fig.update_xaxes(
        rangeslider=dict(visible=not simple, thickness=0.12, bgcolor="#f3f3f3"),
        rangeselector=dict(buttons=[dict(count=1, label="1d", step="day", stepmode="backward"),
                                    dict(count=7, label="1w", step="day", stepmode="backward"),
                                    dict(count=1, label="1m", step="month", stepmode="backward"),
                                    dict(count=3, label="3m", step="month", stepmode="backward"),
                                    dict(step="all", label="All")],
                           font=dict(size=11), bgcolor="#f0f0f0", activecolor="#cce3fd", x=0, y=1.08),
        type="date",
    )
    return fig


def fleet_bias_figure(rows: list[dict]) -> go.Figure:
    """Event bias, shown: raw events per day and events per area the fleet drove through, both indexed to the working day.
    The gap that survives the normalisation is the network; the rest is fleet activity."""
    names = [r["label"] for r in rows]
    fig = go.Figure()
    for key, label, color in (("raw", "Weak-signal events per day", "#7d8f99"), ("norm", "Per active area (≥ 1 event that day)", "#102a35")):
        vals = [r[key] for r in rows]
        fig.add_trace(go.Bar(x=names, y=vals, name=label, marker=dict(color=color, line=dict(width=0)), text=[f"{v:.0f}" for v in vals],
                             textposition="outside", textfont=dict(size=13, color=P.INK), cliponaxis=False,
                             hovertemplate="%{x}: %{y:.0f} (working day = 100)<extra>" + label + "</extra>"))
    base_layout(fig, 250, barmode="group", bargap=0.35, bargroupgap=0.08)
    fig.update_layout(margin=dict(l=48, r=12, t=34, b=30), legend=dict(orientation="h", yanchor="bottom", y=1.04, xanchor="left", x=0,
                                                                         font=dict(size=12, color=P.INK)))
    fig.update_yaxes(title=dict(text="working day = 100", font=dict(size=11, color=P.INK_2)), range=[0, 118], dtick=25)
    return fig


def _noon(col: str) -> pl.Expr:
    """x position of a daily bar: noon, so the bar of day D spans exactly [D, D+1) on a time axis."""
    return (pl.col(col).cast(pl.Datetime("us")) + pl.duration(hours=12)).alias("xc")


def ribbon_figure(days: pl.DataFrame, start: datetime, end: datetime) -> go.Figure:
    """The whole 13-month log on the first screen, under the map: one bar per day, the window in ink, no-data days
    hatched. Click a day to open it, drag across to pick a period (every view follows)."""
    d = days.select("day", "n", "day_type", "logging").with_columns(_noon("day"))
    d0 = pl.lit(start.date())
    inside = (pl.col("day") >= d0) & (pl.col("day") < pl.lit((end - timedelta(microseconds=1)).date() + timedelta(days=1)))
    ok = d.filter(pl.col("day_type") != "no_data").with_columns(inside.alias("in"))
    ymax = float(ok["n"].max() or 1)
    fig = go.Figure()
    for flag, color, name in ((False, "#5f7a86", "day outside the period"), (True, "#e8f1f5", "day in the period")):
        part = ok.filter(pl.col("in") == flag)
        if part.height:
            fig.add_trace(go.Bar(x=part["xc"], y=part["n"], marker=dict(color=color, line=dict(width=0)), name=name,
                                 hovertemplate="%{x|%a %d %b %Y}: %{y:,.0f} drops<br><i>click: open this day · drag: pick a period</i><extra></extra>"))
    nd = d.filter(pl.col("day_type") == "no_data")
    if nd.height:
        fig.add_trace(go.Bar(x=nd["xc"], y=[ymax] * nd.height, name="no data",
                             marker=dict(color="rgba(0,0,0,0)", line=dict(width=0),
                                         pattern=dict(shape="/", fgcolor="#6f8792", bgcolor="rgba(0,0,0,0)", size=5, solidity=0.4)),
                             customdata=nd["logging"], hovertemplate="%{x|%a %d %b %Y}: <b>NO DATA</b> (%{customdata}), not zero drops<extra></extra>"))
    fig.add_vrect(x0=start, x1=end, fillcolor="#8cc0ff", opacity=0.18, line=dict(width=1.5, color="#8cc0ff"), layer="below")
    if end - start <= timedelta(days=7):         # a day or a week is a hairline on 13 months: mark it so it is seen
        mid = start + (end - start) / 2
        fig.add_shape(type="line", x0=mid, x1=mid, y0=0, y1=1, yref="paper", line=dict(color="#8cc0ff", width=3))
        fig.add_trace(go.Scatter(x=[mid], y=[ymax * 1.02], mode="markers", hoverinfo="skip", showlegend=False,
                                 marker=dict(symbol="triangle-down", size=10, color="#8cc0ff", line=dict(width=1, color="#102a35"))))
    fig.update_layout(height=58, margin=dict(l=4, r=4, t=4, b=16), barmode="overlay", bargap=0.08, showlegend=False,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", dragmode="select", selectdirection="h",
                      hoverlabel=dict(font=dict(family=P.FONT, size=12)), font=dict(family=P.FONT, size=10, color="#b9c8cf"))
    fig.update_xaxes(type="date", showgrid=False, tickformat="%b %y", dtick="M1", ticklabelmode="period", ticks="",
                     tickfont=dict(size=10.5, color="#b9c8cf"), fixedrange=True, linecolor="#3a5260",
                     range=[datetime.combine(days["day"].min(), datetime.min.time()),
                            datetime.combine(days["day"].max(), datetime.min.time()) + timedelta(days=1)])
    fig.update_yaxes(visible=False, fixedrange=True, range=[0, ymax * 1.04])
    return fig


BOTTOM_LEGEND = dict(orientation="h", yanchor="top", y=-0.16, xanchor="left", x=0, font=dict(size=11, color=P.INK_2))


def zoom_figure(hourly: pl.DataFrame, metric: str, title: str, window_label: str, unit: str = "hour") -> go.Figure:
    """Bars per hour, or per day when `unit` is 'day' (long windows: daily totals of the same hourly split)."""
    col, ylab = {"outage": ("outage_min", f"Outage minutes in the {unit}"), "started": ("started", f"Drops started in the {unit}"),
                 "active": ("active", "Drops active at any time in the hour")}[metric]
    when = "%{x|%a %d %b %H:00}" if unit == "hour" else "%{x|%a %d %b %Y}"
    h = hourly.with_columns((pl.col("outage_s") / 60).alias("outage_min"),
                            (pl.col("hour") + pl.duration(minutes=30) if unit == "hour" else pl.col("hour") + pl.duration(hours=12)).alias("hour"))
    ok = h.filter(pl.col("logging") == "ok")
    bad = h.filter(pl.col("logging") != "ok")
    fig = go.Figure()
    fig.add_trace(go.Bar(x=ok["hour"], y=ok[col], name=ylab, showlegend=False, marker=dict(color=P.BLUE, line=dict(width=0)),
                         customdata=np.column_stack([ok["started"], ok["active"], ok["outage_min"]]) if ok.height else None,
                         hovertemplate=when + "<br>started %{customdata[0]:,} · "
                                       + ("active %{customdata[1]:,} · " if unit == "hour" else "")
                                       + "%{customdata[2]:,.0f} outage-min<extra></extra>"))
    if bad.height:
        top = float(ok[col].max() or 1) if ok.height else 1.0
        fig.add_trace(go.Bar(x=bad["hour"], y=[top] * bad.height, name="No data (logging gap): not zero drops",
                             marker=dict(color="rgba(0,0,0,0)", line=dict(width=0), pattern=dict(shape="/", fgcolor=P.NODATA, size=6, solidity=0.35)),
                             customdata=bad["logging"], hovertemplate=when + "<br><b>NO DATA</b> (%{customdata})<extra></extra>"))
    base_layout(fig, 250 if bad.height else 230, barmode="overlay", bargap=0.08,
                title=dict(text=f"{title} · {window_label}", font=dict(size=13), x=0.01, y=0.97))
    fig.update_layout(margin=dict(l=52, r=12, t=34, b=48 if bad.height else 28), showlegend=bool(bad.height), legend=BOTTOM_LEGEND)
    fig.update_yaxes(title=dict(text=ylab, font=dict(size=11, color=P.INK_2)))
    return fig


def gantt_figure(ev: pl.DataFrame, w_start, w_end, title: str, carried: pl.DataFrame | None = None) -> go.Figure:
    """Event-level intervals, each drop from its true start to its true end.

    Drops already running when the window opens are dotted; a black ▶ at the right edge marks drops that
    continue after it, so cross-midnight and long drops stand out instead of being silently clipped."""
    cols = ["start", "end", "dur_s", "mob"]
    parts = [ev.select(cols).with_columns(pl.lit(False).alias("carried"))]
    if carried is not None and carried.height:
        parts.append(carried.select(cols).with_columns(pl.lit(True).alias("carried")))
    d = pl.concat(parts, how="vertical_relaxed").sort("start").with_row_index("i")
    fig = go.Figure()

    def lines(part: pl.DataFrame, name: str, color: str, dash: str, width: float = 3) -> None:
        x = np.empty(part.height * 3, dtype=object)
        y = np.empty(part.height * 3, dtype=object)
        x[0::3], x[1::3], x[2::3] = part["start"].to_list(), part["end"].to_list(), None
        y[0::3], y[1::3], y[2::3] = part["i"].to_list(), part["i"].to_list(), None
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line=dict(color=color, width=width, dash=dash), name=name, hoverinfo="skip"))
    colors = {2: P.VIOLET, 1: P.AQUA, 0: "#a6a6a6"}
    for mob, name in [(2, "moving drop"), (1, "stationary drop"), (0, "location unknown")]:
        part = d.filter(~pl.col("carried") & (pl.col("mob") == mob))
        if part.height:
            lines(part, f"{name} ({part.height})", colors[mob], "solid")
    car = d.filter(pl.col("carried"))
    if car.height:
        lines(car, f"already running at {w_start:%H:%M} ({car.height})", P.INK_2, "dot", 2)
    starts, ends = d["start"].to_list(), d["end"].to_list()
    end_txt = [e.strftime("%H:%M:%S") if e.date() == s.date() else e.strftime("%a %d %b %H:%M:%S") for s, e in zip(starts, ends)]
    fig.add_trace(go.Scatter(
        x=[max(s, w_start) for s in starts], y=d["i"].to_list(), mode="markers", showlegend=False,
        marker=dict(size=5, color=[P.INK_2 if c else colors.get(m, "#a6a6a6") for c, m in zip(d["carried"].to_list(), d["mob"].to_list())]),
        customdata=list(zip([s.strftime("%a %d %b %H:%M:%S") for s in starts], end_txt, (d["dur_s"].fill_null(0) / 60).round(1).to_list())),
        hovertemplate="%{customdata[0]} → %{customdata[1]} · %{customdata[2]:.1f} min<extra></extra>"))
    cont = d.filter(pl.col("end") > w_end)
    if cont.height:
        fig.add_trace(go.Scatter(x=[w_end] * cont.height, y=cont["i"].to_list(), mode="markers", hoverinfo="skip",
                                 marker=dict(symbol="triangle-right", size=8, color=P.INK), name=f"continues after the window ({cont.height})"))
    base_layout(fig, 250, title=dict(text=title, font=dict(size=13), x=0.01, y=0.97))
    fig.update_layout(margin=dict(l=52, r=12, t=34, b=48), legend=BOTTOM_LEGEND)
    fig.update_xaxes(range=[w_start, w_end])
    fig.update_yaxes(title=dict(text="drop (sorted by start)", font=dict(size=11, color=P.INK_2)), showticklabels=False, autorange="reversed")
    return fig


def calendar_figure(hours: pl.DataFrame, metric: str, hrs: tuple = (0, 24), fade_days: set | None = None) -> go.Figure:
    h = hours.with_columns((pl.col("outage_s") / 60).alias("outage_min"))
    col, label = {"outage": ("outage_min", "outage-min"), "started": ("started", "drops started")}[metric]
    days = h["day"].unique().sort()
    piv = h.pivot(on="hr", index="day", values=col, aggregate_function="sum").sort("day")
    z = np.array([piv[str(i)].to_numpy() if str(i) in piv.columns else np.zeros(piv.height) for i in range(24)], dtype=float)
    stat = h.pivot(on="hr", index="day", values="logging", aggregate_function="first").sort("day")
    sz = np.array([(stat[str(i)] != "ok").to_numpy() if str(i) in stat.columns else np.zeros(stat.height, bool) for i in range(24)])
    zlog = np.where(sz, np.nan, np.log10(z + 1))
    nod = np.where(sz, 1.0, np.nan)
    x = piv["day"].to_list()
    fig = go.Figure()
    fig.add_trace(go.Heatmap(z=zlog, x=x, y=list(range(24)), colorscale=[[0, "#f4f8fe"]] + [[(i + 1) / len(P.SEQ_BLUE), c] for i, c in enumerate(P.SEQ_BLUE)],
                             customdata=z, hovertemplate="%{x|%a %d %b %Y} %{y}:00<br>%{customdata:,.0f} " + label + "<extra></extra>",
                             colorbar=dict(title=dict(text=label, side="right", font=dict(size=11)), thickness=10, len=0.9,
                                           tickvals=[0, 1, 2, 3, 4], ticktext=["0", "10", "100", "1k", "10k"]), xgap=0, ygap=0, hoverongaps=False))
    fig.add_trace(go.Heatmap(z=nod, x=x, y=list(range(24)), colorscale=[[0, P.NODATA], [1, P.NODATA]], showscale=False, hoverongaps=False,
                             hovertemplate="%{x|%a %d %b %Y} %{y}:00<br><b>NO DATA</b> (missing file / logging gap)<extra></extra>"))
    out = np.array([[(hr < hrs[0] or hr >= hrs[1]) or (fade_days is not None and d in fade_days) for d in x] for hr in range(24)])
    if out.any():                  # hours and day types outside the filters stay visible, veiled: the context is kept
        fig.add_trace(go.Heatmap(z=np.where(out, 1.0, np.nan), x=x, y=list(range(24)), showscale=False, hoverongaps=False, hoverinfo="skip",
                                 colorscale=[[0, "rgba(255,255,255,0.78)"], [1, "rgba(255,255,255,0.78)"]]))
    base_layout(fig, 270, title=dict(text=f"Calendar heatmap: hour of day x date ({label}, log scale; grey = no data"
                                          + ("; veiled = outside the hour / day-type filters" if out.any() else "") + ")",
                                     font=dict(size=13), x=0.01, y=0.97))
    fig.update_layout(margin=dict(l=52, r=12, t=34, b=28), uirevision="calendar")
    fig.update_yaxes(title=dict(text="hour of day", font=dict(size=11, color=P.INK_2)), tickvals=[0, 6, 12, 18, 23],
                     ticktext=["00:00", "06:00", "12:00", "18:00", "23:00"], gridcolor="rgba(0,0,0,0)")
    return fig


def profile_figure(a: pl.DataFrame, b: pl.DataFrame | None, la: str, lb: str, x: str, y: str, ylab: str, kind: str) -> go.Figure:
    fig = go.Figure()
    for df, label, color in [(a, la, P.BLUE), (b, lb, P.ORANGE)]:
        if df is None or df.height == 0:
            continue
        xs = [WEEKDAYS[i - 1] for i in df[x].to_list()] if x == "wd" else df[x].to_list()
        if kind == "line":
            fig.add_trace(go.Scatter(x=xs, y=df[y], mode="lines+markers", name=label, line=dict(color=color, width=2),
                                     marker=dict(size=6), hovertemplate="%{x}: %{y:,.1f}<extra>" + label + "</extra>"))
        else:
            fig.add_trace(go.Bar(x=xs, y=df[y], name=label, marker=dict(color=color, line=dict(width=0)),
                                 hovertemplate="%{x}: %{y:,.0f}<extra>" + label + "</extra>"))
    base_layout(fig, 210, barmode="group", bargap=0.25)
    fig.update_layout(margin=dict(l=48, r=8, t=26, b=26))
    fig.update_yaxes(title=dict(text=ylab, font=dict(size=11, color=P.INK_2)), rangemode="tozero")
    return fig


# ============================================================================ inspector
def cell_daily_figure(daily: pl.DataFrame, w_start, w_end) -> go.Figure:
    fig = go.Figure(go.Bar(x=daily["day"], y=daily["n"], marker=dict(color=P.BLUE, line=dict(width=0)),
                           hovertemplate="%{x|%a %d %b %Y}: %{y:,} drops<extra></extra>"))
    fig.add_vrect(x0=w_start, x1=w_end, fillcolor=P.ORANGE, opacity=0.10, line_width=0)
    base_layout(fig, 150, showlegend=False)
    fig.update_layout(margin=dict(l=40, r=6, t=6, b=22))
    return fig


def cell_week_heat(ev: pl.DataFrame) -> go.Figure:
    g = ev.group_by(pl.col("start").dt.weekday().alias("wd"), pl.col("start").dt.hour().alias("hr")).len()
    z = np.zeros((7, 24))
    for wd, hr, n in g.iter_rows():
        z[wd - 1, hr] = n
    fig = go.Figure(go.Heatmap(z=z, x=list(range(24)), y=WEEKDAYS, colorscale=[[0, "#f4f8fe"]] + [[(i + 1) / 5, c] for i, c in enumerate(P.SEQ_BLUE)],
                               hovertemplate="%{y} %{x}:00 · %{z:,.0f} drops<extra></extra>", showscale=False, xgap=1, ygap=1))
    base_layout(fig, 170, showlegend=False)
    fig.update_layout(margin=dict(l=40, r=6, t=6, b=22))
    fig.update_yaxes(autorange="reversed", gridcolor="rgba(0,0,0,0)")
    fig.update_xaxes(tickvals=[0, 6, 12, 18, 23])
    return fig


def duration_hist(ev: pl.DataFrame) -> go.Figure:
    bins = np.array([0, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 86400])
    labels = ["<15s", "15-30s", "30-60s", "1-2m", "2-5m", "5-10m", "10-20m", "20-30m", "30-60m", "1-2h", ">2h"]
    fig = go.Figure()
    for mob, name, color in [(2, "moving", P.VIOLET), (1, "stationary", P.AQUA)]:
        d = ev.filter((pl.col("mob") == mob) & pl.col("dur_s").is_not_null())["dur_s"].to_numpy()
        if d.size == 0:
            continue
        cnt, _ = np.histogram(d, bins=bins)
        fig.add_trace(go.Bar(x=labels, y=cnt / max(cnt.sum(), 1) * 100, name=f"{name} (n={d.size:,})", marker=dict(color=color, line=dict(width=0)),
                             hovertemplate="%{x}: %{y:.1f}%<extra>" + name + "</extra>"))
    base_layout(fig, 170, barmode="group", bargap=0.2)
    fig.update_layout(margin=dict(l=40, r=6, t=22, b=22), legend=dict(y=1.12))
    fig.update_yaxes(title=dict(text="% of drops", font=dict(size=10, color=P.INK_2)))
    return fig


def case_days_figure(daily: pl.DataFrame, prev, peak=None) -> go.Figure:
    """Daily drops of a case over 3 weeks; robust part (exact position, no flag) solid, the rest light; click a day to open it."""
    fig = go.Figure()
    x = daily["d"].to_list()
    fig.add_trace(go.Bar(x=x, y=daily["r"], name="robust drops", marker=dict(color=P.BLUE, line=dict(width=0)),
                         hovertemplate="%{x|%a %d %b}: %{y:,} robust drops<extra>click to open the day</extra>"))
    fig.add_trace(go.Bar(x=x, y=(daily["n"] - daily["r"]), name="inferred position or flagged", marker=dict(color="#b9d4f5", line=dict(width=0)),
                         hovertemplate="%{x|%a %d %b}: %{y:,} drops with inferred position or a flag<extra>click to open the day</extra>"))
    nd = daily.filter(~pl.col("usable"))
    if nd.height:
        fig.add_trace(go.Bar(x=nd["d"].to_list(), y=[max(float(daily["n"].max() or 1), 1)] * nd.height, name="no data", showlegend=False,
                             marker=dict(color="rgba(0,0,0,0)", pattern=dict(shape="/", fgcolor=P.NODATA, size=5)), hoverinfo="skip"))
    fig.add_vrect(x0=prev + timedelta(days=7) - timedelta(hours=12), x1=prev + timedelta(days=14) - timedelta(hours=12),
                  fillcolor=P.ORANGE, opacity=0.10, line_width=0)
    if peak is not None:
        pr = daily.filter(pl.col("d") == peak)
        fig.add_annotation(x=peak, y=float(pr["n"][0]), text=f"<b>{peak:%a %d %b}: {int(pr['n'][0]):,}</b>", showarrow=True, arrowhead=0,
                           ay=-18, ax=0, font=dict(size=11, color=P.INK), bgcolor="rgba(255,255,255,0.85)")
    base_layout(fig, 188, barmode="stack", bargap=0.15, showlegend=True)
    fig.update_layout(margin=dict(l=40, r=8, t=22, b=60), legend={**BOTTOM_LEGEND, "y": -0.28}, clickmode="event")
    fig.update_yaxes(title=dict(text="drops / day", font=dict(size=10, color=P.INK_2)))
    fig.update_xaxes(tickformat="%d %b")
    return fig


def case_hours_figure(peak_hours: pl.DataFrame, usual: pl.DataFrame, peak) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Bar(x=peak_hours["h"], y=peak_hours["n"], name=f"{peak:%a %d %b}", marker=dict(color=P.ORANGE, line=dict(width=0)),
                         hovertemplate="%{x}:00 - %{y:,} drops<extra></extra>"))
    fig.add_trace(go.Scatter(x=usual["h"], y=usual["n"], name="usual day (week before)", mode="lines+markers", line=dict(color=P.INK, width=2),
                             marker=dict(size=4), hovertemplate="%{x}:00 - %{y:.0f} drops on a usual day<extra></extra>"))
    base_layout(fig, 190, showlegend=True)
    fig.update_layout(margin=dict(l=40, r=8, t=8, b=70), legend={**BOTTOM_LEGEND, "y": -0.42})   # below ticks and axis title
    fig.update_xaxes(dtick=3, range=[-0.5, 23.5], title=dict(text="hour", font=dict(size=10, color=P.INK_2), standoff=4))
    return fig


def month_rhythm_figure(df: pl.DataFrame, ramadan: list, first, last) -> go.Figure:
    """Temporal small multiples as rows: one row per month, the share of its drops in each clock hour; a dot marks the
    month's peak hour. Months without usable data stay visibly empty."""
    from datetime import date as _date
    months, m = [], _date(first.year, first.month, 1)
    while m <= last:
        months.append(m)
        m = _date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    have = {mm: g for (mm,), g in df.group_by(["month"])} if df.height else {}
    z, cd, labels, peak_x, peak_y = [], [], [], [], []
    for mm in months:
        nxt = _date(mm.year + (mm.month == 12), mm.month % 12 + 1, 1)
        ram = any(max(a, mm) < min(b, nxt) and (min(b, nxt) - max(a, mm)).days >= 10 for a, b in ramadan)
        g = have.get(mm)
        lab = f"{mm:%b %Y}" + (" · Ramadan" if ram else "")
        if g is None or g["ud"][0] < 5:
            z.append([None] * 24)
            cd.append([[0, 0]] * 24)
            labels.append(lab + " · no data")
            continue
        g = g.sort("hr")
        row = dict(zip(g["hr"].to_list(), g["share"].to_list()))
        per = dict(zip(g["hr"].to_list(), g["per_day"].to_list()))
        z.append([row.get(h, 0.0) for h in range(24)])
        cd.append([[per.get(h, 0.0), int(g["ud"][0])] for h in range(24)])
        labels.append(lab)
        pk = max(range(24), key=lambda h: row.get(h, 0.0))
        peak_x.append(pk)
        peak_y.append(lab)
    fig = go.Figure()
    fig.add_trace(go.Heatmap(z=z, x=list(range(24)), y=labels, customdata=cd, hoverongaps=False,
                             colorscale=[[0, "#f4f8fe"]] + [[(i + 1) / len(P.SEQ_BLUE), c] for i, c in enumerate(P.SEQ_BLUE)],
                             colorbar=dict(title=dict(text="% of the<br>day's drops", side="right", font=dict(size=10)), thickness=9, len=0.9),
                             hovertemplate="%{y} · %{x}:00<br>%{z:.1f} % of the month's drops in this hour<br>%{customdata[0]:,.0f} drops per usable day"
                                           " (%{customdata[1]} days)<extra></extra>", xgap=1, ygap=1))
    fig.add_trace(go.Scatter(x=peak_x, y=peak_y, mode="markers", name="peak hour", marker=dict(size=7, color="white", line=dict(width=1.5, color=P.INK)),
                             hovertemplate="%{y}: peak at %{x}:00<extra></extra>"))
    base_layout(fig, 250, showlegend=False)
    fig.update_layout(margin=dict(l=128, r=8, t=6, b=28))
    fig.update_xaxes(dtick=3, title=dict(text="hour of day", font=dict(size=10, color=P.INK_2)))
    fig.update_yaxes(autorange="reversed", tickfont=dict(size=10), gridcolor="rgba(0,0,0,0)")
    return fig


def forecast_context_figure(ws: pl.DataFrame, pred: float, lo: float, hi: float, bt: list[dict] | None = None) -> go.Figure:
    """Weekly drops (bars) then next week's forecast as a point with its 80 % interval. With `bt`, the test weeks show the
    interval the model had given one week ahead (grey), and their bar is coloured by the verdict: inside, above or below."""
    fig = go.Figure()
    x = ws["week"].to_list()
    verdict = {}
    for b in bt or []:
        verdict[b["week"]] = "inside" if b["lo"] <= b["actual"] <= b["hi"] else ("above" if b["actual"] > b["hi"] else "below")
    col = {"inside": "#7d8794", "above": P.DIVERGING[4], "below": P.DIVERGING[0]}
    fig.add_trace(go.Bar(x=x, y=ws["n"], name="observed week", marker=dict(color=[col.get(verdict.get(d), "#b9c7d8") for d in x],
                                                                            line=dict(width=0)),
                         customdata=[verdict.get(d, "") for d in x],
                         hovertemplate="week of %{x|%d %b %Y}: %{y:,} drops<extra>%{customdata}</extra>"))
    if bt:
        fig.add_trace(go.Scatter(x=[b["week"] for b in bt], y=[b["pred"] for b in bt], mode="markers", name="test-week forecast (80 %)",
                                 marker=dict(size=8, symbol="diamond-open", color=P.INK, line=dict(width=1.5)),
                                 error_y=dict(type="data", symmetric=False, array=[b["hi"] - b["pred"] for b in bt],
                                              arrayminus=[b["pred"] - b["lo"] for b in bt], color=P.INK_2, thickness=1.5, width=5),
                                 customdata=[[b["lo"], b["hi"], b["actual"], verdict[b["week"]]] for b in bt],
                                 hovertemplate="test week of %{x|%d %b}: forecast %{y:,.0f} (80 %: %{customdata[0]:,.0f}-%{customdata[1]:,.0f}), "
                                               "actual %{customdata[2]:,.0f}: <b>%{customdata[3]}</b><extra></extra>"))
    nxt = (x[-1] + timedelta(days=7)) if x else None
    if nxt is not None:
        fig.add_trace(go.Scatter(x=[nxt], y=[pred], mode="markers", name="forecast (80 % interval)",
                                 marker=dict(size=10, color=P.ORANGE, line=dict(width=1.5, color="white")),
                                 error_y=dict(type="data", symmetric=False, array=[hi - pred], arrayminus=[pred - lo], color=P.ORANGE, thickness=2, width=6),
                                 hovertemplate=f"forecast %{{y:,.0f}} drops (80 % interval {lo:,.0f}-{hi:,.0f})<extra></extra>"))
    base_layout(fig, 178, showlegend=True, bargap=0.2)
    fig.update_layout(margin=dict(l=40, r=8, t=6, b=58), legend={**BOTTOM_LEGEND, "y": -0.30})   # legend below the date ticks
    fig.update_xaxes(tickformat="%d %b")
    fig.update_yaxes(title=dict(text="drops / week", font=dict(size=10, color=P.INK_2)), rangemode="tozero")
    return fig


def share_figure(ws: pl.DataFrame, prev, week) -> go.Figure:
    """A cell's weekly share of national drops; the two compared weeks highlighted; gap weeks left blank."""
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=ws["week"], y=ws["share"], mode="lines+markers", line=dict(color=P.BLUE, width=2),
                             marker=dict(size=4), connectgaps=False, name="share",
                             customdata=ws["n"], hovertemplate="week of %{x|%d %b %Y}: %{y:.2f} % of national drops (%{customdata:,})<extra></extra>"))
    for d, lab in ((prev, "before"), (week, "change")):
        fig.add_vrect(x0=d, x1=d + timedelta(days=7), fillcolor=P.ORANGE if lab == "change" else P.INK_2, opacity=0.18, line_width=0)
    base_layout(fig, 150, showlegend=False)
    fig.update_layout(margin=dict(l=40, r=8, t=6, b=24))
    fig.update_yaxes(title=dict(text="% of national", font=dict(size=10, color=P.INK_2)), rangemode="tozero")
    return fig


def rise_figure(rows: list[dict]) -> go.Figure:
    """'Expected to rise next week' as a dumbbell: each cell's recent level (grey) -> forecast (blue) with its 80 % interval.
    Largest expected rise on top; a click flies to the cell."""
    rows = rows[::-1]
    tag = {"act": "check", "watch": "watch"}
    y = [f"{r['i'] + 1} · {r['place']}" + (f" · {tag[r['action']]}" if r.get("action") in tag else "") for r in rows]
    fig = go.Figure()
    for r, yy in zip(rows, y):
        fig.add_trace(go.Scatter(x=[r["naive"], r["pred"]], y=[yy, yy], mode="lines", line=dict(color="#c9cdd3", width=2),
                                 hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=[r["naive"] for r in rows], y=y, mode="markers", name="recent level: drops / week at the 28-day rate",
                             marker=dict(size=9, color="#9aa3ad", line=dict(width=1.5, color="white")),
                             customdata=[r["i"] for r in rows], hovertemplate="recent level %{x:,.0f} drops / week<extra></extra>"))
    fig.add_trace(go.Scatter(x=[r["pred"] for r in rows], y=y, mode="markers", name="forecast drops next week, 80 % interval",
                             marker=dict(size=11, color=P.BLUE, line=dict(width=1.5, color="white")),
                             error_x=dict(type="data", symmetric=False, array=[r["hi"] - r["pred"] for r in rows],
                                          arrayminus=[r["pred"] - r["lo"] for r in rows], color="rgba(37,125,224,0.45)", thickness=5, width=0),
                             customdata=[r["i"] for r in rows],
                             hovertext=[f"<b>{r['place']}</b><br>forecast {r['pred']:,.0f} (80 %: {r['lo']:,.0f}-{r['hi']:,.0f}) vs recent "
                                        f"{r['naive']:,.0f}<br>why: {r.get('why') or '-'}"
                                        + (f"<br>its record: {r['inside']} of {r['n_rec']} test weeks inside its interval → "
                                           + ("plan a field check" if r.get("action") == "act" else "watch") if r.get("n_rec") else "")
                                        + "<br><i>click to fly there</i>" for r in rows],
                             hoverinfo="text"))
    base_layout(fig, 70 + 24 * len(rows), showlegend=True, clickmode="event")
    fig.update_layout(margin=dict(l=150, r=10, t=8, b=56), legend={**BOTTOM_LEGEND, "y": -0.12 if len(rows) > 6 else -0.3})
    fig.update_xaxes(rangemode="tozero", showgrid=True, gridcolor=P.GRID)
    fig.update_yaxes(showgrid=False, tickfont=dict(size=11, color=P.INK))
    return fig


def calibration_figure(by_size: dict, records: dict, p: float) -> go.Figure:
    """Is the 80 % interval honest? Left: coverage on the test weeks by forecast size, against the 80 % target. Right: r7 cells
    by how many of their 4 test weeks fell inside, against what the same overall rate would give if every cell were alike
    (binomial): a wider spread means some cells are systematically missed - read each cell's own record."""
    from math import comb
    from plotly.subplots import make_subplots
    fig = make_subplots(rows=1, cols=2, column_widths=[0.46, 0.54], horizontal_spacing=0.17,
                        subplot_titles=("coverage by forecast (drops/wk)", "cells by own record (of 4 weeks)"))
    ks = list(by_size)
    lab = {"<10": "<10", "10-100": "10+", "100-1000": "100+", ">=1000": "1k+"}
    fig.add_trace(go.Bar(x=[lab.get(k, k) for k in ks], y=[by_size[k] * 100 for k in ks], marker=dict(color="#7d8794", line=dict(width=0)), showlegend=False,
                         hovertemplate="forecast %{x} drops / week: %{y:.1f} % of test cell-weeks inside<extra></extra>"), row=1, col=1)
    fig.add_hline(y=80, line=dict(color=P.INK, width=1.5, dash="dot"), row=1, col=1)
    n = sum(records.values())
    x = [f"{k}/4" for k in range(5)]
    fig.add_trace(go.Bar(x=x, y=[records.get(k, 0) for k in range(5)], name="cells observed", marker=dict(color="#7d8794", line=dict(width=0)),
                         hovertemplate="%{y:,} r7 cells inside their interval in %{x} test weeks<extra></extra>"), row=1, col=2)
    fig.add_trace(go.Scatter(x=x, y=[n * comb(4, k) * p ** k * (1 - p) ** (4 - k) for k in range(5)], mode="markers",
                             name=f"if every cell had the overall {p * 100:.0f} %", marker=dict(size=10, symbol="diamond", color=P.ORANGE,
                                                                                              line=dict(width=1.5, color="white")),
                             hovertemplate="expected %{y:,.0f} cells at %{x} if all were alike<extra></extra>"), row=1, col=2)
    base_layout(fig, 210, showlegend=True, bargap=0.25)
    fig.update_layout(margin=dict(l=40, r=8, t=24, b=58), legend={**BOTTOM_LEGEND, "y": -0.22})
    fig.update_annotations(font=dict(size=11, color=P.INK_2))
    fig.update_yaxes(range=[0, 100], ticksuffix=" %", row=1, col=1)
    fig.update_xaxes(tickangle=0, tickfont=dict(size=10), row=1, col=1)
    fig.update_yaxes(title=dict(text="r7 cells", font=dict(size=10, color=P.INK_2)), row=1, col=2)
    return fig


def holiday_figure(hols: list[dict], factor: float | None) -> go.Figure:
    """The national forecast's holiday adjustment, exposed: each past public-holiday-like day's drops relative to its normal
    same-weekday level; holidays on a Friday (already the quiet day) barely move."""
    from datetime import date as _d
    d = [_d.fromisoformat(h["day"]) for h in hols]
    wkend = [x.isoweekday() == 5 for x in d]          # Friday: the quiet day of the Fri-Sat weekend
    fig = go.Figure()
    for flag, name, col in ((False, "holiday on any other day", P.ORANGE), (True, "holiday on a Friday (already the quiet day)", "#9aa3ad")):
        idx = [i for i, f in enumerate(wkend) if f == flag]
        fig.add_trace(go.Scatter(x=[d[i] for i in idx], y=[hols[i]["ratio"] for i in idx], mode="markers", name=name,
                                 marker=dict(size=10, color=col, line=dict(width=1.5, color="white")),
                                 hovertemplate="%{x|%a %d %b %Y}: drops = %{y:.2f} × a normal same weekday<extra></extra>"))
    if factor:
        fig.add_hline(y=factor, line=dict(color=P.INK, width=1.2, dash="dot"),
                      annotation=dict(text=f"factor used ×{factor:.2f} (median)", font=dict(size=10, color=P.INK), xanchor="left", x=0))
    fig.add_hline(y=1, line=dict(color=P.AXIS, width=1))
    base_layout(fig, 190, showlegend=True)
    fig.update_layout(margin=dict(l=44, r=10, t=10, b=62), legend={**BOTTOM_LEGEND, "y": -0.3})
    fig.update_xaxes(tickformat="%b %Y")
    fig.update_yaxes(range=[0, 1.1], title=dict(text="× normal day", font=dict(size=10, color=P.INK_2)))
    return fig
