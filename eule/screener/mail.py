"""Tagesmail des Screeners: IG-Positionen, beste Praemie je Index, Marktstress, Risikodaten, Luecken.

Fasst den Praemienlauf (15:45) mit dem letzten Risikolauf (07:30) und der letzten
Einschaetzung zusammen. IG steht vorn, die IBKR-Praemien am Ende. Darstellung
abgelegter Daten; die Markierungen der IG-Positionen folgen der festen Regel in
`positions.py`.
"""

from datetime import datetime

from eule.monitoring.render import _EMAIL_STYLE, _email_document, _esc
from eule.screener.chain import IndexResult
from eule.screener.positions import SIMILAR_DTE_DAYS, assess_position
from eule.screener.risk import risk_errors
from eule.screener.stress import ratios, stress_errors


def _num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}".replace(",", "\u202f").replace(".", ",")


def _day(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}." if iso else "—"


def _table(headers: list[tuple[str, bool]], rows: list[list[str]]) -> str:
    head = "".join(f"<th style='{_EMAIL_STYLE['th_num' if num else 'th']}'>{_esc(h)}</th>" for h, num in headers)
    body = "".join(
        "<tr>" + "".join(
            f"<td style='{_EMAIL_STYLE['td_num' if headers[i][1] else 'td']}'>{_esc(cell)}</td>"
            for i, cell in enumerate(row)
        ) + "</tr>"
        for row in rows
    )
    return f"<table style='{_EMAIL_STYLE['table']}'><tr>{head}</tr>{body}</table>"


def _h3(text: str) -> str:
    return f"<h3 style='{_EMAIL_STYLE['h3']}'>{_esc(text)}</h3>"


def _note(text: str, style: str = "muted") -> str:
    tag = "p" if style == "muted" else "div"
    return f"<{tag} style='{_EMAIL_STYLE[style]}'>{_esc(text)}</{tag}>"


def best_puts(rows: list[dict]) -> list[dict]:
    """Je Index und Broker der Put mit der hoechsten Jahrespraemie auf den Strike (Geldkurs)."""
    best: dict[tuple[str, str], dict] = {}
    for row in rows:
        if not row.get("bid") or not row.get("strike") or not row.get("dte"):
            continue
        yield_pa = row["bid"] / row["strike"] * 365 / row["dte"] * 100
        key = (row["index"], row["broker"])
        if key not in best or yield_pa > best[key]["yield_pa"]:
            best[key] = {**row, "yield_pa": yield_pa}
    return list(best.values())


def _puts_section(rows: list[dict], broker: str) -> str:
    title = _h3(f"Beste {broker.upper()}-Praemie je Index")
    picks = [p for p in best_puts(rows) if p["broker"] == broker]
    if not picks:
        return title + _note("Kein Kontrakt mit Geldkurs im Lauf.", "warn")
    table = _table(
        [("Index", False), ("Verfall", False), ("Tage", True), ("Strike", True), ("Abstand", True),
         ("Geld", True), ("Brief", True), ("Praemie EUR", True), ("% Nominal", True), ("% p. a.", True)],
        [[p["index"], _day(p["expiry"]), str(p["dte"]), _num(p["strike"], 0),
          f"{_num(p.get('distance_pct'), 1)} %", _num(p["bid"]), _num(p.get("ask")), _num(p.get("premium_eur"), 0),
          _num(p.get("premium_pct_notional"), 3), _num(p["yield_pa"])] for p in picks],
    )
    return (title + table
            + _note("Auswahl je Index: hoechster Geldkurs geteilt durch Strike, aufs Jahr gerechnet. Kein Risikomass."))


def _pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{_num(value, digits)} %"


def _candidate(c: dict | None) -> str:
    if not c:
        return "—"
    return (f"{c['index']} {_num(c['strike'], 0)} {_day(c['expiry'])} ({c['dte']} T.): {_num(c['yield_pa'])} % p. a., "
            f"Abstand {_num(c['distance_pct'], 1)} %, Tausch netto {_num(c['net_eur'], 0)} EUR")


