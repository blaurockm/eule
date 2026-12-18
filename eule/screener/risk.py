"""Risikodaten je Index/Land aus oeffentlichen Fremdquellen (deterministisch, kein LLM).

- Polymarket (Gamma API): aktive politische und wirtschaftliche Ereignisse mit
  Marktwahrscheinlichkeit, Enddatum und Handelsvolumen.
- GDELT (DOC 2.0 API): Tonalitaet der Berichterstattung aus Medien des Landes
  als Tagesreihe.

Die Daten sind die messbare Seite der Risikoeinschaetzung; eine Bewertung
findet hier nicht statt.
"""

import json
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from eule.screener.universe import IndexSpec, RiskParams

POLYMARKET_SEARCH_URL = "https://gamma-api.polymarket.com/public-search"
POLYMARKET_EVENT_URL = "https://polymarket.com/event/"
POLYMARKET_PAGE_SIZE = 50
POLYMARKET_MAX_PAGES = 6

GDELT_DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
# GDELT erlaubt eine Abfrage je 5 s und lehnt auch danach gelegentlich ab.
GDELT_PAUSE_SECS = 8.0
GDELT_RETRIES = 4

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; screener)", "Accept": "application/json"}
_TIMEOUT = 30.0


# ── Polymarket ───────────────────────────────────────


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _json_list(value) -> list:
    """Polymarket liefert Listen (outcomes, outcomePrices) als JSON-Text."""
    if isinstance(value, list):
        return value
    try:
        return json.loads(value or "[]")
    except (TypeError, ValueError):
        return []


def event_matches(event: dict, terms: tuple[str, ...], params: RiskParams) -> bool:
    """Gehoert das Ereignis zum Index und ist es politisch/wirtschaftlich relevant?"""
    tags = {str(t.get("label") or "").strip() for t in event.get("tags") or []}
    if not tags & params.include_tags or tags & params.exclude_tags:
        return False
    title = event.get("title") or ""
    lower_tags = {t.lower() for t in tags}
    return any(
        term.lower() in lower_tags or re.search(rf"\b{re.escape(term)}\b", title, re.IGNORECASE) for term in terms
    )


def _condense_event(event: dict, max_markets: int) -> dict:
    markets = [m for m in event.get("markets") or [] if m.get("active") and not m.get("closed")]
    markets.sort(key=lambda m: _to_float(m.get("volume")) or 0.0, reverse=True)
    return {
        "id": str(event.get("id")),
        "title": event.get("title"),
        "url": POLYMARKET_EVENT_URL + str(event.get("slug") or ""),
        "end_date": (event.get("endDate") or "")[:10] or None,
        "volume": _to_float(event.get("volume")),
        "liquidity": _to_float(event.get("liquidity")),
        "tags": sorted(str(t.get("label") or "").strip() for t in event.get("tags") or []),
        "n_markets": len(markets),
        "markets": [
            {
                "question": m.get("question"),
                "label": m.get("groupItemTitle") or None,
                "end_date": (m.get("endDate") or "")[:10] or None,
                "outcomes": _json_list(m.get("outcomes")),
                "prices": [_to_float(p) for p in _json_list(m.get("outcomePrices"))],
                "volume": _to_float(m.get("volume")),
                "week_change": _to_float(m.get("oneWeekPriceChange")),
            }
            for m in markets[:max_markets]
        ],
    }


def fetch_polymarket(client: httpx.Client, terms: tuple[str, ...], params: RiskParams) -> list[dict]:
    """Aktive, relevante Polymarket-Ereignisse fuer die Suchbegriffe; nach Volumen absteigend."""
    events: dict[str, dict] = {}
    for term in terms:
        for page in range(1, POLYMARKET_MAX_PAGES + 1):
            response = client.get(
                POLYMARKET_SEARCH_URL,
                params={"q": term, "limit_per_type": POLYMARKET_PAGE_SIZE, "events_status": "active", "page": page},
            )
            response.raise_for_status()
            data = response.json()
            for event in data.get("events") or []:
                if event.get("closed") or not event.get("active"):
                    continue
                if (_to_float(event.get("volume")) or 0.0) < params.min_event_volume:
                    continue
                if event_matches(event, terms, params):
                    events[str(event.get("id"))] = _condense_event(event, params.max_markets_per_event)
            if not (data.get("pagination") or {}).get("hasMore"):
                break
    return sorted(events.values(), key=lambda e: e["volume"] or 0.0, reverse=True)


