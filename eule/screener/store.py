"""Ablage der Screener-Laeufe: je Lauf eine komprimierte CSV (Praemien) bzw. JSON-Datei (Risikodaten, Einschaetzungen, Marktstress)."""

import csv
import gzip
import json
import os
from datetime import datetime
from pathlib import Path

DEFAULT_DIR = "~/.eule/screener"
_PREFIX = "puts-"
_SUFFIX = ".csv.gz"
_FLOAT_FIELDS = (
    "spot", "strike", "multiplier", "bid", "ask", "last", "fx_to_eur",
    "distance_pct", "mid", "spread_pct", "premium", "premium_eur", "premium_pct_notional",
)


def screener_dir() -> Path:
    """Ablageverzeichnis (Override via EULE_SCREENER_DIR)."""
    return Path(os.environ.get("EULE_SCREENER_DIR", DEFAULT_DIR)).expanduser()


def write_run(rows: list[dict], run_ts: datetime, base_dir: Path | None = None) -> Path:
    """Schreibt einen Lauf als puts-YYYYMMDD-HHMMSS.csv.gz."""
    target_dir = base_dir or screener_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{_PREFIX}{run_ts:%Y%m%d-%H%M%S}{_SUFFIX}"
    fieldnames = list(rows[0].keys()) if rows else []
    with gzip.open(path, "wt", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def list_runs(base_dir: Path | None = None) -> list[Path]:
    """Alle Lauf-Dateien, aelteste zuerst."""
    target_dir = base_dir or screener_dir()
    if not target_dir.is_dir():
        return []
    return sorted(target_dir.glob(f"{_PREFIX}*{_SUFFIX}"))


def find_run(run_date: str | None = None, base_dir: Path | None = None) -> Path | None:
    """Letzter Lauf, optional der letzte eines Tages (YYYY-MM-DD)."""
    runs = list_runs(base_dir)
    if run_date:
        marker = _PREFIX + run_date.replace("-", "")
        runs = [r for r in runs if r.name.startswith(marker)]
    return runs[-1] if runs else None


def read_run(path: Path) -> list[dict]:
    """Liest einen Lauf; Zahlenfelder als float (leer → None), dte als int."""
    with gzip.open(path, "rt", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        for name in _FLOAT_FIELDS:
            if name in row:
                row[name] = float(row[name]) if row[name] != "" else None
        if "dte" in row:
            row["dte"] = int(row["dte"])
    return rows


_JSON_SUFFIX = ".json.gz"
_RISK_PREFIX = "risk-"
_ASSESSMENT_PREFIX = "assessment-"
_STRESS_PREFIX = "stress-"
_POSITIONS_PREFIX = "positions-"


def _write_json(prefix: str, data: dict, run_ts: datetime, base_dir: Path | None) -> Path:
    target_dir = base_dir or screener_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{prefix}{run_ts:%Y%m%d-%H%M%S}{_JSON_SUFFIX}"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    return path


def _find_json(prefix: str, run_date: str | None, base_dir: Path | None) -> Path | None:
    target_dir = base_dir or screener_dir()
    if not target_dir.is_dir():
        return None
    marker = prefix + (run_date.replace("-", "") if run_date else "")
    runs = sorted(p for p in target_dir.glob(f"{prefix}*{_JSON_SUFFIX}") if p.name.startswith(marker))
    return runs[-1] if runs else None


def read_json(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def write_risk(data: dict, run_ts: datetime, base_dir: Path | None = None) -> Path:
    """Schreibt die Risikodaten eines Laufs als risk-YYYYMMDD-HHMMSS.json.gz."""
    return _write_json(_RISK_PREFIX, data, run_ts, base_dir)


def find_risk(run_date: str | None = None, base_dir: Path | None = None) -> Path | None:
    """Letzte Risikodatei, optional die letzte eines Tages (YYYY-MM-DD)."""
    return _find_json(_RISK_PREFIX, run_date, base_dir)


def write_assessment(data: dict, run_ts: datetime, base_dir: Path | None = None) -> Path:
    """Schreibt eine Risikoeinschaetzung als assessment-YYYYMMDD-HHMMSS.json.gz."""
    return _write_json(_ASSESSMENT_PREFIX, data, run_ts, base_dir)


def find_assessment(run_date: str | None = None, base_dir: Path | None = None) -> Path | None:
    """Letzte Einschaetzung, optional die letzte eines Tages (YYYY-MM-DD)."""
    return _find_json(_ASSESSMENT_PREFIX, run_date, base_dir)


def write_stress(data: dict, run_ts: datetime, base_dir: Path | None = None) -> Path:
    """Schreibt die Marktstress-Daten eines Laufs als stress-YYYYMMDD-HHMMSS.json.gz."""
    return _write_json(_STRESS_PREFIX, data, run_ts, base_dir)


def find_stress(run_date: str | None = None, base_dir: Path | None = None) -> Path | None:
    """Letzte Marktstress-Datei, optional die letzte eines Tages (YYYY-MM-DD)."""
    return _find_json(_STRESS_PREFIX, run_date, base_dir)


def write_positions(data: dict, run_ts: datetime, base_dir: Path | None = None) -> Path:
    """Schreibt die IG-Positionen eines Laufs als positions-YYYYMMDD-HHMMSS.json.gz."""
    return _write_json(_POSITIONS_PREFIX, data, run_ts, base_dir)


def find_positions(run_date: str | None = None, base_dir: Path | None = None) -> Path | None:
    """Letzte Positionsdatei, optional die letzte eines Tages (YYYY-MM-DD)."""
    return _find_json(_POSITIONS_PREFIX, run_date, base_dir)
