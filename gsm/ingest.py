"""Raw CSV -> typed event table.

The raw export drifts across the year (verified on all 334 files):
  * 184 files (2023-03-01..2023-08-31): comma-separated, coordinates quoted.
  * 148 files (2023-09-01..2024-03-30): semicolon-separated, UTF-8 BOM,
    coordinates *unquoted* ("2.95 , 36.74") - a naive comma parser mangles them.
  * 2 files (2023-09-03, 2024-01-24): semicolon + an extra `EventType` column.
`read_raw_file` sniffs the delimiter per file and returns the 9 documented
columns as text; `parse_events` types them. Nothing is dropped here: rows that
fail parsing are kept with nulls and flagged later in `gsm.clean`.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

STD_COLS = [
    "EventDescription", "EventStartDate", "EventStartTime", "EventEndDate", "EventEndTime",
    "EventValue", "TotalDuration", "StartLongLat", "EndLongLat",
]
DT_FMT = "%d/%m/%Y %H:%M:%S"


def sniff_format(path: Path) -> tuple[str, int]:
    """Return (separator, n_header_columns) from the first line."""
    with open(path, "rb") as f:
        header = f.readline().decode("utf-8-sig").strip()
    sep = ";" if header.count(";") > header.count(",") else ","
    return sep, len(header.split(sep))


def read_raw_file(path: Path, day: date) -> pl.DataFrame:
    sep, ncols = sniff_format(path)
    df = pl.read_csv(path, separator=sep, infer_schema=False, quote_char='"')
    df = df.rename({c: c.lstrip("﻿").strip() for c in df.columns})
    missing = [c for c in STD_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    fmt = {",": "comma", ";": "semicolon"}[sep] + ("+EventType" if "EventType" in df.columns else "")
    return df.select(STD_COLS).with_columns(
        pl.lit(day).alias("file_day"),
        pl.lit(fmt).cast(pl.Categorical).alias("src_format"),
    )


def _lonlat(col: str, prefix: str) -> list[pl.Expr]:
    parts = pl.col(col).str.split(",")
    return [
        parts.list.get(i, null_on_oob=True).str.strip_chars().cast(pl.Float64, strict=False).alias(f"{prefix}{name}")
        for i, name in ((0, "lon"), (1, "lat"))
    ]


def _hms_seconds(col: str) -> pl.Expr:
    """'HH:MM:SS' (hours may exceed 23) -> seconds; anything else -> null."""
    ok = pl.col(col).str.contains(r"^\d+:\d{2}:\d{2}$")
    p = pl.col(col).str.split(":")
    secs = (p.list.get(0).cast(pl.Int64) * 3600 + p.list.get(1).cast(pl.Int64) * 60 + p.list.get(2).cast(pl.Int64))
    return pl.when(ok).then(secs).otherwise(None)


def parse_events(raw: pl.DataFrame | pl.LazyFrame) -> pl.LazyFrame:
    lf = raw.lazy()
    return lf.select(
        pl.col("file_day"),
        pl.col("src_format"),
        (pl.col("EventStartDate") + " " + pl.col("EventStartTime")).str.strptime(pl.Datetime("ms"), DT_FMT, strict=False).alias("start"),
        (pl.col("EventEndDate") + " " + pl.col("EventEndTime")).str.strptime(pl.Datetime("ms"), DT_FMT, strict=False).alias("end"),
        _hms_seconds("TotalDuration").alias("dur_rep_s"),
        pl.col("EventValue").cast(pl.Float64, strict=False).cast(pl.Float32).alias("value"),
        *_lonlat("StartLongLat", "s"),
        *_lonlat("EndLongLat", "e"),
        (pl.col("EventDescription") != "Signal GSM < 30%").alias("other_description"),
    )
