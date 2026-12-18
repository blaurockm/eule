"""IG-Abruf fuer den Screener: Index-Puts fuer dieselben Strikes wie bei IBKR.

IG stellt Index-Optionen als OTC-Kontrakte (1 Waehrungseinheit je Punkt). Die
Kette wird ueber die Marktsuche Version 2 gefunden, eine Abfrage je Strike:
"<Marktname> <Strike> PUT" liefert alle Verfaelle dieses Strikes mit Bid/Offer.
Exakter Verfall und Punktwert kommen aus den Kontraktdetails, eine Abfrage je
Optionsserie.

Die Version-1-Suche der trading_ig-Bibliothek (search_markets) wird von IG zum
01.01.2027 abgeschaltet — deshalb der direkte Aufruf mit Version 2.
"""

import re
import time
from datetime import date, datetime

from loguru import logger

from eule.fx import get_fx_rate
from eule.screener.chain import IndexResult, PutQuote, expiry_months
from eule.screener.universe import IndexSpec, ScreenParams

# IG begrenzt Abfragen je Minute; gemessen kam nach rund 50 Abfragen in wenigen
# Minuten "exceeded". 2 s Abstand bleibt darunter.
REQUEST_PAUSE_SECS = 2.0
EXCEEDED_WAIT_SECS = 60.0

_NAME_RE = re.compile(r"^(?P<label>.*?)\s+(?P<strike>\d+(?:\.\d+)?)\s+(?P<right>put|call)\b", re.IGNORECASE)


class IgRequestError(Exception):
    """IG hat eine Abfrage abgelehnt."""


def _get(service, endpoint: str, params: dict, version: str) -> dict:
    """GET gegen die IG-REST-API mit Drosselung; bei Ratenlimit einmal warten und wiederholen."""
    for attempt in (1, 2):
        time.sleep(REQUEST_PAUSE_SECS)
        response = service._req("read", endpoint, params, None, version)
        if response.status_code == 200:
            return response.json()
        if attempt == 1 and "exceeded" in response.text:
            logger.warning(f"IG-Ratenlimit erreicht, warte {EXCEEDED_WAIT_SECS:.0f} s")
            time.sleep(EXCEEDED_WAIT_SECS)
            continue
        raise IgRequestError(f"{endpoint}: HTTP {response.status_code} {response.text[:120]}")
    raise IgRequestError(f"{endpoint}: Ratenlimit")  # pragma: no cover — Schleife endet per return/raise


def parse_expiry(text: str) -> date | None:
    """Parst datierte IG-Verfaelle wie '29-JAN-27'; Monatsangaben ('JAN-27') ergeben None."""
    try:
        return datetime.strptime(text.title(), "%d-%b-%y").date()
    except ValueError:
        return None


def _month_code(text: str) -> str:
    """'JAN-27' oder '29-JAN-27' → 'JAN27'."""
    return "".join(text.upper().split("-")[-2:])


def match_put(market: dict, ig_name: str, strike: float) -> bool:
    """Ist der Suchtreffer ein Put dieses Index mit genau diesem Strike?"""
    if market.get("instrumentType") != "OPT_INDICES":
        return False
    m = _NAME_RE.match(market.get("instrumentName", ""))
    if not m or m.group("right").lower() != "put":
        return False
    return ig_name.lower() in m.group("label").lower() and float(m.group("strike")) == strike


def _md_status(market: dict) -> str:
    status = str(market.get("marketStatus", "")).lower()
    if status != "tradeable":
        return status or "no_data"
    return "delayed" if market.get("delayTime") else "realtime"


def _series_details(service, epic: str) -> tuple[date | None, float, str]:
    """Kontraktdetails einer Serie: (letzter Handelstag, Punktwert, Waehrung)."""
    instrument = _get(service, f"/markets/{epic}", {}, "3")["instrument"]
    last_dealing = (instrument.get("expiryDetails") or {}).get("lastDealingDate") or ""
    try:
        expiry = date.fromisoformat(last_dealing[:10].replace("/", "-"))
    except ValueError:
        expiry = None
    currencies = instrument.get("currencies") or [{}]
    return expiry, float(instrument["valueOfOnePip"]), str(currencies[0].get("code") or "")


def fetch_index(
    service, spec: IndexSpec, params: ScreenParams, today: date, run_ts: str, reference: IndexResult
) -> IndexResult:
    """Holt die IG-Puts eines Index fuer die Strikes des IBKR-Ergebnisses.

    Indexstand und Strikes kommen aus `reference` (IBKR-Lauf), damit beide
    Broker auf derselben Bezugsgroesse verglichen werden.
    """
    result = IndexResult(key=spec.key, broker="ig", spot=reference.spot, spot_source=reference.spot_source)
    strikes = sorted({q.strike for q in reference.quotes})
    if reference.spot is None or not strikes:
        result.errors.append("kein Indexstand oder keine Strikes aus dem IBKR-Abruf")
        return result

    months = set(expiry_months(today, params.min_dte, params.max_dte))
    series_cache: dict[tuple[str, str], tuple[date | None, float, str]] = {}
    seen: set[str] = set()
    try:
        for strike in strikes:
            markets = _get(service, "/markets", {"searchTerm": f"{spec.ig_name} {strike:g} PUT"}, "2").get("markets", [])
            for market in markets:
                epic = market.get("epic", "")
                if epic in seen or not match_put(market, spec.ig_name, strike):
                    continue
                seen.add(epic)
                expiry_text = market.get("expiry", "")
                dated = parse_expiry(expiry_text)
                if dated is not None:
                    if not params.min_dte <= (dated - today).days <= params.max_dte:
                        continue
                elif _month_code(expiry_text) not in months:
                    continue

                series = epic.split(".")[2] if epic.count(".") >= 2 else epic
                if (series, expiry_text) not in series_cache:
                    series_cache[(series, expiry_text)] = _series_details(service, epic)
                last_dealing, point_value, currency = series_cache[(series, expiry_text)]
                expiry = last_dealing or dated
                if expiry is None or not params.min_dte <= (expiry - today).days <= params.max_dte:
                    continue

                bid, offer = market.get("bid"), market.get("offer")
                result.quotes.append(
                    PutQuote(
                        run_ts=run_ts,
                        broker="ig",
                        index=spec.key,
                        currency=currency or spec.currency,
                        spot=reference.spot,
                        spot_source=reference.spot_source,
                        expiry=expiry.isoformat(),
                        dte=(expiry - today).days,
                        trading_class=series,
                        strike=strike,
                        multiplier=point_value,
                        conid=epic,
                        bid=float(bid) if bid else None,  # IG meldet "kein Geldkurs" als 0.0
                        ask=float(offer) if offer else None,
                        last=None,
                        md_status=_md_status(market),
                        fx_to_eur=get_fx_rate(currency or spec.currency, "EUR"),
                    )
                )
    except Exception as e:
        logger.warning(f"Screener {spec.key} (IG): Abruf fehlgeschlagen: {e}")
        result.errors.append(f"Abruf fehlgeschlagen: {e}")
    result.quotes.sort(key=lambda q: (q.expiry, q.trading_class, q.strike))
    return result


def fetch_universe(
    service, params: ScreenParams, specs: list[IndexSpec], today: date, run_ts: str,
    references: dict[str, IndexResult],
) -> list[IndexResult]:
    """Holt alle Indizes mit IG-Marktnamen nacheinander ueber eine IG-Session."""
    return [
        fetch_index(service, spec, params, today, run_ts, references[spec.key])
        for spec in specs
        if spec.ig_name and spec.key in references
    ]
