"""Tests fuer Pruefung, Ablage und CLI der Risikoeinschaetzung."""

import copy
import json

import pytest
from typer.testing import CliRunner

from eule.cli import app
from eule.screener.assessment import AssessmentError, validate_assessment
from eule.screener.universe import load_universe

KEYS = ["dax", "omxs30"]
VALID = {
    "risk_file": "risk-20261219-073000.json.gz",
    "horizon_weeks": 8,
    "global": {"summary": "Keine uebergreifenden Termine.", "sources": ["https://example.org/world"]},
    "indices": {
        "dax": {
            "level": "erhoeht",
            "rationale": "Koalitionsstreit um den Haushalt.",
            "events": [{"date": "2027-02-01", "title": "Haushaltsabstimmung"}, {"date": "2027-01-10", "title": "Parteitag"},
                       {"date": None, "title": "Moegliche Vertrauensfrage"}],
            "polymarket": [{"title": "Merz out by March 31?", "probability": 0.07}],
            "sources": ["https://example.org/de"],
        },
        "omxs30": {"level": "unklar", "rationale": "Kaum Berichte gefunden.", "sources": []},
    },
}


def _broken(change) -> dict:
    data = copy.deepcopy(VALID)
    change(data)
    return data


def test_valid_assessment_is_normalized():
    data = validate_assessment(VALID, KEYS)
    assert data["horizon_weeks"] == 8 and data["risk_file"] == "risk-20261219-073000.json.gz"
    assert [e["title"] for e in data["indices"]["dax"]["events"]] == [
        "Parteitag", "Haushaltsabstimmung", "Moegliche Vertrauensfrage"]      # nach Datum, offene zuletzt
    assert data["indices"]["omxs30"] == {"level": "unklar", "rationale": "Kaum Berichte gefunden.",
                                         "events": [], "polymarket": [], "sources": []}


@pytest.mark.parametrize("change, expected", [
    (lambda d: d["indices"].pop("omxs30"), "es fehlen omxs30"),
    (lambda d: d["indices"].update(nikkei={}), "unbekannt nikkei"),
    (lambda d: d["indices"]["dax"].update(level="hoch"), "dax.level"),
    (lambda d: d["indices"]["dax"].update(rationale=" "), "dax.rationale: Text fehlt"),
    (lambda d: d["indices"]["dax"].update(sources=[]), "ohne Quelle"),
    (lambda d: d["indices"]["dax"].update(sources=["siehe Zeitung"]), "dax.sources: Liste von Links"),
    (lambda d: d["indices"]["dax"]["events"][0].update(date="01.02.2027"), "events[0].date"),
    (lambda d: d["indices"]["dax"]["polymarket"][0].update(probability=7), "probability"),
    (lambda d: d.pop("global"), "global: Abschnitt fehlt"),
    (lambda d: d.update(horizon_weeks="acht"), "horizon_weeks"),
])
def test_invalid_assessment_is_rejected(change, expected):
    with pytest.raises(AssessmentError, match=expected.replace("[", r"\[").replace("]", r"\]")):
        validate_assessment(_broken(change), KEYS)


def test_all_problems_are_reported_together():
    data = _broken(lambda d: (d["indices"]["dax"].update(level="hoch"), d["indices"].pop("omxs30")))
    with pytest.raises(AssessmentError) as err:
        validate_assessment(data, KEYS)
    assert "dax.level" in str(err.value) and "es fehlen omxs30" in str(err.value)


def _full() -> dict:
    data = copy.deepcopy(VALID)
    data["indices"] = {
        k: copy.deepcopy(VALID["indices"]["omxs30"]) for k, spec in load_universe()[1].items() if spec.has_risk
    }
    data["indices"]["dax"] = copy.deepcopy(VALID["indices"]["dax"])
    return data


def test_cli_import_and_show(tmp_path, monkeypatch):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(app, ["screener", "assess-import", "--format", "json"], input=json.dumps(_full()))
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert out["ok"] and out["assessed_at"] and out["indices"]["dax"]["level"] == "erhoeht"
    files = list(tmp_path.glob("assessment-*.json.gz"))
    assert len(files) == 1 and out["file"] == str(files[0])

    shown = runner.invoke(app, ["screener", "assess-show", "--index", "dax", "--format", "json"])
    assert shown.exit_code == 0
    data = json.loads(shown.output)
    assert list(data["indices"]) == ["dax"] and data["assessed_at"] == out["assessed_at"]
    assert runner.invoke(app, ["screener", "assess-show"]).exit_code == 0


def test_cli_import_rejects_and_stores_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("EULE_SCREENER_DIR", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(app, ["screener", "assess-import", "--format", "json"], input=json.dumps(VALID))
    assert result.exit_code == 1
    assert "es fehlen" in json.loads(result.output)["error"]
    assert runner.invoke(app, ["screener", "assess-import"], input="kein json").exit_code == 1
    assert not list(tmp_path.glob("*"))
    assert runner.invoke(app, ["screener", "assess-show"]).exit_code == 1