# ── GDELT ────────────────────────────────────────────


def summarize_series(points: list[dict]) -> dict:
    """Tagesreihe (GDELT-Format) → Reihe plus Mittel der letzten 7 Werte und der ganzen Reihe."""
    series = [{"date": str(p["date"])[:8], "value": round(float(p["value"]), 4)} for p in points]
    values = [p["value"] for p in series]
    return {
        "last_date": series[-1]["date"] if series else None,
        "mean_7d": round(sum(values[-7:]) / len(values[-7:]), 4) if values else None,
        "mean_all": round(sum(values) / len(values), 4) if values else None,
        "series": series,
    }


def fetch_gdelt_tone(client: httpx.Client, country: str, params: RiskParams) -> dict:
    """Tonalitaet (timelinetone) der Berichterstattung aus Medien eines Landes."""
    query = {"query": f"{params.gdelt_tone_query} sourcecountry:{country}", "mode": "timelinetone",
             "timespan": params.gdelt_timespan, "format": "json"}
    last_error = ""
    for _ in range(GDELT_RETRIES):
        time.sleep(GDELT_PAUSE_SECS)
        response = client.get(GDELT_DOC_URL, params=query)
        try:
            timeline = response.json().get("timeline") or []
        except ValueError:
            last_error = response.text[:80].strip()  # Ratenlimit- und Fehlermeldungen kommen als Text
            continue
        return summarize_series(timeline[0]["data"] if timeline else [])
    raise RuntimeError(f"GDELT: {last_error or 'keine Antwort'}")


# ── Lauf ─────────────────────────────────────────────


def fetch_risk(specs: list[IndexSpec], params: RiskParams, client: httpx.Client | None = None) -> dict:
    """Holt die Risikodaten aller Indizes; Fehler einer Quelle bleiben je Index vermerkt."""
    own_client = client is None
    client = client or httpx.Client(headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True)
    result: dict = {
        "run_ts": datetime.now(ZoneInfo("Europe/Berlin")).isoformat(timespec="seconds"),
        "indices": {},
    }
    try:
        for spec in specs:
            entry: dict = {"name": spec.name, "country": spec.country,
                           "polymarket": {"terms": list(spec.risk_terms), "events": [], "error": None},
                           "gdelt": None}
            try:
                entry["polymarket"]["events"] = fetch_polymarket(client, spec.risk_terms, params)
            except Exception as e:
                logger.warning(f"Screener-Risiko {spec.key}: Polymarket fehlgeschlagen: {e}")
                entry["polymarket"]["error"] = str(e)
            if spec.gdelt_country:
                entry["gdelt"] = {"country": spec.gdelt_country, "tone": None, "error": None}
                try:
                    entry["gdelt"]["tone"] = fetch_gdelt_tone(client, spec.gdelt_country, params)
                except Exception as e:
                    logger.warning(f"Screener-Risiko {spec.key}: GDELT fehlgeschlagen: {e}")
                    entry["gdelt"]["error"] = str(e)
            result["indices"][spec.key] = entry
    finally:
        if own_client:
            client.close()
    return result


def risk_errors(result: dict) -> list[str]:
    """Fehlerliste eines Laufs: jede fehlgeschlagene Quelle je Index."""
    errors: list[str] = []
    for key, entry in result["indices"].items():
        if entry["polymarket"]["error"]:
            errors.append(f"{key} (polymarket): {entry['polymarket']['error']}")
        if entry["gdelt"] and entry["gdelt"]["error"]:
            errors.append(f"{key} (gdelt): {entry['gdelt']['error']}")
    return errors


def blocking_errors(result: dict) -> list[str]:
    """Fehler, die einen Lauf unbrauchbar machen.

    GDELT lehnt einzelne Abfragen regelmaessig per Ratenlimit ab; solche Luecken
    stehen in der Ablage, gelten aber erst als Fehler, wenn kein Land Werte hat.
    """
    errors = risk_errors(result)
    gdelt = [e["gdelt"] for e in result["indices"].values() if e["gdelt"]]
    if any(g["error"] is None for g in gdelt):
        errors = [e for e in errors if "(gdelt)" not in e]
    return errors
