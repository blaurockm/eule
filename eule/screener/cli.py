"""Screener-CLI — Index-Put-Praemien abrufen und anzeigen."""

import typer
from rich.table import Table

from eule.output import console, output_json

screener_app = typer.Typer(name="screener", help="Options-Screener: Index-Put-Praemien je Index und Broker")


@screener_app.command(name="fetch")
def screener_fetch(
    index: list[str] = typer.Option(None, "--index", help="Nur diese Indizes (Schluessel aus universe.yaml)"),
    with_ig: bool = typer.Option(True, "--ig/--no-ig", help="IG als zweite Quelle abrufen"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Put-Ketten bei IBKR und IG abrufen und als Lauf ablegen."""
    from eule.config import ConfigError
    from eule.screener.run import run_fetch

    try:
        now, path, results = run_fetch(index, with_ig=with_ig)
    except (ConfigError, RuntimeError, ValueError) as e:
        console.print(f"[red]Fehler:[/red] {e}")
        raise typer.Exit(1)
    summaries = [r.summary() for r in results]

    if output_format == "json":
        output_json({"run_ts": now.isoformat(timespec="seconds"), "file": str(path) if path else None,
                     "indices": summaries})
        return

    table = Table(title=f"Screener-Lauf {now:%Y-%m-%d %H:%M}")
    for col in ("Index", "Broker", "Stand", "Quelle Stand", "Kontrakte", "mit Bid/Ask", "Fehler"):
        table.add_column(col, justify="left" if col in ("Index", "Broker", "Quelle Stand", "Fehler") else "right")
    for s in summaries:
        table.add_row(s["index"], s["broker"], f"{s['spot']:,.2f}" if s["spot"] else "—", s["spot_source"],
                      str(s["contracts"]), str(s["with_bid_ask"]), "; ".join(s["errors"]))
    console.print(table)
    console.print(f"[dim]Ablage: {path}[/dim]" if path else "[yellow]Keine Daten — nichts abgelegt.[/yellow]")


def _fmt(value: float | None, pattern: str = "{:,.2f}") -> str:
    return "—" if value is None else pattern.format(value)


@screener_app.command(name="show")
def screener_show(
    index: list[str] = typer.Option(None, "--index", help="Nur diese Indizes"),
    broker: str = typer.Option(None, "--broker", help="Nur dieser Broker: ibkr oder ig"),
    run_date: str = typer.Option(None, "--date", help="Lauf eines Tages (YYYY-MM-DD), Default: letzter Lauf"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Abgelegten Screener-Lauf anzeigen."""
    from eule.screener.store import find_run, read_run

    path = find_run(run_date)
    if path is None:
        console.print("[red]Fehler:[/red] Kein Screener-Lauf gefunden")
        raise typer.Exit(1)
    rows = read_run(path)
    if index:
        rows = [r for r in rows if r["index"] in index]
    if broker:
        rows = [r for r in rows if r["broker"] == broker]

    if output_format == "json":
        output_json({"file": str(path), "rows": rows})
        return

    for key, brk in dict.fromkeys((r["index"], r["broker"]) for r in rows):
        idx_rows = [r for r in rows if r["index"] == key and r["broker"] == brk]
        first = idx_rows[0]
        table = Table(title=f"{key} · {brk} — Stand {first['spot']:,.2f} {first['currency']} "
                            f"({first['run_ts'][:16].replace('T', ' ')}, {first['spot_source']})")
        for col in ("Verfall", "Tage", "Klasse", "Strike", "Abstand", "Bid", "Ask", "Spread", "Prämie €",
                    "% Notional", "Daten"):
            table.add_column(col, justify="left" if col in ("Verfall", "Klasse", "Daten") else "right")
        for r in idx_rows:
            table.add_row(
                r["expiry"], str(r["dte"]), r["trading_class"], f"{r['strike']:,.0f}",
                _fmt(r["distance_pct"], "{:.1f} %"), _fmt(r["bid"]), _fmt(r["ask"]),
                _fmt(r["spread_pct"], "{:.0f} %"), _fmt(r["premium_eur"]),
                _fmt(r["premium_pct_notional"], "{:.3f} %"), r["md_status"],
            )
        console.print(table)
    console.print(f"[dim]Quelle: {path}[/dim]")


@screener_app.command(name="risk-fetch")
def screener_risk_fetch(
    index: list[str] = typer.Option(None, "--index", help="Nur diese Indizes (Schluessel aus universe.yaml)"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Risikodaten je Land abrufen (Polymarket-Ereignisse, GDELT-Tonalitaet) und ablegen."""
    from eule.screener.risk import risk_errors
    from eule.screener.run import run_risk_fetch

    try:
        path, data = run_risk_fetch(index)
    except ValueError as e:
        console.print(f"[red]Fehler:[/red] {e}")
        raise typer.Exit(1)

    if output_format == "json":
        output_json({"file": str(path), "errors": risk_errors(data), **data})
        return
    _print_risk_overview(data)
    console.print(f"[dim]Ablage: {path}[/dim]")


def _print_risk_overview(data: dict) -> None:
    table = Table(title=f"Risikodaten {data['run_ts'][:16].replace('T', ' ')}")
    for col in ("Index", "Land", "Ereignisse", "Ton 7 T.", "Ton 30 T.", "Fehler"):
        table.add_column(col, justify="left" if col in ("Index", "Land", "Fehler") else "right")
    for key, entry in data["indices"].items():
        gdelt = entry["gdelt"] or {}
        tone = gdelt.get("tone") or {}
        errors = [e for e in (entry["polymarket"]["error"], gdelt.get("error")) if e]
        table.add_row(
            key, entry["country"], str(len(entry["polymarket"]["events"])),
            _fmt(tone.get("mean_7d")), _fmt(tone.get("mean_all")), "; ".join(errors),
        )
    console.print(table)


@screener_app.command(name="risk-show")
def screener_risk_show(
    index: list[str] = typer.Option(None, "--index", help="Nur diese Indizes"),
    run_date: str = typer.Option(None, "--date", help="Lauf eines Tages (YYYY-MM-DD), Default: letzter Lauf"),
    top: int = typer.Option(8, "--top", help="Ereignisse je Index (nach Handelsvolumen)"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Abgelegte Risikodaten anzeigen."""
    from eule.screener.store import find_risk, read_risk

    path = find_risk(run_date)
    if path is None:
        console.print("[red]Fehler:[/red] Keine Risikodaten gefunden")
        raise typer.Exit(1)
    data = read_risk(path)
    if index:
        data["indices"] = {k: v for k, v in data["indices"].items() if k in index}

    if output_format == "json":
        output_json({"file": str(path), **data})
        return

    _print_risk_overview(data)
    for key, entry in data["indices"].items():
        events = entry["polymarket"]["events"]
        if not events:
            continue
        table = Table(title=f"{key} ({entry['country']}) — Polymarket, {len(events)} Ereignisse")
        for col in ("Ereignis / Markt", "Ende", "Wahrsch.", "Δ Woche", "Volumen $"):
            table.add_column(col, justify="left" if col.startswith("Ereignis") else "right")
        for event in events[:top]:
            table.add_row(f"[bold]{event['title']}[/bold]", event["end_date"] or "—", "", "",
                          _fmt(event["volume"], "{:,.0f}"))
            for market in event["markets"][:4]:
                prices = market["prices"]
                yes = prices[0] if prices and market["outcomes"][:1] == ["Yes"] else None
                table.add_row(f"  {market['label'] or market['question']}", market["end_date"] or "—",
                              _fmt(yes * 100 if yes is not None else None, "{:.1f} %"),
                              _fmt(market["week_change"] * 100 if market["week_change"] is not None else None,
                                   "{:+.1f}"),
                              _fmt(market["volume"], "{:,.0f}"))
        console.print(table)
    console.print(f"[dim]Quelle: {path}[/dim]")
