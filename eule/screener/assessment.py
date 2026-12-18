"""Risikoeinschaetzung je Index: Pruefung und Normalisierung eines von aussen gelieferten Datensatzes.

Die Einschaetzung selbst entsteht ausserhalb von Eule (LLM-Skill). Eule prueft
nur die Form, ergaenzt den Zeitstempel und legt den Datensatz ab.
"""

from datetime import date

LEVELS = ("ruhig", "erhoeht", "akut", "unklar")  # unklar = Quellenlage zu duenn fuer eine Einstufung


class AssessmentError(ValueError):
    """Der gelieferte Datensatz ist unvollstaendig oder fehlerhaft."""


def _text(value, where: str, problems: list[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{where}: Text fehlt")
        return ""
    return value.strip()


def _urls(value, where: str, problems: list[str]) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(u, str) or not u.startswith("http") for u in value):
        problems.append(f"{where}: Liste von Links (http...) erwartet")
        return []
    return value


def _iso_date(value, where: str, problems: list[str]) -> str | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        problems.append(f"{where}: Datum als YYYY-MM-DD oder null erwartet")
        return None


def validate_assessment(raw: dict, index_keys: list[str]) -> dict:
    """Prueft den Datensatz gegen die Indizes des Universums und gibt ihn normalisiert zurueck.

    Wirft AssessmentError mit allen gefundenen Maengeln.
    """
    if not isinstance(raw, dict):
        raise AssessmentError("JSON-Objekt erwartet")
    problems: list[str] = []

    horizon = raw.get("horizon_weeks")
    if not isinstance(horizon, int) or horizon <= 0:
        problems.append("horizon_weeks: positive ganze Zahl erwartet")

    raw_global = raw.get("global") if isinstance(raw.get("global"), dict) else {}
    if not raw_global:
        problems.append("global: Abschnitt fehlt")
    global_part = {
        "summary": _text(raw_global.get("summary"), "global.summary", problems),
        "sources": _urls(raw_global.get("sources", []), "global.sources", problems),
    }

    raw_indices = raw.get("indices") if isinstance(raw.get("indices"), dict) else {}
    missing = [k for k in index_keys if k not in raw_indices]
    unknown = [k for k in raw_indices if k not in index_keys]
    if missing:
        problems.append(f"indices: es fehlen {', '.join(missing)}")
    if unknown:
        problems.append(f"indices: unbekannt {', '.join(unknown)}")

    indices: dict[str, dict] = {}
    for key in index_keys:
        item = raw_indices.get(key)
        if not isinstance(item, dict):
            continue
        level = item.get("level")
        if level not in LEVELS:
            problems.append(f"{key}.level: eine von {', '.join(LEVELS)} erwartet")
        sources = _urls(item.get("sources", []), f"{key}.sources", problems)
        if level in ("ruhig", "erhoeht", "akut") and not sources:
            problems.append(f"{key}.sources: Einstufung '{level}' ohne Quelle (sonst 'unklar' verwenden)")
        events = []
        for i, event in enumerate(item.get("events") or []):
            if not isinstance(event, dict):
                problems.append(f"{key}.events[{i}]: Objekt erwartet")
                continue
            events.append({
                "date": _iso_date(event.get("date"), f"{key}.events[{i}].date", problems),
                "title": _text(event.get("title"), f"{key}.events[{i}].title", problems),
            })
        markets = []
        for i, market in enumerate(item.get("polymarket") or []):
            where = f"{key}.polymarket[{i}]"
            if not isinstance(market, dict):
                problems.append(f"{where}: Objekt erwartet")
                continue
            probability = market.get("probability")
            if isinstance(probability, bool) or not isinstance(probability, (int, float)) or not 0 <= probability <= 1:
                problems.append(f"{where}.probability: Zahl zwischen 0 und 1 erwartet")
            markets.append({"title": _text(market.get("title"), f"{where}.title", problems),
                            "probability": probability})
        indices[key] = {
            "level": level,
            "rationale": _text(item.get("rationale"), f"{key}.rationale", problems),
            "events": sorted(events, key=lambda e: e["date"] or "9999"),
            "polymarket": markets,
            "sources": sources,
        }

    if problems:
        raise AssessmentError("; ".join(problems))
    return {
        "risk_file": raw.get("risk_file") if isinstance(raw.get("risk_file"), str) else None,
        "horizon_weeks": horizon,
        "global": global_part,
        "indices": indices,
    }
