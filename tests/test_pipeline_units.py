"""Unit tests on *synthetic* rows only - the competition data is confidential
and never ships with the repo. Run: python -m pytest -q
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import h3
import polars as pl
import pytest

from gsm.aggregate import garwood, hourly_overlap, jeffreys
from gsm.classify import evidence_expr
from gsm.clean import FLAGS, MOB_MOBILE, MOB_STATIONARY, MOB_UNKNOWN, clean_events
from gsm.ingest import parse_events, read_raw_file, sniff_format
from gsm.io import file_date, folder_year_month

HEADER = ("EventDescription,EventStartDate,EventStartTime,EventEndDate,EventEndTime,"
          "EventValue,TotalDuration,StartLongLat,EndLongLat")


# ----------------------------------------------------------------------------- io
@pytest.mark.parametrize("folder,expected", [
    ("Août 2023", (2023, 8)), ("Décembre 2023", (2023, 12)), ("Février 2024", (2024, 2)),
    ("septembre 2023", (2023, 9)), ("Mars 2024", (2024, 3)),
])
def test_folder_year_month(folder, expected):
    assert folder_year_month(folder) == expected


@pytest.mark.parametrize("folder,name,expected", [
    ("Août 2023", "Detailed Event Report 01-08.csv", date(2023, 8, 1)),          # day-month only
    ("Avril 2023", "Detailed Event Report 21-04-2023.csv", date(2023, 4, 21)),   # full date
    ("Février 2024", "Detailed Event Report29-02-2024.csv", date(2024, 2, 29)),  # no space, leap day
])
def test_file_date(folder, name, expected):
    assert file_date(Path(folder) / name) == expected


def test_file_date_rejects_folder_mismatch():
    with pytest.raises(ValueError):
        file_date(Path("Mai 2023") / "Detailed Event Report 03-06-2023.csv")


# ----------------------------------------------------------------------------- ingest
def _write(tmp: Path, name: str, text: str, bom: bool = False) -> Path:
    p = tmp / name
    p.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    return p


def test_formats_parse_to_same_coordinates(tmp_path):
    comma = _write(tmp_path, "c.csv", HEADER + "\n"
                   'Signal GSM < 30%,01/08/2023,10:00:00,01/08/2023,10:02:00,29,00:02:00,"2.95,36.74","2.96,36.75"\n')
    semi = _write(tmp_path, "s.csv", HEADER.replace(",", ";") + "\n"
                  "Signal GSM < 30%;01/09/2023;10:00:00;01/09/2023;10:02:00;29;00:02:00;2.95 , 36.74;2.96 , 36.75\n",
                  bom=True)
    assert sniff_format(comma)[0] == "," and sniff_format(semi)[0] == ";"
    for path, day in ((comma, date(2023, 8, 1)), (semi, date(2023, 9, 1))):
        ev = parse_events(read_raw_file(path, day)).collect()
        row = ev.row(0, named=True)
        assert (row["slon"], row["slat"], row["elon"], row["elat"]) == (2.95, 36.74, 2.96, 36.75)
        assert row["dur_rep_s"] == 120 and row["start"] == datetime(day.year, day.month, day.day, 10)


def test_extra_eventtype_column_is_ignored(tmp_path):
    hdr = HEADER.replace(",", ";") + ";EventType"
    p = _write(tmp_path, "e.csv", hdr + "\nSignal GSM < 30%;03/09/2023;00:00:01;03/09/2023;00:00:31;29;00:00:30;3.0 , 36.0;3.0 , 36.0;X\n", bom=True)
    ev = parse_events(read_raw_file(p, date(2023, 9, 3))).collect()
    assert ev.height == 1 and ev["dur_rep_s"][0] == 30


# ----------------------------------------------------------------------------- clean
def _typed(rows: list[dict]) -> pl.LazyFrame:
    base = {"file_day": date(2023, 8, 1), "src_format": "comma", "value": 29.0, "other_description": False}
    df = pl.DataFrame([{**base, **r} for r in rows], schema_overrides={
        "start": pl.Datetime("ms"), "end": pl.Datetime("ms"), "dur_rep_s": pl.Int64, "value": pl.Float32,
        "slon": pl.Float64, "slat": pl.Float64, "elon": pl.Float64, "elat": pl.Float64})
    return df.lazy()


def test_clean_flags_and_mobility():
    t0 = datetime(2023, 8, 1, 10)
    rows = [
        # stationary: 11 m apart
        dict(start=t0, end=datetime(2023, 8, 1, 10, 5), dur_rep_s=300, slon=3.0, slat=36.0, elon=3.0, elat=36.0001),
        # mobile: ~1.1 km in 5 min (~13 km/h)
        dict(start=t0, end=datetime(2023, 8, 1, 10, 5), dur_rep_s=300, slon=3.0, slat=36.0, elon=3.0, elat=36.01),
        # GPS jump: ~111 km in 60 s
        dict(start=t0, end=datetime(2023, 8, 1, 10, 1), dur_rep_s=60, slon=3.0, slat=36.0, elon=3.0, elat=37.0),
        # no start GPS -> anchored on end, mobility unknown
        dict(start=t0, end=datetime(2023, 8, 1, 10, 1), dur_rep_s=60, slon=None, slat=None, elon=3.0, elat=36.0),
        # never-closed session (> 24 h) -> duration excluded from statistics
        dict(start=t0, end=datetime(2023, 8, 3, 10, 0), dur_rep_s=48 * 3600, slon=3.0, slat=36.0, elon=3.0, elat=36.0),
        # outside Algeria
        dict(start=t0, end=datetime(2023, 8, 1, 10, 1), dur_rep_s=60, slon=-20.0, slat=36.0, elon=-20.0, elat=36.0),
    ]
    fixed = pl.LazyFrame(schema={"lon": pl.Float64, "lat": pl.Float64, "fp_days": pl.UInt32})
    out = clean_events(_typed(rows), fixed).collect()
    mob, flags = out["mob"].to_list(), out["flags"].to_list()
    assert mob[0] == MOB_STATIONARY and mob[1] == MOB_MOBILE
    assert flags[2] & FLAGS["GPS_JUMP"] and mob[2] == MOB_UNKNOWN and out["h8"][2] is None
    assert flags[3] & FLAGS["NO_START_GPS"] and mob[3] == MOB_UNKNOWN and out["lat"][3] == pytest.approx(36.0)
    assert flags[4] & FLAGS["DUR_GT_24H"] and out["dur_s"][4] is None
    assert flags[5] & FLAGS["OUT_OF_AREA"] and out["h8"][5] is None
    assert out["h8"][0] is not None and h3.get_resolution(h3.int_to_str(out["h8"][0])) == 8


def test_exact_duplicates_removed():
    t0 = datetime(2023, 8, 1, 10)
    r = dict(start=t0, end=datetime(2023, 8, 1, 10, 1), dur_rep_s=60, slon=3.0, slat=36.0, elon=3.0, elat=36.0)
    fixed = pl.LazyFrame(schema={"lon": pl.Float64, "lat": pl.Float64, "fp_days": pl.UInt32})
    assert clean_events(_typed([r, r, r]), fixed).collect().height == 1


# ----------------------------------------------------------------------------- hourly split
def _ev(start: datetime, end: datetime) -> dict:
    return {"start": start, "end": end, "dur_s": int((end - start).total_seconds())}


def test_hourly_overlap_conserves_outage_seconds_and_crosses_midnight():
    evs = [
        _ev(datetime(2023, 8, 1, 23, 50), datetime(2023, 8, 2, 0, 20)),   # crosses midnight
        _ev(datetime(2023, 8, 1, 10, 15), datetime(2023, 8, 1, 13, 45)),  # spans 4 clock hours
        _ev(datetime(2023, 8, 1, 9, 59, 30), datetime(2023, 8, 1, 10, 0)),  # ends exactly on the hour
        _ev(datetime(2023, 8, 1, 7, 0), datetime(2023, 8, 1, 7, 0)),      # zero duration
    ]
    ev = pl.DataFrame(evs, schema_overrides={"start": pl.Datetime("ms"), "end": pl.Datetime("ms")}).lazy()
    h = hourly_overlap(ev).collect().sort("hour")
    assert h["outage_s"].sum() == sum(e["dur_s"] for e in evs)        # nothing lost or double counted
    assert h["started"].sum() == len(evs)                              # each event starts exactly once
    by = {r["hour"]: r for r in h.iter_rows(named=True)}
    assert by[datetime(2023, 8, 1, 23)]["outage_s"] == 600 and by[datetime(2023, 8, 2, 0)]["outage_s"] == 1200
    assert by[datetime(2023, 8, 2, 0)]["started"] == 0 and by[datetime(2023, 8, 2, 0)]["active"] == 1
    assert [by[datetime(2023, 8, 1, k)]["outage_s"] for k in (10, 11, 12, 13)] == [2700, 3600, 3600, 2700]
    assert datetime(2023, 8, 1, 10) in by and by[datetime(2023, 8, 1, 10)]["active"] == 1  # only the 10:15 event
    assert by[datetime(2023, 8, 1, 7)]["started"] == 1 and by[datetime(2023, 8, 1, 7)]["outage_s"] == 0


def test_hourly_counts_drops_of_unknown_duration_as_started():
    """A drop never closed / > 24 h has no usable duration: it still started, so hourly == daily counts."""
    evs = [_ev(datetime(2023, 8, 1, 8, 10), datetime(2023, 8, 1, 8, 20)),
           {**_ev(datetime(2023, 8, 1, 8, 30), datetime(2023, 8, 3, 9, 0)), "dur_s": None}]
    ev = pl.DataFrame(evs, schema_overrides={"start": pl.Datetime("ms"), "end": pl.Datetime("ms"), "dur_s": pl.Int32}).lazy()
    h = hourly_overlap(ev).collect()
    assert h["started"].sum() == 2 and h.height == 1                    # both in 08:00, nothing spread over 2 days
    assert h["outage_s"].sum() == 600                                    # unknown duration adds no degraded seconds


def test_int32_duration_sums_do_not_wrap():
    """16 M drops x ~210 s exceeds Int32: every duration sum must be cast first (a review found -1.0 min)."""
    d = pl.DataFrame({"dur_s": pl.Series([2_000_000_000, 2_000_000_000], dtype=pl.Int32)})
    assert d.select(pl.col("dur_s").cast(pl.Float64).sum()).item() == 4e9


# ----------------------------------------------------------------------------- statistics
def test_confidence_intervals_bracket_the_estimate():
    import numpy as np
    k = np.array([0.0, 1.0, 10.0, 100.0])
    lo, hi = garwood(k)
    assert (lo <= k).all() and (hi >= k).all() and lo[0] == 0.0
    plo, phi = jeffreys(np.array([0.0, 5.0, 10.0]), np.array([10.0, 10.0, 10.0]))
    assert plo[0] == 0.0 and phi[2] == 1.0 and plo[1] < 0.5 < phi[1]


def test_evidence_classes():
    df = pl.DataFrame({"n": [1, 0, 10, 20, 10], "n_rec": [1, 0, 30, 2, 10], "n_path": [0, 9, 0, 0, 0]})
    assert df.select(evidence_expr())["evidence"].to_list() == ["sparse", "pass", "recovery", "core", "edge"]


def test_forecast_calendar_is_known_in_advance():
    """Forecast day types come from the official calendar, never from the day's own volume."""
    from gsm.models import _cal_type
    assert _cal_type(date(2023, 7, 5)) == "holiday_like"      # Independence Day (Wednesday)
    assert _cal_type(date(2024, 3, 15)) == "weekend"          # Friday
    assert _cal_type(date(2024, 3, 16)) == "weekend"          # Saturday
    assert _cal_type(date(2024, 3, 17)) == "workday"          # Sunday is a working day in Algeria


# ----------------------------------------------------------------------------- dashboard helpers
def test_h3_children_form_one_contiguous_range():
    """app.data.child_range relies on this: a parent's r8 children are a contiguous id block."""
    from app.data import child_range
    parent = h3.latlng_to_cell(36.75, 3.05, 6)
    lo, hi = child_range(h3.str_to_int(parent), 6)
    kids = sorted(h3.str_to_int(c) for c in h3.cell_to_children(parent, 8))
    assert (lo, hi) == (kids[0], kids[-1])
    # no r8 cell of a *different* parent falls inside the range
    neighbours = [c for n in h3.grid_disk(parent, 1) if n != parent for c in h3.cell_to_children(n, 8)]
    assert not any(lo <= h3.str_to_int(c) <= hi for c in neighbours)


def test_h3_ids_survive_json_as_strings():
    """64-bit ids lose precision as JSON numbers (JS doubles) - the app stores them as hex strings."""
    import json
    cell = h3.str_to_int(h3.latlng_to_cell(36.75, 3.05, 8))
    assert float(cell) != cell or cell < 2 ** 53  # documents the precision trap
    assert h3.str_to_int(json.loads(json.dumps(h3.int_to_str(cell)))) == cell
