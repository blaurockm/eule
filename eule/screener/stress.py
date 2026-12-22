"""Marktstress fuer den Screener: eingepreiste Schwankung nach Laufzeit, ohne Bewertung.

Zwei Quellen:
- IBKR: Volatilitaetsindizes (VIX-Familie, VSTOXX) als laufender Wert und die naechsten
  VSTOXX-Futures. Laeuft ueber die Sitzung des Screener-Laufs.
- STOXX: Schlusskurse des Vortags fuer alle VSTOXX-Laufzeiten, je Index eine Textdatei
  (Zeilen `TT.MM.JJJJ;SYMBOL;Wert`).

Jede Reihe steht mit Wert oder Fehlertext in der Ablage; eine Luecke bricht nichts ab.
"""

import re
import time
from datetime import date, datetime

import httpx
from loguru import logger

from eule.quotes import _parse_ibkr_price, interpret_md_code

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; screener)"}
_TIMEOUT = 30.0
# Die Dateien enthalten die ganze Historie; gebraucht wird nur die letzte Zeile.
_STOXX_TAIL_BYTES = 2000
STOXX_PAUSE_SECS = 0.5
_STOXX_ROW = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4});([^;]+);([-0-9.]+)\s*$")

# Verhaeltnisse kurz/lang als reine Rechengroesse: (Quelle, kurze Reihe, lange Reihe)
RATIO_PAIRS = (
    ("ibkr", "VIX9D", "VIX"),
    ("ibkr", "VIX", "VIX3M"),
    ("ibkr", "VIX3M", "VIX6M"),
    ("stoxx", "V2TX", "VSTX90"),
    ("stoxx", "VSTX90", "VSTX180"),
)


def _row(source: str, market: str, series: str, **fields) -> dict:
    row = {"source": source, "market": market, "series": series, "days": None, "months": None, "expiry": None,
           "value": None, "as_of": None, "md_status": None, "is_close": None, "error": None}
    row.update(fields)
    return row


def _snapshot_value(row: dict, snap: dict) -> None:
    row["value"] = _parse_ibkr_price(snap)
    row["md_status"] = interpret_md_code(snap.get("6509"))
    row["is_close"] = str(snap.get("31", "")).upper().startswith("C")
    if row["value"] is None:
        row["error"] = "kein Wert von IBKR"


def fetch_ibkr(client, config: dict, today: date) -> list[dict]:
    """Volatilitaetsindizes und VSTOXX-Futures ueber die bestehende IBKR-Sitzung."""
    from eule.screener.ibkr import _snapshot

    rows: list[dict] = []
    indices = config.get("indices") or []
    try:
        snaps = _snapshot(client, [str(i["conid"]) for i in indices], "31,84,86,6509", need_quotes=False)
    except Exception as e:
        logger.warning(f"Screener-Stress: IBKR-Indizes fehlgeschlagen: {e}")
        snaps, index_error = {}, str(e)
    else:
        index_error = None
    for item in indices:
        row = _row("ibkr", item["market"], item["series"], days=item.get("days"))
        if index_error:
            row["error"] = index_error
        else:
            _snapshot_value(row, snaps.get(str(item["conid"]), {}))
        rows.append(row)

    today_int = int(today.strftime("%Y%m%d"))
    for item in config.get("futures") or []:
        try:
            listed = (client.get("trsrv/futures", {"symbols": item["symbol"]}).data or {}).get(item["symbol"]) or []
            live = sorted(
                (f for f in listed if str(f.get("underlyingConid")) == str(item["conid"])
                 and int(f.get("expirationDate", 0)) > today_int),
                key=lambda f: int(f["expirationDate"]),
            )[: int(item["count"])]
            if not live:
                rows.append(_row("ibkr", item["market"], item["series"], error="keine Futures von IBKR"))
                continue
            snaps = _snapshot(client, [str(f["conid"]) for f in live], "31,84,86,6509", need_quotes=False)
            for fut in live:
                expiry = datetime.strptime(str(fut["expirationDate"]), "%Y%m%d").date().isoformat()
                row = _row("ibkr", item["market"], item["series"], expiry=expiry)
                _snapshot_value(row, snaps.get(str(fut["conid"]), {}))
                rows.append(row)
        except Exception as e:
            logger.warning(f"Screener-Stress: IBKR-Futures {item['symbol']} fehlgeschlagen: {e}")
            rows.append(_row("ibkr", item["market"], item["series"], error=str(e)))
    return rows


def parse_stoxx_tail(text: str, symbol: str) -> tuple[str, float]:
    """Letzte Datenzeile einer STOXX-Datei → (Datum ISO, Wert)."""
    for line in reversed(text.splitlines()):
        m = _STOXX_ROW.match(line.strip())
        if m and m.group(4).upper() == symbol.upper():
            day, month, year = m.group(1), m.group(2), m.group(3)
            return f"{year}-{month}-{day}", float(m.group(5))
    raise ValueError("keine Datenzeile gefunden")


def fetch_stoxx(config: dict, client: httpx.Client | None = None) -> list[dict]:
    """Schlusskurse aller konfigurierten VSTOXX-Reihen von STOXX."""
    own_client = client is None
    client = client or httpx.Client(headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True)
    rows: list[dict] = []
    try:
        for n, item in enumerate(config.get("series") or []):
            if n:
                time.sleep(STOXX_PAUSE_SECS)
            series = item["series"]
            row = _row("stoxx", "eu", series, days=item.get("days"), months=item.get("months"), is_close=True)
            try:
                response = client.get(config["url"].format(symbol=series.lower()),
                                      headers={"Range": f"bytes=-{_STOXX_TAIL_BYTES}"})
                response.raise_for_status()
                row["as_of"], row["value"] = parse_stoxx_tail(response.text, series)
            except Exception as e:
                logger.warning(f"Screener-Stress: STOXX {series} fehlgeschlagen: {e}")
                row["error"] = str(e)
            rows.append(row)
    finally:
        if own_client:
            client.close()
    return rows


def fetch_stress(ibkr_client, config: dict, run_ts: datetime, http: httpx.Client | None = None) -> dict:
    """Holt beide Quellen und liefert den Datensatz eines Laufs."""
    rows: list[dict] = []
    if config.get("ibkr"):
        rows += fetch_ibkr(ibkr_client, config["ibkr"], run_ts.date())
    if config.get("stoxx"):
        rows += fetch_stoxx(config["stoxx"], http)
    return {"run_ts": run_ts.isoformat(timespec="seconds"), "series": rows}


def stress_errors(data: dict) -> list[str]:
    """Fehlerliste eines Laufs: jede Reihe ohne Wert."""
    return [f"{r['series']} ({r['source']}): {r['error']}" for r in data["series"] if r["error"]]


def ratios(data: dict) -> list[dict]:
    """Verhaeltnis kurze zu lange Laufzeit je Paar; nur Paare mit beiden Werten."""
    values = {(r["source"], r["series"]): r["value"] for r in data["series"] if r["expiry"] is None}
    result = []
    for source, short, long in RATIO_PAIRS:
        a, b = values.get((source, short)), values.get((source, long))
        if a and b:
            result.append({"source": source, "short": short, "long": long, "ratio": round(a / b, 4)})
    return result