def _positions_section(positions: dict | None, rows: list[dict], assessment: dict | None) -> str:
    title = _h3("IG-Positionen — Short-Puts")
    if positions is None:
        return title + _note("Kein Positionsabruf zu diesem Praemienlauf.", "warn")
    out = title
    if positions["positions"]:
        levels = (assessment or {}).get("indices", {})
        table_rows, verdict_rows = [], []
        for raw in positions["positions"]:
            p = assess_position(raw, rows, positions["min_distance_pct"], (levels.get(raw["index"]) or {}).get("level"))
            table_rows.append([
                p["index"], _day(p["expiry"]), "—" if p["dte"] is None else str(p["dte"]), _num(p["strike"], 0),
                _num(p["size"], 0), _pct(p["distance_pct"]), _num(p["entry"]), _num(p["offer"]),
                _pct(p["captured_pct"], 0), _num(p["rest_yield_pa"])])
            verdict_rows.append([f"{p['index']} {_num(p['strike'], 0)} {_day(p['expiry'])}", _candidate(p["better"]),
                                 _candidate(p["better_similar"]), ", ".join(p["flags"]) or "—"])
        out += _table(
            [("Index", False), ("Verfall", False), ("Tage", True), ("Strike", True), ("Groesse", True),
             ("Abstand", True), ("Einstand", True), ("Rueckkauf", True), ("Vereinnahmt", True),
             ("Rest % p. a.", True)], table_rows)
        out += _table([("Position", False), ("Besser bei IG", False), ("Besser, aehnliche Laufzeit", False),
                       ("Hinweise", False)], verdict_rows)
        out += _note("Rueckkauf = Briefkurs. Vereinnahmt = 1 − Rueckkauf / Einstand. Rest % p. a. = Rueckkauf / Strike, "
                     "aufs Jahr gerechnet. Besser bei IG = Kontrakt des Laufs (alle Indizes, Band und Laufzeitfenster "
                     "des Screeners) mit mindestens gleichem Abstand und hoeherer Jahrespraemie als der Rest; "
                     f"gezeigt wird der mit der hoechsten. Aehnliche Laufzeit = hoechstens {SIMILAR_DTE_DAYS} Tage "
                     "Unterschied zur Position. Tausch netto = Praemie des Kandidaten (Geldkurs) minus Rueckkauf "
                     "(Briefkurs), in EUR je Kontrakt, ohne Positionsgroesse.")
    else:
        out += _note("Keine offenen Short-Puts auf Indizes des Universums.", "info")
    if positions["other"]:
        out += _note("Nicht bewertet: " + ", ".join(positions["other"]) + ".")
    return out


def _stress_line(rows: list[dict], label) -> str:
    return " · ".join(f"{label(r)} {_num(r['value'], 1)}" for r in rows if r["value"] is not None) or "—"


def _stress_section(data: dict | None) -> str:
    if not data:
        return _h3("Marktstress") + _note("Kein Marktstress-Lauf zu diesem Praemienlauf.", "warn")
    series = data["series"]
    us = [r for r in series if r["source"] == "ibkr" and r["market"] == "us"]
    eu_live = [r for r in series if r["source"] == "ibkr" and r["market"] == "eu"]
    fixed = [r for r in series if r["source"] == "stoxx" and r["days"]]
    expiries = [r for r in series if r["source"] == "stoxx" and r["months"]]
    as_of = max((r["as_of"] for r in fixed + expiries if r["as_of"]), default=None)
    lines = [
        ["USA heute", _stress_line(us, lambda r: r["series"])],
        ["Europa heute", _stress_line(eu_live, lambda r: f"Future {_day(r['expiry'])}" if r["expiry"] else "VSTOXX")],
        [f"VSTOXX Schluss {_day(as_of)}", _stress_line(fixed, lambda r: f"{r['days']} T.")],
        ["VSTOXX je Verfall", _stress_line(expiries, lambda r: f"{r['months']} M.")],
        ["Kurz / lang", " · ".join(f"{p['short']}/{p['long']} {_num(p['ratio'])}" for p in ratios(data)) or "—"],
    ]
    return (_h3("Marktstress — eingepreiste Schwankung nach Laufzeit")
            + _table([("Reihe", False), ("Werte", False)], lines))


