"""Tests fuer eule/screener/positions.py mit nachgebautem IG-Service."""

from datetime import date
from types import SimpleNamespace

import pytest

from eule.screener import ig, positions
from eule.screener.chain import IndexResult
from eule.screener.universe import IndexSpec, ScreenParams

PARAMS = ScreenParams(min_distance_pct=10, max_distance_pct=25, min_dte=14, max_dte=56)
TODAY = date(2026, 12, 24)
STOXX = IndexSpec(key="stoxx50", name="Euro Stoxx 50", country="EU", currency="EUR", strike_step=50,
                  ibkr_symbol="ESTX50", ig_name="EU Stocks 50")
SPX = IndexSpec(key="spx", name="S&P 500", country="US", currency="USD", strike_step=50,
                ibkr_symbol="SPX", ig_name="US 500")
REFERENCES = {"stoxx50": IndexResult(key="stoxx50", spot=6300.0), "spx": IndexResult(key="spx", spot=7450.0)}


def _entry(name, epic, direction="SELL", size=7.0, level=5.3, bid=1.3, offer=3.3, status="TRADEABLE"):
    return {"position": {"size": size, "direction": direction, "level": level, "currency": "EUR",
                         "createdDateUTC": "2026-12-21T16:09:42"},
            "market": {"instrumentName": name, "expiry": "JAN-27", "epic": epic, "instrumentType": "UNKNOWN",
                       "bid": bid, "offer": offer, "delayTime": 0, "marketStatus": status}}


ENTRIES = [
    _entry("US 500 6600 PUT ($1)", "OP.D.OTCSPX4.6600P.IP", size=4.0, level=9.08, bid=4.6, offer=5.2),
    _entry("Eu Stocks 50 5500 PUT (E1)", "OP.D.OTCSTXE1.5500P.IP", status="EDITS_ONLY"),
    _entry("Eu Stocks 50 5500 PUT (E1)", "OP.D.OTCSTXE1.5500P.IP", direction="BUY"),
    _entry("US 500 7000 CALL ($1)", "OP.D.OTCSPX4.7000C.IP"),
    _entry("Japan 225 40000 PUT", "OP.D.OTCJAP1.40000P.IP"),
    _entry("Germany 40 Cash (1 EUR)", "IX.D.DAX.IFMM.IP"),
]


class FakeService:
    def __init__(self, entries=ENTRIES, fail=False):
        self.entries, self.fail = entries, fail

    def _req(self, action, endpoint, params, session, version):
        if self.fail:
            return SimpleNamespace(status_code=500, text="kaputt", json=lambda: {})
        if endpoint == "/positions":
            body = {"positions": self.entries}
        else:
            body = {"instrument": {"expiryDetails": {"lastDealingDate": "2027-01-15T11:55"},
                                   "valueOfOnePip": "1.00", "currencies": [{"code": "EUR"}]}}
        return SimpleNamespace(status_code=200, text="", json=lambda: body)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda _: None)
    monkeypatch.setattr(positions, "get_fx_rate", lambda a, b: 0.9)


def test_keeps_short_puts_of_the_universe_and_lists_the_rest():
    data = positions.fetch_short_puts(FakeService(), [STOXX, SPX], PARAMS, TODAY, "ts", REFERENCES)
    assert [(p["index"], p["strike"], p["size"]) for p in data["positions"]] == [
        ("spx", 6600.0, 4.0), ("stoxx50", 5500.0, 7.0)]
    spx, stoxx = data["positions"]
    assert spx["expiry"] == "2027-01-15" and spx["dte"] == 22 and spx["spot"] == 7450.0
    assert (spx["entry"], spx["bid"], spx["offer"], spx["md_status"]) == (9.08, 4.6, 5.2, "realtime")
    assert (spx["point_value"], spx["fx_to_eur"], spx["currency"]) == (1.0, 0.9, "EUR")
    assert stoxx["md_status"] == "edits_only" and stoxx["opened"] == "2026-12-21"
    assert data["other"] == ["Eu Stocks 50 5500 PUT (E1)", "US 500 7000 CALL ($1)", "Japan 225 40000 PUT",
                             "Germany 40 Cash (1 EUR)"]
    assert data["errors"] == [] and data["min_distance_pct"] == 10


