"""Central configuration: paths, study-area bounds and analysis thresholds.

Every threshold used by the pipeline lives here so that REPORT.md can cite one
place and the jury can audit / change a rule without hunting through code.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Raw competition data (never modified, never committed - see .gitignore).
RAW_DIR = Path(os.environ.get("GSM_RAW_DIR", ROOT / "Rapports Signal GSM"))
DATA_DIR = Path(os.environ.get("GSM_DATA_DIR", ROOT / "data"))
INTERIM_DIR = DATA_DIR / "interim"      # cleaned per-month event tables
PROCESSED_DIR = DATA_DIR / "processed"  # aggregates served to the dashboard
MODELS_DIR = DATA_DIR / "models"        # forecast / anomaly model outputs
REPORTS_DIR = ROOT / "reports"          # profiling + experiment outputs (numbers only)

# French month folder names -> month number.
FRENCH_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "août": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}

# Algeria's land extent (lon -8.67..11.98, lat 18.96..37.09) with a small margin.
ALGERIA_BBOX = {"lon_min": -8.8, "lon_max": 12.1, "lat_min": 18.9, "lat_max": 37.2}

# Ramadan (public calendar knowledge, used only as a period-comparison preset
# and a forecasting calendar feature): 1444 AH and 1445 AH as observed in Algeria.
from datetime import date as _d  # noqa: E402

RAMADAN = [(_d(2023, 3, 23), _d(2023, 4, 20)), (_d(2024, 3, 11), _d(2024, 4, 9))]

# Official Algerian public holidays inside the data range (known in advance, so the
# forecasts may use them without look-ahead). Religious dates as observed in Algeria.
PUBLIC_HOLIDAYS = {
    _d(2023, 4, 21): "Eid al-Fitr", _d(2023, 4, 22): "Eid al-Fitr (day 2)", _d(2023, 5, 1): "Labour Day",
    _d(2023, 6, 28): "Eid al-Adha", _d(2023, 6, 29): "Eid al-Adha (day 2)", _d(2023, 7, 5): "Independence Day",
    _d(2023, 7, 19): "Islamic New Year", _d(2023, 7, 28): "Ashura", _d(2023, 9, 28): "Mawlid an-Nabi",
    _d(2023, 11, 1): "Revolution Day", _d(2024, 1, 1): "New Year", _d(2024, 1, 12): "Yennayer",
    _d(2024, 4, 10): "Eid al-Fitr", _d(2024, 4, 11): "Eid al-Fitr (day 2)",
}
