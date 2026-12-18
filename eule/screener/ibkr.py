"""IBKR-Abruf fuer den Screener: Index-Put-Ketten im Band und Laufzeitfenster.

Ablauf je Index (Client Portal API via ibind):
1. Symbolsuche — liefert Index-Kontrakt und Options-Boerse und waermt die
   Session auf (ohne sie liefert secdef/info "No Contracts retrieved").
2. Indexstand per Snapshot.
3. Strike-Liste je Verfallsmonat, reduziert auf Raster-Strikes im Band.
4. Kontraktdaten je Strike, reduziert auf das Laufzeitfenster.
5. Bid/Ask per Snapshot in Paketen.
"""

import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from loguru import logger

from eule.fx import get_fx_rate
from eule.quotes import _init_ibkr_session, _parse_ibkr_float, _parse_ibkr_price, interpret_md_code
from eule.screener.chain import (
    Contract,
    PutQuote,
    effective_multiplier,
    expiry_months,
    grid_strikes,
    select_contracts,
)
from eule.screener.store import write_run
from eule.screener.universe import IndexSpec, ScreenParams, load_universe

SNAPSHOT_BATCH = 40
SNAPSHOT_RETRIES = 24
SNAPSHOT_PAUSE_SECS = 0.5
# Anteil der Kontrakte, die Bid oder Ask haben muessen, bevor nicht weiter gepollt wird
SNAPSHOT_MIN_QUOTED = 0.7


