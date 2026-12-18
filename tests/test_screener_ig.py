"""Tests fuer eule/screener/ig.py mit nachgebautem IG-Service."""

from datetime import date
from types import SimpleNamespace

import pytest

from eule.screener import ig
from eule.screener.chain import IndexResult, PutQuote
from eule.screener.universe import IndexSpec, ScreenParams

PARAMS = ScreenParams(min_distance_pct=10, max_distance_pct=25, min_dte=14, max_dte=56)
TODAY = date(2026, 12, 18)
DAX = IndexSpec(key="dax", name="DAX", country="DE", currency="EUR", strike_step=500,
                ibkr_symbol="DAX", ibkr_conid="825711", ig_name="Germany 40")


def _reference(strikes=(22500.0,), spot=25000.0) -> IndexResult:
    ref = IndexResult(key="dax", spot=spot, spot_source="ibkr-index")
    for k in strikes:
        ref.quotes.append(PutQuote(
            run_ts="ts", broker="ibkr", index="dax", currency="EUR", spot=spot, spot_source="ibkr-index",
            expiry="2027-01-15", dte=28, trading_class="ODAX", strike=k, multiplier=5.0, conid="1",
            bid=28.0, ask=30.0, last=None, md_status="realtime", fx_to_eur=1.0))
    return ref


def _market(epic, name, expiry, bid, offer, itype="OPT_INDICES", status="TRADEABLE"):
    return {"epic": epic, "instrumentName": name, "instrumentType": itype, "expiry": expiry,
            "bid": bid, "offer": offer, "marketStatus": status, "delayTime": 0}


MARKETS = [
    _market("OP.D.OTCDAX1.022500P.IP", "Germany 40 (E1) 22500 Put", "JAN-27", 26.8, 30.8),
    _market("OP.D.OTCDAX4.022500P.IP", "Germany 40 (E1) 22500 Put", "FEB-27", 102.9, 108.9),   # 19.02. = dte 63
    _market("OP.D.OTCDAX2.022500P.IP", "Germany 40 (E1) 22500 Put", "MAR-27", 171.8, 179.8),   # Monat ausserhalb
    _market("OP.D.OTCDAXEOM.22500P.IP", "Germany 40 (End of Month) (E1) 22500 Put", "29-JAN-27", 0.0, 55.0),
    _market("OP.D.OTCDAXWK.22500P.IP", "Weekly Germany 40 (E1) 22500 Put", "21-DEC-26", 0.0, 2.5),  # dte 3
    _market("OP.D.OTCDAX1.022500C.IP", "Germany 40 (E1) 22500 Call", "JAN-27", 2900.0, 2910.0),
    _market("OP.D.OTCDAX1.022550P.IP", "Germany 40 (E1) 22550 Put", "JAN-27", 27.5, 31.5),      # anderer Strike
    _market("OP.D.OTCFRA1.22500P.IP", "France 40 (E1) 22500 Put", "JAN-27", 1.0, 2.0),          # anderer Index
    _market("IX.D.DAX.OPGPUT.IP", "Germany 40 Knock-Out Short", "FEB-27", 25000.0, 25001.0, itype="KNOCKOUTS_INDICES"),
]
LAST_DEALING = {"OTCDAX1": "2027-01-15T11:55", "OTCDAX4": "2027-02-19T11:55", "OTCDAXEOM": "2027-01-29T16:30"}


class FakeService:
    def __init__(self, markets=MARKETS, fail_first_with=None):
        self.markets = markets
        self.calls: list[tuple[str, dict, str]] = []
        self.fail_first_with = fail_first_with

    def _req(self, action, endpoint, params, session, version):
        self.calls.append((endpoint, params, version))
        if self.fail_first_with and len(self.calls) == 1:
            return SimpleNamespace(status_code=self.fail_first_with[0], text=self.fail_first_with[1], json=lambda: {})
        if endpoint == "/markets":
            body = {"markets": self.markets, "totalPages": 1}
        else:
            series = endpoint.split(".")[2]
            body = {"instrument": {"expiryDetails": {"lastDealingDate": LAST_DEALING[series]},
                                   "valueOfOnePip": "1.00", "currencies": [{"code": "EUR"}]}}
        return SimpleNamespace(status_code=200, text="", json=lambda: body)


@pytest.fixture(autouse=True)
def _no_sleep_no_network(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda _: None)
    monkeypatch.setattr(ig, "get_fx_rate", lambda from_ccy, to_ccy: 1.0)


