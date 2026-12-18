"""Tests fuer eule/screener/ibkr.py mit nachgebautem ibind-Client."""

from datetime import date
from types import SimpleNamespace

import pytest

from eule.screener import ibkr
from eule.screener.universe import IndexSpec, ScreenParams

PARAMS = ScreenParams(min_distance_pct=10, max_distance_pct=25, min_dte=14, max_dte=56)
TODAY = date(2026, 12, 18)
DAX = IndexSpec(key="dax", name="DAX", country="DE", currency="EUR", strike_step=500,
                ibkr_symbol="DAX", ibkr_conid="825711")


def _res(data):
    return SimpleNamespace(data=data)


class FakeClient:
    """Bildet die vom Screener genutzten ibind-Aufrufe nach."""

    def __init__(self, spot="25000.00", quotes=None, search=None, futures=None, future_price="24900"):
        self.spot = spot
        self.futures = futures or []
        self.future_price = future_price
        self.quotes = quotes if quotes is not None else {"101": ("28.00", "30.00"), "102": ("8.00", "9.50")}
        self.search = search
        self.secdef_calls: list[tuple[str, str]] = []

    def receive_brokerage_accounts(self):
        return None

    def search_contract_by_symbol(self, symbol, sec_type=None):
        if self.search is not None:
            return _res(self.search)
        return _res([
            "unerwarteter Eintrag",
            {"conid": "999", "sections": [{"secType": "OPT", "exchange": "SMART;AMEX"}]},
            {"conid": "825711", "sections": [{"secType": "IND"}, {"secType": "OPT", "exchange": "EUREX"}]},
        ])

    def search_strikes_by_conid(self, conid, sec_type, month, exchange):
        assert exchange == "EUREX"
        return _res({"put": [18000.0, 20000.0, 20100.0, 22500.0, 24000.0], "call": []})

    def search_secdef_info_by_conid(self, conid, sec_type, month, exchange, strike, right):
        self.secdef_calls.append((month, strike))
        if month != "JAN27":
            return _res([])
        cid = {"22500": "101", "20000": "102"}[strike]
        return _res([
            {"conid": cid, "strike": float(strike), "maturityDate": "20270115", "tradingClass": "ODAX",
             "multiplier": "5"},
            # ausserhalb des Fensters (dte 7)
            {"conid": cid + "9", "strike": float(strike), "maturityDate": "20261225", "tradingClass": "ODAX",
             "multiplier": "5"},
        ])

    def get(self, path, params=None, log=True):
        if path == "trsrv/futures":
            return _res({params["symbols"]: self.futures})
        if path != "iserver/marketdata/snapshot":
            return _res(None)
        rows = []
        for cid in params["conids"].split(","):
            if cid == "825711":
                row = {"conid": 825711, "6509": "DP"}
                if self.spot:
                    row["31"] = self.spot
            elif cid.startswith("77"):
                row = {"conid": int(cid), "6509": "DB", "31": self.future_price}
            else:
                row = {"conid": int(cid), "6509": "RBd"}
                if cid in self.quotes:
                    row["84"], row["86"] = self.quotes[cid]
            rows.append(row)
        return _res(rows)


@pytest.fixture(autouse=True)
def _no_sleep_no_network(monkeypatch):
    monkeypatch.setattr(ibkr.time, "sleep", lambda _: None)
    monkeypatch.setattr(ibkr, "get_fx_rate", lambda from_ccy, to_ccy: 1.0)


def test_fetch_index_builds_quotes_for_grid_strikes_in_window():
    client = FakeClient()
    result = ibkr.fetch_index(client, DAX, PARAMS, TODAY, "2026-12-18T15:45:00+01:00")

    assert result.errors == []
    assert result.spot == 25000.0
    # Nur Raster-Strikes im Band 18750..22500, fuer beide Verfallsmonate angefragt
    assert client.secdef_calls == [("JAN27", "20000"), ("JAN27", "22500"), ("FEB27", "20000"), ("FEB27", "22500")]
    assert [(q.strike, q.expiry, q.bid, q.ask) for q in result.quotes] == [
        (20000.0, "2027-01-15", 8.0, 9.5),
        (22500.0, "2027-01-15", 28.0, 30.0),
    ]
    q = result.quotes[1]
    assert q.dte == 28 and q.multiplier == 5.0 and q.md_status == "realtime"
    assert q.premium_eur == pytest.approx(140.0)
    assert result.summary()["with_bid_ask"] == 2


