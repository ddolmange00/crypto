"""Common trigger grammar (STRATEGY.md PB-CORE)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class TriggerEvent(str, Enum):
    TOUCH = "TOUCH"
    CLOSE_BREAK = "CLOSE_BREAK"
    RECLAIM = "RECLAIM"
    REJECT = "REJECT"
    ACCEPT = "ACCEPT"
    RETEST_HOLD = "RETEST_HOLD"
    SWEEP_RECLAIM = "SWEEP_RECLAIM"
    PULLBACK_RESUME = "PULLBACK_RESUME"
    INVALIDATE = "INVALIDATE"
    STALE = "STALE"
    EXPIRE = "EXPIRE"
    TARGET_REACHED = "TARGET_REACHED"
    OPPOSITE_STRUCTURE_CONFIRMED = "OPPOSITE_STRUCTURE_CONFIRMED"


class ManagementEvent(str, Enum):
    TARGET_REACHED = "TARGET_REACHED"
    CONTINUATION_WEAKENED = "CONTINUATION_WEAKENED"
    OPPOSITE_STRUCTURE_CONFIRMED = "OPPOSITE_STRUCTURE_CONFIRMED"
    ORIGINAL_THESIS_INVALID = "ORIGINAL_THESIS_INVALID"


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    symbol: str
    side: str  # LONG | SHORT
    thesis: str
    zone_a_lo: float
    zone_a_hi: float
    invalidate_price: float
    revision: int = 1
    consumed_keys: tuple[str, ...] = ()


@dataclass
class ActionIntent:
    action: str  # ManagementAction value
    reason: str
    bar_idx: int
    price: float | None = None
    quantity: float = 0.0
    candidates: list[str] = field(default_factory=list)
