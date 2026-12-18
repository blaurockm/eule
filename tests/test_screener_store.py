"""Tests fuer eule/screener/store.py."""

from datetime import datetime

from eule.screener.store import find_run, list_runs, read_run, write_run

ROWS = [
    {"run_ts": "2026-12-18T15:45:00", "index": "dax", "strike": 22500.0, "dte": 28, "bid": 28.0,
     "ask": 30.0, "premium_eur": 140.0, "trading_class": "ODAX"},
    {"run_ts": "2026-12-18T15:45:00", "index": "dax", "strike": 20000.0, "dte": 28, "bid": None,
     "ask": None, "premium_eur": None, "trading_class": "ODAX"},
]


def test_roundtrip_restores_types(tmp_path):
    path = write_run(ROWS, datetime(2026, 12, 18, 15, 45), tmp_path)
    assert path.name == "puts-20261218-154500.csv.gz"
    rows = read_run(path)
    assert rows[0]["strike"] == 22500.0
    assert rows[0]["dte"] == 28
    assert rows[0]["premium_eur"] == 140.0
    assert rows[1]["bid"] is None
    assert rows[1]["trading_class"] == "ODAX"


def test_find_run_latest_and_by_date(tmp_path):
    write_run(ROWS, datetime(2026, 12, 17, 15, 45), tmp_path)
    write_run(ROWS, datetime(2026, 12, 18, 9, 0), tmp_path)
    latest = write_run(ROWS, datetime(2026, 12, 18, 15, 45), tmp_path)
    assert len(list_runs(tmp_path)) == 3
    assert find_run(base_dir=tmp_path) == latest
    assert find_run("2026-12-17", tmp_path).name == "puts-20261217-154500.csv.gz"
    assert find_run("2026-12-18", tmp_path) == latest
    assert find_run("2026-12-01", tmp_path) is None


def test_no_runs_in_missing_dir(tmp_path):
    assert list_runs(tmp_path / "missing") == []
    assert find_run(base_dir=tmp_path / "missing") is None
