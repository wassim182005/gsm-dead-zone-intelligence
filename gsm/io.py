"""Discovery of raw daily CSV files and the calendar day each file represents."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path

from .config import FRENCH_MONTHS, RAW_DIR

_DAY_MONTH = re.compile(r"(\d{1,2})-(\d{1,2})(?:-(\d{4}))?")


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def folder_year_month(folder: str) -> tuple[int, int]:
    """'Août 2023' -> (2023, 8). Folder names are French month + year."""
    name, year = folder.strip().rsplit(" ", 1)
    key = _strip_accents(name).lower()
    return int(year), FRENCH_MONTHS[key]


def file_date(path: Path) -> date:
    """Calendar day of a daily report.

    File names are inconsistent across months ('... 01-08.csv',
    '...01-02-2024.csv', '... 01-03-2023.csv'), so the day comes from the
    file name and the year/month from the parent folder; a file name that
    disagrees with its folder raises instead of being silently mis-dated.
    """
    year, month = folder_year_month(path.parent.name)
    m = _DAY_MONTH.search(path.stem)
    if not m:
        raise ValueError(f"cannot parse day from {path.name}")
    day, fmonth = int(m.group(1)), int(m.group(2))
    if fmonth != month or (m.group(3) and int(m.group(3)) != year):
        raise ValueError(f"file {path.name} disagrees with folder {path.parent.name}")
    return date(year, month, day)


def discover_raw_files(raw_dir: Path = RAW_DIR) -> list[tuple[date, Path]]:
    files = sorted(raw_dir.glob("*/*.csv"))
    if not files:
        raise FileNotFoundError(
            f"No CSV found under {raw_dir}. Download the competition data and "
            "point GSM_RAW_DIR to the 'Rapports Signal GSM' folder (see README)."
        )
    dated = sorted(((file_date(p), p) for p in files), key=lambda t: t[0])
    days = [d for d, _ in dated]
    if len(days) != len(set(days)):
        raise ValueError("two raw files map to the same calendar day")
    return dated
