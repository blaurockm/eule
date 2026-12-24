"""Tests fuer eule/screener/run.py und den Scheduler-Job."""

import pytest

from eule.screener import run
from eule.screener.chain import IndexResult
from tests.test_screener_ibkr import DAX, PARAMS, FakeClient
from tests.test_screener_ig import DAX as DAX_WITH_IG
from tests.test_screener_ig import FakeService


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(run.ibkr.time, "sleep", lambda _: None)
    monkeypatch.setattr(run.ig.time, "sleep", lambda _: None)
    monkeypatch.setattr(run.ibkr, "get_fx_rate", lambda a, b: 1.0)
    monkeypatch.setattr(run.ig, "get_fx_rate", lambda a, b: 1.0)
    monkeypatch.setattr(run, "ibkr_client", lambda: FakeClient())
    monkeypatch.setattr(run, "ig_service", lambda: FakeService())
    monkeypatch.setattr(run, "load_universe", lambda: (PARAMS, {"dax": DAX_WITH_IG}))
    monkeypatch.setattr(run, "load_stress_config", lambda: None)
    return tmp_path


def test_rejects_unknown_index():
    with pytest.raises(ValueError, match="Unbekannter Index: nikkei"):
        run.run_fetch(["nikkei"])


def test_run_stores_rows_of_both_brokers(_isolated):
    from eule.screener.store import read_run

    now, path, results = run.run_fetch()
    assert [(r.key, r.broker) for r in results] == [("dax", "ibkr"), ("dax", "ig")]
    assert path.parent == _isolated and now.tzinfo is not None
    rows = read_run(path)
    assert {r["broker"] for r in rows} == {"ibkr", "ig"}
    # IG nutzt Indexstand und Strikes des IBKR-Abrufs
    assert {r["spot"] for r in rows} == {25000.0}
    assert {r["strike"] for r in rows if r["broker"] == "ig"} <= {r["strike"] for r in rows if r["broker"] == "ibkr"}


def test_no_ig_flag_skips_ig():
    _, _, results = run.run_fetch(with_ig=False)
    assert [r.broker for r in results] == ["ibkr"]


def test_index_without_ig_name_is_ibkr_only(monkeypatch):
    monkeypatch.setattr(run, "load_universe", lambda: (PARAMS, {"dax": DAX}))
    _, _, results = run.run_fetch()
    assert [r.broker for r in results] == ["ibkr"]


def test_ig_login_failure_keeps_ibkr_rows(monkeypatch):
    def boom():
        raise RuntimeError("401 invalid-details")

    monkeypatch.setattr(run, "ig_service", boom)
    _, path, results = run.run_fetch()
    assert path is not None
    ig_result = [r for r in results if r.broker == "ig"][0]
    assert ig_result.errors == ["IG-Anmeldung fehlgeschlagen: 401 invalid-details"]
    assert len([r for r in results if r.broker == "ibkr"][0].quotes) == 2


def test_scheduler_job_silent_on_success(_isolated):
    from eule.monitoring.jobs import INTERNAL_JOBS

    assert INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=None, job_config=None) is None
    assert len(list(_isolated.glob("puts-*.csv.gz"))) == 1


def test_scheduler_job_raises_and_names_failed_broker(monkeypatch):
    from eule.monitoring.jobs import INTERNAL_JOBS

    monkeypatch.setattr(run, "ibkr_client", lambda: FakeClient(spot=None))
    with pytest.raises(RuntimeError, match=r"dax \(ibkr\): kein Indexstand von IBKR; dax \(ig\): kein Indexstand"):
        INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=None, job_config=None)


def test_summary_carries_broker():
    assert IndexResult(key="dax", broker="ig").summary()["broker"] == "ig"


def test_full_run_stores_ig_positions_and_index_run_does_not(_isolated):
    from eule.screener.store import find_positions, read_json

    run.run_fetch(["dax"])
    assert find_positions() is None
    now, _, _ = run.run_fetch()
    assert read_json(find_positions())["run_ts"] == now.isoformat(timespec="seconds")