def _risk_section(risk: dict | None, assessment: dict | None) -> str:
    title = _h3("Risikodaten je Land")
    if not risk:
        return title + _note("Kein Risikolauf abgelegt.", "warn")
    levels = (assessment or {}).get("indices", {})
    rows = []
    for key, entry in risk["indices"].items():
        tone = (entry["gdelt"] or {}).get("tone") or {}
        rows.append([key, entry["country"], str(len(entry["polymarket"]["events"])), _num(tone.get("mean_7d")),
                     _num(tone.get("mean_all")), (levels.get(key) or {}).get("level", "—")])
    stand = f"Risikolauf {_day(risk['run_ts'])} {risk['run_ts'][11:16]}"
    stand += (f", Stufe aus der Einschaetzung vom {_day(assessment['assessed_at'])}" if assessment
              else ", keine Einschaetzung abgelegt")
    out = title + _table(
        [("Index", False), ("Land", False), ("Ereignisse", True), ("Ton 7 T.", True), ("Ton 30 T.", True),
         ("Stufe", False)], rows) + _note(stand + ".")
    if assessment:
        out += _note(f"Global: {assessment['global']['summary']}", "info")
    return out


def _gaps_section(
    results: list[IndexResult], stress: dict | None, risk: dict | None, positions: dict | None
) -> str:
    gaps = [f"IG-Positionen: {e}" for e in (positions or {}).get("errors", [])]
    gaps += [f"Praemien {r.key} ({r.broker}): {'; '.join(r.errors)}" for r in results if r.errors]
    gaps += [f"Marktstress {e}" for e in (stress_errors(stress) if stress else [])]
    gaps += [f"Risikodaten {e}" for e in (risk_errors(risk) if risk else [])]
    if not gaps:
        return _h3("Luecken") + _note("Keine.", "info")
    return _h3("Luecken") + "".join(_note(g, "warn") for g in gaps)


def render_screener_email_html(
    now: datetime, rows: list[dict], results: list[IndexResult], stress: dict | None, risk: dict | None,
    assessment: dict | None, positions: dict | None,
) -> str:
    body = (_positions_section(positions, rows, assessment) + _puts_section(rows, "ig") + _stress_section(stress)
            + _risk_section(risk, assessment) + _gaps_section(results, stress, risk, positions)
            + _puts_section(rows, "ibkr"))
    return _email_document(f"Screener — {now:%d.%m.%Y %H:%M}", body)


def build_screener_email(now: datetime, path, results: list[IndexResult]) -> tuple[str, str]:
    """Betreff und HTML aus dem Praemienlauf und den zuletzt abgelegten Positions-, Stress-, Risiko- und
    Einschaetzungsdaten. Positionen und Marktstress zaehlen nur mit dem Zeitstempel dieses Laufs."""
    from eule.screener.store import find_assessment, find_positions, find_risk, find_stress, read_json, read_run

    rows = read_run(path) if path else []
    stress_path, risk_path, assessment_path = find_stress(), find_risk(), find_assessment()
    stress = read_json(stress_path) if stress_path else None
    if stress and stress["run_ts"] != now.isoformat(timespec="seconds"):
        stress = None
    positions_path = find_positions()
    positions = read_json(positions_path) if positions_path else None
    if positions and positions["run_ts"] != now.isoformat(timespec="seconds"):
        positions = None
    risk = read_json(risk_path) if risk_path else None
    assessment = read_json(assessment_path) if assessment_path else None
    html = render_screener_email_html(now, rows, results, stress, risk, assessment, positions)
    return f"Screener {now:%d.%m.} — IG-Positionen, Praemien, Marktstress, Risikodaten", html
