"""Tests fuer eule/screener/risk.py mit nachgebautem HTTP-Client."""

from types import SimpleNamespace

import pytest

from eule.screener import risk
from eule.screener.store import find_risk, read_json, write_risk
from eule.screener.universe import IndexSpec, RiskParams, load_risk_params, load_universe

PARAMS = RiskParams(
    include_tags=frozenset({"Politics", "Elections", "Finance"}),
    exclude_tags=frozenset({"Sports", "Culture"}),
    max_markets_per_event=2,
    min_event_volume=500,
    gdelt_tone_query="(government OR election OR economy)",
    gdelt_timespan="1m",
)
ITALY = IndexSpec(key="ftsemib", name="FTSE MIB", country="IT", currency="EUR", strike_step=1000,
                  ibkr_symbol="FTMIB", risk_terms=("Italy", "Italian"), gdelt_country="italy")
EU = IndexSpec(key="estx50", name="EURO STOXX 50", country="EU", currency="EUR", strike_step=100,
               ibkr_symbol="ESTX50", risk_terms=("ECB",))


def _market(question, yes, volume, label=None, active=True, closed=False):
    return {"question": question, "groupItemTitle": label, "endDate": "2027-01-01T04:59:00Z",
            "outcomes": '["Yes", "No"]', "outcomePrices": f'["{yes}", "{1 - yes}"]', "volume": str(volume),
            "oneWeekPriceChange": 0.001, "active": active, "closed": closed}


def _event(eid, title, tags, volume=10000.0, markets=None, active=True, closed=False):
    return {"id": eid, "title": title, "slug": f"slug-{eid}", "endDate": "2027-01-01T04:59:00Z",
            "volume": volume, "liquidity": 100.0, "active": active, "closed": closed,
            "tags": [{"label": t} for t in tags],
            "markets": markets if markets is not None else [_market(title, 0.015, volume)]}


EVENTS = [
    _event("1", "Meloni out as Prime Minister of Italy by...?", ["Italy", "Politics", "World"], 183108.0, [
        _market("by December 31?", 0.015, 37480.0, "December 31"),
        _market("by March 31?", 0.05, 90000.0, "March 31"),
        _market("by June 30?", 0.09, 20000.0, "June 30"),
        _market("already resolved", 1.0, 99999.0, "old", closed=True),
    ]),
    _event("2", "Next Prime Minister of ITALY?", ["Politics", "Elections"]),              # Begriff nur im Titel
    _event("3", "Will a new coalition form?", ["Italy", "Politics"]),                     # Begriff nur als Schlagwort
    _event("4", "Who will represent Italy at Eurovision 2027?", ["Italy", "Culture"]),    # ausgeschlossen
    _event("5", "Italy Serie A: Champion", ["Sports", "Politics"]),                       # exclude schlaegt include
    _event("6", "Vesuvius eruption in Italy?", ["Weather", "Italy"]),                     # kein include_tag
    _event("7", "Which countries will Trump visit?", ["Politics", "World"]),              # kein Bezug zum Land
    _event("8", "Italy budget passes?", ["Italy", "Politics"], volume=120.0),             # zu wenig Volumen
    _event("9", "Italy referendum result", ["Italy", "Politics"], closed=True),           # geschlossen
    _event("10", "Capitalia merger announced?", ["Finance"]),                             # kein Bezug zum Land
]


class FakeHttp:
    def __init__(self, gdelt_failures=0, polymarket_status=200):
        self.gdelt_failures = gdelt_failures
        self.polymarket_status = polymarket_status
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, params=None):
        self.calls.append((url, params))
        if url == risk.POLYMARKET_SEARCH_URL:
            def raise_for_status():
                if self.polymarket_status != 200:
                    raise RuntimeError(f"HTTP {self.polymarket_status}")
            page_events = EVENTS if params["page"] == 1 and params["q"] == "Italy" else []
            return SimpleNamespace(raise_for_status=raise_for_status,
                                   json=lambda: {"events": page_events, "pagination": {"hasMore": False}})
        if self.gdelt_failures > 0:
            self.gdelt_failures -= 1

            def bad_json():
                raise ValueError("no json")
            return SimpleNamespace(json=bad_json, text="Please limit requests to one every 5 seconds")
        data = [{"date": f"202612{d:02d}T000000Z", "value": float(d)} for d in range(1, 11)]
        return SimpleNamespace(json=lambda: {"timeline": [{"series": "Average Tone", "data": data}]}, text="")

    def close(self):
        pass


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(risk.time, "sleep", lambda _: None)


