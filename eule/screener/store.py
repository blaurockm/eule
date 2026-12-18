"""Ablage der Screener-Laeufe: eine komprimierte CSV-Datei pro Lauf."""

import csv
import gzip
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
