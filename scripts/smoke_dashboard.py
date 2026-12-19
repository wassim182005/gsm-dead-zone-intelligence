"""Smoke test of the running dashboard: drives every Dash callback over HTTP exactly as the browser
does - every time-window preset, map view, zoom level, compare period and tab - and checks the answers.

    python -m app.main                                        # terminal 1
    python scripts/smoke_dashboard.py [http://127.0.0.1:8050]  # terminal 2

Standard library only; reads no data itself. Prints one line per check and the slowest callbacks,
and exits 1 if any check failed. Run it on the demo laptop before presenting.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8050").rstrip("/")
RESULTS: list[tuple[bool, str, str]] = []
TIMES: list[tuple[float, str]] = []


def _http(path: str, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    rq = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(rq, timeout=300) as r:
        body = r.read()
        return r.status, (json.loads(body) if body else None)


DEPS = {d["output"]: d for d in _http("/_dash-dependencies")[1]}


def _plain(out: str) -> str:
    """Output string without the @hash Dash adds to allow_duplicate outputs."""
    import re
    return re.sub(r"@[0-9a-f]+", "", out)


def _dep(first: str, inputs_hint: str | None = None) -> dict:
    """The callback whose first output is `first` (e.g. 'map.figure'); `inputs_hint` picks among duplicates."""
    for out, d in DEPS.items():
        o = _plain(out)
        if (o == first or o.startswith(f"..{first}...")) and (inputs_hint is None or inputs_hint in json.dumps(d["inputs"])):
            return d
    raise KeyError(first)


def call(first: str, values: dict, changed: tuple = (), label: str = "", hint: str | None = None) -> dict:
    """POST one callback; `values` maps 'id.prop' -> value for its inputs and state."""
    if first == "compare-body.children":          # the comparison is computed only while its tab is open, as in the browser
        values = {**values, "tabs.value": "compare"}
    d = _dep(first, hint)
    out = d["output"]
    parts = out.strip(".").split("...") if out.startswith("..") else [out]
    outs = [{"id": p.rsplit(".", 1)[0], "property": p.rsplit(".", 1)[1]} for p in parts]
    def pack(items):
        out = []
        for i in items:
            if i["id"].startswith("{"):                     # pattern-matching ALL input: a list of concrete ids
                out.append(values.get(f"{i['id']}.{i['property']}", []))
            else:
                out.append({"id": i["id"], "property": i["property"], "value": values.get(f"{i['id']}.{i['property']}")})
        return out
    payload = {"output": out, "outputs": outs if out.startswith("..") else outs[0], "inputs": pack(d["inputs"]),
               "state": pack(d.get("state", [])), "changedPropIds": list(changed)}
    t = time.perf_counter()
    try:
        status, body = _http("/_dash-update-component", payload)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} from {first}: {e.read()[:300]!r}") from None
    TIMES.append((time.perf_counter() - t, f"{first} {label}".strip()))
    if status == 204:
        return {}
    resp = body.get("response", body)
    return {f"{i}.{p.split('@')[0]}": v for i, props in resp.items() for p, v in props.items()}


def check(name: str, fn) -> None:
    try:
        detail = fn()
        RESULTS.append((True, name, detail or ""))
        print(f"PASS  {name}  {detail or ''}")
    except Exception as e:  # noqa: BLE001 - report every failure, keep going
        RESULTS.append((False, name, str(e)))
        print(f"FAIL  {name}  {e}")


def texts(node) -> str:
    """All strings in a Dash component / figure JSON tree."""
    if isinstance(node, str):
        return node + " "
    if isinstance(node, dict):
        return "".join(texts(v) for v in node.values())
    if isinstance(node, list):
        return "".join(texts(v) for v in node)
    return ""


def trace_names(fig: dict) -> list[str]:
    return [t.get("name") or "" for t in fig.get("data", [])]


def title(fig: dict) -> str:
    t = fig.get("layout", {}).get("title", {})
    return t.get("text", "") if isinstance(t, dict) else str(t)


def cells(fig: dict) -> list:
    tr = [t for t in fig.get("data", []) if t.get("name") == "cells"]
    return tr[0].get("customdata", []) if tr else []


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


# ---------------------------------------------------------------- state as the page starts
ALGIERS = {"lat": 36.74, "lon": 3.06}
S = {"hours.value": [0, 24], "daytypes.value": ["workday", "weekend", "holiday_like"], "mob.value": "all",
     "view.value": "bivariate", "resmode.value": "auto", "basemap.value": "streets", "selected.data": None,
     "bpreset.value": "prev", "drawn.data": None, "ov-metric.value": "n", "zoom-metric.value": "outage",
     "cal-metric.value": "outage", "tabs.value": "inspect", "mapstate.data": {"zoom": 4.6, "center": {"lat": 31.0, "lon": 2.6}},
     "player.disabled": True}
FULL = call("window.data", {**S, "reset.n_clicks": 1}, ("reset.n_clicks",))["window.data"]
S["window.data"] = FULL
print(f"server {BASE} · history {FULL['start']} -> {FULL['end']}")

PRESETS = ["all", "last4w", "ramadan23", "summer23", "winter", "dec_outage", "week", "day", "hour"]
WIN: dict[str, dict] = {}


def _presets():
    for p in PRESETS:
        neutral = {"start": "2023-07-01T00:00:00", "end": "2023-07-02T00:00:00"}   # a window equal to the preset is left alone
        w = call("window.data", {**S, "window.data": neutral, "preset.value": p}, ("preset.value",), p)["window.data"]
        expect(w["start"] < w["end"], f"{p}: empty window {w}")
        WIN[p] = w
    expect(WIN["hour"]["start"].endswith("08:00:00") and WIN["hour"]["end"].endswith("09:00:00"), f"hour preset {WIN['hour']}")
    return f"{len(WIN)} presets"


check("window presets", _presets)


def _brush():
    w = call("window.data", {**S, "overview.relayoutData": {"xaxis.range[0]": "2023-06-10 05:12:00", "xaxis.range[1]": "2023-06-20 17:00:00"}},
             ("overview.relayoutData",), "brush")["window.data"]
    expect(w == {"start": "2023-06-10T00:00:00", "end": "2023-06-21T00:00:00"}, f"brush not snapped to days: {w}")
    w2 = call("window.data", {**S, "overview.relayoutData": {"xaxis.autorange": True}}, ("overview.relayoutData",), "autorange")["window.data"]
    expect(w2 == FULL, "autorange did not restore the full history")
    w3 = call("window.data", {**S, "calendar.clickData": {"points": [{"x": "2024-02-14", "y": 8}]}}, ("calendar.clickData",), "calendar click")["window.data"]
    expect(w3 == {"start": "2024-02-14T00:00:00", "end": "2024-02-15T00:00:00"}, f"calendar click: {w3}")
    return "brush snaps to days · autorange resets · calendar click opens the day"


check("timeline brush / calendar click", _brush)


def _navigate():
    nav = lambda wd, b: call("window.data", {**S, "window.data": wd, f"{b}.n_clicks": 1}, (f"{b}.n_clicks",), b).get("window.data")  # noqa: E731
    h = WIN["hour"]
    nx, pv = nav(h, "step-next"), nav(h, "step-prev")
    expect(nx == {"start": "2024-02-14T09:00:00", "end": "2024-02-14T10:00:00"} and pv["start"] == "2024-02-14T07:00:00", f"step: {nx} {pv}")
    chain, w = [], h
    for _ in range(4):
        w = nav(w, "zoom-out")
        chain.append(f"{w['start'][:10]}..{w['end'][:10]}")
    expect(chain == ["2024-02-14..2024-02-15", "2024-02-11..2024-02-18", "2024-02-01..2024-03-01", "2023-03-01..2024-04-01"], f"zoom-out chain {chain}")
    expect(nav(FULL, "step-prev") is None, "stepping before the log should do nothing")
    return "◀ ▶ steps by the window length · ⤢ " + " → ".join(chain)


check("step / zoom-out navigation", _navigate)

# ---------------------------------------------------------------- per window: label, KPIs, zoom, rhythm, compare
for p in PRESETS:
    st = {**S, "window.data": WIN[p]}

    def _per_window(p=p, st=st):
        lab = texts(call("window-label.children", st, ("window.data",), p))
        k = call("k-n.children", st, ("window.data",), p)
        expect(len(k) == 16 and k["k-n.children"] not in ("-", "0", "no data"), f"KPIs {k.get('k-n.children')} ({len(k)} outputs)")
        z = call("zoom.figure", st, ("window.data",), p)["zoom.figure"]
        zt = title(z)
        hours = {"hour": 1, "day": 24, "week": 168}.get(p)
        if p == "hour":
            expect("Event level" in zt and "250 longest" in zt, f"hour window should be a Gantt: {zt[:80]}")
        elif p in ("all", "summer23", "winter"):
            expect("daily" in zt, f"> 31 days should be daily: {zt[:80]}")
        else:
            expect("hourly" in zt, f"<= 31 days should be hourly: {zt[:80]}")
        if p == "dec_outage":
            expect(any("No data" in n for n in trace_names(z)), "outage window: no 'No data' bars")
        prof = call("profile-hour.figure", st, ("window.data",), p)["profile-hour.figure"]
        expect(len(prof.get("data", [])) >= 1, "empty daily-rhythm chart")
        cmp_ = texts(call("compare-body.children", st, ("window.data",), p))
        if p == "all":                       # nothing exists before the log: refused, never a fake +60,000 %
            expect("Period B has no day" in cmp_, "whole-history comparison should be refused")
        elif p == "dec_outage":              # 6-30 Nov 2023 has no file: refused, never compared with missing data
            expect("no usable logging day" in cmp_, "comparison with missing data should be refused")
        else:
            expect("Show where it changed" in cmp_, "compare panel incomplete")
        return f"{lab.strip()[:48]:48s} · n={k['k-n.children']} · usable {k['k-cov.children']} · zoom: {zt.split(' · ')[0][:40]}"
    check(f"window {p}", _per_window)

# ---------------------------------------------------------------- overview, calendar (both render paths)
def _overview():
    out = []
    for m in ("n", "outage_h", "dur", "per_cell"):
        f = call("overview.figure", {**S, "ov-metric.value": m}, ("ov-metric.value",), m)["overview.figure"]
        names = trace_names(f)
        syms = {t.get("marker", {}).get("symbol") for t in f["data"] if "Unusual day" in (t.get("name") or "")}
        expect(syms == {"triangle-up", "triangle-down"}, f"{m}: unusual-day markers missing ({syms})")
        expect(any("No data" in n for n in names), f"{m}: no-data band missing")
        out.append(m)
    call("overview.figure", {**S, "window.data": WIN["week"]}, ("window.data",), "patch")
    return "metrics " + ",".join(out) + " · ▲/▼ unusual-day markers + no-data band present · window patch ok"


check("history overview", _overview)


def _calendar():
    for m in ("outage", "started"):
        f = call("calendar.figure", {**S, "cal-metric.value": m}, ("cal-metric.value",), m)["calendar.figure"]
        expect(any(t.get("type") == "heatmap" for t in f["data"]), f"{m}: no heatmap")
    call("calendar.figure", {**S, "window.data": WIN["day"]}, ("window.data",), "patch")
    return "both metrics render · window outline patch ok"


check("calendar heatmap", _calendar)

def _play():
    tick = lambda wd, n: call("window.data", {**S, "window.data": wd, "player.n_intervals": n}, ("player.n_intervals",), "play tick")["window.data"]  # noqa: E731
    w1 = tick(FULL, 1)
    expect(w1 == {"start": "2023-03-05T00:00:00", "end": "2023-03-12T00:00:00"}, f"first week {w1}")
    w2 = tick(w1, 2)
    expect(w2 == {"start": "2023-03-12T00:00:00", "end": "2023-03-19T00:00:00"}, f"second week {w2}")
    wrap = tick({"start": "2024-03-24T00:00:00", "end": "2024-03-31T00:00:00"}, 3)
    expect(wrap == w1, f"no wrap at the end: {wrap}")
    h1 = tick(WIN["hour"], 4)
    expect(h1 == {"start": "2024-02-14T09:00:00", "end": "2024-02-14T10:00:00"}, f"hour replay step {h1}")
    h23 = tick({"start": "2024-02-14T23:00:00", "end": "2024-02-15T00:00:00"}, 5)
    expect(h23 == {"start": "2024-02-14T00:00:00", "end": "2024-02-14T01:00:00"}, f"hour replay should loop over its day: {h23}")
    d1 = tick(WIN["day"], 6)
    expect(d1 == {"start": "2024-02-15T00:00:00", "end": "2024-02-16T00:00:00"}, f"day replay step {d1}")
    ctl = call("player.disabled", {**S, "play.n_clicks": 1, "player.disabled": True}, ("play.n_clicks",), "play button")
    expect(ctl["player.disabled"] is False and "Pause" in ctl["play.children"], f"play toggle {ctl}")
    r = call("map.figure", {**S, "window.data": w2, "player.disabled": False}, ("window.data",), "playing map")
    expect("fixed to whole-history" in texts(r["legend.children"]), "fixed scale not announced while playing")
    expect("▶ week of 12 Mar 2023" in texts(r["map.figure"]["layout"].get("annotations", [])), "no date badge on the map while playing")
    gap = call("map.figure", {**S, "window.data": {"start": "2023-10-08T00:00:00", "end": "2023-10-15T00:00:00"}}, ("window.data",), "no-data week")
    expect("NO DATA" in texts(gap["map.figure"]["layout"].get("annotations", [])), "no-data week not flagged on the map")
    gw = {**S, "window.data": {"start": "2023-10-08T00:00:00", "end": "2023-10-15T00:00:00"}}
    for out in ("inspector.children", "k-n.children", "zoom.figure", "profile-hour.figure", "compare-body.children", "window-label.children"):
        call(out, gw, ("window.data",), f"no-data week {out}")       # must not fail on an empty window
    return f"weeks {w1['start'][:10]} -> {w2['start'][:10]} · hour and day replay · wraps · play/pause · fixed scale + date badge · NO DATA overlay on Oct 2023"


check("play through weeks", _play)

# ---------------------------------------------------------------- map: every view at national zoom
VIEWS = ["bivariate", "persistence", "typology", "evidence", "change", "forecast", "anomaly", "frequency", "duration"]
for v in VIEWS:
    def _view(v=v):
        r = call("map.figure", {**S, "view.value": v}, ("view.value",), v)
        cd, cap, leg = cells(r["map.figure"]), r["map-caption.children"], texts(r["legend.children"])
        ann = texts(r["map.figure"]["layout"].get("annotations", []))
        if v == "change":                 # whole history vs the previous period: nothing exists before the log
            expect(len(cd) == 0 and "Nothing to compare" in ann, "whole-history change map should explain there is nothing to compare")
            return "nothing to compare (B before the log) · overlay shown"
        if v in ("forecast", "anomaly"):  # models exist at r5-r7 only: auto size clamps to r5; an explicit r4 is explained, never faked
            expect(len(cd) > 100 and "shown at r5" in texts(cap), f"AI layer at national zoom should be drawn at r5: {texts(cap)[:120]}")
            r4 = call("map.figure", {**S, "view.value": v, "resmode.value": "4"}, ("resmode.value",), v + " explicit r4")
            expect(len(cells(r4["map.figure"])) == 0 and "r5-r7" in texts(r4["map.figure"]["layout"].get("annotations", []))
                   and "Not available" in texts(r4["legend.children"]), "an explicit r4 AI map should explain it is unavailable")
            return "auto size draws it at r5 · explicit r4 explained (overlay + legend), no fake scale"
        expect(len(cd) > 0, "no hexagons drawn")
        expect(len(leg) > 10, "legend empty")
        return f"{len(cd):,} hexagons · {cap.split(' · ')[0]}"
    check(f"map view {v} (national)", _view)

# ---------------------------------------------------------------- map: zoom ladder r4..r8 around Algiers, AI views at city zoom
BUSY: dict = {}
for z, res in [(6.0, 5), (7.5, 6), (9.0, 7), (10.0, 8)]:
    def _zoom(z=z, res=res):
        ms = {"zoom": z, "center": ALGIERS}
        r = call("map.figure", {**S, "mapstate.data": ms}, ("mapstate.data",), f"r{res}")
        cd, cap = cells(r["map.figure"]), r["map-caption.children"]
        expect(f"H3 r{res}" in cap, f"zoom {z} should draw r{res}: {cap[:60]}")
        expect(0 < len(cd) <= 15_000, f"{len(cd)} hexagons")
        if res == 7:
            BUSY["cell"] = max(cd, key=lambda c: c[1])[0]
        return f"{len(cd):,} hexagons drawn ({cap.split(' · ')[1][:60]})"
    check(f"map zoom {z} -> r{res}", _zoom)


def _ai_views():
    ms = {"zoom": 9.0, "center": ALGIERS}
    f = call("map.figure", {**S, "mapstate.data": ms, "view.value": "forecast"}, ("view.value",), "forecast r7")
    expect("LightGBM forecast" in f["map-caption.children"], "forecast caption missing (no model at r7?)")
    a = call("map.figure", {**S, "mapstate.data": ms, "view.value": "anomaly"}, ("view.value",), "anomaly r7")
    expect(len(cells(a["map.figure"])) > 0, "anomaly view empty")
    o = call("map.figure", {**S, "mapstate.data": ms, "basemap.value": "none"}, ("basemap.value",), "offline")
    expect(o["map.figure"]["layout"]["map"]["style"] == "white-bg", "offline basemap not applied")
    return f"forecast {len(cells(f['map.figure'])):,} · anomaly {len(cells(a['map.figure'])):,} hexagons at r7 · offline basemap ok"


check("AI map views at city zoom", _ai_views)


def _change():
    out = []
    for b in ("prev", "yoy", "all", "ramadan23", "summer23", "winter"):
        st = {**S, "window.data": WIN["ramadan23"], "view.value": "change", "bpreset.value": b, "mapstate.data": {"zoom": 6.0, "center": ALGIERS}}
        r = call("map.figure", st, ("bpreset.value",), f"change B={b}")
        cd = cells(r["map.figure"])
        if b in ("yoy", "ramadan23"):     # 52 weeks before Ramadan 2023 is before the log; Ramadan vs itself has nothing left
            expect(len(cd) == 0 and "Nothing to compare" in texts(r["map.figure"]["layout"].get("annotations", [])), f"B={b} should be refused")
            out.append(f"{b}:refused")
            continue
        expect("A = " in r["map-caption.children"], f"B={b}: caption lacks A/B")
        out.append(f"{b}:{len(cd)}")
    return "hexagons per period B -> " + " ".join(out)


check("change map vs every period B (A = Ramadan 2023, r5)", _change)

# ---------------------------------------------------------------- selection: inspector, segments, event-level Gantt
def _select():
    cell = BUSY.get("cell")
    expect(cell, "no busy cell found at r7")
    sel = call("selected.data", {**S, "map.clickData": {"points": [{"location": cell}]}}, ("map.clickData",), "click")
    expect(sel["selected.data"] == {"cell": cell, "res": 7} and sel["tabs.value"] == "inspect", f"select: {sel}")
    s = {**S, "selected.data": sel["selected.data"], "mapstate.data": {"zoom": 9.0, "center": ALGIERS}}
    ins = texts(call("inspector.children", s, ("selected.data",), "inspector"))
    expect(len(ins) > 200, "inspector nearly empty")
    m = call("map.figure", s, ("selected.data",), "selected map")["map.figure"]
    names = trace_names(m)
    expect("selected" in names, "selected outline missing")
    segs = [n for n in names if n.startswith(("moving drop", "stationary drop", "recovery"))]
    # isolate one drop by clicking its start point
    rec = next(t["customdata"][0] for t in m["data"] if isinstance(t.get("customdata"), list) and t["customdata"]
               and isinstance(t["customdata"][0], list) and t["customdata"][0][0] == "seg")
    iso = call("selected.data", {**s, "map.clickData": {"points": [{"customdata": rec}]}}, ("map.clickData",), "click start point")
    expect("selected.data" not in iso and iso.get("seg.data", {}).get("start") == rec[1], f"segment click: {list(iso)}")
    s2 = {**s, "seg.data": iso["seg.data"]}
    m2 = call("map.figure", s2, ("seg.data",), "isolated map")["map.figure"]
    expect(any(t.get("opacity", 1) < 0.5 for t in m2["data"]) and len(m2["data"]) > len(m["data"]), "isolated drop not highlighted")
    ins2 = texts(call("inspector.children", s2, ("seg.data",), "isolated inspector"))
    expect("Isolated drop" in ins2 and rec[1] in ins2, "isolated-drop card missing")
    jumps = [n for n in names if n.startswith("GPS jump")]
    zd = call("zoom.figure", {**s, "window.data": WIN["day"]}, ("selected.data",), "zoom day+cell")["zoom.figure"]
    expect("Region of the selected cell" in title(zd), f"day zoom with selection: {title(zd)[:60]}")
    za = call("zoom.figure", {**s, "window.data": WIN["all"]}, ("selected.data",), "zoom history+cell")["zoom.figure"]
    expect("Region of the selected cell" in title(za) and "daily" in title(za), f"history zoom with selection: {title(za)[:60]}")
    zh = call("zoom.figure", {**s, "window.data": WIN["hour"]}, ("selected.data",), "gantt hour+cell")["zoom.figure"]
    gantt = title(zh) or texts(zh.get("layout", {}).get("annotations", []))
    expect("selected" in gantt or "No drop" in gantt, f"hour zoom with selection: {gantt[:60]}")
    clr = call("selected.data", {**s, "clear.n_clicks": 1}, ("clear.n_clicks",), "clear")
    expect(clr.get("selected.data", "x") is None, "clear did not deselect")
    return (f"cell {cell} · inspector {len(ins):,} chars · {len(segs)} segment layers · drop isolated ({rec[1]}) · "
            f"{jumps[0] if jumps else 'no GPS jump in this cell'} · hour Gantt: {gantt.split(' · ')[0][:40]}")


check("hexagon selection", _select)

# ---------------------------------------------------------------- filters, reset, tabs, map state
def _filters():
    st = {**S, "hours.value": [6, 10], "daytypes.value": ["weekend"], "mob.value": "mobile"}
    k0 = call("k-n.children", S, ("window.data",), "unfiltered")["k-n.children"]
    k1 = call("k-n.children", st, ("hours.value",), "filtered")["k-n.children"]
    expect(k1 != k0, "filters did not change the KPI")
    lab = texts(call("window-label.children", st, ("hours.value",), "filtered"))
    expect("06:00-10:00" in lab and "mobile" in lab, f"label lacks filters: {lab}")
    r = call("map.figure", st, ("mob.value",), "filtered map")
    expect(len(cells(r["map.figure"])) > 0, "filtered map empty")
    rs = call("hours.value", {**st, "reset.n_clicks": 1}, ("reset.n_clicks",), "reset")
    expect(rs["hours.value"] == [0, 24] and rs["mob.value"] == "all" and rs["view.value"] == "bivariate", f"reset: {rs}")
    sc = call("view.value", {**st, "show-change.n_clicks": 1}, ("show-change.n_clicks",), "show change", hint="show-change")
    expect(sc.get("view.value") == "change", f"show-change: {sc}")
    ms = call("mapstate.data", {**S, "map.relayoutData": {"map.zoom": 8.2, "map.center": ALGIERS}}, ("map.relayoutData",), "pan/zoom")
    expect(ms["mapstate.data"]["zoom"] == 8.2, "map state not stored")
    return f"KPI {k0} -> {k1} (06-10h, Fri-Sat, moving) · reset · show-change · pan/zoom state"


check("filters / reset / map state", _filters)


def _tabs():
    r = call("ai-body.children", {**S, "tabs.value": "ai"}, ("tabs.value",), "tabs")
    ai, dq, me = (texts(r[k]) for k in ("ai-body.children", "dq-body.children", "method-body.children"))
    for needle in ("Hotspot forecast", "National daily drops", "anomaly", "Unusual days", "screening aid"):
        expect(needle in ai, f"AI tab lacks '{needle}'")
    expect(len(dq) > 300 and len(me) > 300, "Data-quality or Method tab nearly empty")
    expect("does the priority ranking survive" in dq and "Spearman" in dq, "ranking sensitivity missing from the Quality tab")
    return f"AI {len(ai):,} chars · Data quality {len(dq):,} · Method {len(me):,}"


check("AI / Data quality / Method tabs", _tabs)

# ---------------------------------------------------------------- regressions from live testing (REPORT §5)
def _regressions():
    notes = []
    # 1. whole history vs the previous period is refused (it used to print +60,050 %); B never overlaps A
    c1 = texts(call("compare-body.children", {**S, "window.data": FULL, "bpreset.value": "prev"}, ("bpreset.value",), "compare all vs prev"))
    expect("Period B has no day" in c1, "full-history comparison should be refused")
    c2 = texts(call("compare-body.children", {**S, "window.data": WIN["ramadan23"], "bpreset.value": "all"}, ("bpreset.value",), "ramadan vs rest"))
    expect("excluding A" in c2, "whole-history baseline must exclude A")
    # 2. one hour is compared with the same clock hours, not with a daily average
    k = call("k-n.children", {**S, "window.data": WIN["hour"]}, ("window.data",), "hour KPIs")
    expect(k["k-perday-label.children"] == "Per hour" and "same hours" in k["k-perday-sub.children"],
           f"hour KPI: {k['k-perday-label.children']} / {k['k-perday-sub.children']}")
    notes.append("1 h: " + k["k-perday-sub.children"])
    # 3. an isolated drop is cleared when the window changes
    picked = f"{FULL['start']}|{FULL['end']}|[0, 24]|['holiday_like', 'weekday', 'workday']|all"   # not S's day types: stale
    same = f"{FULL['start']}|{FULL['end']}|[0, 24]|['holiday_like', 'weekend', 'workday']|all"     # = seg_ctx(S, whole history)
    cl = call("seg.data", {**S, "window.data": WIN["ramadan23"], "seg.data": {"start": "x", "ctx": same}}, ("window.data",), "clear isolated drop")
    expect(cl.get("seg.data", "x") is None, "isolated drop survives a window change")
    cl2 = call("seg.data", {**S, "window.data": FULL, "seg.data": {"start": "x", "ctx": picked}}, ("daytypes.value",), "clear on filter change")
    expect(cl2.get("seg.data", "x") is None, "isolated drop survives a filter change")
    # ... but the same window and filters re-sent (each tour step resets them) keep the drop the step has just isolated
    kept = call("seg.data", {**S, "window.data": FULL, "seg.data": {"start": "x", "ctx": same}}, ("hours.value",), "keep isolated drop")
    expect(kept.get("seg.data", "x") == "x", f"isolated drop wiped by an unchanged state: {kept}")
    # 4. the hourly rhythm follows the drop-type filter
    pa = call("profile-hour.figure", {**S, "mob.value": "all"}, ("mob.value",), "rhythm all")["profile-hour.figure"]
    ps = call("profile-hour.figure", {**S, "mob.value": "stationary"}, ("mob.value",), "rhythm stationary")["profile-hour.figure"]
    expect(json.dumps(pa["data"]) != json.dumps(ps["data"]) and "stationary" in texts(ps["layout"]), "rhythm ignores the drop-type filter")
    # 5. a missing day (18 Oct 2023): explicit 'no data', and no view fails
    gap = {**S, "window.data": {"start": "2023-10-18T00:00:00", "end": "2023-10-19T00:00:00"}}
    kg = call("k-n.children", gap, ("window.data",), "missing-day KPIs")
    expect(kg["k-n.children"] == "no data" and "-100" not in json.dumps(kg), f"missing day KPI: {kg['k-n.children']}")
    for out in ("inspector.children", "zoom.figure", "profile-hour.figure", "compare-body.children", "map.figure", "overview.figure", "calendar.figure"):
        call(out, gap, ("window.data",), f"missing day {out}")
    # 6. 29 February against 52 weeks earlier (Thu 02 Mar 2023), no crash
    c3 = texts(call("compare-body.children", {**S, "window.data": {"start": "2024-02-29T00:00:00", "end": "2024-03-01T00:00:00"},
                                              "bpreset.value": "yoy"}, ("bpreset.value",), "29 Feb vs 52 weeks"))
    expect("02 Mar 2023" in c3 and "Usable logging days" in c3, f"29 Feb comparison: {c3[:100]}")
    # 7. the calendar never shows a NO DATA hover over a valid hour
    cal = call("calendar.figure", {**S, "cal-metric.value": "started"}, ("cal-metric.value",), "calendar gaps")["calendar.figure"]
    expect(all(t.get("hoverongaps") is False for t in cal["data"] if t.get("type") == "heatmap"), "calendar heatmaps hover on gaps")
    # 8. the event-level chart says exactly how many drops it draws
    zg = title(call("zoom.figure", {**S, "window.data": WIN["hour"]}, ("window.data",), "gantt title")["zoom.figure"])
    expect("250 longest of" in zg and "already running" in zg, f"gantt title: {zg[:100]}")
    notes.append(zg.split(" · ")[0].replace("Event level: ", ""))
    # 10. forecast tooltips keep the historical evidence label; 11. one forecast period everywhere
    ms = {"zoom": 9.0, "center": ALGIERS}
    fm = call("map.figure", {**S, "mapstate.data": ms, "view.value": "forecast"}, ("view.value",), "forecast tooltips")
    cd = cells(fm["map.figure"])
    bad = [c for c in cd if c[1] >= 30 and not str(c[13]).startswith("reliable")]
    expect(cd and not bad and all("forecast certainty" in c[14] for c in cd), f"{len(bad)} forecast tooltips mislabel evidence")
    ai = texts(call("ai-body.children", {**S, "tabs.value": "ai"}, ("tabs.value",), "ai horizons")["ai-body.children"])
    import re as _re
    hz = _re.findall(r"(?:Sun|Mon|Tue|Wed|Thu|Fri|Sat) \d\d \w\w\w - \w\w\w \d\d \w\w\w \d{4}", ai)
    expect(len(hz) >= 2 and len(set(hz)) == 1 and hz[0] in fm["map-caption.children"], f"forecast periods differ: {set(hz)}")
    notes.append("forecasts: " + hz[0])
    # 12. a one-day window never names a persistent dead-zone type
    tm = call("map.figure", {**S, "mapstate.data": ms, "view.value": "typology", "window.data": WIN["day"]}, ("view.value",), "typology 1 day")
    types = {c[12] for c in cells(tm["map.figure"])}
    expect(not any(t.startswith(("Stationary", "Persistent", "Brief")) for t in types), f"1-day window typed cells: {types}")
    # 13. degraded time is accumulated inside the window (exact) and labelled so
    kd = call("k-n.children", {**S, "window.data": WIN["day"]}, ("window.data",), "degraded time")
    expect("in the period" in kd["k-outage-sub.children"], kd["k-outage-sub.children"])   # business wording: accumulated in the window
    return " · ".join(notes)


check("regressions from live testing (13 items)", _regressions)


def _discover():
    body = texts(call("discover-body.children", {"disc-filter.value": "all"}, ("disc-filter.value",), "discover list"))
    expect("Investigate" in body and "significant changes" in body, "discover list empty")
    ids = [{"id": {"index": 1, "type": "disc-go"}, "property": "n_clicks", "value": 1}]
    vals = {**S, '{"index":["ALL"],"type":"disc-go"}.n_clicks': ids, '{"index":["ALL"],"type":"disc-child"}.n_clicks': []}
    inv = call("window.data", vals, ('{"index":1,"type":"disc-go"}.n_clicks',), "investigate #1", hint="disc-go")
    # a browser stores JSON numbers as doubles: round every integer above 2**53 the way JavaScript would
    f = {k: (float(v) if isinstance(v, int) and abs(v) > 2 ** 53 else v) for k, v in (inv.get("finding.data") or {}).items()}
    expect(inv.get("view.value") == "change" and inv.get("bpreset.value") == "prev" and inv.get("selected.data", {}).get("cell") == f.get("cell_s"),
           f"investigate outputs: {sorted(inv)}")
    st = {**S, "window.data": inv["window.data"], "selected.data": inv["selected.data"], "finding.data": f, "bpreset.value": "prev",
          "view.value": "change", "mapstate.data": inv["mapstate.data"]}
    ins = texts(call("inspector.children", st, ("finding.data",), "investigation card"))
    expect("Investigation" in ins and "How far to trust it" in ins and "What the models say" in ins, "investigation card incomplete")
    ch = call("map.figure", st, ("view.value",), "change map of the finding")
    expect(len(cells(ch["map.figure"])) > 0, "no change map for the finding")
    tr = call("map.figure", {**S, "view.value": "trajectory", "mapstate.data": {"zoom": 7.5, "center": ALGIERS}}, ("view.value",), "trajectories")
    expect("Persistent hotspot" in texts(tr["legend.children"]) and len(cells(tr["map.figure"])) > 0, "trajectory view empty")
    return (f"#1 {f.get('place')} week {f.get('week')}: {f.get('n_prev')} -> {f.get('n_now')} ({f.get('episode')}) · "
            f"investigation card · change map · trajectories {len(cells(tr['map.figure'])):,} hexagons")


check("discover -> investigate -> trajectories", _discover)


def _legend():
    lg = texts(call("map.figure", {**S, "view.value": "bivariate"}, ("view.value",), "legend counts")["legend.children"])
    expect("Click a square" in lg, "legend is not interactive")
    clicks = [{"id": {"index": 8, "type": "biv"}, "property": "n_clicks", "value": 1}]
    v = {**S, '{"index":["ALL"],"type":"biv"}.n_clicks': clicks, "bivsel.data": None}
    sel = call("bivsel.data", v, ('{"index":8,"type":"biv"}.n_clicks',), "legend click").get("bivsel.data")
    expect(sel == 8, f"legend click -> {sel}")
    r = call("map.figure", {**S, "bivsel.data": 8}, ("bivsel.data",), "isolated class")
    expect("showing only frequent and long" in r["map-caption.children"], "isolated class not announced")
    again = call("bivsel.data", {**v, "bivsel.data": 8}, ('{"index":8,"type":"biv"}.n_clicks',), "legend click again").get("bivsel.data", "x")
    expect(again is None, "second click should show all classes")
    return "counts in the 3x3 legend · click isolates 'frequent and long' · click again restores"


check("interactive bivariate legend", _legend)


def _uncertainty_fade():
    r = call("map.figure", {**S, "mapstate.data": {"zoom": 9.0, "center": ALGIERS}}, ("mapstate.data",), "bivariate r7 opacity")
    tr = [t for t in r["map.figure"]["data"] if t.get("name") == "cells"][0]
    op = tr["marker"]["opacity"]
    expect(isinstance(op, list) and 0.45 in op and 0.9 in op, "bivariate cells are not faded by evidence")
    cd = tr["customdata"]
    expect(all((o == 0.9) == str(c[13]).startswith("reliable") for o, c in zip(op, cd)), "fade does not match the evidence label")
    return f"{op.count(0.45):,} uncertain cells faded, {op.count(0.9):,} reliable at full strength (r7, Algiers)"


check("uncertainty built into the bivariate map", _uncertainty_fade)


def _backtest():
    st = {**S, "view.value": "backtest", "mapstate.data": {"zoom": 9.0, "center": ALGIERS},
          "window.data": {"start": "2024-03-10T00:00:00", "end": "2024-03-17T00:00:00"}}
    r = call("map.figure", st, ("view.value",), "backtest week 10-16 Mar")
    cap, lg, cd = r["map-caption.children"], texts(r["legend.children"]), cells(r["map.figure"])
    expect("backtest week Sun 10 Mar" in cap and "within their 80 % interval" in cap and "Backtest" in lg and cd, f"backtest: {cap[:120]}")
    expect(all("Backtest week" in c[14] for c in cd), "backtest tooltips missing")
    other = call("map.figure", {**st, "window.data": FULL}, ("window.data",), "backtest default week")["map-caption.children"]
    expect("Sun 24 Mar" in other and "set the window to a March 2024 week" in other, "default backtest week")
    return cap.split(" · ")[2][:110] if len(cap.split(" · ")) > 2 else cap[:110]


check("AI backtest explorer", _backtest)


def _zones():
    ins = texts(call("inspector.children", S, ("window.data",), "priorities"))
    expect("Where to act first" in ins and "Rank check" in ins, "priority zones missing")
    clicks = [{"id": {"index": 1, "type": "zone-go"}, "property": "n_clicks", "value": 1}]
    v = {**S, '{"index":["ALL"],"type":"zone-go"}.n_clicks': clicks}
    r = call("mapstate.data", v, ('{"index":1,"type":"zone-go"}.n_clicks',), "zone go", hint="zone-go")
    expect(r.get("mapstate.data", {}).get("fly") == 1 and r.get("selected.data", {}).get("res") == 7, f"zone go: {r}")
    import re as _re
    m = _re.search(r"1 ([A-Z][^0-9]*?(?: \d+ km \w+)?) \d+ cells", ins)
    return f"zone #1 {m.group(1) if m else ''} · fly to zoom {r['mapstate.data']['zoom']:.1f} · worst r7 cell selected"


check("priority zones (where to act first)", _zones)


def _tour():
    step = call("tour.data", {**S, "tour-open.n_clicks": 1, "tour.data": None}, ("tour-open.n_clicks",), "tour open").get("tour.data")
    expect(step == 0, f"tour open -> {step}")
    seen = []
    first = call("window.data", {**S, "tour.data": 0, "mapstate.data": S["mapstate.data"]}, ("tour.data",), "tour step count", hint="tour")
    m = re.search(r"Guided tour · 1 / (\d+)", texts(first.get("tour-text.children")))
    N = int(m.group(1)) if m else 8
    for k in range(N):
        # started with filters on (review 5): every step must restore neutral filters, or it narrates unfiltered facts on filtered maps
        r = call("window.data", {**S, "tour.data": k, "mapstate.data": S["mapstate.data"], "hours.value": [7, 9], "daytypes.value": ["weekend"],
                                 "mob.value": "stationary", "resmode.value": "r8"}, ("tour.data",), f"tour step {k + 1}", hint="tour")
        expect(r.get("tour-box.style", {}).get("display") in ("block", "flex") and texts(r.get("tour-text.children")), f"tour step {k + 1} empty")
        expect(r.get("hours.value") == [0, 24] and r.get("mob.value") == "all" and len(r.get("daytypes.value") or []) == 3
               and r.get("resmode.value") == "auto", f"tour step {k + 1} kept the user's filters: {[r.get(x) for x in ('hours.value', 'mob.value', 'daytypes.value', 'resmode.value')]}")
        seen.append(r.get("view.value") or "-")
        # stepping BACK must land on the step's own state: every step sets every output (no carry-over from the previous one)
        unset = [o for o in ("window.data", "view.value", "bpreset.value", "selected.data", "tabs.value", "finding.data",
                             "bivsel.data", "seg.data", "player.disabled") if o not in r]
        expect(not unset, f"tour step {k + 1} leaves {unset} to whatever the previous step set")
        expect("mapstate.data" in r or r.get("fitmap.data"), f"tour step {k + 1} sets no map position")
        if N == 8 and k == 2:
            expect(r.get("player.disabled") is False and r.get("play.children") == "⏸ Pause", "tour step 3 should play the year")
        if N == 8 and k == 4:
            sg = r.get("seg.data") or {}
            expect(sg.get("start") and sg.get("ctx"), "tour step 5 should isolate a drop (with its window)")
            w4 = r["window.data"]
            expect(sg.get("ctx", "").startswith(f"{w4['start']}|{w4['end']}|"), f"tour step 5 drop picked under another window: {sg.get('ctx')}")
            kept = call("seg.data", {**S, "window.data": w4, "seg.data": sg}, ("hours.value",), "tour drop survives its filter reset")
            expect(kept.get("seg.data", "x") == "x", "tour step 5: the filter reset wipes the isolated drop")
    nxt = call("tour.data", {**S, "tour-next.n_clicks": 1, "tour.data": N - 1}, ("tour-next.n_clicks",), "tour end").get("tour.data", "x")
    expect(nxt is None, "tour should close after the last step")
    expect(N != 8 or seen[6] == "evidence", f"tour step 7 should show the Evidence view: {seen}")
    expect(seen[-1] == "forecast", f"the last tour step should end on the forecast decision: {seen}")
    return f"{N} steps · every output set at every step (back = forward) · filters reset · views " + " → ".join(seen)


def _ribbon():
    rb = call("ribbon.figure", {**S, "window.data": WIN["ramadan23"]}, ("window.data",), "history ribbon")["ribbon.figure"]
    names = [t.get("name") for t in rb["data"]]
    expect("day in the period" in names and "no data" in names, f"ribbon traces: {names}")
    n_in = sum(len(t["x"]) for t in rb["data"] if t.get("name") == "day in the period")
    expect(25 <= n_in <= 31, f"Ramadan 2023 window should ink ~29 days, got {n_in}")
    w1 = call("window.data", {**S, "ribbon.clickData": {"points": [{"x": "2023-06-01"}]}}, ("ribbon.clickData",), "ribbon click")["window.data"]
    expect(w1["start"].startswith("2023-06-01") and w1["end"].startswith("2023-06-02"), f"ribbon click -> {w1}")
    w2 = call("window.data", {**S, "ribbon.selectedData": {"range": {"x": ["2023-07-10 05:00", "2023-08-13 19:00"]}}},
              ("ribbon.selectedData",), "ribbon drag")["window.data"]
    expect(w2["start"].startswith("2023-07-10") and w2["end"].startswith("2023-08-14"), f"ribbon drag -> {w2}")
    pl_ = call("player.disabled", {**S, "player.disabled": False, "ribbon.clickData": {"points": [{"x": "2023-06-01"}]}},
               ("ribbon.clickData",), "ribbon pauses")
    expect(pl_.get("player.disabled") is True, "a ribbon click should pause playback")
    return f"Ramadan 2023 inked ({n_in} days) · click → 1 day · drag → {w2['start'][:10]} .. {w2['end'][:10]} · pauses playback"


check("history ribbon on the first screen", _ribbon)


check("guided demo tour", _tour)


def _headlines():
    ins = texts(call("inspector.children", S, ("window.data",), "headlines"))
    expect("Executive summary" in ins and "of all weak-signal time" in ins and "a hidden incident" in ins and "likely to get worse next week" in ins
           and "GPS errors" in ins and "→" in ins,
           "headlines missing on the opening view")
    got = {}
    for b in ("hl-zone", "hl-disc", "hl-traj", "hl-bt", "hl-rise", "hl-gps"):
        r = call("window.data", {**S, f"{b}.n_clicks": 1}, (f"{b}.n_clicks",), b, hint="hl-zone")
        got[b] = r.get("view.value")
    expect(got == {"hl-zone": "bivariate", "hl-disc": "change", "hl-traj": "trajectory", "hl-bt": "backtest", "hl-rise": "forecast",
                   "hl-gps": "bivariate"},
           f"headline actions {got}")
    import re as _re
    m = _re.search(r"(\d+) % hl-n", ins)                     # hero number of the first headline (drop-time share)
    dq = texts(call("ai-body.children", {**S, "tabs.value": "dq"}, ("tabs.value",), "gps week")["dq-body.children"])
    g = _re.search(r"(\d+) % of all ([\d,]+) GPS jumps", dq)
    expect(g and int(g.group(1)) >= 80, "GPS jump week missing from the Quality tab")
    return (f"{m.group(1) if m else 0} % of drop time in one zone · 6 hero headlines, each opens its evidence · "
            f"{g.group(1)} % of {g.group(2)} GPS jumps in the 8 days from the collector restart")


check("opening headlines", _headlines)


def _cvd():
    seen = []
    for n in (1, 2, 3, 4):
        r = call("page.className", {"cvd.n_clicks": n}, ("cvd.n_clicks",), f"cvd {n}")
        seen.append(r["page.className"].replace("page", "").strip() or "normal")
    expect(seen == ["cvd-deuteranopia", "cvd-protanopia", "cvd-tritanopia", "normal"], f"cvd cycle {seen}")
    return " → ".join(seen)


check("colour-vision preview", _cvd)


def _find_ids(node, out):
    """(text, disc-go index) pairs from a rendered Discover list."""
    if isinstance(node, dict):
        props = node.get("props", {})
        if isinstance(props.get("id"), dict) and props["id"].get("type") == "disc-go":
            out.append(props["id"]["index"])
        for v in node.values():
            _find_ids(v, out)
    elif isinstance(node, list):
        for v in node:
            _find_ids(v, out)
    return out


def _review2():
    notes = []
    # 1. a change from zero is 'new', never +27,400 %; 0 -> 275 -> 0 -> 0 -> 0 is a one-week spike
    for flt in ("all", "up", "down", "spike"):
        call("discover-body.children", {"disc-filter.value": flt}, ("disc-filter.value",), f"discover {flt}")
    body = call("discover-body.children", {"disc-filter.value": "spike"}, ("disc-filter.value",), "spikes")["discover-body.children"]
    rows = body["props"]["children"]
    djanet = None
    for r in rows:
        t = texts(r)
        if "Djanet 134 km W" in t:
            djanet = _find_ids(r, [])[0]
            expect("new" in t and "27,400" not in t and "27400" not in t, f"zero baseline shown as a percentage: {t[:120]}")
    expect(djanet is not None, "the 0 -> 275 -> 0 Djanet case should be listed among one-week spikes")
    v = {**S, '{"index":["ALL"],"type":"disc-go"}.n_clicks': [{"id": {"index": djanet, "type": "disc-go"}, "property": "n_clicks", "value": 1}],
         '{"index":["ALL"],"type":"disc-child"}.n_clicks': []}
    inv = call("window.data", v, ('{"index":%d,"type":"disc-go"}.n_clicks' % djanet,), "investigate Djanet", hint="disc-go")
    f = inv["finding.data"]
    expect(f["n_prev"] == 0 and f["episode"] == "one-week spike" and f["cell_pct"] is None, f"Djanet: {f['n_prev']} {f['episode']} {f['cell_pct']}")
    card = {**S, "window.data": inv["window.data"], "selected.data": inv["selected.data"], "finding.data": f}
    expect("(new)" in texts(call("inspector.children", card, ("finding.data",), "Djanet card")), "case card should say 'new'")
    notes.append(f"Djanet #{djanet}: 0 -> {f['n_now']} = new, one-week spike")
    # 2. 08-09 against the previous hour: B keeps its own clock hour (07-08 had 2,033 drops)
    c = texts(call("compare-body.children", {**S, "window.data": WIN["hour"], "bpreset.value": "prev"}, ("bpreset.value",), "hour vs previous hour"))
    expect("2,033" in c, f"previous hour should show its 2,033 drops: {c[:200]}")
    notes.append("07-08 h = 2,033")
    # 3. the case card belongs to its two weeks
    away = texts(call("inspector.children", {**card, "window.data": WIN["ramadan23"]}, ("window.data",), "card elsewhere"))
    expect("Investigation" not in away, "case card still shown in an unrelated period")
    # 4. headlines say exactly what the classifications establish
    hl = texts(call("inspector.children", S, ("window.data",), "headline wording"))
    expect("problems all year round" in hl and "for similar areas" in hl, "headline wording")   # business edition
    # 5. the zone rank check uses the same metric as the ranking
    expect("same drop-time ranking" in hl, "rank check must use the ranking's own metric")
    return " · ".join(notes) + " · card scoped to its weeks · precise headlines · same-metric rank check"


check("review fixes (zero baselines, hourly B, card scope, headlines, rank check)", _review2)


def _forensics():
    ids = [{"id": {"index": 1, "type": "disc-go"}, "property": "n_clicks", "value": 1}]
    v = {**S, '{"index":["ALL"],"type":"disc-go"}.n_clicks': ids, '{"index":["ALL"],"type":"disc-child"}.n_clicks': []}
    inv = call("window.data", v, ('{"index":1,"type":"disc-go"}.n_clicks',), "investigate #1", hint="disc-go")
    card = texts(call("inspector.children", {**S, "window.data": inv["window.data"], "selected.data": inv["selected.data"],
                                             "finding.data": inv["finding.data"]}, ("finding.data",), "forensic card"))
    for needle in ("When exactly", "Thursday 01 June 2023, 1,549 drops", "Robust to data quality", "745 → 2,449", "703 drops while moving, 302 stationary and 544 of unknown mobility", "cannot prove a network",
                   "✔ significant · z = 39", "✔ robust drops 745 → 2,449", "• area-wide signature"):
        expect(needle in card, f"case card lacks '{needle}'")
    day = call("window.data", {"case-days.clickData": {"points": [{"x": "2023-06-01"}]}}, ("case-days.clickData",), "open the day", hint="case-days")
    expect(day.get("window.data") == {"start": "2023-06-01T00:00:00", "end": "2023-06-02T00:00:00"}, f"open day: {day}")
    return "Oran: Thu 01 Jun 2023 = 1,549 drops · robust 745 → 2,449 · 703 moving / 302 stationary / 544 unknown, no causal overclaim · click opens the day"


check("case forensics (Oran spike)", _forensics)


def _case_export():
    f = call("window.data", {**S, '{"index":["ALL"],"type":"disc-go"}.n_clicks': [{"id": {"index": 1, "type": "disc-go"}, "property": "n_clicks", "value": 1}],
                             '{"index":["ALL"],"type":"disc-child"}.n_clicks': []}, ('{"index":1,"type":"disc-go"}.n_clicks',), "investigate #1",
             hint="disc-go")["finding.data"]
    v = {**S, "finding.data": f, '{"index":["ALL"],"type":"case-export"}.n_clicks': [{"id": {"index": 0, "type": "case-export"}, "property": "n_clicks", "value": 1}]}
    r = call("case-md.data", v, ('{"index":0,"type":"case-export"}.n_clicks',), "export case", hint="case-export")
    md = (r.get("case-md.data") or {}).get("content", "")
    for needle in ("# Investigation #1: Oran 12 km SW", "**Checks:** ✔ significant", "745 → 2,449", "cannot prove a network cause"):
        expect(needle in md, f"exported case lacks '{needle}'")
    return f"{r['case-md.data']['filename']} · {len(md):,} characters of Markdown, verdict + forensics + caveats"


check("export an investigation (Markdown brief)", _case_export)


def _operator():
    sel = {"cell": "87395a481ffffff", "res": 7}
    ins = texts(call("inspector.children", {**S, "selected.data": sel}, ("selected.data",), "forecast in context"))
    expect("Forecast in context" in ins and "80 % interval" in ins, "forecast in context missing")
    expect("Algiers" in ins, "place name missing in the inspector header")
    dl = call("zones-csv.data", {**S, "zones-dl.n_clicks": 1}, ("zones-dl.n_clicks",), "action list csv")["zones-csv.data"]
    head = dl["content"].splitlines()[0]
    expect(head.startswith("priority,place,lat,lon") and "rank_shift_without_doubtful_drops" in head, f"csv header {head}")
    return f"forecast in context + place name in the inspector · action list CSV ({len(dl['content'].splitlines()) - 1} zones, {dl['filename']})"


check("operator tools (forecast in context, place names, action list)", _operator)


def _seasonality():
    f = call("profile-hour.figure", {**S, "rhythm-mode.value": "month", "daytypes.value": ["workday"]}, ("rhythm-mode.value",), "rhythm by month")["profile-hour.figure"]
    hm = [t for t in f["data"] if t.get("type") == "heatmap"][0]
    labels = hm["y"]
    expect(len(labels) == 13 and any("Ramadan" in l for l in labels) and sum("no data" in l for l in labels) == 2, f"month rows {labels}")
    pk = [t for t in f["data"] if t.get("name") == "peak hour"][0]
    peaks = dict(zip(pk["y"], pk["x"]))
    return "13 month rows (Oct-Nov 2023 no data) · peak hour " + ", ".join(f"{k.split(' ·')[0]} {v}h" for k, v in list(peaks.items())[:3]) + " ..."


check("seasonality small multiples (rhythm by month)", _seasonality)


def _place_findings():
    sel = {"cell": "863823047ffffff", "res": 6}
    resp = call("inspector.children", {**S, "selected.data": sel}, ("selected.data",), "discoveries here")["inspector.children"]
    ins = texts(resp)
    expect("Discoveries here" in ins, "place findings missing")
    ids = []

    def walk(n):
        if isinstance(n, dict):
            i = n.get("props", {}).get("id")
            if isinstance(i, dict) and i.get("type") == "cell-disc":
                ids.append(i["index"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(resp)
    expect(ids, "no Investigate button for this place")
    v = {**S, '{"index":["ALL"],"type":"disc-go"}.n_clicks': [], '{"index":["ALL"],"type":"disc-child"}.n_clicks': [],
         '{"index":["ALL"],"type":"cell-disc"}.n_clicks': [{"id": {"index": ids[0], "type": "cell-disc"}, "property": "n_clicks", "value": 1}]}
    inv = call("window.data", v, ('{"index":%d,"type":"cell-disc"}.n_clicks' % ids[0],), "investigate from a place", hint="cell-disc")
    expect(inv.get("view.value") == "change" and inv.get("finding.data", {}).get("rank") == ids[0], "investigate from the inspector failed")
    return f"Oran r6 cell: {len(ids)} discoveries listed · Investigate opens finding #{ids[0]}"


check("discoveries for any inspected place", _place_findings)


def _menu_sync():
    sp = lambda wd, cur, paused=True: call("preset.value", {**S, "window.data": wd, "preset.value": cur, "player.disabled": paused},  # noqa: E731
                                           ("window.data",), "menu sync").get("preset.value", "unchanged")
    a = sp({"start": "2023-05-28T00:00:00", "end": "2023-06-04T00:00:00"}, "all")
    b = sp(WIN["day"], "custom")
    c = sp(WIN["week"], "custom", paused=False)
    d = sp(FULL, "all")
    # while playing, a week equal to a preset leaves the menu on 'custom' (no update): never mistaken for a user's choice
    expect(a == "custom" and b == "day" and c == "unchanged" and d == "unchanged", f"menu sync {a} {b} {c} {d}")
    loop = call("window.data", {**S, "preset.value": "day", "window.data": WIN["day"]}, ("preset.value",), "no loop").get("window.data", "no_update")
    expect(loop == "no_update", "a synchronised menu must not re-set the window")
    return "custom window shown when brushed/stepped · preset recognised · never a real preset while playing · no feedback loop"


check("time-window menu mirrors the window", _menu_sync)


def _rise():
    ai = texts(call("ai-body.children", {**S, "tabs.value": "ai"}, ("tabs.value",), "rise list")["ai-body.children"])
    expect("Expected to rise next week" in ai and "Backtest of this list" in ai, "expected-to-rise list or its backtest missing")
    clicks = [{"id": {"index": 0, "type": "rise-chart"}, "property": "clickData", "value": {"points": [{"customdata": 0}]}}]
    v = {**S, '{"index":["ALL"],"type":"rise-chart"}.clickData': clicks}
    r = call("view.value", v, ('{"index":0,"type":"rise-chart"}.clickData',), "rise chart click", hint="rise-chart")
    sel = r.get("selected.data") or {}
    expect(r.get("view.value") == "forecast" and sel.get("res") == 7 and r.get("tabs.value") == "inspect", f"rise go: {r}")
    ins = texts(call("inspector.children", {**S, "selected.data": sel, "view.value": "forecast"}, ("selected.data",), "rise inspector"))
    expect("Why this forecast" in ins and "expects a rise" in ins, "forecast explanation missing in the inspector")
    m = call("map.figure", {**S, "view.value": "forecast", "mapstate.data": r["mapstate.data"]}, ("view.value",), "forecast r7 map")["map.figure"]
    hov = json.dumps(m)
    expect("main drivers" in hov, "SHAP drivers missing from forecast tooltips")
    expect("Expected to rise next week" in hov, "rising cells not ringed on the forecast map")
    expect("The holiday adjustment, exposed" in ai, "national holiday factor not shown")
    import re as _re
    bt = _re.search(r"\((\d+) cells flagged\): (\d+) % of them rose.*?against (\d+) %", ai)
    expect("It held in each of the 4 weeks" in ai, "the per-week backtest of the rise list is missing")
    return (f"chart click → forecast map at r7, cell inspected with its drivers · backtest: {bt.group(2)} % of {bt.group(1)} flagged rose vs "
            f"{bt.group(3)} % at a similar level, in each of the 4 weeks" if bt else "list ok")


check("AI: expected to rise next week (explained, backtested)", _rise)


def _overflow():
    # review 3: whole history with hours 00-23 summed 16 M Int32 durations and wrapped to a negative mean drop
    out = {}
    for hrs in ([0, 24], [0, 23], [1, 24]):
        r = call("k-n.children", {**S, "hours.value": hrs}, ("hours.value",), f"kpis hours {hrs}")
        out[tuple(hrs)] = texts(r.get("k-dur.children"))
    import re as _re
    vals = {k: float(_re.search(r"(-?[\d.]+)\s*min", v).group(1)) for k, v in out.items()}
    expect(all(3.0 <= v <= 4.0 for v in vals.values()), f"mean drop must stay ~3.5 min for any hour range: {vals}")
    return " · ".join(f"hours {k[0]:02d}-{k[1]:02d}: {v} min" for k, v in vals.items())


check("mean drop never overflows (hour filters on the whole history)", _overflow)


def _movers():
    wk = {"start": "2023-05-28T00:00:00", "end": "2023-06-04T00:00:00"}
    resp = call("compare-body.children", {**S, "window.data": wk, "bpreset.value": "prev"}, ("bpreset.value",), "movers")
    txt = texts(resp)
    expect("Where it moved most" in txt and "Oran" in txt, "the Oran week should list Oran among the places that moved")
    import re as _re
    ids = []

    def walk(n):
        if isinstance(n, dict):
            i = n.get("props", {}).get("id")
            if isinstance(i, dict) and i.get("type") == "mover-go":
                ids.append(i["index"])
            for x in n.values():
                walk(x)
        elif isinstance(n, list):
            for x in n:
                walk(x)
    walk(resp)
    expect(ids, "no Go button on the movers")
    v = {**S, '{"index":["ALL"],"type":"mover-go"}.n_clicks': [{"id": {"index": ids[0], "type": "mover-go"}, "property": "n_clicks", "value": 1}]}
    r = call("view.value", v, ('{"index":"%s","type":"mover-go"}.n_clicks' % ids[0],), "mover go", hint="mover-go")
    expect(r.get("view.value") == "change" and (r.get("selected.data") or {}).get("res") == 6, f"mover go: {r}")
    first = _re.search(r"[▲▼] ([^0-9]+?) \d", txt)
    return f"Oran week vs previous: {len(ids)} movers, first: {first.group(1).strip() if first else '?'} · Go → change map, r6 cell selected"


check("compare: where it moved most", _movers)


def _cmp_suggest():
    resp = call("compare-body.children", {**S, "window.data": FULL, "bpreset.value": "prev"}, ("bpreset.value",), "compare suggestions")
    txt = texts(resp)
    expect("Try a comparison" in txt, "the 'nothing to compare' state should offer one-click comparisons")
    got = []
    for k, (start, b) in enumerate([("2023-03-23", "all"), ("2023-06-01", "winter"), ("2024-03-", "yoy"), ("2023-05-28", "prev")]):
        v = {**S, '{"index":["ALL"],"type":"cmp-go"}.n_clicks': [{"id": {"index": k, "type": "cmp-go"}, "property": "n_clicks", "value": 1}]}
        r = call("window.data", v, ('{"index":%d,"type":"cmp-go"}.n_clicks' % k,), f"compare suggestion {k}", hint="cmp-go")
        expect(r.get("window.data", {}).get("start", "").startswith(start) and r.get("bpreset.value") == b, f"suggestion {k}: {r}")
        body = texts(call("compare-body.children", {**S, "window.data": r["window.data"], "bpreset.value": b}, ("bpreset.value",), f"suggested comparison {k}"))
        expect("A vs B" in body, f"suggestion {k} gives no comparison: {body[:120]}")
        got.append(b)
    return "whole history vs previous → 4 one-click comparisons, each yields a full A vs B table (" + ", ".join(got) + ")"


check("compare: one-click suggestions", _cmp_suggest)


def _drill_decision():
    import datetime as _dt
    tour = call("window.data", {**S, "tour.data": 4, "mapstate.data": S["mapstate.data"]}, ("tour.data",), "tour last step", hint="tour")
    t7 = texts(tour.get("tour-text.children"))
    sel = tour.get("selected.data") or {}
    expect(tour.get("view.value") == "forecast" and sel.get("res") == 7, f"tour step 8 should open an r7 cell on the forecast map: {sel}")
    expect("carries" in t7 and "past forecasts" in t7 and ("watch it" in t7 or "field check" in t7), f"tour step 8 text: {t7[:160]}")
    fnd = tour.get("finding.data")
    card = texts(call("inspector.children", {**S, "selected.data": {"cell": fnd["cell_s"], "res": int(fnd["res"])}, "finding.data": fnd,
                                             "window.data": {"start": fnd["week"] + "T00:00:00",
                                                             "end": (_dt.date.fromisoformat(fnd["week"]) + _dt.timedelta(days=7)).isoformat() + "T00:00:00"}},
                      ("selected.data",), "case card drill"))
    expect("Where exactly (r7" in card and "Then what?" in card and "Suggested action" in card, f"case card drill-down: {card[:200]}")
    ins = texts(call("inspector.children", {**S, "selected.data": sel, "view.value": "forecast", "window.data": FULL}, ("selected.data",), "r7 decision"))
    expect(ins.find("Forecast in context") < ins.find("Drops in window") and "own track record" in ins and "Suggested action" in ins,
           "forecast view: the forecast, its track record and the action should lead the inspector")
    v = {**S, '{"index":["ALL"],"type":"drill-go"}.n_clicks': [{"id": {"index": sel["cell"], "type": "drill-go"}, "property": "n_clicks", "value": 1}]}
    g = call("view.value", v, ('{"index":"%s","type":"drill-go"}.n_clicks' % sel["cell"],), "drill go", hint="drill-go")
    expect(g.get("view.value") == "forecast" and (g.get("selected.data") or {}).get("cell") == sel["cell"], f"drill go: {g}")
    rec = ins[ins.find("own track record"):][:90]
    return f"Oran → r7 {sel['cell']} · {rec} · tour step 8 ends on a rule-based action"


check("discovery → r7 drill-down → forecast → track record → action", _drill_decision)


def _eligibility():
    import re as _re
    ms = {"zoom": 9.3, "center": {"lat": 35.62, "lon": -0.69}}
    caps = []
    for wd in (FULL, WIN["day"], {"start": "2023-10-15T00:00:00", "end": "2023-10-22T00:00:00"}):   # whole history, one day, a no-data week
        r = call("map.figure", {**S, "view.value": "forecast", "mapstate.data": ms, "window.data": wd}, ("window.data",), "forecast map by window")
        cap = texts(r.get("map-caption.children"))
        m = _re.search(r"of ([\d,]+) cells forecast", cap)
        expect(m and "whatever the window" in cap and ">= 5 drops above it" in cap, f"forecast caption: {cap[:200]}")
        overlay = json.dumps(r.get("map.figure", {}).get("layout", {}).get("annotations", []))
        expect("NO DATA" not in overlay, "a forecast map must not be covered by the window's NO DATA overlay")
        caps.append(m.group(1) if m else "?")
    expect(len(set(caps)) == 1, f"forecast cells should not depend on the window: {caps}")
    return f"r7 forecast cells = {caps[0]} for the whole history, one day and a no-data week · ring rule in full"


check("AI eligibility: the forecast map ignores the time window", _eligibility)


def _case(rank):
    ids = [{"id": {"index": rank, "type": "disc-go"}, "property": "n_clicks", "value": 1}]
    vals = {**S, '{"index":["ALL"],"type":"disc-go"}.n_clicks': ids, '{"index":["ALL"],"type":"disc-child"}.n_clicks': []}
    inv = call("window.data", vals, ('{"index":%d,"type":"disc-go"}.n_clicks' % rank,), f"investigate #{rank}", hint="disc-go")
    st = {**S, "window.data": inv["window.data"], "selected.data": inv["selected.data"], "finding.data": inv["finding.data"],
          "view.value": "change", "mapstate.data": inv["mapstate.data"]}
    return texts(call("inspector.children", st, ("finding.data",), f"case card #{rank}"))


def _drill_sums():
    import re as _re
    c1, c69, c281 = _case(1), _case(69), _case(281)
    m = _re.search(r"carries (\d+) % of the extra drops", c1)
    expect(m and 40 <= int(m.group(1)) <= 100 and "shift inside" not in c1, f"#1 drill: {c1[c1.find('Where exactly'):][:160]}")
    expect("shift inside the cell" in c69 and "net excess" in c69, "#69: offsetting sub-cells should be reported")
    expect("Where exactly (r7" not in c281, "#281 (share up while drops fell, no dominant sub-cell) must not name a sub-cell")
    pcts = [int(x) for x in _re.findall(r"carries (\d+) % of the", c1 + c69)]
    expect(all(p <= 100 for p in pcts), f"a drill-down share above 100 %: {pcts}")
    return f"#1 {m.group(1) if m else '?'} % of the extra drops · #69 offset reported · #281 no sub-cell claimed · shares <= 100 %"


check("drill-down on the tested quantity (excess, usable days, offsets)", _drill_sums)


def _live_review():
    """Findings of a live browser review (Codex): Reset, empty day types, hourly weekly rhythm, honest inspector, on-map callouts."""
    import re as _re
    # 1. no callback may mix always-present inputs with inputs that exist only on some screens: it would silently never fire
    lay_ids = set(_re.findall(r'"id":\s*"([^"]+)"', json.dumps(_http("/_dash-layout")[1])))
    trap = []
    for d in DEPS.values():
        plain = [i["id"] for i in d["inputs"] if isinstance(i["id"], str) and not i["id"].startswith("{")]   # pattern ids: fine
        if len(d["inputs"]) > 1 and any(i in lay_ids for i in plain) and any(i not in lay_ids for i in plain):
            trap.append(plain)
    expect(not trap, f"callbacks that never fire while a screen-dependent input is absent: {trap}")
    rs = call("hours.value", {**S, "reset.n_clicks": 1}, ("reset.n_clicks",), "reset everything", hint="reset")
    expect(rs.get("view.value") == "bivariate" and rs.get("resmode.value") == "auto" and rs.get("tabs.value") == "inspect"
           and rs.get("mob.value") == "all" and len(rs.get("daytypes.value") or []) == 3 and "tour.data" in rs, f"reset: {rs}")
    # 2. the hourly comparison's weekly rhythm counts that hour only, not the whole day
    cmp_ = call("compare-body.children", {**S, "window.data": WIN["hour"], "bpreset.value": "prev"}, ("bpreset.value",), "hour vs previous hour")
    figs = []

    def walk(n):
        if isinstance(n, dict):
            if isinstance(n.get("props", {}).get("figure"), dict):
                figs.append(n["props"]["figure"])
            for x in n.values():
                walk(x)
        elif isinstance(n, list):
            for x in n:
                walk(x)
    walk(cmp_)
    wk = figs[1]["data"] if len(figs) > 1 else []

    def nums(y):                     # Plotly 7 ships numeric arrays as base64 'bdata' blocks
        if isinstance(y, dict) and "bdata" in y:
            import base64, struct
            code = {"f8": "d", "f4": "f", "i4": "i", "i2": "h", "i1": "b", "u1": "B", "u2": "H", "u4": "I", "i8": "q"}[y["dtype"]]
            raw = base64.b64decode(y["bdata"])
            return list(struct.unpack("<%d%s" % (len(raw) // struct.calcsize(code), code), raw))
        return [v for v in (y or []) if isinstance(v, (int, float))]
    ya, yb = ([sum(v for v in nums(t.get("y")) if v == v) for t in wk[:2]] + [0, 0])[:2]
    expect(len(wk) >= 2 and ya != yb and max(ya, yb) < 20000, f"hour vs previous hour, weekly rhythm A/B totals: {ya} / {yb}")
    # 3. honest inspector in a no-data window and for a forecast cell there
    oct_ = {"start": "2023-10-15T00:00:00", "end": "2023-10-22T00:00:00"}
    ins = texts(call("inspector.children", {**S, "window.data": oct_, "view.value": "forecast",
                                            "selected.data": {"cell": "873823041ffffff", "res": 7}}, ("selected.data",), "inspector, no-data week"))
    expect("no logging data" in ins and "Forecast in context" in ins, f"no-data inspector: {ins[:160]}")
    # 4. the isolated drop and the decision, spelled out on the map
    # business edition: a 5-step story without the drop step; the drop callout is asserted on main
    m8 = call("map.figure", {**S, "view.value": "forecast", "selected.data": {"cell": "873823041ffffff", "res": 7},
                             "mapstate.data": {"zoom": 9.3, "center": {"lat": 35.62, "lon": -0.69}}}, ("view.value",), "decision callout")
    ann8 = json.dumps(m8["map.figure"]["layout"].get("annotations", []))
    expect("WATCH" in ann8 or "FIELD CHECK" in ann8, "no on-map decision for a selected flagged cell")
    return (f"no screen-dependent callback trap · Reset restores view, hex size, tab, filters, tour · 1 h vs previous hour: "
            f"{ya:,.0f} vs {yb:,.0f} drops/day (not the full day) · no-data inspector honest · decision callout on the map")


check("live review fixes (Reset, day types, hourly rhythm, inspector, callouts)", _live_review)


def _final_review():
    import re as _re
    # AI maps at national zoom (auto size) are drawn at r5, never an empty "zoom in" map
    for view in ("forecast", "anomaly"):
        r = call("map.figure", {**S, "view.value": view, "mapstate.data": {"zoom": 4.6, "center": {"lat": 31.0, "lon": 2.6}}},
                 ("view.value",), f"{view} at national zoom")
        cap = texts(r.get("map-caption.children"))
        expect("H3 r5" in cap and "shown at r5" in cap and len(cells(r["map.figure"])) > 100, f"{view} at national zoom: {cap[:140]}")
    # a sub-day window entirely outside the hour filter says so (map overlay), instead of a blank map read as 'no drop'
    hw = {"start": "2024-02-14T08:00:00", "end": "2024-02-14T09:00:00"}
    r = call("map.figure", {**S, "window.data": hw, "hours.value": [12, 18]}, ("hours.value",), "hour filter excludes the window")
    expect("excludes this whole window" in json.dumps(r["map.figure"]["layout"].get("annotations", [])), "no 'hour filter excludes' overlay")
    # Reset also restores every chart's own control; Play starts on the first week, never on a stale whole-history frame
    rs = call("hours.value", {**S, "reset.n_clicks": 1}, ("reset.n_clicks",), "reset chart controls", hint="reset")
    expect(rs.get("ov-metric.value") == "n" and rs.get("zoom-metric.value") == "outage" and rs.get("rhythm-mode.value") == "window"
           and rs.get("disc-filter.value") == "all", f"reset chart controls: {rs}")
    pw = call("window.data", {**S, "window.data": FULL, "play.n_clicks": 1, "player.disabled": True}, ("play.n_clicks",), "play first frame")
    w0 = pw.get("window.data") or {}
    expect(w0.get("start", "").startswith("2023-03-05") and w0.get("end", "").startswith("2023-03-12"), f"play first frame: {w0}")
    leg = texts(call("map.figure", {**S, "view.value": "anomaly", "mapstate.data": {"zoom": 6.6, "center": {"lat": 35.5, "lon": 2.5}}},
                     ("view.value",), "anomaly legend").get("legend.children"))
    expect("data-quality screen" in leg and "end fix" in leg, "anomaly legend should explain the score and GPS jumps")
    return "AI maps clamp to r5 at national zoom · hour-filter overlay · Reset restores chart controls · Play starts on week 1 · anomaly explained"


check("final design review fixes (AI resolution, hour filter, reset, play, anomaly)", _final_review)


def _codex_round3():
    # 1. a narrow hour filter keeps missing days hatched in the daily zoom, never zeros
    z = call("zoom.figure", {**S, "window.data": FULL, "hours.value": [7, 9]}, ("hours.value",), "zoom 07-09 h")["zoom.figure"]
    nd = [t for t in z["data"] if "No data" in (t.get("name") or "")]
    n_nd = (len(nd[0]["x"]) if isinstance(nd[0]["x"], list) else 1) if nd else 0
    expect(n_nd >= 60, f"07-09 h filter: only {n_nd} no-data days hatched in the daily zoom")
    # 2. several inputs changed at once (Reset, tour): the overview is rebuilt, not just re-ranged
    ov = call("overview.figure", {**S, "window.data": FULL, "hours.value": [0, 24], "mob.value": "all", "ov-metric.value": "n"},
              ("window.data", "hours.value", "mob.value"), "overview after reset")["overview.figure"]
    expect(isinstance(ov, dict) and "data" in ov and "layout" in ov, "overview after a multi-input change must be rebuilt, not patched")
    # 3. an investigation opens with neutral filters, whatever was set before
    ids = [{"id": {"index": 1, "type": "disc-go"}, "property": "n_clicks", "value": 1}]
    vals = {**S, "hours.value": [7, 9], "mob.value": "stationary", '{"index":["ALL"],"type":"disc-go"}.n_clicks': ids,
            '{"index":["ALL"],"type":"disc-child"}.n_clicks': []}
    inv = call("window.data", vals, ('{"index":1,"type":"disc-go"}.n_clicks',), "investigate with filters", hint="disc-go")
    expect(inv.get("hours.value") == [0, 24] and inv.get("mob.value") == "all", f"investigate keeps the filters: {inv.get('hours.value')}")
    card = texts(call("inspector.children", {**S, "hours.value": [7, 9], "window.data": inv["window.data"], "selected.data": inv["selected.data"],
                                             "finding.data": inv["finding.data"]}, ("hours.value",), "case card with filters re-applied"))
    expect("Filters are on" in card, "the case card should say its numbers are as tested when filters are re-applied")
    return f"07-09 h: {n_nd} missing days stay hatched · overview rebuilt after Reset/tour · Investigate resets filters · card flags re-applied filters"


check("browser review round 3 (hour-filter gaps, stale charts, filtered investigations)", _codex_round3)


def _bdata(y):
    if isinstance(y, dict) and "bdata" in y:
        import base64, struct
        code = {"f8": "d", "f4": "f", "i4": "i", "i2": "h", "i1": "b", "u1": "B", "u2": "H", "u4": "I", "i8": "q"}[y["dtype"]]
        raw = base64.b64decode(y["bdata"])
        return list(struct.unpack("<%d%s" % (len(raw) // struct.calcsize(code), code), raw))
    return [v for v in (y or []) if isinstance(v, (int, float))]


def _kpi_zoom_agree():
    # Holiday-like days, 08:00-09:00: the KPI and the zoom chart's total must agree (an outage day's logged hour is no data)
    st = {**S, "window.data": FULL, "daytypes.value": ["holiday_like"], "hours.value": [8, 9], "zoom-metric.value": "started"}
    k = call("k-n.children", st, ("hours.value",), "KPI holiday-like 08-09")["k-n.children"]
    z = call("zoom.figure", st, ("hours.value",), "zoom holiday-like 08-09")["zoom.figure"]
    ok = [t for t in z["data"] if "No data" not in (t.get("name") or "")]
    tot = sum(sum(v for v in _bdata(t.get("y")) if v == v) for t in ok)
    kv = float(str(k).replace(",", "").replace(" k", "e3").replace(" M", "e6"))
    expect(abs(kv - tot) <= max(1.0, 0.002 * tot), f"KPI {k} vs zoom total {tot:,.0f}")
    cl = call("window.data", {**S, "tour.data": None, "mapstate.data": S["mapstate.data"]}, ("tour.data",), "tour closed", hint="tour")
    expect(cl.get("player.disabled") is True and cl.get("play.children") == "▶ Play", f"closing the tour should stop playback: {cl.get('player.disabled')}")
    return f"holiday-like 08-09 h: KPI {k} = zoom total {tot:,.0f} (outage-day hours left out of both) · closing the tour stops playback"


check("KPI and zoom totals agree under filters", _kpi_zoom_agree)


def _split():
    import re as _re
    r = call("map.figure", {**S, "view.value": "forecast", "mapstate.data": {"zoom": 6.1, "center": {"lat": 35.3, "lon": 3.0}}},
             ("view.value",), "forecast rings by action")
    rings = [t for t in r["map.figure"]["data"] if t.get("name") == "expected to rise (ring)"]
    cols = (rings[0]["marker"]["color"] if rings else [])
    n_dark, n_blue = sum(c != "#1b64be" for c in cols), sum(c == "#1b64be" for c in cols)
    ai = texts(call("ai-body.children", {**S, "tabs.value": "ai"}, ("tabs.value",), "ai tab split"))
    m = _re.search(r"(\d+) to check, (\d+) to watch", ai)
    expect(m and int(m.group(1)) == n_dark and int(m.group(2)) == n_blue and n_dark + n_blue > 0,
           f"AI split {m.group(0) if m else '?'} vs rings dark {n_dark} / blue {n_blue}")
    return f"{n_dark + n_blue} rings: {n_dark} dark (field check) + {n_blue} blue (watch), same split in the AI tab"


check("early-warning list split by each cell's own record", _split)


def _calib_csv():
    ai = texts(call("ai-body.children", {**S, "tabs.value": "ai"}, ("tabs.value",), "ai tab calibration"))
    expect("How honest is the 80 % interval" in ai and "close to chance" in ai and "flagged cells are different" in ai, "AI tab: calibration by size and per cell missing")
    r = call("rise-csv.data", {**S, "rise-dl.n_clicks": 1}, ("rise-dl.n_clicks",), "action list csv", hint="rise-dl")
    rx = call("rise-csv.data", {**S, "ex-dl.n_clicks": 1}, ("ex-dl.n_clicks",), "executive list csv", hint="ex-dl")
    expect((rx.get("rise-csv.data") or {}).get("filename", "").endswith(".csv"), "the executive view's download should give the same list")
    d = r.get("rise-csv.data") or {}
    body = d.get("content", "")
    lines = [x for x in body.splitlines() if x and not x.startswith("#")]
    expect(d.get("filename", "").endswith(".csv") and lines[0].startswith("priority,place,h3_r7") and len(lines) - 1 == 33,
           f"action list: {d.get('filename')} {len(lines) - 1} rows")
    acts = [x.split(",")[11] for x in lines[1:]]
    return f"calibration chart in the AI tab · {d.get('filename')}: {len(lines) - 1} cells, {acts.count('plan a field check')} check / {acts.count('watch')} watch"


check("AI: interval calibration + next week's action list (CSV)", _calib_csv)

# ---------------------------------------------------------------- report
bad = [r for r in RESULTS if not r[0]]
print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} checks passed · {len(TIMES)} callbacks · slowest:")
for t, name in sorted(TIMES, reverse=True)[:6]:
    print(f"  {t:6.2f} s  {name}")
sys.exit(1 if bad else 0)