def test_event_matches_uses_word_boundaries():
    assert risk.event_matches(_event("x", "UK election called by...?", ["Politics"]), ("UK",), PARAMS)
    assert not risk.event_matches(_event("x", "Ukraine ceasefire by...?", ["Politics"]), ("UK",), PARAMS)


def test_polymarket_filter_and_condensing():
    events = risk.fetch_polymarket(FakeHttp(), ITALY.risk_terms, PARAMS)
    assert [e["id"] for e in events] == ["1", "2", "3"]          # nach Volumen absteigend, 2 und 3 gleichauf
    meloni = events[0]
    assert meloni["url"] == "https://polymarket.com/event/slug-1"
    assert meloni["end_date"] == "2027-01-01" and meloni["volume"] == 183108.0
    assert meloni["n_markets"] == 3                              # geschlossener Markt zaehlt nicht
    assert [m["label"] for m in meloni["markets"]] == ["March 31", "December 31"]   # Top 2 nach Volumen
    assert meloni["markets"][0]["outcomes"] == ["Yes", "No"]
    assert meloni["markets"][0]["prices"] == [0.05, 0.95]


def test_summarize_series():
    summary = risk.summarize_series([{"date": f"202612{d:02d}T000000Z", "value": d} for d in range(1, 11)])
    assert summary["last_date"] == "20261210"
    assert summary["mean_7d"] == pytest.approx(7.0)    # Werte 4..10
    assert summary["mean_all"] == pytest.approx(5.5)
    assert len(summary["series"]) == 10
    assert risk.summarize_series([]) == {"last_date": None, "mean_7d": None, "mean_all": None, "series": []}


def test_fetch_risk_collects_both_sources():
    http = FakeHttp()
    data = risk.fetch_risk([ITALY, EU], PARAMS, client=http)
    italy = data["indices"]["ftsemib"]
    assert italy["country"] == "IT" and len(italy["polymarket"]["events"]) == 3
    assert italy["gdelt"]["tone"]["mean_7d"] == pytest.approx(7.0)
    assert data["indices"]["estx50"]["gdelt"] is None            # kein Land → kein GDELT-Abruf
    assert risk.risk_errors(data) == []
    gdelt_calls = [c for c in http.calls if c[0] == risk.GDELT_DOC_URL]
    assert len(gdelt_calls) == 1
    assert gdelt_calls[0][1]["query"] == "(government OR election OR economy) sourcecountry:italy"
    assert gdelt_calls[0][1]["mode"] == "timelinetone"


def test_gdelt_rate_limit_is_retried():
    data = risk.fetch_risk([ITALY], PARAMS, client=FakeHttp(gdelt_failures=2))
    assert data["indices"]["ftsemib"]["gdelt"]["error"] is None
    assert data["indices"]["ftsemib"]["gdelt"]["tone"]["last_date"] == "20261210"


def test_source_failures_are_recorded_per_index():
    data = risk.fetch_risk([ITALY], PARAMS, client=FakeHttp(gdelt_failures=99, polymarket_status=503))
    assert risk.risk_errors(data) == [
        "ftsemib (polymarket): HTTP 503",
        "ftsemib (gdelt): GDELT: Please limit requests to one every 5 seconds",
    ]
    assert data["indices"]["ftsemib"]["polymarket"]["events"] == []


def test_partial_gdelt_failure_is_not_blocking():
    spain = IndexSpec(key="ibex", name="IBEX", country="ES", currency="EUR", strike_step=100,
                      ibkr_symbol="IBEX", risk_terms=("Spain",), gdelt_country="spain")
    # Italien scheitert an GDELT (4 Versuche), Spanien bekommt danach Werte
    data = risk.fetch_risk([ITALY, spain], PARAMS, client=FakeHttp(gdelt_failures=risk.GDELT_RETRIES))
    assert risk.risk_errors(data) == ["ftsemib (gdelt): GDELT: Please limit requests to one every 5 seconds"]
    assert risk.blocking_errors(data) == []


