"""Colour system (one place). Light theme only - chosen for projector legibility.

Built from the validated reference palette of the dataviz method:
  * sequential = one hue light->dark, diverging = blue <-> red with grey midpoint,
  * categorical maps use at most the first three validated slots (blue, orange, aqua)
    plus neutral greys for "occasional" / "sparse",
  * bivariate 3x3 = blue arm (frequency) x orange arm (duration), multiply-mixed.
    Validator (all 36 pairs): CVD separation PASS (worst dE 10.6, target >= 8);
    normal-vision worst dE 14.9 on a *diagonal* pair (never adjacent on either
    axis). Secondary encodings: numeric legend, tooltips, univariate views.
"""
from __future__ import annotations

INK = "#2b3a42"
INK_2 = "#5d6d77"
GRID = "#e3e9ec"
AXIS = "#b9c6cc"
SURFACE = "#ffffff"
PAGE = "#eef2f3"
NODATA = "#bdbdbd"          # hatched "no data" bars / cells
SPARSE = "#e4e4e4"
OCCASIONAL = "#c9c9c9"

BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
VIOLET = "#6a4ce2"
RED = "#dc3c3d"             # status: critical (GPS anomaly), always with label/icon

# rows: duration class (low -> high); columns: frequency class (low -> high)
BIVARIATE = [
    ["#ededed", "#8fc0ec", "#2a73c6"],
    ["#f5b483", "#949282", "#2b576d"],
    ["#dc6b24", "#855724", "#27341e"],
]

SEQ_BLUE = ["#cce3fd", "#9dc8f7", "#519ced", "#1b64be", "#0e3d7e"]
SEQ_ORANGE = ["#fde3d2", "#f9b48b", "#f47230", "#c4530f", "#8a3605"]
SEQ_VIOLET = ["#e3ddfb", "#b9abf3", "#8a74ea", "#6a4ce2", "#3f2aa0"]

# Value-suppressing uncertainty palette (Correll, Moritz & Heer, CHI 2018):
# reliable cells get 4 value classes, uncertain cells 2 (blended toward grey),
# sparse cells 1 neutral class - uncertainty literally removes resolution.
VSUP_BLUE = {0: ["#9dc8f7", "#519ced", "#1b64be", "#0e3d7e"], 1: ["#b9c7d8", "#7f93ab"], 2: ["#dadada"]}
VSUP_ORANGE = {0: ["#f9b48b", "#f47230", "#c4530f", "#8a3605"], 1: ["#dcc2b2", "#b88f74"], 2: ["#dadada"]}

DIVERGING = ["#1b64be", "#84b9f3", "#e8e8e8", "#f19a9a", "#d6332f"]  # decrease ... increase

TYPOLOGY_COLORS = {
    "stationary": AQUA, "brief": BLUE, "route": ORANGE, "occasional": OCCASIONAL, "sparse": SPARSE,
}
EVIDENCE_COLORS = {
    "core": ORANGE, "edge": AQUA, "recovery": BLUE, "pass": "#a6a6a6", "sparse": SPARSE,
}
DAYTYPE_COLORS = {"workday": "#1f5fb0", "weekend": "#62a8ee", "holiday_like": "#e8692a"}   # validated: lightness, chroma, CVD ΔE 21+
MOB_COLORS = {"stationary": AQUA, "mobile": VIOLET, "unknown": "#a6a6a6"}

FONT = 'Bahnschrift, "DIN Alternate", "D-DIN", "Barlow Semi Condensed", "Segoe UI", system-ui, sans-serif'


def discrete_scale(colors: list[str]) -> list[list]:
    """Plotly colorscale that maps integer codes 0..K-1 to flat colours."""
    k = len(colors)
    out = []
    for i, c in enumerate(colors):
        out += [[i / k, c], [(i + 1) / k, c]]
    return out

# hotspot trajectories (gsm/insights.py): the three validated hue slots + neutrals, lightness-separated
TRAJECTORY_COLORS = {"persistent": "#262626", "emerging": ORANGE, "fading": BLUE, "recurring": "#7b3294",
                     "sporadic": "#a9a9a9", "never": "#e8e8e8"}
