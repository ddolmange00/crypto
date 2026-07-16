"""Pre-trade execution cost and capacity contract."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Tuple


class FeasibilityQuality(str, Enum):
    VALID = "valid"
    DEGRADED = "degraded"
    UNUSABLE = "unusable"


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _non_negative(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


def _unit(value: float, name: str) -> None:
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be in [0, 1]")


@dataclass(frozen=True)
class ExecutionFeasibility:
    scenario_id: str
    as_of: datetime
    expires_at: datetime
    liquidity_state: str
    spread_r: float
    expected_impact_r: float
    impact_tail_r: float
    fill_probability: float
    adverse_selection_r: float
    participation_cap: float
    capacity_notional: float
    assumed_notional: float
    latency_budget_ms: int
    gap_through_r: float
    cancel_risk: float
    quality: FeasibilityQuality
    provenance: Tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.scenario_id.strip() or not self.liquidity_state.strip():
            raise ValueError("feasibility identity must be non-empty")
        _aware(self.as_of, "as_of")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.as_of:
            raise ValueError("feasibility expires_at must be after as_of")
        for name in (
            "spread_r",
            "expected_impact_r",
            "impact_tail_r",
            "adverse_selection_r",
            "capacity_notional",
            "assumed_notional",
            "gap_through_r",
        ):
            _non_negative(getattr(self, name), name)
        for name in ("fill_probability", "participation_cap", "cancel_risk"):
            _unit(getattr(self, name), name)
        if self.latency_budget_ms < 0:
            raise ValueError("latency_budget_ms must be non-negative")
        if self.assumed_notional <= 0:
            raise ValueError("assumed_notional must be positive")
        if self.capacity_notional > self.assumed_notional:
            raise ValueError("capacity cannot exceed the notional used for feasibility")
        provenance = tuple(value.strip() for value in self.provenance if value.strip())
        if not provenance:
            raise ValueError("feasibility provenance must be non-empty")
        object.__setattr__(self, "scenario_id", self.scenario_id.strip())
        object.__setattr__(self, "liquidity_state", self.liquidity_state.strip())
        object.__setattr__(self, "provenance", provenance)

    def usable(self, now: datetime) -> bool:
        _aware(now, "now")
        return (
            self.quality is FeasibilityQuality.VALID
            and self.as_of <= now <= self.expires_at
            and self.capacity_notional > 0
            and self.fill_probability > 0
        )

    @property
    def conservative_cost_tail_r(self) -> float:
        return (
            self.spread_r
            + self.impact_tail_r
            + self.adverse_selection_r
            + self.gap_through_r
        )


__all__ = ["ExecutionFeasibility", "FeasibilityQuality"]