def test_total_gdelt_failure_and_polymarket_failure_are_blocking():
    data = risk.fetch_risk([ITALY], PARAMS, client=FakeHttp(gdelt_failures=99, polymarket_status=503))
    assert len(risk.blocking_errors(data)) == 2


def test_risk_store_roundtrip(tmp_path):
    from datetime import datetime

    data = risk.fetch_risk([ITALY], PARAMS, client=FakeHttp())
    path = write_risk(data, datetime(2026, 12, 18, 7, 30), tmp_path)
    assert path.name == "risk-20261218-073000.json.gz"
    assert find_risk(base_dir=tmp_path) == path
    assert find_risk("2026-12-18", tmp_path) == path
    assert find_risk("2026-12-17", tmp_path) is None
    assert read_json(path) == data


def test_shipped_risk_config_loads():
    params = load_risk_params()
    assert "Politics" in params.include_tags and "Sports" in params.exclude_tags
    assert params.min_event_volume > 0 and params.max_markets_per_event > 0
    _, indices = load_universe()
    assert [k for k, spec in indices.items() if not spec.has_risk] == ["xsp"]
    assert indices["ftsemib"].gdelt_country == "italy"
    assert indices["estx50"].gdelt_country is None


def test_scheduler_job_raises_with_source_errors(monkeypatch, tmp_path):
    from eule.monitoring.jobs import INTERNAL_JOBS
    from eule.screener import run

    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(run, "load_universe", lambda: (None, {"ftsemib": ITALY}))
    monkeypatch.setattr(run, "load_risk_params", lambda: PARAMS)
    fetch = risk.fetch_risk
    monkeypatch.setattr(run.risk, "fetch_risk", lambda specs, params: fetch(specs, params, client=FakeHttp()))
    assert INTERNAL_JOBS["screener_risk"](alert_callback=None, email_callback=None, job_config=None) is None
    assert find_risk(base_dir=tmp_path) is not None

    monkeypatch.setattr(run.risk, "fetch_risk",
                        lambda specs, params: fetch(specs, params, client=FakeHttp(polymarket_status=503)))
    with pytest.raises(RuntimeError, match=r"ftsemib \(polymarket\): HTTP 503"):
        INTERNAL_JOBS["screener_risk"](alert_callback=None, email_callback=None, job_config=None)


def test_risk_show_top_and_brief(tmp_path, monkeypatch):
    import json
    from datetime import datetime

    from typer.testing import CliRunner

    from eule.cli import app

    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    write_risk(risk.fetch_risk([ITALY], PARAMS, client=FakeHttp()), datetime(2026, 12, 18, 7, 30), tmp_path)
    runner = CliRunner()
    full = json.loads(runner.invoke(app, ["screener", "risk-show", "--top", "0", "--format", "json"]).output)
    assert len(full["indices"]["ftsemib"]["polymarket"]["events"]) == 3
    assert "series" in full["indices"]["ftsemib"]["gdelt"]["tone"]

    out = json.loads(runner.invoke(app, ["screener", "risk-show", "--top", "2", "--brief", "--format", "json"]).output)
    entry = out["indices"]["ftsemib"]
    assert entry["polymarket"]["n_events"] == 3 and len(entry["polymarket"]["events"]) == 2
    assert "tags" not in entry["polymarket"]["events"][0]
    assert entry["polymarket"]["events"][0]["markets"][0]["prices"] == [0.05, 0.95]
    assert "series" not in entry["gdelt"]["tone"] and entry["gdelt"]["tone"]["mean_7d"] is not None
    assert runner.invoke(app, ["screener", "risk-show", "--brief"]).exit_code == 0


def test_risk_run_skips_indices_without_risk_config(monkeypatch, tmp_path):
    from eule.screener import run

    mini = IndexSpec(key="xsp", name="Mini-S&P 500", country="US", currency="USD", strike_step=10, ibkr_symbol="XSP")
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    monkeypatch.setattr(run, "load_universe", lambda: (None, {"ftsemib": ITALY, "xsp": mini}))
    monkeypatch.setattr(run, "load_risk_params", lambda: PARAMS)
    fetch = risk.fetch_risk
    monkeypatch.setattr(run.risk, "fetch_risk", lambda specs, params: fetch(specs, params, client=FakeHttp()))
    _, data = run.run_risk_fetch()
    assert list(data["indices"]) == ["ftsemib"]
