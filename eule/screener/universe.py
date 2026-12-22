"""Screener-Universum aus universe.yaml laden."""

from dataclasses import dataclass
from pathlib import Path

import yaml

UNIVERSE_FILE = Path(__file__).with_name("universe.yaml")


@dataclass(frozen=True)
class IndexSpec:
    """Ein Index des Screener-Universums."""

    key: str
    name: str
    country: str
    currency: str
    strike_step: float
    ibkr_symbol: str
    ibkr_conid: str | None = None
    ig_name: str | None = None
    risk_terms: tuple[str, ...] = ()
    gdelt_country: str | None = None

    @property
    def has_risk(self) -> bool:
        """Ob fuer den Index eigene Risikodaten abgerufen und eingeschaetzt werden."""
        return bool(self.risk_terms or self.gdelt_country)


@dataclass(frozen=True)
class ScreenParams:
    """Band (Abstand unter Kurs) und Fenster (Restlaufzeit) des Screeners."""

    min_distance_pct: float
    max_distance_pct: float
    min_dte: int
    max_dte: int


@dataclass(frozen=True)
class RiskParams:
    """Filter und Abfragen fuer die Risikodaten (Polymarket, GDELT)."""

    include_tags: frozenset[str]
    exclude_tags: frozenset[str]
    max_markets_per_event: int
    min_event_volume: float
    gdelt_tone_query: str
    gdelt_timespan: str


def load_risk_params(path: Path | None = None) -> RiskParams:
    """Liest den Abschnitt `risk` der Universe-Datei."""
    raw = yaml.safe_load((path or UNIVERSE_FILE).read_text())["risk"]
    return RiskParams(
        include_tags=frozenset(raw["polymarket"]["include_tags"]),
        exclude_tags=frozenset(raw["polymarket"]["exclude_tags"]),
        max_markets_per_event=int(raw["polymarket"]["max_markets_per_event"]),
        min_event_volume=float(raw["polymarket"]["min_event_volume"]),
        gdelt_tone_query=raw["gdelt"]["tone_query"],
        gdelt_timespan=raw["gdelt"]["timespan"],
    )


def load_universe(path: Path | None = None) -> tuple[ScreenParams, dict[str, IndexSpec]]:
    """Liest Parameter und Indizes aus der Universe-Datei."""
    raw = yaml.safe_load((path or UNIVERSE_FILE).read_text())
    params = ScreenParams(
        min_distance_pct=float(raw["band"]["min_distance_pct"]),
        max_distance_pct=float(raw["band"]["max_distance_pct"]),
        min_dte=int(raw["window"]["min_dte"]),
        max_dte=int(raw["window"]["max_dte"]),
    )
    indices: dict[str, IndexSpec] = {}
    for key, item in raw["indices"].items():
        conid = item["ibkr"].get("conid")
        indices[key] = IndexSpec(
            key=key,
            name=item["name"],
            country=item["country"],
            currency=item["currency"],
            strike_step=float(item["strike_step"]),
            ibkr_symbol=item["ibkr"]["symbol"],
            ibkr_conid=str(conid) if conid is not None else None,
            ig_name=(item.get("ig") or {}).get("name"),
            risk_terms=tuple((item.get("risk") or {}).get("polymarket") or ()),
            gdelt_country=(item.get("risk") or {}).get("gdelt"),
        )
    return params, indices


def load_stress_config(path: Path | None = None) -> dict | None:
    """Liest den Abschnitt `stress` der Universe-Datei (None, wenn er fehlt)."""
    return yaml.safe_load((path or UNIVERSE_FILE).read_text()).get("stress")