def test_missing_quote_is_kept_without_prices():
    client = FakeClient(quotes={"101": ("28.00", "30.00")})
    result = ibkr.fetch_index(client, DAX, PARAMS, TODAY, "ts")
    by_strike = {q.strike: q for q in result.quotes}
    assert by_strike[20000.0].bid is None and by_strike[20000.0].ask is None
    assert result.summary() == {
        "index": "dax", "spot": 25000.0, "spot_source": "ibkr-index",
        "contracts": 2, "with_bid_ask": 1, "errors": [],
    }


def test_missing_spot_is_reported_as_error():
    result = ibkr.fetch_index(FakeClient(spot=None), DAX, PARAMS, TODAY, "ts")
    assert result.quotes == []
    assert result.spot is None
    assert result.errors == ["kein Indexstand von IBKR"]


FUTURES = [
    {"conid": 7701, "expirationDate": 20261218, "underlyingConid": 825711},  # heute verfallen
    {"conid": 7703, "expirationDate": 20270618, "underlyingConid": 825711},
    {"conid": 7702, "expirationDate": 20270319, "underlyingConid": 825711},
    {"conid": 7700, "expirationDate": 20270115, "underlyingConid": 111},     # anderer Basiswert
]


def test_spot_falls_back_to_next_future_when_index_has_no_price():
    result = ibkr.fetch_index(FakeClient(spot=None, futures=FUTURES), DAX, PARAMS, TODAY, "ts")
    assert result.errors == []
    assert result.spot == 24900.0
    assert result.spot_source == "ibkr-future-20270319"
    assert all(q.spot_source == "ibkr-future-20270319" for q in result.quotes)


def test_future_preferred_over_stale_index_close():
    result = ibkr.fetch_index(FakeClient(spot="C24000.00", futures=FUTURES), DAX, PARAMS, TODAY, "ts")
    assert (result.spot, result.spot_source) == (24900.0, "ibkr-future-20270319")


def test_index_close_used_when_no_future_available():
    result = ibkr.fetch_index(FakeClient(spot="C25000.00"), DAX, PARAMS, TODAY, "ts")
    assert (result.spot, result.spot_source) == (25000.0, "ibkr-index-close")
    assert result.errors == []


def test_unknown_underlying_is_reported_as_error():
    result = ibkr.fetch_index(FakeClient(search=[{"conid": "1", "sections": [{"secType": "IND"}]}]),
                              DAX, PARAMS, TODAY, "ts")
    assert result.errors == ["kein Index-Kontrakt mit Optionen fuer Symbol DAX"]


def test_exception_in_one_index_does_not_abort_universe():
    class Broken(FakeClient):
        def search_strikes_by_conid(self, **kwargs):
            raise RuntimeError("500 Internal Server Error")

    results = ibkr.fetch_universe(Broken(), PARAMS, [DAX, DAX], TODAY, "ts")
    assert len(results) == 2
    assert all("Abruf fehlgeschlagen" in r.errors[0] for r in results)


def test_run_fetch_rejects_unknown_index():
    with pytest.raises(ValueError, match="Unbekannter Index: nikkei"):
        ibkr.run_fetch(["nikkei"])


def test_run_fetch_writes_run_file(monkeypatch, tmp_path):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(ibkr, "ibkr_client", lambda: FakeClient())
    now, path, results = ibkr.run_fetch(["dax"])
    assert path is not None and path.parent == tmp_path
    assert [r.key for r in results] == ["dax"]
    assert now.tzinfo is not None


def test_scheduler_job_raises_when_an_index_failed(monkeypatch, tmp_path):
    from eule.monitoring.jobs import INTERNAL_JOBS

    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(ibkr, "ibkr_client", lambda: FakeClient(spot=None))
    monkeypatch.setattr(ibkr, "load_universe", lambda: (PARAMS, {"dax": DAX}))
    with pytest.raises(RuntimeError, match="dax: kein Indexstand von IBKR"):
        INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=None, job_config=None)


def test_scheduler_job_silent_on_success(monkeypatch, tmp_path):
    from eule.monitoring.jobs import INTERNAL_JOBS

    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(ibkr, "ibkr_client", lambda: FakeClient())
    monkeypatch.setattr(ibkr, "load_universe", lambda: (PARAMS, {"dax": DAX}))
    assert INTERNAL_JOBS["screener_fetch"](alert_callback=None, email_callback=None, job_config=None) is None
    assert len(list(tmp_path.glob("puts-*.csv.gz"))) == 1
