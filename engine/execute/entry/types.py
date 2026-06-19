from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class MarketContext:
    symbol: str
    price: float
    snapshot: Any = None
    regime: str = "neutral"
    news_risk: float = 0.0
    features: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SignalResult:
    name: str
    symbol: str
    side: str
    score: float
    confidence: float
    trigger_price: float
    stop_loss: Optional[float] = None
    take_profit_1: Optional[float] = None
    take_profit_2: Optional[float] = None
    reasons: tuple[str, ...] = ()
    source_signal: Any = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


SignalFunction = Callable[[MarketContext], Optional[SignalResult]]


@dataclass(frozen=True)
class EntryScenario:
    symbol: str
    side: str
    primary_signal: str
    score: float
    confidence: float
    trigger_price: float
    stop_loss: Optional[float] = None
    take_profit_1: Optional[float] = None
    take_profit_2: Optional[float] = None
    source_signals: tuple[str, ...] = ()
    source_signal: Any = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EntryDecision:
    approved: bool
    reason: str
    scenario: Optional[EntryScenario] = None
    risk_pct: float = 0.0


@dataclass(frozen=True)
class EntryPlan:
    symbol: str
    side: str
    entry_price: float
    stop_loss: Optional[float]
    take_profit_1: Optional[float]
    take_profit_2: Optional[float]
    risk_pct: float
    signal: Any = None
    scenario: Optional[EntryScenario] = None
