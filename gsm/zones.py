"""Dead-zone zones: connected clusters of hot H3 cells, ranked by drops (REPORT §2.6).

A *hot* cell is an r7 cell (~5 km2) that, in the chosen window,
  * has reliable evidence (>= 30 drops, see classify.RELIABLE_N),
  * is in the top 10 % of drop rates (per usable day) among reliable cells, and
  * is degraded on >= 25 % of its usable days (recurring, not a one-off).
Hot cells that touch (H3 neighbours, k = 1) form one zone. Zones are ranked by total drops and
named after the nearest wilaya capital, so a planner gets a short "fix these first" list instead
of thousands of hexagons.
"""
from __future__ import annotations

import math

import h3
import polars as pl

ZONE_RES = 7
HOT_QUANTILE = 0.90
MIN_PERSIST = 0.25
R7_KM2 = 5.16                  # mean H3 r7 cell area
MIN_RELIABLE = 20              # fewer reliable cells than this: no zones (too little evidence)

# wilaya capitals and a few large towns (approximate centres), used only to name zones
CITIES = [
    ("Algiers", 36.754, 3.059), ("Oran", 35.697, -0.631), ("Constantine", 36.365, 6.615), ("Annaba", 36.900, 7.767),
    ("Blida", 36.470, 2.828), ("Batna", 35.555, 6.174), ("Setif", 36.191, 5.414), ("Sidi Bel Abbes", 35.190, -0.631),
    ("Biskra", 34.850, 5.733), ("Tebessa", 35.404, 8.124), ("Tlemcen", 34.878, -1.315), ("Bejaia", 36.751, 5.057),
    ("Tiaret", 35.371, 1.317), ("Tizi Ouzou", 36.717, 4.050), ("Chlef", 36.165, 1.335), ("Djelfa", 34.670, 3.263),
    ("Skikda", 36.876, 6.909), ("Mostaganem", 35.931, 0.089), ("Medea", 36.264, 2.754), ("Bordj Bou Arreridj", 36.073, 4.763),
    ("M'Sila", 35.706, 4.542), ("Ouargla", 31.949, 5.325), ("Ghardaia", 32.491, 3.673), ("Laghouat", 33.800, 2.865),
    ("Bechar", 31.617, -2.217), ("Jijel", 36.821, 5.767), ("Bouira", 36.380, 3.900), ("Boumerdes", 36.760, 3.480),
    ("Tipaza", 36.590, 2.448), ("Relizane", 35.737, 0.556), ("Mascara", 35.397, 0.140), ("Souk Ahras", 36.286, 7.951),
    ("Guelma", 36.462, 7.426), ("El Oued", 33.368, 6.867), ("Adrar", 27.874, -0.294), ("Tamanrasset", 22.785, 5.523),
    ("Hassi Messaoud", 31.680, 6.070), ("Khenchela", 35.436, 7.143), ("Oum El Bouaghi", 35.878, 7.114), ("Mila", 36.450, 6.264),
    ("Ain Defla", 36.264, 1.968), ("Saida", 34.830, 0.152), ("El Bayadh", 33.683, 1.019), ("Tissemsilt", 35.607, 1.811),
    ("Ain Temouchent", 35.298, -1.140), ("Naama", 33.267, -0.317), ("Touggourt", 33.106, 6.064), ("In Salah", 27.195, 2.483),
    ("Tindouf", 27.674, -8.147), ("Illizi", 26.483, 8.467), ("Djanet", 24.555, 9.485), ("In Amenas", 28.050, 9.633),
    ("Timimoun", 29.263, 0.231), ("El Menia", 30.579, 2.879), ("Bordj Badji Mokhtar", 21.330, 0.950), ("In Guezzam", 19.567, 5.767),
    ("Beni Abbes", 30.130, -2.170), ("Bou Saada", 35.213, 4.174), ("Barika", 35.389, 5.366), ("Aflou", 34.113, 2.102),
    ("Ouled Djellal", 34.420, 5.070), ("Messaad", 34.155, 3.500), ("Ain Oussera", 35.451, 2.906), ("Hassi R'Mel", 32.930, 3.270),
]
_COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def nearest_city(lat: float, lon: float) -> str:
    """'Blida 8 km NE' style label (approximate city centres)."""
    best = None
    for name, clat, clon in CITIES:
        dy = (lat - clat) * 111.2
        dx = (lon - clon) * 111.2 * math.cos(math.radians((lat + clat) / 2))
        d = math.hypot(dx, dy)
        if best is None or d < best[0]:
            best = (d, name, dx, dy)
    d, name, dx, dy = best
    if d < 3:
        return name
    return f"{name} {d:.0f} km {_COMPASS[int(((math.degrees(math.atan2(dx, dy)) + 360) % 360 + 22.5) // 45) % 8]}"


def find_zones(m: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
    """m: per-cell metrics at ZONE_RES (cell, n, rate, persist, unc, dur_mean, typology, clat, clon).

    Returns (zones ranked by drops, member cells with their zone rank)."""
    empty = (pl.DataFrame(schema={"rank": pl.UInt32, "cells": pl.UInt32, "drops": pl.Int64}),
             pl.DataFrame(schema={"cell": pl.UInt64, "rank": pl.UInt32}))
    rel = m.filter(pl.col("unc") == 0)
    if rel.height < MIN_RELIABLE:
        return empty
    thr = float(rel["rate"].quantile(HOT_QUANTILE))
    hot = rel.filter((pl.col("rate") >= thr) & (pl.col("persist") >= MIN_PERSIST)).sort("cell")
    if hot.is_empty():
        return empty
    ids = hot["cell"].to_list()
    pos = {c: i for i, c in enumerate(ids)}
    parent = list(range(len(ids)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, c in enumerate(ids):                       # union-find over H3 neighbours
        for nb in h3.grid_disk(h3.int_to_str(c), 1):
            j = pos.get(h3.str_to_int(nb))
            if j is not None:
                a, b = find(i), find(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    members = hot.with_columns(pl.Series("comp", [find(i) for i in range(len(ids))], dtype=pl.UInt32))
    w = pl.col("n").cast(pl.Float64)
    zones = (members.group_by("comp").agg(
        pl.len().cast(pl.UInt32).alias("cells"), pl.col("n").sum().cast(pl.Int64).alias("drops"),
        ((w * pl.col("dur_mean").fill_null(0)).sum() / 3600).alias("outage_h"),
        ((w * pl.col("clat")).sum() / w.sum()).alias("lat"), ((w * pl.col("clon")).sum() / w.sum()).alias("lon"),
        pl.col("clat").min().alias("lat0"), pl.col("clat").max().alias("lat1"),
        pl.col("clon").min().alias("lon0"), pl.col("clon").max().alias("lon1"),
        pl.col("persist").mean().alias("persist"),
        pl.col("rate").sum().alias("rate"),
        pl.col("typology").sort_by("n", descending=True).first().cast(pl.String).alias("main_type"),
        pl.col("cell").sort_by("n", descending=True).first().alias("top_cell"),
    ).sort(["drops", "comp"], descending=[True, False]).with_row_index("rank", offset=1))
    zones = zones.with_columns((pl.col("cells") * R7_KM2).alias("area_km2"),
                               pl.Series("place", [nearest_city(a, b) for a, b in zip(zones["lat"].to_list(), zones["lon"].to_list())]))
    members = members.join(zones.select("comp", "rank"), on="comp", how="left").select("cell", "rank")
    return zones.drop("comp"), members
