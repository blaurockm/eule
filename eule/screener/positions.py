"""Offene IG-Short-Puts auf Indizes des Universums und ihr Vergleich mit dem Praemienlauf.

Der Abruf laeuft in der IG-Session des Praemienlaufs (eine Abfrage fuer alle
Positionen, eine je Position fuer den exakten Verfall). Die Bewertung ist eine
feste Regel auf abgelegten Daten:

- vereinnahmt  = 1 - Rueckkaufkurs / Einstand
- Rest p. a.   = Rueckkaufkurs / Strike * 365 / Resttage
- besser       = IG-Kandidat des Laufs (alle Indizes) mit mindestens gleichem Abstand
                 und hoeherer Jahrespraemie (Geldkurs) als die Restrendite der Position;
                 einmal ueber alle Laufzeiten, einmal nur mit aehnlicher Restlaufzeit
- Tausch netto = Praemie des Kandidaten (Geldkurs) - Rueckkauf der Position (Briefkurs),
                 in EUR je Kontrakt; Positionsgroesse bleibt unberuecksichtigt
"""

from datetime import date

from loguru import logger

from eule.fx import get_fx_rate
from eule.screener import ig
from eule.screener.chain import IndexResult
from eule.screener.universe import IndexSpec, ScreenParams

CAPTURED_THRESHOLD_PCT = 50.0
SIMILAR_DTE_DAYS = 7


def _match_spec(label: str, specs: list[IndexSpec]) -> IndexSpec | None:
    """Index mit dem laengsten passenden IG-Marktnamen (z.B. 'US 500' vor 'US')."""
    hits = [s for s in specs if s.ig_name and s.ig_name.lower() in label.lower()]
    return max(hits, key=lambda s: len(s.ig_name)) if hits else None


def fetch_short_puts(
    service, specs: list[IndexSpec], params: ScreenParams, today: date, run_ts: str,
    references: dict[str, IndexResult],
) -> dict:
    """Holt die offenen IG-Positionen und behaelt Short-Puts auf Indizes des Universums.

    Returns:
        {"run_ts", "min_distance_pct", "positions": [...], "other": [Namen], "errors": [...]}
    """
    data = {"run_ts": run_ts, "min_distance_pct": params.min_distance_pct, "positions": [], "other": [], "errors": []}
    try:
        entries = ig._get(service, "/positions", {}, "2").get("positions", [])
    except Exception as e:
        logger.warning(f"Screener-Positionen (IG): Abruf fehlgeschlagen: {e}")
        data["errors"].append(f"Abruf fehlgeschlagen: {e}")
        return data

    for entry in entries:
        position, market = entry.get("position") or {}, entry.get("market") or {}
        name = str(market.get("instrumentName", ""))
        m = ig._NAME_RE.match(name)
        spec = _match_spec(m.group("label"), specs) if m else None
        if not m or m.group("right").lower() != "put" or position.get("direction") != "SELL" or spec is None:
            data["other"].append(name)
            continue

        epic = str(market.get("epic", ""))
        expiry = ig.parse_expiry(str(market.get("expiry", "")))
        currency = str(position.get("currency") or spec.currency)
        point_value = None
        try:
            last_dealing, point_value, details_currency = ig._series_details(service, epic)
            expiry, currency = last_dealing or expiry, details_currency or currency
        except Exception as e:
            logger.warning(f"Screener-Positionen (IG): Kontraktdetails {epic}: {e}")
            data["errors"].append(f"{name}: Kontraktdetails fehlen ({e})")
        if expiry is None:
            data["errors"].append(f"{name}: Verfall nicht ermittelbar")
        reference = references.get(spec.key)
        if reference is None or reference.spot is None:
            data["errors"].append(f"{name}: kein Indexstand aus dem IBKR-Abruf")
        data["positions"].append({
            "index": spec.key,
            "name": name,
            "epic": epic,
            "expiry": expiry.isoformat() if expiry else None,
            "dte": (expiry - today).days if expiry else None,
            "strike": float(m.group("strike")),
            "size": float(position.get("size") or 0),
            "entry": float(position.get("level") or 0) or None,
            "bid": float(market.get("bid") or 0) or None,  # IG meldet "kein Kurs" als 0.0
            "offer": float(market.get("offer") or 0) or None,
            "currency": currency,
            "point_value": point_value,
            "fx_to_eur": get_fx_rate(currency, "EUR"),
            "spot": reference.spot if reference else None,
            "md_status": ig._md_status(market),
            "opened": str(position.get("createdDateUTC") or "")[:10] or None,
        })
    data["positions"].sort(key=lambda p: (p["index"], p["expiry"] or "", p["strike"]))
    return data


def _yield_pa(price: float, strike: float, dte: int) -> float:
    return price / strike * 365 / dte * 100


def assess_position(position: dict, rows: list[dict], min_distance_pct: float, level: str | None) -> dict:
    """Kennzahlen, bessere IG-Kandidaten (alle Laufzeiten / aehnliche Laufzeit) und Markierungen fuer eine Position.

    Args:
        rows: Zeilen des Praemienlaufs (alle Broker; verglichen wird nur mit IG)
        level: Risikostufe des Index aus der letzten Einschaetzung
    """
    offer, entry, dte, spot = position["offer"], position["entry"], position["dte"], position["spot"]
    captured_pct = (1 - offer / entry) * 100 if offer and entry else None
    rest_yield_pa = _yield_pa(offer, position["strike"], dte) if offer and dte and dte > 0 else None
    distance_pct = (spot - position["strike"]) / spot * 100 if spot else None

    buyback_eur = offer * position["point_value"] * position["fx_to_eur"] if offer and position["point_value"] else None

    def best(similar_only: bool) -> dict | None:
        pick = None
        if rest_yield_pa is None or distance_pct is None:
            return None
        for row in rows:
            if row.get("broker") != "ig" or not row.get("bid") or not row.get("strike") or not row.get("dte"):
                continue
            if row.get("distance_pct") is None or row["distance_pct"] < distance_pct:
                continue
            if similar_only and abs(row["dte"] - dte) > SIMILAR_DTE_DAYS:
                continue
            yield_pa = _yield_pa(row["bid"], row["strike"], row["dte"])
            if yield_pa > rest_yield_pa and (pick is None or yield_pa > pick["yield_pa"]):
                premium_eur = row.get("premium_eur")
                net_eur = premium_eur - buyback_eur if premium_eur is not None and buyback_eur is not None else None
                pick = {**row, "yield_pa": yield_pa, "net_eur": net_eur}
        return pick

    better, better_similar = best(False), best(True)

    flags = []
    if captured_pct is not None and captured_pct >= CAPTURED_THRESHOLD_PCT:
        flags.append(f"{CAPTURED_THRESHOLD_PCT:.0f} % vereinnahmt")
    if distance_pct is not None and distance_pct < min_distance_pct:
        flags.append(f"Abstand unter {min_distance_pct:g} %")
    if level == "akut":
        flags.append("Risikostufe akut")
    if position["md_status"] not in ("realtime", "delayed"):
        flags.append(f"Markt {position['md_status']}")
    return {**position, "captured_pct": captured_pct, "rest_yield_pa": rest_yield_pa, "distance_pct": distance_pct,
            "better": better, "better_similar": better_similar, "flags": flags}
