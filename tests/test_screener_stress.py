"""Tests fuer eule/screener/stress.py: Marktstress aus IBKR und STOXX."""

import json
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from eule.cli import app
from eule.screener import run, stress
from eule.screener.store import find_stress, read_json, write_stress
from eule.screener.universe import load_stress_config
from tests.test_screener_ibkr import PARAMS, DAX, FakeClient

NOW = datetime(2026, 12, 22, 15, 45, tzinfo=ZoneInfo("Europe/Berlin"))
IBKR_CONFIG = {
    "indices": [
        {"series": "VIX9D", "conid": 11, "market": "us", "days": 9},
        {"series": "VIX", "conid": 12, "market": "us", "days": 30},
        {"series": "VIX3M", "conid": 13, "market": "us", "days": 90},
    ],
    "futures": [{"series": "FVS", "symbol": "V2TX", "conid": 35, "market": "eu", "count": 2}],
}
STOXX_CONFIG = {
    "url": "https://stoxx.test/h_{symbol}.txt",
    "series": [{"series": "V2TX", "days": 30}, {"series": "VSTX90", "days": 90}, {"series": "V6I1", "months": 1}],
}


def _res(data):
    return SimpleNamespace(data=data)


class StressClient:
    """IBKR-Client mit Snapshots fuer Indizes und Futures."""

    def __init__(self, snaps=None, futures=None):
        self.snaps = snaps if snaps is not None else {
            "11": {"31": "14.80", "6509": "R"}, "12": {"31": "C17.75", "6509": "Z"}, "13": {"6509": "Z"},
            "71": {"84": "18.80", "86": "19.00", "6509": "R"}, "72": {"31": "19.90", "6509": "R"},
        }
        self.futures = futures if futures is not None else [
            {"conid": 70, "underlyingConid": 35, "expirationDate": 20261216},
            {"conid": 72, "underlyingConid": 35, "expirationDate": 20270217},
            {"conid": 71, "underlyingConid": 35, "expirationDate": 20270120},
            {"conid": 73, "underlyingConid": 35, "expirationDate": 20270317},
            {"conid": 99, "underlyingConid": 1, "expirationDate": 20270120},
        ]
        self.paths: list[str] = []

    def get(self, path, params=None, log=True):
        self.paths.append(path)
        if path == "trsrv/futures":
            return _res({params["symbols"]: self.futures})
        if path == "iserver/marketdata/snapshot":
            return _res([{"conid": int(c), **self.snaps.get(c, {"6509": "Z"})} for c in params["conids"].split(",")])
        return _res(None)


class FakeHttp:
    def __init__(self, missing=()):
        self.missing = set(missing)
        self.requests: list[tuple[str, dict]] = []

    def get(self, url, headers=None):
        self.requests.append((url, headers or {}))
        symbol = url.rsplit("h_", 1)[1].removesuffix(".txt").upper()
        if symbol in self.missing:
            return SimpleNamespace(text="", raise_for_status=lambda: (_ for _ in ()).throw(RuntimeError("HTTP 404")))
        value = {"V2TX": "15.9224", "VSTX90": "19.0012", "V6I1": "15.1378"}[symbol]
        text = f"abgeschnittene Zeile;x\n18.12.2026;{symbol};16.6138\n21.12.2026;{symbol};{value}\n"
        return SimpleNamespace(text=text, raise_for_status=lambda: None)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(stress.time, "sleep", lambda _: None)
    monkeypatch.setattr("eule.screener.ibkr.time.sleep", lambda _: None)


def test_ibkr_indices_carry_value_status_and_gap():
    rows = stress.fetch_ibkr(StressClient(), IBKR_CONFIG, date(2026, 12, 22))
    by = {r["series"]: r for r in rows if r["expiry"] is None}
    assert (by["VIX9D"]["value"], by["VIX9D"]["md_status"], by["VIX9D"]["is_close"]) == (14.8, "realtime", False)
    assert (by["VIX"]["value"], by["VIX"]["is_close"], by["VIX"]["days"]) == (17.75, True, 30)
    assert by["VIX3M"]["value"] is None and by["VIX3M"]["error"] == "kein Wert von IBKR"


def test_ibkr_futures_are_next_expiries_of_the_underlying():
    rows = stress.fetch_ibkr(StressClient(), IBKR_CONFIG, date(2026, 12, 22))
    futures = [r for r in rows if r["series"] == "FVS"]
    assert [(r["expiry"], r["value"]) for r in futures] == [("2027-01-20", 18.9), ("2027-02-17", 19.9)]
    assert all(r["market"] == "eu" and r["error"] is None for r in futures)


def test_ibkr_without_futures_records_gap():
    rows = stress.fetch_ibkr(StressClient(futures=[]), IBKR_CONFIG, date(2026, 12, 22))
    assert [r["error"] for r in rows if r["series"] == "FVS"] == ["keine Futures von IBKR"]


