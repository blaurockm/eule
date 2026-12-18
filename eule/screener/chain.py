"""Reine Rechenlogik des Screeners: Band, Laufzeitfenster, Kennzahlen je Put.

Kein Netzwerkzugriff — alle Funktionen sind deterministisch und testbar.
"""

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


@dataclass(frozen=True)
class Contract:
    """Ein Put-Kontrakt, wie ihn der Broker listet."""

    conid: str
    strike: float
    expiry: date
    trading_class: str
    multiplier: float


@dataclass
class PutQuote:
    """Ein Put mit Kursen und abgeleiteten Kennzahlen (eine Zeile der Ablage)."""

    run_ts: str
    broker: str
    index: str
    currency: str
    spot: float
    spot_source: str
    expiry: str
    dte: int
    trading_class: str
    strike: float
    multiplier: float
    conid: str
    bid: float | None
    ask: float | None
    last: float | None
    md_status: str
    fx_to_eur: float

    @property
    def distance_pct(self) -> float:
        """Abstand des Strikes unter dem Indexstand in Prozent."""
        return (self.spot - self.strike) / self.spot * 100

    @property
    def mid(self) -> float | None:
        if self.bid is None or self.ask is None:
            return None
        return (self.bid + self.ask) / 2

    @property
    def spread_pct(self) -> float | None:
        """Relativer Spread (Ask - Bid) / Mid in Prozent."""
        mid = self.mid
        if not mid:
            return None
        return (self.ask - self.bid) / mid * 100

    @property
    def premium(self) -> float | None:
        """Bruttopraemie eines Kontrakts in Kontraktwaehrung (konservativ: Bid)."""
        if self.bid is None:
            return None
        return self.bid * self.multiplier

    @property
    def premium_eur(self) -> float | None:
        premium = self.premium
        return None if premium is None else premium * self.fx_to_eur

    @property
    def premium_pct_notional(self) -> float | None:
        """Bid in Prozent des Indexstands — vergleichbar ueber Indizes und Kontraktgroessen."""
        if self.bid is None:
            return None
        return self.bid / self.spot * 100

    def to_dict(self) -> dict:
        data = asdict(self)
        for name in ("distance_pct", "mid", "spread_pct", "premium", "premium_eur", "premium_pct_notional"):
            value = getattr(self, name)
            data[name] = None if value is None else round(value, 4)
        return data


@dataclass
class IndexResult:
    """Ergebnis des Abrufs fuer einen Index bei einem Broker."""

    key: str
    broker: str = "ibkr"
    spot: float | None = None
    spot_source: str = ""
    quotes: list[PutQuote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        quoted = sum(1 for q in self.quotes if q.bid is not None and q.ask is not None)
        return {
            "index": self.key,
            "broker": self.broker,
            "spot": self.spot,
            "spot_source": self.spot_source,
            "contracts": len(self.quotes),
            "with_bid_ask": quoted,
            "errors": self.errors,
        }


def expiry_months(today: date, min_dte: int, max_dte: int) -> list[str]:
    """Verfallsmonate (IBKR-Format, z.B. 'JAN27'), die das Laufzeitfenster beruehren."""
    first = today + timedelta(days=min_dte)
    last = today + timedelta(days=max_dte)
    months: list[str] = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        months.append(f"{_MONTHS[month - 1]}{year % 100:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def grid_strikes(
    strikes: list[float], spot: float, step: float, min_distance_pct: float, max_distance_pct: float
) -> list[float]:
    """Strikes im Band unter dem Kurs, die auf dem runden Raster liegen."""
    low = spot * (1 - max_distance_pct / 100)
    high = spot * (1 - min_distance_pct / 100)
    return sorted(s for s in strikes if low <= s <= high and s % step == 0)


def select_contracts(contracts: list[Contract], today: date, min_dte: int, max_dte: int) -> list[Contract]:
    """Kontrakte im Laufzeitfenster; je Handelsklasse und Kalenderwoche nur der spaeteste Verfall.

    Reduziert taegliche Verfaelle (z.B. SPXW) auf den Wochenverfall, ohne
    Monats-, Wochen- und Mini-Klassen zusammenzuwerfen.
    """
    in_window = [c for c in contracts if min_dte <= (c.expiry - today).days <= max_dte]
    latest: dict[tuple[str, tuple[int, int]], date] = {}
    for c in in_window:
        key = (c.trading_class, c.expiry.isocalendar()[:2])
        if key not in latest or c.expiry > latest[key]:
            latest[key] = c.expiry
    selected = [c for c in in_window if latest[(c.trading_class, c.expiry.isocalendar()[:2])] == c.expiry]
    return sorted(set(selected), key=lambda c: (c.expiry, c.trading_class, c.strike))


def effective_multiplier(multiplier: float, listed_strike: float, requested_strike: float) -> float:
    """Geldwert eines Indexpunkts.

    Manche Boersen listen den Strike skaliert (FTSE 100 bei ICE: 84.0 statt 8400
    mit Multiplikator 1000). Der Punktwert ist dann Multiplikator * Skalierung.
    """
    return multiplier * listed_strike / requested_strike
