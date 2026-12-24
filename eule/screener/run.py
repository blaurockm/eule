"""Kompletter Screener-Lauf: Universum laden, bei den Brokern abrufen, ablegen."""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from loguru import logger

from eule.screener import ibkr, ig, positions, risk, stress
from eule.screener.chain import IndexResult
from eule.screener.store import write_positions, write_risk, write_run, write_stress
from eule.screener.universe import load_risk_params, load_stress_config, load_universe


def _adapter(broker_type: str, adapter_cls):
    """Erster aktiver Broker-Adapter dieses Typs aus der Eule-Config."""
    from eule.bestand.aggregator import create_adapter
    from eule.config import load_config

    for broker_cfg in load_config().brokers.values():
        if broker_cfg.enabled and broker_cfg.broker_type == broker_type:
            adapter = create_adapter(broker_cfg)
            if isinstance(adapter, adapter_cls):
                return adapter
    raise RuntimeError(f"Kein aktiver Broker vom Typ '{broker_type}' konfiguriert")


def ibkr_client():
    from eule.brokers.ibkr import IbkrAdapter

    return _adapter("ibkr", IbkrAdapter).get_client()


def ig_service():
    from eule.brokers.ig import IgAdapter

    return _adapter("ig", IgAdapter).get_service()


def _select_specs(index_keys: list[str] | None) -> tuple:
    params, indices = load_universe()
    unknown = [k for k in index_keys or [] if k not in indices]
    if unknown:
        raise ValueError(f"Unbekannter Index: {', '.join(unknown)}. Verfuegbar: {', '.join(indices)}")
    return params, ([indices[k] for k in index_keys] if index_keys else list(indices.values()))


def run_risk_fetch(index_keys: list[str] | None = None) -> tuple[Path, dict]:
    """Holt die Risikodaten (Polymarket, GDELT) und legt sie als einen Lauf ab."""
    _, specs = _select_specs(index_keys)
    data = risk.fetch_risk([s for s in specs if s.has_risk], load_risk_params())
    path = write_risk(data, datetime.fromisoformat(data["run_ts"]))
    return path, data


def _store_stress(client, now: datetime) -> None:
    """Marktstress mit dem vollen Lauf ablegen; ein Fehler hier laesst den Praemienlauf unberuehrt."""
    config = load_stress_config()
    if not config:
        return
    try:
        data = stress.fetch_stress(client, config, now)
        write_stress(data, now)
        for error in stress.stress_errors(data):
            logger.warning(f"Screener-Stress: Luecke — {error}")
    except Exception as e:
        logger.warning(f"Screener-Stress: Abruf fehlgeschlagen: {e}")
    finally:
        try:
            client.get("iserver/marketdata/unsubscribeall")
        except Exception as e:
            logger.debug(f"unsubscribeall fehlgeschlagen: {e}")


def run_fetch(
    index_keys: list[str] | None = None, with_ig: bool = True
) -> tuple[datetime, Path | None, list[IndexResult]]:
    """Ruft IBKR und danach IG ab und legt alle Zeilen als einen Lauf ab.

    IG laeuft nach IBKR, weil es dessen Indexstand und Strikes als Bezug nutzt.
    Ein voller Lauf (ohne Indexauswahl) legt zusaetzlich den Marktstress und die
    offenen IG-Short-Puts ab.

    Returns:
        (Laufzeitpunkt, Ablagedatei oder None wenn keine Daten, Ergebnis je Index und Broker)
    """
    params, specs = _select_specs(index_keys)

    now = datetime.now(ZoneInfo("Europe/Berlin"))
    run_ts = now.isoformat(timespec="seconds")
    client = ibkr_client()
    results = ibkr.fetch_universe(client, params, specs, now.date(), run_ts)
    if index_keys is None:
        _store_stress(client, now)

    ig_specs = [s for s in specs if s.ig_name]
    if with_ig and ig_specs:
        try:
            service = ig_service()
        except Exception as e:
            logger.warning(f"Screener: IG-Anmeldung fehlgeschlagen: {e}")
            results += [
                IndexResult(key=s.key, broker="ig", errors=[f"IG-Anmeldung fehlgeschlagen: {e}"]) for s in ig_specs
            ]
        else:
            references = {r.key: r for r in results}
            results += ig.fetch_universe(service, params, ig_specs, now.date(), run_ts, references)
            if index_keys is None:
                write_positions(
                    positions.fetch_short_puts(service, ig_specs, params, now.date(), run_ts, references), now)

    rows = [q.to_dict() for r in results for q in r.quotes]
    path = write_run(rows, now) if rows else None
    return now, path, results
