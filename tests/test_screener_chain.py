"""Tests fuer eule/screener/chain.py und universe.py."""

from datetime import date

import pytest

from eule.screener.chain import (
    Contract,
    PutQuote,
    effective_multiplier,
    expiry_months,
    grid_strikes,
    select_contracts,
)
from eule.screener.universe import load_universe


def _quote(**overrides) -> PutQuote:
    base = dict(
        run_ts="2026-12-18T15:45:00+01:00", broker="ibkr", index="dax", currency="EUR",
        spot=25000.0, spot_source="ibkr-index", expiry="2027-01-15", dte=28, trading_class="ODAX",
        strike=22500.0, multiplier=5.0, conid="1", bid=28.0, ask=30.0, last=29.0,
        md_status="realtime", fx_to_eur=1.0,
    )
    base.update(overrides)
    return PutQuote(**base)


class TestExpiryMonths:
    def test_window_spans_year_change(self):
        assert expiry_months(date(2026, 12, 18), 14, 56) == ["JAN27", "FEB27"]

    def test_window_within_one_month(self):
        assert expiry_months(date(2026, 3, 1), 14, 28) == ["MAR26"]


class TestGridStrikes:
    def test_keeps_only_round_strikes_in_band(self):
        strikes = [18500.0, 19000.0, 19100.0, 20000.0, 22500.0, 22600.0, 23000.0]
        # Band bei Spot 25000: 18750 .. 22500
        assert grid_strikes(strikes, 25000.0, 500, 10, 25) == [19000.0, 20000.0, 22500.0]

    def test_empty_when_nothing_on_grid(self):
        assert grid_strikes([19100.0, 19300.0], 25000.0, 500, 10, 25) == []


class TestSelectContracts:
    def test_filters_window_and_keeps_latest_expiry_per_week_and_class(self):
        today = date(2026, 12, 18)
        contracts = [
            Contract("1", 6500.0, date(2026, 12, 28), "SPXW", 100.0),  # dte 10 — zu kurz
            Contract("2", 6500.0, date(2027, 1, 13), "SPXW", 100.0),   # Mi, gleiche Woche wie 15.01.
            Contract("3", 6500.0, date(2027, 1, 15), "SPXW", 100.0),   # Fr
            Contract("4", 6500.0, date(2027, 1, 14), "SPX", 100.0),    # andere Klasse bleibt
            Contract("5", 6500.0, date(2027, 3, 19), "SPX", 100.0),    # dte 91 — zu lang
        ]
        selected = select_contracts(contracts, today, 14, 56)
        assert [c.conid for c in selected] == ["4", "3"]


class TestEffectiveMultiplier:
    def test_scaled_listing(self):
        # FTSE 100 bei ICE: Strike 84.0 statt 8400, Multiplikator 1000 → 10 GBP je Punkt
        assert effective_multiplier(1000.0, 84.0, 8400.0) == pytest.approx(10.0)

    def test_unscaled_listing(self):
        assert effective_multiplier(5.0, 22500.0, 22500.0) == pytest.approx(5.0)


class TestPutQuote:
    def test_metrics(self):
        q = _quote()
        assert q.distance_pct == pytest.approx(10.0)
        assert q.mid == pytest.approx(29.0)
        assert q.spread_pct == pytest.approx(2.0 / 29.0 * 100)
        assert q.premium == pytest.approx(140.0)
        assert q.premium_eur == pytest.approx(140.0)
        assert q.premium_pct_notional == pytest.approx(0.112)

    def test_premium_converted_to_eur(self):
        q = _quote(currency="USD", fx_to_eur=0.9, multiplier=100.0, bid=10.0)
        assert q.premium == pytest.approx(1000.0)
        assert q.premium_eur == pytest.approx(900.0)

    def test_missing_bid_yields_none(self):
        q = _quote(bid=None)
        assert q.mid is None
        assert q.spread_pct is None
        assert q.premium is None
        assert q.premium_eur is None
        assert q.premium_pct_notional is None
        assert q.to_dict()["premium_eur"] is None

    def test_to_dict_contains_raw_and_derived_fields(self):
        d = _quote().to_dict()
        assert d["strike"] == 22500.0
        assert d["distance_pct"] == 10.0
        assert d["premium_eur"] == 140.0


class TestUniverse:
    def test_shipped_universe_loads(self):
        params, indices = load_universe()
        assert (params.min_distance_pct, params.max_distance_pct) == (10, 25)
        assert (params.min_dte, params.max_dte) == (14, 56)
        assert len(indices) == 11
        assert indices["dax"].ibkr_conid == "825711"
        assert indices["spx"].ibkr_conid is None
        assert (indices["xsp"].ibkr_symbol, indices["xsp"].strike_step) == ("XSP", 10)
        assert all(spec.strike_step > 0 for spec in indices.values())
