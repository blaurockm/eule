"""Screener-CLI — Index-Put-Praemien, Risikodaten und Einschaetzungen."""

import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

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
            key, entry["country"], str(entry["polymarket"].get("n_events", len(entry["polymarket"]["events"]))),
            _fmt(tone.get("mean_7d")), _fmt(tone.get("mean_all")), "; ".join(errors),
        )
    console.print(table)


@screener_app.command(name="risk-show")
def screener_risk_show(
    index: list[str] = typer.Option(None, "--index", help="Nur diese Indizes"),
    run_date: str = typer.Option(None, "--date", help="Lauf eines Tages (YYYY-MM-DD), Default: letzter Lauf"),
    top: int = typer.Option(8, "--top", help="Ereignisse je Index (nach Handelsvolumen), 0 = alle"),
    brief: bool = typer.Option(False, "--brief", help="Gekuerzt: 5 Maerkte je Ereignis, ohne Schlagwoerter/Tagesreihe"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Abgelegte Risikodaten anzeigen."""
    from eule.screener.store import find_risk, read_json

    path = find_risk(run_date)
    if path is None:
        console.print("[red]Fehler:[/red] Keine Risikodaten gefunden")
        raise typer.Exit(1)
    data = read_json(path)
    if index:
        data["indices"] = {k: v for k, v in data["indices"].items() if k in index}
    if top > 0:
        for entry in data["indices"].values():
            entry["polymarket"]["n_events"] = len(entry["polymarket"]["events"])
            entry["polymarket"]["events"] = entry["polymarket"]["events"][:top]
    if brief:
        for entry in data["indices"].values():
            for event in entry["polymarket"]["events"]:
                event["markets"] = [{k: m[k] for k in ("question", "label", "end_date", "outcomes", "prices", "volume",
                                                       "week_change")} for m in event["markets"][:5]]
                for field in ("id", "tags", "liquidity", "url"):
                    event.pop(field, None)
            if entry["gdelt"] and entry["gdelt"]["tone"]:
                entry["gdelt"]["tone"].pop("series", None)

    if output_format == "json":
        output_json({"file": str(path), **data})
        return

    _print_risk_overview(data)
    for key, entry in data["indices"].items():
        events = entry["polymarket"]["events"]
        if not events:
            continue
        total = entry["polymarket"].get("n_events", len(events))
        table = Table(title=f"{key} ({entry['country']}) — Polymarket, {len(events)} von {total} Ereignissen")
        for col in ("Ereignis / Markt", "Ende", "Wahrsch.", "Δ Woche", "Volumen $"):
            table.add_column(col, justify="left" if col.startswith("Ereignis") else "right")
        for event in events:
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


@screener_app.command(name="assess-import")
def screener_assess_import(
    file: str = typer.Option("-", "--file", help="JSON-Datei mit der Einschaetzung, '-' = Standardeingabe"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Extern erstellte Risikoeinschaetzung pruefen und ablegen (Eule bewertet nicht selbst)."""
    from eule.screener.assessment import AssessmentError, validate_assessment
    from eule.screener.store import write_assessment
    from eule.screener.universe import load_universe

    try:
        text = sys.stdin.read() if file == "-" else open(file, encoding="utf-8").read()
        data = validate_assessment(
            json.loads(text), [k for k, spec in load_universe()[1].items() if spec.has_risk]
        )
    except (OSError, ValueError) as e:  # AssessmentError und JSONDecodeError sind ValueError
        kind = "Einschaetzung abgelehnt" if isinstance(e, AssessmentError) else "Eingabe nicht lesbar"
        if output_format == "json":
            output_json({"ok": False, "error": f"{kind}: {e}"})
        else:
            console.print(f"[red]Fehler:[/red] {kind}: {e}")
        raise typer.Exit(1)

    now = datetime.now(ZoneInfo("Europe/Berlin"))
    data = {"assessed_at": now.isoformat(timespec="seconds"), **data}
    path = write_assessment(data, now)
    if output_format == "json":
        output_json({"ok": True, "file": str(path), **data})
        return
    _print_assessment(data)
    console.print(f"[dim]Ablage: {path}[/dim]")


_LEVEL_STYLE = {"ruhig": "green", "erhoeht": "yellow", "akut": "red", "unklar": "dim"}


def _print_assessment(data: dict) -> None:
    table = Table(title=f"Risikoeinschaetzung {data['assessed_at'][:16].replace('T', ' ')} "
                        f"(naechste {data['horizon_weeks']} Wochen, landesspezifisch)")
    for col in ("Index", "Stufe", "Termine im Fenster", "Begruendung"):
        table.add_column(col)
    for key, item in data["indices"].items():
        style = _LEVEL_STYLE.get(item["level"], "")
        events = "\n".join(f"{e['date'] or 'offen'} {e['title']}" for e in item["events"]) or "—"
        table.add_row(key, f"[{style}]{item['level']}[/{style}]", events, item["rationale"])
    console.print(table)
    console.print(f"[bold]Global:[/bold] {data['global']['summary']}")


@screener_app.command(name="assess-show")
def screener_assess_show(
    index: list[str] = typer.Option(None, "--index", help="Nur diese Indizes"),
    run_date: str = typer.Option(None, "--date", help="Einschaetzung eines Tages (YYYY-MM-DD), Default: letzte"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Abgelegte Risikoeinschaetzung anzeigen."""
    from eule.screener.store import find_assessment, read_json

    path = find_assessment(run_date)
    if path is None:
        console.print("[red]Fehler:[/red] Keine Einschaetzung gefunden")
        raise typer.Exit(1)
    data = read_json(path)
    if index:
        data["indices"] = {k: v for k, v in data["indices"].items() if k in index}

    if output_format == "json":
        output_json({"file": str(path), **data})
        return
    _print_assessment(data)
    for key, item in data["indices"].items():
        for url in item["sources"]:
            console.print(f"[dim]{key}: {url}[/dim]")
    console.print(f"[dim]Quelle: {path}[/dim]")


def _tenor(row: dict) -> str:
    if row["expiry"]:
        return row["expiry"]
    if row["months"]:
        return f"{row['months']} Mon."
    return f"{row['days']} T." if row["days"] else "—"


@screener_app.command(name="stress-show")
def screener_stress_show(
    run_date: str = typer.Option(None, "--date", help="Lauf eines Tages (YYYY-MM-DD), Default: letzter Lauf"),
    output_format: str = typer.Option("table", "--format", help="Output-Format: table oder json"),
) -> None:
    """Abgelegten Marktstress anzeigen (eingepreiste Schwankung nach Laufzeit, ohne Bewertung)."""
    from eule.screener.store import find_stress, read_json
    from eule.screener.stress import ratios, stress_errors

    path = find_stress(run_date)
    if path is None:
        console.print("[red]Fehler:[/red] Keine Marktstress-Daten gefunden")
        raise typer.Exit(1)
    data = read_json(path)
    pairs = ratios(data)

    if output_format == "json":
        output_json({"file": str(path), "errors": stress_errors(data), "ratios": pairs, **data})
        return

    table = Table(title=f"Marktstress {data['run_ts'][:16].replace('T', ' ')}")
    for col in ("Markt", "Quelle", "Reihe", "Laufzeit/Verfall", "Wert", "Stand", "Fehler"):
        table.add_column(col, justify="right" if col == "Wert" else "left")
    for row in data["series"]:
        if row["source"] == "stoxx":
            stand = f"Schluss {row['as_of']}" if row["as_of"] else "—"
        else:
            stand = "Schlusskurs" if row["is_close"] else (row["md_status"] or "—")
        table.add_row(row["market"], row["source"], row["series"], _tenor(row), _fmt(row["value"]), stand,
                      row["error"] or "")
    console.print(table)
    if pairs:
        console.print("Verhaeltnis kurz/lang: "
                      + ", ".join(f"{p['short']}/{p['long']} {p['ratio']:.2f}" for p in pairs))
    console.print(f"[dim]Quelle: {path}[/dim]")
