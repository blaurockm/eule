# CLAUDE.md

## Projekt

Eule 🦉 — Zentrales Portfolio-Monitoring, Trade-Management und Performance-Analyse CLI.
Teil des Trading-Ökosystems (Hase, Hamster, Dachs, Igel, Fuchs, Elster).

### Scope

- **Positions-Aggregation** über alle Broker (IBKR, TR, Tradier, Willbe)
- **Options-Tracking** (50%-Regel, DTE-Warnungen, Roll-Vorbereitung)
- **Allocation** (Soll vs. Ist, Kategorien: Kern, Opportunistisch, Gold, Anleihen)
- **Thesis-Check** (Exit-Kriterien aus positions-bh.md gegen Live-Daten)
- **EP-Trading** (Episodic Pivot Scanner, Trade-Tracking, Morning Briefs)
- **Hase-Performance** (Elster: Sharpe, Drawdown, Win-Rate, Regime-Vergleich)
- **Hase-Runtime-Monitoring** (Precheck, Baselines, Anomalie-Alerts)
- **Hamster-Pipeline-Check** (Data Lake Freshness, Timer-Status)
- **Telegram Bot** (Wachtel: interaktiver Monitor mit Claude-Agent)
- **GbR-Buchhaltung** (Joint-Account real2-ibkr: Doppik, asymmetrische Verteilung, Vercel-Share-App)

## Spezifikation

Lies `eule-spec-prompt.md` in diesem Repo — das ist die vollständige Anforderung.

## Referenz-Dateien (auf Server "systematic")

| Was | Pfad |
|-----|------|
| Hase-Runtime-Logs | `EULE_HASE_DIR` oder `/srv/hase/{staging,prod}/werkstatt/logs` |
| Hase-Strategy-JSONs | `EULE_STRATEGIES_DIR` oder `/srv/hase/docs-src/strategies` |
| Positionen + Thesen + Exit-Kriterien | `~/fin/trading-collab/positions-bh.md` |
| B&H Playbook | `~/fin/trading-collab/buy-and-hold-playbook.md` |
| EP Daily Playbook | `~/fin/trading-collab/ep-daily-playbook.md` |
| EP-Trades (JSON) | `~/trading-collab/ep-trades.json` |
| Backlog + offene Fragen | `~/fin/trading-collab/skills-backlog.md` (Abschnitt 5) |

## Umgebungsvariablen

DB-Zugang über Umgebungsvariablen (in `~/eule/.env` auf systematic):