def test_parse_expiry():
    assert ig.parse_expiry("29-JAN-27") == date(2027, 1, 29)
    assert ig.parse_expiry("JAN-27") is None


def test_match_put_accepts_both_name_orders():
    assert ig.match_put(_market("e", "Germany 40 (E1) 22500 Put", "JAN-27", 1, 2), "Germany 40", 22500.0)
    assert ig.match_put(_market("e", "Eu Stocks 50 5000 PUT (E1)", "JAN-27", 1, 2), "EU Stocks 50", 5000.0)
    assert not ig.match_put(_market("e", "Germany 40 (E1) 22500 Call", "JAN-27", 1, 2), "Germany 40", 22500.0)
    assert not ig.match_put(_market("e", "Germany 40 (E1) 22550 Put", "JAN-27", 1, 2), "Germany 40", 22500.0)


def test_fetch_index_keeps_only_matching_puts_in_window():
    service = FakeService()
    result = ig.fetch_index(service, DAX, PARAMS, TODAY, "ts", _reference())

    assert result.errors == []
    assert result.broker == "ig" and result.spot == 25000.0
    assert [(q.conid, q.expiry, q.bid, q.ask) for q in result.quotes] == [
        ("OP.D.OTCDAX1.022500P.IP", "2027-01-15", 26.8, 30.8),
        ("OP.D.OTCDAXEOM.22500P.IP", "2027-01-29", None, 55.0),   # Bid 0.0 = kein Geldkurs
    ]
    q = result.quotes[0]
    assert (q.broker, q.strike, q.dte, q.multiplier, q.trading_class) == ("ig", 22500.0, 28, 1.0, "OTCDAX1")
    assert q.md_status == "realtime" and q.premium_eur == pytest.approx(26.8)
    # eine Suche (Version 2) je Strike; Details (Version 3) nur fuer Serien, die das Fenster beruehren
    assert service.calls[0] == ("/markets", {"searchTerm": "Germany 40 22500 PUT"}, "2")
    assert sorted(c[0] for c in service.calls[1:]) == [
        "/markets/OP.D.OTCDAX1.022500P.IP", "/markets/OP.D.OTCDAX4.022500P.IP", "/markets/OP.D.OTCDAXEOM.22500P.IP"]


def test_series_details_fetched_once_per_series():
    markets = [
        _market("OP.D.OTCDAX1.022500P.IP", "Germany 40 (E1) 22500 Put", "JAN-27", 26.8, 30.8),
        _market("OP.D.OTCDAX1.022000P.IP", "Germany 40 (E1) 22000 Put", "JAN-27", 19.9, 23.9),
    ]
    service = FakeService(markets)
    result = ig.fetch_index(service, DAX, PARAMS, TODAY, "ts", _reference(strikes=(22000.0, 22500.0)))
    assert [q.strike for q in result.quotes] == [22000.0, 22500.0]
    assert [c[0] for c in service.calls].count("/markets") == 2
    assert len([c for c in service.calls if c[0].startswith("/markets/")]) == 1


def test_rate_limit_waits_and_retries_once():
    service = FakeService(fail_first_with=(403, '{"errorCode":"error.public-api.exceeded-api-key-allowance"}'))
    result = ig.fetch_index(service, DAX, PARAMS, TODAY, "ts", _reference())
    assert result.errors == []
    assert len(result.quotes) == 2


def test_request_error_is_reported_and_keeps_index_result():
    service = FakeService(fail_first_with=(500, "Internal Server Error"))
    result = ig.fetch_index(service, DAX, PARAMS, TODAY, "ts", _reference())
    assert result.quotes == []
    assert "HTTP 500" in result.errors[0]


def test_missing_reference_is_reported():
    result = ig.fetch_index(FakeService(), DAX, PARAMS, TODAY, "ts", IndexResult(key="dax"))
    assert result.errors == ["kein Indexstand oder keine Strikes aus dem IBKR-Abruf"]


def test_fetch_universe_skips_indices_without_ig_name():
    smi = IndexSpec(key="smi", name="SMI", country="CH", currency="CHF", strike_step=100, ibkr_symbol="SMI")
    results = ig.fetch_universe(FakeService(), PARAMS, [DAX, smi], TODAY, "ts",
                                {"dax": _reference(), "smi": IndexResult(key="smi", spot=14800.0)})
    assert [r.key for r in results] == ["dax"]