def test_stoxx_reads_last_row_and_requests_only_the_tail():
    http = FakeHttp()
    rows = stress.fetch_stoxx(STOXX_CONFIG, http)
    assert [(r["series"], r["as_of"], r["value"]) for r in rows] == [
        ("V2TX", "2026-12-21", 15.9224), ("VSTX90", "2026-12-21", 19.0012), ("V6I1", "2026-12-21", 15.1378)]
    assert rows[2]["months"] == 1 and rows[0]["days"] == 30 and all(r["is_close"] for r in rows)
    assert http.requests[0] == ("https://stoxx.test/h_v2tx.txt", {"Range": "bytes=-2000"})


def test_stoxx_gap_is_recorded_and_others_continue():
    rows = stress.fetch_stoxx(STOXX_CONFIG, FakeHttp(missing={"VSTX90"}))
    assert [r["error"] for r in rows] == [None, "HTTP 404", None]
    with pytest.raises(ValueError, match="keine Datenzeile"):
        stress.parse_stoxx_tail("Date;Symbol;Indexvalue\n", "V2TX")


def test_fetch_stress_errors_and_ratios():
    data = stress.fetch_stress(StressClient(), {"ibkr": IBKR_CONFIG, "stoxx": STOXX_CONFIG}, NOW, FakeHttp())
    assert data["run_ts"] == "2026-12-22T15:45:00+01:00" and len(data["series"]) == 8
    assert stress.stress_errors(data) == ["VIX3M (ibkr): kein Wert von IBKR"]
    assert stress.ratios(data) == [
        {"source": "ibkr", "short": "VIX9D", "long": "VIX", "ratio": round(14.8 / 17.75, 4)},
        {"source": "stoxx", "short": "V2TX", "long": "VSTX90", "ratio": round(15.9224 / 19.0012, 4)},
    ]


def test_shipped_stress_config_loads():
    config = load_stress_config()
    assert [i["series"] for i in config["ibkr"]["indices"]][:3] == ["VIX1D", "VIX9D", "VIX"]
    assert len(config["stoxx"]["series"]) == 20 and "{symbol}" in config["stoxx"]["url"]
    known = {(s, i["series"]) for s in ("ibkr",) for i in config["ibkr"]["indices"]}
    known |= {("stoxx", i["series"]) for i in config["stoxx"]["series"]}
    assert all((src, a) in known and (src, b) in known for src, a, b in stress.RATIO_PAIRS)


def _full_run(monkeypatch, tmp_path, client):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(run.ibkr, "get_fx_rate", lambda a, b: 1.0)
    monkeypatch.setattr(run, "ibkr_client", lambda: client)
    monkeypatch.setattr(run, "load_universe", lambda: (PARAMS, {"dax": DAX}))
    monkeypatch.setattr(run, "load_stress_config", lambda: {"ibkr": IBKR_CONFIG})


def test_full_run_stores_stress_next_to_puts(monkeypatch, tmp_path):
    _full_run(monkeypatch, tmp_path, FakeClient())
    now, path, _ = run.run_fetch()
    stress_path = find_stress(base_dir=tmp_path)
    assert stress_path.name == path.name.replace("puts-", "stress-").replace(".csv.gz", ".json.gz")
    assert len(read_json(stress_path)["series"]) == 4


def test_partial_run_and_stress_failure_do_not_touch_the_put_run(monkeypatch, tmp_path):
    _full_run(monkeypatch, tmp_path, FakeClient())
    run.run_fetch(["dax"])
    assert find_stress(base_dir=tmp_path) is None

    def boom(*args, **kwargs):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(run.stress, "fetch_stress", boom)
    _, path, results = run.run_fetch()
    assert path is not None and not results[0].errors and find_stress(base_dir=tmp_path) is None


def test_scheduler_job_ignores_stress_gaps(monkeypatch, tmp_path):
    from eule.monitoring.jobs import INTERNAL_JOBS

    _full_run(monkeypatch, tmp_path, FakeClient())
    assert INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=None, job_config=None) is None
    assert stress.stress_errors(read_json(find_stress(base_dir=tmp_path)))


def test_cli_stress_show(monkeypatch, tmp_path):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    runner = CliRunner()
    assert runner.invoke(app, ["screener", "stress-show"]).exit_code == 1
    data = stress.fetch_stress(StressClient(), {"ibkr": IBKR_CONFIG, "stoxx": STOXX_CONFIG}, NOW, FakeHttp())
    write_stress(data, NOW, tmp_path)
    result = runner.invoke(app, ["screener", "stress-show", "--format", "json"])
    assert result.exit_code == 0, result.output
    shown = json.loads(result.output)
    assert shown["errors"] == ["VIX3M (ibkr): kein Wert von IBKR"] and len(shown["ratios"]) == 2
    table = runner.invoke(app, ["screener", "stress-show", "--date", "2026-12-22"])
    assert table.exit_code == 0 and "FVS" in table.output and "VIX9D/VIX 0.83" in table.output
