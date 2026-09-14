"""Symbol-agnostic O6 market context (Stage 1 — observation only).

``MarketContext`` is the once-per-frame, symbol-INDEPENDENT half of the planned
``ObservationFrame = MarketContext + SymbolSnapshot[]`` contract (01_observe/plan §7).
Putting the US-index / macro-event facts here — NOT on ``SymbolSnapshot`` — is deliberate:

  * a global fact copied onto N per-symbol snapshots drifts (the exact V2 IMP-361 bug
    where two paths saw different regimes in one scan), and
  * ``SymbolSnapshot`` staying byte-unchanged is what preserves weapon-folder pluggability
    (no existing strategy is touched).

Every macro field carries its OWN ``event_time`` and ``MacroFreshness`` grade, so the
point-in-time journal records field-level provenance (the lookahead-safety requirement).
Manage/risk consume bounded shrink-only priors from this frame. N5 projects it through the separate
raw ``MacroAlignmentFact`` contract; strategy owns relation/direction judgment and no active weapon
declares that evidence before its forward census.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.market_data.macro_calendar import EventContext
from auto_trade.market_data.level_regime import LevelRegime
from auto_trade.market_data.news_severity import NewsAssessment, NewsSeverity
from auto_trade.market_data.option_gamma import GammaProfile
from auto_trade.market_data.quality import ReceptionStatus
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState


@dataclass(frozen=True)
class MacroField:
    """One macro datum with its own provenance and freshness grade.

    ``value`` is the primary number (ETF last price, or a FRED series level). ``change_pct``
    / ``prev_close`` are ETF-only (None for FRED). ``event_time`` is the SOURCE timestamp
    (Finnhub ``t`` / FRED observation date), the point-in-time coordinate — never the fetch
    time. ``freshness`` is graded against the session state at ``resolved_at``.
    """

    name: str  # "SPY", "QQQ", "DGS10", …
    kind: str  # "etf" | "index" | "fred"
    value: Optional[float]
    event_time: Optional[datetime]
    freshness: MacroFreshness
    change_pct: Optional[float] = None
    prev_close: Optional[float] = None
    source: str = "unstamped"
    received_at: Optional[datetime] = None
    available_at: Optional[datetime] = None
    reception_status: ReceptionStatus = ReceptionStatus.DELIVERED
    coverage: str = "point"
    calculation_version: str = "raw_v1"

    def __post_init__(self) -> None:
        for name in ("received_at", "available_at"):
            value = getattr(self, name)
            if value is not None and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError(f"{name} must be timezone-aware when present")
        if not self.source.strip() or not self.coverage.strip() or not self.calculation_version.strip():
            raise ValueError("macro source, coverage and calculation_version must be non-empty")
        if not isinstance(self.reception_status, ReceptionStatus):
            object.__setattr__(
                self, "reception_status", ReceptionStatus(self.reception_status)
            )

    @property
    def is_healthy(self) -> bool:
        """FRESH or SESSION_CLOSED — both are NORMAL states (holding a real value)."""
        return self.freshness in (MacroFreshness.FRESH, MacroFreshness.SESSION_CLOSED)

    @property
    def is_dead(self) -> bool:
        return self.freshness is MacroFreshness.DEAD


@dataclass(frozen=True)
class UsMarketContext:
    """US-index ETF-proxy snapshot + the current equity session state."""

    resolved_at: datetime
    session_state: UsSessionState
    fields: Mapping[str, MacroField]  # by field name (SPY/QQQ/UUP/TLT/VIXY, DGS10, …)

    def field(self, name: str) -> Optional[MacroField]:
        return self.fields.get(name)

    @property
    def dead_fields(self) -> Tuple[str, ...]:
        return tuple(sorted(name for name, f in self.fields.items() if f.is_dead))

    @property
    def any_dead(self) -> bool:
        return any(f.is_dead for f in self.fields.values())


@dataclass(frozen=True)
class MarketContext:
    """The symbol-agnostic macro context for one observation frame."""

    resolved_at: datetime
    us_market: UsMarketContext
    events: EventContext
    # Headline-hazard verdict for this frame (2026-07-22). ``None`` on any deploy without the news
    # credential, or whenever the news lane failed — consumers MUST treat None as "no hazard
    # evidence" and change nothing, never as a reason to shrink. See ``observe/news_severity``.
    news: Optional[NewsAssessment] = None
    # Index LEVEL regimes, each scored against that series' OWN history (observe/level_regime).
    # Empty until the history reaches ``min_samples`` — an absent entry means "no reading", never
    # "neutral by measurement", and every consumer must treat it as no-op.
    level_regimes: Mapping[str, LevelRegime] = MappingProxyType({})
    # Dealer gamma-exposure profiles by CURRENCY ("BTC"/"ETH", not "BTCUSDT") from the Deribit
    # option chain (observe/option_gamma). RECORD-ONLY (INN-1): nothing in detector / materializer /
    # entry / risk / manage reads this, so its presence or absence cannot change a decision. An
    # absent entry means "no reading" (feed dead or chain unusable), never a measured zero — the
    # arithmetic's sign also depends on a dealer-positioning assumption that is still unproven for
    # crypto (see ``option_gamma.SIGN_CONVENTION``), so a consumer may not be wired to the SIGN
    # before that is measured from taker flow.
    option_gamma: Mapping[str, GammaProfile] = MappingProxyType({})

    @property
    def any_dead_feed(self) -> bool:
        return self.us_market.any_dead

    def level_regime(self, symbol: str) -> Optional[LevelRegime]:
        """The percentile regime for one index symbol, or ``None`` when there is no reading."""
        return self.level_regimes.get(symbol.strip().upper())

    def gamma_profile(self, currency: str) -> Optional[GammaProfile]:
        """The dealer-gamma profile for one option currency, or ``None`` when there is no reading."""
        return self.option_gamma.get(currency.strip().upper())

    @property
    def news_severity(self) -> NewsSeverity:
        """The frame's news hazard, defaulting to NONE when the lane is absent (fail-quiet)."""
        return NewsSeverity.NONE if self.news is None else self.news.severity


__all__ = [
    "GammaProfile",
    "MacroField",
    "MarketContext",
    "LevelRegime",
    "NewsAssessment",
    "NewsSeverity",
    "UsMarketContext",
]
