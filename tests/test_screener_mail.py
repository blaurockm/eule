"""Tests fuer die Tagesmail des Screeners."""

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from eule.screener import mail, run
from eule.screener.chain import IndexResult
from eule.screener.store import write_assessment, write_risk, write_stress
from tests.test_screener_ibkr import DAX, PARAMS, FakeClient

NOW = datetime(2026, 12, 22, 15, 45, tzinfo=ZoneInfo("Europe/Berlin"))
ROWS = [
    {"index": "dax", "broker": "ibkr", "expiry": "2027-01-15", "dte": 24, "strike": 23000.0, "bid": 20.0, "ask": 22.0,
     "distance_pct": 10.7, "premium_eur": 100.0, "premium_pct_notional": 0.078},
    {"index": "dax", "broker": "ibkr", "expiry": "2027-02-12", "dte": 52, "strike": 23000.0, "bid": 60.0, "ask": 63.0,
     "distance_pct": 10.7, "premium_eur": 300.0, "premium_pct_notional": 0.233},
    {"index": "dax", "broker": "ig", "expiry": "2027-01-15", "dte": 24, "strike": 23000.0, "bid": 17.4, "ask": 21.4,
     "distance_pct": 10.7, "premium_eur": 17.4, "premium_pct_notional": 0.068},
    {"index": "dax", "broker": "ibkr", "expiry": "2027-01-15", "dte": 24, "strike": 20000.0, "bid": None, "ask": 2.0,
     "distance_pct": 22.3, "premium_eur": None, "premium_pct_notional": None},
]
STRESS = {"run_ts": "2026-12-22T15:45:00+01:00", "series": [
    {"source": "ibkr", "market": "us", "series": "VIX9D", "days": 9, "months": None, "expiry": None, "value": 14.8,
     "as_of": None, "md_status": "realtime", "is_close": False, "error": None},
    {"source": "ibkr", "market": "us", "series": "VIX", "days": 30, "months": None, "expiry": None, "value": 17.75,
     "as_of": None, "md_status": "realtime", "is_close": False, "error": None},
    {"source": "ibkr", "market": "eu", "series": "FVS", "days": None, "months": None, "expiry": "2027-01-20",
     "value": 18.9, "as_of": None, "md_status": "realtime", "is_close": False, "error": None},
    {"source": "stoxx", "market": "eu", "series": "V2TX", "days": 30, "months": None, "expiry": None, "value": 15.92,
     "as_of": "2026-12-21", "md_status": None, "is_close": True, "error": None},
    {"source": "stoxx", "market": "eu", "series": "V6I1", "days": None, "months": 1, "expiry": None, "value": None,
     "as_of": None, "md_status": None, "is_close": True, "error": "HTTP 404"},
]}
RISK = {"run_ts": "2026-12-22T07:30:11+01:00", "indices": {"dax": {
    "name": "DAX", "country": "DE", "polymarket": {"terms": ["Germany"], "events": [{}, {}], "error": None},
    "gdelt": {"country": "germany", "tone": None, "error": "Ratenlimit"}}}}
POSITIONS = {"run_ts": "2026-12-22T15:45:00+01:00", "min_distance_pct": 10, "other": ["US 500 7000 CALL ($1)"],
             "errors": ["Japan: Verfall nicht ermittelbar"], "positions": [
    {"index": "spx", "name": "US 500 6600 PUT ($1)", "epic": "E", "expiry": "2027-01-15", "dte": 24, "strike": 6600.0,
     "size": 4.0, "entry": 9.08, "bid": 0.1, "offer": 0.2, "currency": "USD", "point_value": 1.0, "fx_to_eur": 0.9,
     "spot": 7300.0,
     "md_status": "realtime", "opened": "2026-12-21"}]}
ASSESSMENT = {"assessed_at": "2026-12-19T16:35:57+01:00", "global": {"summary": "Oel <teuer> & Notenbanken straff."},
              "indices": {"dax": {"level": "erhoeht"}}}