@dataclass
class IndexResult:
    """Ergebnis des Abrufs fuer einen Index."""

    key: str
    spot: float | None = None
    spot_source: str = ""
    quotes: list[PutQuote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        quoted = sum(1 for q in self.quotes if q.bid is not None and q.ask is not None)
        return {
            "index": self.key,
            "spot": self.spot,
            "spot_source": self.spot_source,
            "contracts": len(self.quotes),
            "with_bid_ask": quoted,
            "errors": self.errors,
        }


def _find_underlying(client, spec: IndexSpec) -> tuple[str, str] | None:
    """Sucht den Index-Kontrakt; gibt (conid, Options-Boerse) zurueck."""
    results = client.search_contract_by_symbol(spec.ibkr_symbol, sec_type="IND").data or []
    for item in results:
        if not isinstance(item, dict):
            continue
        option_sections = [s for s in item.get("sections", []) if s.get("secType") == "OPT"]
        if not option_sections:
            continue
        if spec.ibkr_conid and str(item.get("conid")) != spec.ibkr_conid:
            continue
        exchange = (option_sections[0].get("exchange") or "").split(";")[0]
        return str(item["conid"]), exchange
    return None


def _snapshot(client, conids: list[str], fields: str, need_quotes: bool) -> dict[str, dict]:
    """Pollt Snapshots, bis IBKR die Felder geliefert hat (Warmup ueber Feld 6509)."""
    params = {"conids": ",".join(conids), "fields": fields}
    data: list[dict] = []
    for _ in range(SNAPSHOT_RETRIES):
        data = client.get("iserver/marketdata/snapshot", params, log=False).data or []
        warmed_up = bool(data) and all("6509" in d for d in data)
        quoted = sum(1 for d in data if "84" in d or "86" in d)
        if warmed_up and (not need_quotes or quoted >= len(data) * SNAPSHOT_MIN_QUOTED):
            break
        time.sleep(SNAPSHOT_PAUSE_SECS)
    return {str(d.get("conid")): d for d in data}


def _fetch_spot(client, spec: IndexSpec, conid: str, today: date) -> tuple[float | None, str]:
    """Indexstand mit Quelle: laufender Indexkurs, sonst naechster Future, sonst Schlusskurs.

    Fuer manche Indizes (FTSE MIB, FTSE 100, IBEX Mini) liefert IBKR keinen
    laufenden Indexkurs. Der naechste Future liegt um die Basis neben dem Index;
    fuer den Abstand in Prozent ist das genau genug, die Quelle wird ausgewiesen.
    """
    snap = _snapshot(client, [conid], "31,6509", need_quotes=False).get(conid, {})
    index_price = _parse_ibkr_price(snap)
    is_close = str(snap.get("31", "")).upper().startswith("C")
    if index_price and not is_close:
        return index_price, "ibkr-index"

    futures = (client.get("trsrv/futures", {"symbols": spec.ibkr_symbol}).data or {}).get(spec.ibkr_symbol) or []
    today_int = int(today.strftime("%Y%m%d"))
    live = sorted(
        (f for f in futures if str(f.get("underlyingConid")) == conid and int(f.get("expirationDate", 0)) > today_int),
        key=lambda f: int(f["expirationDate"]),
    )
    if live:
        fut_conid = str(live[0]["conid"])
        fut_price = _parse_ibkr_price(_snapshot(client, [fut_conid], "31,84,86,6509", need_quotes=False).get(fut_conid, {}))
        if fut_price:
            return fut_price, f"ibkr-future-{live[0]['expirationDate']}"

    if index_price:
        return index_price, "ibkr-index-close"
    return None, ""


def _fetch_contracts(
    client, conid: str, exchange: str, spot: float, spec: IndexSpec, params: ScreenParams, today: date
) -> list[Contract]:
    contracts: list[Contract] = []
    for month in expiry_months(today, params.min_dte, params.max_dte):
        strikes = client.search_strikes_by_conid(conid=conid, sec_type="OPT", month=month, exchange=exchange).data or {}
        selected = grid_strikes(
            strikes.get("put", []), spot, spec.strike_step, params.min_distance_pct, params.max_distance_pct
        )
        for strike in selected:
            infos = client.search_secdef_info_by_conid(
                conid=conid, sec_type="OPT", month=month, exchange=exchange, strike=f"{strike:g}", right="P"
            ).data or []
            for info in infos:
                contracts.append(
                    Contract(
                        conid=str(info["conid"]),
                        strike=strike,
                        expiry=datetime.strptime(info["maturityDate"], "%Y%m%d").date(),
                        trading_class=str(info.get("tradingClass") or ""),
                        multiplier=effective_multiplier(float(info["multiplier"]), float(info["strike"]), strike),
                    )
                )
    return select_contracts(contracts, today, params.min_dte, params.max_dte)


def fetch_index(client, spec: IndexSpec, params: ScreenParams, today: date, run_ts: str) -> IndexResult:
    """Holt alle Puts eines Index im Band und Laufzeitfenster."""
    result = IndexResult(key=spec.key)
    try:
        underlying = _find_underlying(client, spec)
        if underlying is None:
            result.errors.append(f"kein Index-Kontrakt mit Optionen fuer Symbol {spec.ibkr_symbol}")
            return result
        conid, exchange = underlying

        result.spot, result.spot_source = _fetch_spot(client, spec, conid, today)
        if result.spot is None:
            result.errors.append("kein Indexstand von IBKR")
            return result

        contracts = _fetch_contracts(client, conid, exchange, result.spot, spec, params, today)
        if not contracts:
            result.errors.append("keine Kontrakte im Band und Laufzeitfenster")
            return result

        snaps: dict[str, dict] = {}
        conids = [c.conid for c in contracts]
        for start in range(0, len(conids), SNAPSHOT_BATCH):
            snaps.update(_snapshot(client, conids[start:start + SNAPSHOT_BATCH], "31,84,86,6509", need_quotes=True))

        fx_to_eur = get_fx_rate(spec.currency, "EUR")
        for c in contracts:
            snap = snaps.get(c.conid, {})
            result.quotes.append(
                PutQuote(
                    run_ts=run_ts,
                    broker="ibkr",
                    index=spec.key,
                    currency=spec.currency,
                    spot=result.spot,
                    spot_source=result.spot_source,
                    expiry=c.expiry.isoformat(),
                    dte=(c.expiry - today).days,
                    trading_class=c.trading_class,
                    strike=c.strike,
                    multiplier=c.multiplier,
                    conid=c.conid,
                    bid=_parse_ibkr_float(snap.get("84")),
                    ask=_parse_ibkr_float(snap.get("86")),
                    last=_parse_ibkr_float(snap.get("31")),
                    md_status=interpret_md_code(snap.get("6509")),
                    fx_to_eur=fx_to_eur,
                )
            )
    except Exception as e:
        logger.warning(f"Screener {spec.key}: Abruf fehlgeschlagen: {e}")
        result.errors.append(f"Abruf fehlgeschlagen: {e}")
    return result


def fetch_universe(
    client, params: ScreenParams, specs: list[IndexSpec], today: date, run_ts: str
) -> list[IndexResult]:
    """Holt alle Indizes nacheinander ueber eine IBKR-Session."""
    _init_ibkr_session(client)
    results = [fetch_index(client, spec, params, today, run_ts) for spec in specs]
    try:
        client.get("iserver/marketdata/unsubscribeall")
    except Exception as e:
        logger.debug(f"unsubscribeall fehlgeschlagen: {e}")
    return results


def ibkr_client():
    """Client des ersten aktiven IBKR-Brokers aus der Eule-Config."""
    from eule.bestand.aggregator import create_adapter
    from eule.brokers.ibkr import IbkrAdapter
    from eule.config import load_config

    for broker_cfg in load_config().brokers.values():
        if broker_cfg.enabled and broker_cfg.broker_type == "ibkr":
            adapter = create_adapter(broker_cfg)
            if isinstance(adapter, IbkrAdapter):
                return adapter.get_client()
    raise RuntimeError("Kein aktiver IBKR-Broker konfiguriert")


def run_fetch(index_keys: list[str] | None = None) -> tuple[datetime, Path | None, list[IndexResult]]:
    """Kompletter Lauf: Universum laden, bei IBKR abrufen, ablegen.

    Returns:
        (Laufzeitpunkt, Ablagedatei oder None wenn keine Daten, Ergebnis je Index)
    """
    params, indices = load_universe()
    unknown = [k for k in index_keys or [] if k not in indices]
    if unknown:
        raise ValueError(f"Unbekannter Index: {', '.join(unknown)}. Verfuegbar: {', '.join(indices)}")
    specs = [indices[k] for k in index_keys] if index_keys else list(indices.values())

    now = datetime.now(ZoneInfo("Europe/Berlin"))
    results = fetch_universe(ibkr_client(), params, specs, now.date(), now.isoformat(timespec="seconds"))
    rows = [q.to_dict() for r in results for q in r.quotes]
    path = write_run(rows, now) if rows else None
    return now, path, results
