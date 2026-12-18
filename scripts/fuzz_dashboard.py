"""Randomised robustness test of the running dashboard (complements smoke_dashboard.py).

Draws random but reachable UI states - any time window (including no-data months, the outage, single
hours at the edges of the history), any hour range, day-type subset (even none), drop type, map view,
hexagon size, zoom/centre, comparison period, selected cell - and fires the main callbacks for each.
Every HTTP error is reported with the state that caused it, so it can be replayed.

    python scripts/fuzz_dashboard.py [n_states] [seed] [base_url]
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

N = int(sys.argv[1]) if len(sys.argv) > 1 else 60
SEED = int(sys.argv[2]) if len(sys.argv) > 2 else 7
BASE = (sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8050").rstrip("/")


def _http(path: str, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    rq = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(rq, timeout=300) as r:
        body = r.read()
        return r.status, (json.loads(body) if body else None)


DEPS = [d for d in _http("/_dash-dependencies")[1] if not d.get("clientside_function")]


def _dep(first: str) -> dict:
    for d in DEPS:
        o = re.sub(r"@[0-9a-f]+", "", d["output"])
        if o == first or o.startswith(f"..{first}..."):
            return d
    raise KeyError(first)


def call(first: str, values: dict, changed: tuple) -> dict:
    if first == "compare-body.children":          # computed only while its tab is open, as in the browser
        values = {**values, "tabs.value": "compare"}
    d = _dep(first)
    out = d["output"]
    parts = out.strip(".").split("...") if out.startswith("..") else [out]
    outs = [{"id": p.rsplit(".", 1)[0], "property": p.rsplit(".", 1)[1]} for p in parts]
    pack = lambda items: [values.get(f"{i['id']}.{i['property']}", []) if i["id"].startswith("{")  # noqa: E731
                          else {"id": i["id"], "property": i["property"], "value": values.get(f"{i['id']}.{i['property']}")} for i in items]
    payload = {"output": out, "outputs": outs if out.startswith("..") else outs[0], "inputs": pack(d["inputs"]),
               "state": pack(d.get("state", [])), "changedPropIds": list(changed)}
    status, body = _http("/_dash-update-component", payload)
    if status == 204:
        return {}
    resp = body.get("response", body)
    return {f"{i}.{p.split('@')[0]}": v for i, props in resp.items() for p, v in props.items()}


def options(layout) -> dict:
    """Every dropdown / radio / checklist option value in the page, by component id."""
    found = {}

    def walk(n):
        if isinstance(n, dict):
            p = n.get("props", {})
            if isinstance(p.get("id"), str) and isinstance(p.get("options"), list):
                found[p["id"]] = [o["value"] if isinstance(o, dict) else o for o in p["options"]
                                  if not (isinstance(o, dict) and o.get("disabled"))]
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(layout)
    return found


OPT = options(_http("/_dash-layout")[1])
need = ["view", "resmode", "bpreset", "ov-metric", "zoom-metric", "cal-metric", "rhythm-mode", "daytypes", "mob", "basemap"]
missing = [k for k in need if k not in OPT]
if missing:
    sys.exit(f"option lists not found in the layout: {missing}")

rng = random.Random(SEED)
H0, H1 = datetime(2023, 3, 1), datetime(2024, 4, 1)
SPANS = [timedelta(hours=1), timedelta(hours=3), timedelta(days=1), timedelta(days=3), timedelta(days=7),
         timedelta(days=30), timedelta(days=90), None]
HOTSPOTS = [(36.74, 3.06), (35.70, -0.63), (36.36, 6.61), (31.95, 5.32), (24.55, 9.48), (33.0, 1.5), (27.87, -0.29)]


def rand_window() -> dict:
    span = rng.choice(SPANS)
    if span is None:
        return {"start": H0.isoformat(), "end": H1.isoformat()}
    special = rng.random()
    if special < 0.15:      # inside the months without files
        start = datetime(2023, 10, 1) + timedelta(days=rng.randrange(55))
    elif special < 0.25:    # the collector outage
        start = datetime(2023, 12, 9) + timedelta(hours=rng.randrange(24 * 8))
    elif special < 0.35:    # the very edges of the history
        start = rng.choice([H0, H1 - span])
    else:
        start = H0 + timedelta(hours=rng.randrange(int((H1 - H0 - span).total_seconds() // 3600) + 1))
    start = start.replace(minute=0, second=0)
    return {"start": start.isoformat(), "end": min(start + span, H1).isoformat()}


def rand_state() -> dict:
    a = rng.randrange(0, 24)
    hours = [0, 24] if rng.random() < 0.6 else [a, rng.randrange(a + 1, 25)]
    dt = OPT["daytypes"]
    days = dt if rng.random() < 0.6 else rng.sample(dt, rng.randrange(0, len(dt) + 1))
    lat, lon = rng.choice(HOTSPOTS)
    z = rng.choice([4.6, 5.5, 6.5, 7.5, 8.6, 9.0, 10.0, 11.5])
    return {"window.data": rand_window(), "hours.value": hours, "daytypes.value": days,
            "mob.value": rng.choice(OPT["mob"]), "view.value": rng.choice(OPT["view"]), "resmode.value": rng.choice(OPT["resmode"]),
            "basemap.value": rng.choice(OPT["basemap"]), "bpreset.value": rng.choice(OPT["bpreset"]),
            "mapstate.data": {"zoom": z, "center": {"lat": lat + rng.uniform(-0.3, 0.3), "lon": lon + rng.uniform(-0.3, 0.3)}},
            "selected.data": None, "seg.data": None, "finding.data": None, "drawn.data": None, "bivsel.data": None,
            "player.disabled": True, "tabs.value": "inspect",
            "ov-metric.value": rng.choice(OPT["ov-metric"]), "zoom-metric.value": rng.choice(OPT["zoom-metric"]),
            "cal-metric.value": rng.choice(OPT["cal-metric"]), "rhythm-mode.value": rng.choice(OPT["rhythm-mode"])}


FAILS, n_calls, t0 = [], 0, time.time()
for k in range(N):
    s = rand_state()
    steps = [("map.figure", ("window.data",)), ("k-n.children", ("window.data",)), ("window-label.children", ("window.data",)),
             ("overview.figure", ("window.data",)), ("calendar.figure", ("window.data",)), ("profile-hour.figure", ("window.data",)),
             ("compare-body.children", ("window.data",)), ("inspector.children", ("window.data",)), ("zoom.figure", ("window.data",))]
    for first, changed in steps:
        try:
            r = call(first, s, changed)
            n_calls += 1
            if first == "map.figure":       # select a drawn hexagon for the inspector / zoom calls, as a click would
                tr = [t for t in r.get("map.figure", {}).get("data", []) if t.get("name") == "cells" and t.get("customdata")]
                if tr and rng.random() < 0.7:
                    cd = rng.choice(tr[0]["customdata"])
                    cap = r.get("map-caption.children", "")
                    m = re.search(r"H3 r(\d)", cap if isinstance(cap, str) else json.dumps(cap))
                    if m and isinstance(cd, list) and isinstance(cd[0], str):
                        s["selected.data"] = {"cell": cd[0], "res": int(m.group(1))}
                        r2 = call("map.figure", s, ("selected.data",))       # the selected-cell map with its drop segments
                        n_calls += 1
        except urllib.error.HTTPError as e:
            FAILS.append((first, e.code, e.read()[:200].decode("utf-8", "replace"), json.dumps(s)))
            print(f"FAIL state {k} {first}: HTTP {e.code}")
        except Exception as e:  # noqa: BLE001
            FAILS.append((first, "exc", repr(e)[:200], json.dumps(s)))
            print(f"FAIL state {k} {first}: {e!r}"[:200])
    if (k + 1) % 10 == 0:
        print(f"{k + 1}/{N} states · {n_calls} callbacks · {len(FAILS)} failures · {time.time() - t0:.0f} s", flush=True)

print(f"\n{N} random states, {n_calls} callbacks, {len(FAILS)} failures in {time.time() - t0:.0f} s (seed {SEED})")
for f in FAILS[:15]:
    print(" ", f[0], f[1], f[2][:120], "\n    state:", f[3][:400])
sys.exit(1 if FAILS else 0)