| Variable | Environment | Beispiel |
|----------|-------------|----------|
| `EULE_DB_REAL_IBKR` | Production IBKR | `postgresql://user:pass@host/db` |
| `EULE_DB_REAL2_IBKR` | Production IBKR #2 | `postgresql://...` |
| `EULE_DB_STAGING_IBKR` | Staging IBKR | `postgresql://...` |
| `EULE_DB_STAGING_HL` | Staging HL | `postgresql://...` |
| `EULE_HASE_DIR` | Override fuer die Runtime-Logs (Tests/Dev) | `/srv/hase/{staging,prod}/werkstatt` (default) |
| `EULE_STRATEGIES_DIR` | Hase-Strategy-JSONs (Checkout, taeglich gepullt) | `/srv/hase/docs-src/strategies` (default) |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASS` / `EMAIL_FROM` / `EMAIL_TO` | Mailversand (Pipeline + Wachtel); `EMAIL_TO` kommasepariert | `posteo.de` / `587` / … |
| `EULE_TRADINGGBR_DIR` | tradingGbr-Buchhaltungsdaten | `~/Dokumente/obsidian/tradingGbr` (default) |
| `EULE_IBKR_FLEX_TOKEN` | IBKR Flex Web Service Token (1 Jahr gueltig) | aus IBKR Account Management |
| `EULE_IBKR_FLEX_QUERY_ID` | Flex-Query-ID fuer Statement of Funds | aus IBKR Flex Queries |
| `EULE_SCREENER_DIR` | Ablage der Screener-Laeufe | `~/.eule/screener` (default) |

## Regeln

- Python 3.12+, Poetry, Typer CLI
- **Jeder CLI-Befehl MUSS `--format json` unterstützen** (für Wachtel-Integration via SSH)
- Kein LLM in Eule — nur deterministische Datenverarbeitung
- Tests schreiben (pytest)
- Nicht raten. Originale lesen.

## Implementierungsstatus

### Fertig (Phase 1 + EP)

- `eule trades` — Hase PostgreSQL-Import + Roundtrip-Erkennung
- `eule envs` — Hase-Environments auflisten
- `eule positions` — Cross-Broker Positions-Aggregation (IBKR, TR, Tradier, Willbe)
- `eule options` — Options-Dashboard (50%-Regel, DTE, Rolls)
- `eule allocation` — Soll vs. Ist Allokation
- `eule briefing` — Gesamt-Briefing
- `eule thesis` — Exit-Kriterien prüfen
- `eule config` — Config init/show/check
- `eule report` — Performance-Report (Sharpe, Drawdown, Win-Rate)
- `eule compare` — Live vs. Baseline-Vergleich
- `eule portfolio` — Portfolio-Korrelationsanalyse
- `eule precheck` — Health-Check (Hase-APIs gegen Baselines)
- `eule bot` — Wachtel Telegram Bot
- `eule ep` — EP Scanner, Trades, Morning Brief + Email
- `eule accounting` — GbR-Buchhaltung fuer Joint-Account real2-ibkr (fetch, refresh, balances, journal, ledger, tax)
- `eule screener` — Options-Screener: Index-Put-Praemien bei IBKR und IG sowie Risikodaten je Land abrufen und ablegen (fetch, show, stress-show, risk-fetch, risk-show, assess-import, assess-show)

### Eule Accounting (GbR-Buchhaltung)

Modul `eule.accounting` fuer den Joint-Account hinter `EULE_DB_REAL2_IBKR`.

**Verteilungsregeln** (symmetrisch, GbR-Mitunternehmerschaft):
- Trading-Gewinne und -Verluste: 60:40 zugunsten/zulasten Operator
- Externe Kosten: 50:50 nach capital_share
- Zinsen/Dividenden: nicht erfasst (User-Entscheidung)
- Steuerlich: alles Kapitaleinkuenfte (§20 EStG, Anlage KAP) — kein Honorar

**Datenquellen** (alle in `~/Dokumente/obsidian/tradingGbr/`, Override via `EULE_TRADINGGBR_DIR`):
- `config.yaml` — Holders, Operator, Verguetungsregel, Pfad zur balances.json
- `cash.yaml` — deposits, withdrawals, transfers, externe Aufwendungen (Giro) — NUR was nicht aus IBKR kommt
- `tokens.yaml` — Token pro Holder fuer Vercel-App-URL
- `sof/*.csv` — IBKR-Statement-of-Funds-Cache (Trades + IBKR-Cash-Adjustments)

**Single source of truth**: IBKR-Statement-of-Funds (Activity Flex Query, Section
"Statement of Funds", LevelOfDetail=BaseCurrency). Wird per `eule accounting fetch`
aus dem IBKR Flex Web Service gezogen und nach `sof/sof-current.csv` geschrieben.
Aeltere Jahre als statische Archive (`sof-2024.csv`, `sof-2025.csv`) daneben.

Beim Refresh werden alle `sof/*.csv` gelesen; pro Datum gewinnt das File mit den
meisten Posten (typischerweise das umfassendste Statement). Keine persistierten
Aggregate — die Pipeline rechnet jedes Mal frisch aus dem Cache.

Klassifikation (siehe `import_sof.py`):
- AssetClass != ''                               → Trade (FUT/OPT/FOP/CASH)
- AssetClass == '' und |amount| >= 100 EUR       → Transfer (skip — bereits in cash.yaml als transfers)
- AssetClass == '' und |amount| < 100 EUR        → Fee/Adjustment (mit Vorzeichen)

Trades werden pro (Description, AssetClass, Geschaeftsjahr) ueber alle Cashflows
aggregiert (eine Buchung pro Roundtrip, Datum = Close-Date). Per-Year-Split
verhindert, dass cross-year Symbole (z.B. EUR.USD) in einem Aggregat zusammenfallen.

`CashExpense.amount_eur` darf negativ sein (Storno einer fruheren Buchung):
das Journal kehrt dann Soll/Haben um.

Beispiel-Templates: `eule/accounting/examples/*.yaml`.

**Outputs**:
- `eule accounting fetch` — IBKR Flex API → `sof/sof-current.csv`
- `eule accounting refresh` — liest sof/*.csv + cash.yaml, schreibt `web/balances.json`
- `eule accounting balances --format json` — berechnete Sicht (Saldo pro Holder)
- `eule accounting journal --year YYYY --format csv` — Doppik-Journal fuer Steuerberater
- `eule accounting ledger --year YYYY --format csv` — Hauptbuch (Konten-Salden)
- `eule accounting tax --year YYYY --format csv` — Steuer-Report (Kapitaleinkuenfte)

**Workflow**: `eule accounting fetch && eule accounting refresh && git push`
→ danach Vercel-Deploy von Hand anstossen (der Push loest KEIN automatisches Deployment aus).

**Vercel-App** (`web/`): vanilla HTML+JS, kein Build. Vercel-Project auf das Repo zeigen, Root Directory = `web/`.

**Steuerlicher Hinweis**: 60:40 als symmetrischer Verteilungsschluessel der Trading-GbR ist sauber modellierbar als Mitunternehmerschaft (alles §20 Anlage KAP). Muss aber im Gesellschaftsvertrag dokumentiert sein, sonst kann das Finanzamt den Schluessel auf 50:50 zurueckrechnen. Vor Live-Gang mit Steuerberater abstimmen. Details in `eule/accounting/README.md`.

### Eule Screener (Index-Put-Praemien)

Modul `eule.screener`: sucht Short-Put-Kandidaten auf Index-Optionen. Stand: nur
Praemienseite, IBKR als Hauptquelle und IG als zweite Quelle. Keine Griechen, kein
Score — Vergleich rein ueber Preise.

- `universe.yaml` — Indizes (IBKR-conid, IG-Marktname, Waehrung, Strike-Raster), Band
  (10-25 % unter Kurs) und Laufzeitfenster (14-56 Tage). Ein Index ohne Abschnitt `risk`
  (xsp: Mini-S&P 500, gleicher Index wie spx) wird nur fuer Praemien abgerufen und fehlt in
  Risikodaten und Risikoeinschaetzung
- `eule screener fetch [--index KEY] [--no-ig]` — holt je Index die Puts auf dem runden
  Strike-Raster und legt den Lauf als `puts-YYYYMMDD-HHMMSS.csv.gz` ab (eine Zeile je
  Kontrakt und Broker, Spalte `broker`)
- `eule screener show [--index KEY] [--broker ibkr|ig] [--date YYYY-MM-DD]` — zeigt den letzten Lauf
- Scheduler-Job `screener_fetch` (Mo-Fr 15:45 in `~/.eule/schedule.yaml`)
- Mit `notify: [email]` am Job geht nach dem Lauf die Tagesmail raus (siehe `mail.py`): IG-Positionen, beste
  IG-Praemie je Index, Marktstress, Risikodaten des letzten Risikolaufs mit Stufe der letzten Einschaetzung,
  Luecken, am Ende die beste IBKR-Praemie je Index

IG-Positionen (siehe `positions.py`) — offene Short-Puts auf Indizes des Universums:
- Werden mit jedem vollen `eule screener fetch` (ohne `--index`, nicht mit `--no-ig`) in der IG-Session des
  Praemienlaufs abgerufen, Ablage `positions-YYYYMMDD-HHMMSS.json.gz` mit dem Zeitstempel des Praemienlaufs
- Feste Regel je Position: vereinnahmt = 1 − Rueckkauf (Briefkurs) / Einstand; Rest % p. a. = Rueckkauf / Strike
  aufs Jahr; "besser" = IG-Kontrakt des Laufs (alle Indizes) mit mindestens gleichem Abstand und hoeherer
  Jahrespraemie (Geldkurs) als der Rest — einmal ueber alle Laufzeiten, einmal mit hoechstens 7 Tagen
  Unterschied zur Restlaufzeit der Position; dazu "Tausch netto" (Praemie Kandidat − Rueckkauf, EUR je Kontrakt)
- Markierungen: ab 50 % vereinnahmt, Abstand unter der Bandgrenze, Risikostufe akut, Markt nicht handelbar
- Andere IG-Positionen (Calls, Long, fremde Maerkte) werden nur namentlich genannt

Besonderheiten des IBKR-Abrufs (siehe `ibkr.py`):
- Vor Kontraktabfragen ist die Symbolsuche als Aufwaermabfrage noetig.
- Fuer FTSE MIB, IBEX und FTSE 100 liefert IBKR keinen laufenden Indexstand; dann wird
  der naechste Future genommen und in `spot_source` ausgewiesen.
- FTSE 100 ist skaliert gelistet (Strike 84.0, Multiplikator 1000 → 10 GBP je Punkt).
- Taegliche Verfaelle werden je Handelsklasse auf den spaetesten Verfall der Woche reduziert.

Besonderheiten des IG-Abrufs (siehe `ig.py`):
- Laeuft nach IBKR und nutzt dessen Indexstand und Strikes als Bezug.
- Marktsuche Version 2 per Direktaufruf (eine Abfrage je Strike); `search_markets` der
  trading_ig-Bibliothek nutzt Version 1, die IG zum 01.01.2027 abschaltet.
- Gedrosselt auf eine Abfrage je 2 s (IG-Ratenlimit); ein Lauf dauert rund 4 Minuten.
- IG hat fast nur Monatsoptionen: meist liegt genau ein Verfall im Laufzeitfenster.

Risikodaten (siehe `risk.py`) — messbare Fremddaten je Land, ohne Bewertung:
- `eule screener risk-fetch [--index KEY]` — holt je Index Polymarket-Ereignisse (Wahrscheinlichkeit,
  Enddatum, Volumen) und die GDELT-Tonalitaet der Landesmedien, Ablage `risk-YYYYMMDD-HHMMSS.json.gz`
- `eule screener risk-show [--index KEY] [--top N] [--brief]` — zeigt den letzten Lauf (`--brief` kuerzt die JSON-Ausgabe fuer den Skill)
- Scheduler-Job `screener_risk`
- Polymarket-Filter ueber Schlagwoerter (include/exclude) und Mindestvolumen, konfiguriert im
  Abschnitt `risk` der `universe.yaml`; Suchbegriffe und GDELT-Land je Index unter `indices.*.risk`
- GDELT lehnt Abfragen oft per Ratenlimit ab (eine je 5 s, auch danach unzuverlaessig); Luecken
  einzelner Laender stehen in der Ablage und loesen keinen Scheduler-Fehler aus. Ein Lauf dauert
  deshalb rund 8 Minuten.

Marktstress (siehe `stress.py`) — eingepreiste Schwankung nach Laufzeit, ohne Bewertung:
- Wird mit jedem vollen `eule screener fetch` (ohne `--index`) abgerufen, Ablage `stress-YYYYMMDD-HHMMSS.json.gz`
  mit dem Zeitstempel des Praemienlaufs; konfiguriert im Abschnitt `stress` der `universe.yaml`
- IBKR (dieselbe Sitzung wie der Praemienlauf): VIX1D, VIX9D, VIX, VIX3M, VIX6M, VIX1Y, VSTOXX als laufender
  Wert und die naechsten drei VSTOXX-Futures
- STOXX (HTTP, Schlusskurse des Vortags): zwoelf feste VSTOXX-Laufzeiten (30-360 Tage) und acht
  Verfalls-Indizes (1-24 Monate), je Index eine Datei `h_<symbol>.txt`; abgerufen wird nur das Dateiende
- `eule screener stress-show [--date YYYY-MM-DD]` — zeigt den letzten Lauf und die Verhaeltnisse kurz/lang
- Luecken einzelner Reihen stehen in der Ablage und loesen keinen Scheduler-Fehler aus

Risikoeinschaetzung (siehe `assessment.py`) — entsteht ausserhalb von Eule im Skill `/screener-risiko`
(`~/.claude/commands/screener-risiko.md`, LLM + Websuche auf Basis der Risikodaten):
- `eule screener assess-import [--file F]` — prueft den gelieferten JSON-Datensatz (Standardeingabe)
  und legt ihn als `assessment-YYYYMMDD-HHMMSS.json.gz` ab; Unvollstaendiges wird abgelehnt
- `eule screener assess-show [--index KEY] [--date YYYY-MM-DD]` — zeigt die letzte Einschaetzung
- Je Index eine Stufe `ruhig | erhoeht | akut | unklar` (unklar = Quellenlage zu duenn), Begruendung,
  Termine im Fenster, herangezogene Polymarket-Maerkte, Quellen-Links; dazu ein Feld `global`
- Die Stufe gilt nur fuer landesspezifisches Risiko im Horizont; Eule bewertet nichts selbst

### Offen (Phase 2: Trade Journal)

- Multi-Broker Trade-Import (CSV, API)
- Setup-Tagging (EP, RS-Breakout, Earnings, etc.)
- Fehler-Tagging (early_exit, no_stop, fomo, etc.)
- R-Multiple Tracking
- Journal-Reports, Equity Curve, Stats
- Konsistenz-Check Journal vs. Broker