def test_fetch_failure_and_missing_spot_are_recorded():
    failed = positions.fetch_short_puts(FakeService(fail=True), [SPX], PARAMS, TODAY, "ts", REFERENCES)
    assert failed["positions"] == [] and "Abruf fehlgeschlagen" in failed["errors"][0]
    no_spot = positions.fetch_short_puts(FakeService(ENTRIES[:1]), [SPX], PARAMS, TODAY, "ts", {})
    assert no_spot["positions"][0]["spot"] is None
    assert no_spot["errors"] == ["US 500 6600 PUT ($1): kein Indexstand aus dem IBKR-Abruf"]


POSITION = {"index": "spx", "strike": 6600.0, "dte": 22, "entry": 9.08, "bid": 4.6, "offer": 5.2, "spot": 7450.0,
            "md_status": "realtime", "point_value": 1.0, "fx_to_eur": 0.9}


def _row(index, strike, dte, bid, distance_pct, broker="ig"):
    return {"index": index, "broker": broker, "strike": strike, "dte": dte, "bid": bid, "distance_pct": distance_pct,
            "premium_eur": bid}


def test_assess_computes_metrics_and_picks_best_candidate_across_indices():
    rest = 5.2 / 6600 * 365 / 22 * 100
    rows = [
        _row("spx", 6600.0, 22, 4.6, 11.4),            # dieselbe Option: Geld < Brief, nie besser
        _row("dax", 21500.0, 22, 20.0, 14.0),          # mehr Abstand, mehr p. a.
        _row("stoxx50", 5400.0, 27, 7.0, 14.3),        # mehr Abstand, bestes mit aehnlicher Laufzeit
        _row("stoxx50", 5400.0, 50, 30.0, 14.3),       # laengere Laufzeit, am meisten p. a.
        _row("dax", 22500.0, 22, 60.0, 10.0),          # weniger Abstand
        _row("dax", 21500.0, 22, 90.0, 14.0, "ibkr"),  # anderer Broker
        _row("dax", 20000.0, 22, None, 20.0),
    ]
    result = positions.assess_position(POSITION, rows, 10, "ruhig")
    assert result["captured_pct"] == pytest.approx((1 - 5.2 / 9.08) * 100)
    assert result["rest_yield_pa"] == pytest.approx(rest)
    assert result["distance_pct"] == pytest.approx(850 / 7450 * 100)
    assert (result["better"]["index"], result["better"]["dte"]) == ("stoxx50", 50)
    assert result["better"]["yield_pa"] == pytest.approx(30.0 / 5400 * 365 / 50 * 100)
    assert result["better"]["net_eur"] == pytest.approx(30.0 - 5.2 * 0.9)
    assert (result["better_similar"]["index"], result["better_similar"]["dte"]) == ("stoxx50", 27)
    assert result["better_similar"]["net_eur"] == pytest.approx(7.0 - 5.2 * 0.9)
    assert result["flags"] == []


def test_assess_flags():
    position = {**POSITION, "offer": 4.0, "strike": 6800.0, "md_status": "edits_only"}
    result = positions.assess_position(position, [], 10, "akut")
    assert result["better"] is None and result["better_similar"] is None
    assert result["flags"] == ["50 % vereinnahmt", "Abstand unter 10 %", "Risikostufe akut", "Markt edits_only"]


def test_assess_without_price_or_expiry_has_no_metrics():
    result = positions.assess_position({**POSITION, "offer": None, "dte": None}, [_row("dax", 1.0, 22, 9.0, 50.0)],
                                       10, None)
    assert result["captured_pct"] is None and result["rest_yield_pa"] is None and result["better"] is None