def test_best_put_is_highest_annualised_bid_on_strike_per_index_and_broker():
    picks = {(p["index"], p["broker"]): p for p in mail.best_puts(ROWS)}
    assert picks[("dax", "ibkr")]["expiry"] == "2027-02-12"
    assert picks[("dax", "ibkr")]["yield_pa"] == pytest.approx(60 / 23000 * 365 / 52 * 100)
    assert picks[("dax", "ig")]["bid"] == 17.4 and len(picks) == 2


def test_mail_shows_all_sections_and_gaps():
    results = [IndexResult(key="dax"), IndexResult(key="dax", broker="ig", errors=["IG-Anmeldung fehlgeschlagen"])]
    html = mail.render_screener_email_html(NOW, ROWS, results, STRESS, RISK, ASSESSMENT, POSITIONS)
    order = [html.index(t) for t in ("IG-Positionen", "Beste IG-Praemie", "Marktstress", "Luecken",
                                     "Beste IBKR-Praemie")]
    assert order == sorted(order)
    assert html.count("dax 23\u202f000 15.01. (24 T.): 1,15 % p. a., Abstand 10,7 %, Tausch netto 17 EUR") == 2 and "50 % vereinnahmt" in html
    assert "Nicht bewertet: US 500 7000 CALL ($1)." in html and "IG-Positionen: Japan: Verfall" in html
    assert "Screener — 22.12.2026 15:45" in html and "12.02." in html and "23\u202f000" in html
    assert "VIX9D 14,8 · VIX 17,8" in html and "Future 20.01. 18,9" in html and "VSTOXX Schluss 21.12." in html
    assert "VIX9D/VIX 0,83" in html
    assert "erhoeht" in html and "Einschaetzung vom 19.12." in html and "Oel &lt;teuer&gt; &amp; Notenbanken" in html
    for gap in ("Praemien dax (ig): IG-Anmeldung fehlgeschlagen", "Marktstress V6I1 (stoxx): HTTP 404",
                "Risikodaten dax (gdelt): Ratenlimit"):
        assert gap in html


def test_mail_without_data_names_what_is_missing():
    html = mail.render_screener_email_html(NOW, [], [IndexResult(key="dax")], None, None, None, None)
    for text in ("Kein Positionsabruf", "Kein Kontrakt mit Geldkurs", "Kein Marktstress-Lauf", "Kein Risikolauf", "Keine."):
        assert text in html


@pytest.fixture
def _job(monkeypatch, tmp_path):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(run.ibkr.time, "sleep", lambda _: None)
    monkeypatch.setattr(run.ibkr, "get_fx_rate", lambda a, b: 1.0)
    monkeypatch.setattr(run, "ibkr_client", lambda: FakeClient())
    monkeypatch.setattr(run, "load_universe", lambda: (PARAMS, {"dax": DAX}))
    monkeypatch.setattr(run, "load_stress_config", lambda: None)
    write_risk(RISK, NOW, tmp_path)
    write_assessment(ASSESSMENT, NOW, tmp_path)
    write_stress(STRESS, NOW, tmp_path)  # anderer Zeitstempel als der Lauf → gehoert nicht in die Mail
    sent: list[tuple] = []
    return sent, lambda subject, body, html=False: sent.append((subject, body, html))


def test_job_sends_mail_only_with_email_in_notify(_job):
    from eule.monitoring.jobs import INTERNAL_JOBS

    sent, callback = _job
    INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=callback,
                                    job_config=SimpleNamespace(notify=()))
    assert sent == []
    INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=callback,
                                    job_config=SimpleNamespace(notify=("email",)))
    subject, body, html = sent[0]
    assert subject.startswith("Screener ") and html is True
    assert "ODAX" not in body and "dax" in body and "Kein Marktstress-Lauf" in body and "erhoeht" in body


def test_job_sends_mail_with_gaps_before_raising(_job, monkeypatch):
    from eule.monitoring.jobs import INTERNAL_JOBS

    sent, callback = _job
    monkeypatch.setattr(run, "ibkr_client", lambda: FakeClient(spot=None))
    with pytest.raises(RuntimeError, match="kein Indexstand von IBKR"):
        INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=callback,
                                        job_config=SimpleNamespace(notify=("email",)))
    assert "Praemien dax (ibkr): kein Indexstand von IBKR" in sent[0][1]
