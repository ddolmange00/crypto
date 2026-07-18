"""Immutable management situations and one-action decision contract."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, IntEnum
from typing import Tuple


class Situation(str, Enum):
    LIQUIDATION_IMMINENT = "liquidation_imminent"
    EXCHANGE_DEGRADED_WITH_POSITION = "exchange_degraded_with_position"
    PROTECTION_DEBT = "protection_debt"
    KILL_EXIT_REQUIRED = "kill_exit_required"
    STRUCTURAL_INVALIDATION = "structural_invalidation"
    THESIS_DISQUALIFIER_FIRED = "thesis_disqualifier_fired"
    SCENARIO_EXPIRED = "scenario_expired"
    ADVERSE_LIQUIDITY_SHIFT = "adverse_liquidity_shift"
    REVERSAL_EVIDENCE = "reversal_evidence"
    TP1_REACHED = "tp1_reached"
    BREAKEVEN_EARNED = "breakeven_earned"
    EXHAUSTION_GIVEBACK = "exhaustion_giveback"
    TIME_BUDGET_EXHAUSTED = "time_budget_exhausted"
    TREND_ALIVE = "trend_alive"
    HEALTHY_PULLBACK = "healthy_pullback"
    EVENT_WINDOW_APPROACHING = "event_window_approaching"
    REGIME_TRANSITION = "regime_transition"
    PLANNED_LADDER_READY = "planned_ladder_ready"
    PYRAMID_PROOF_READY = "pyramid_proof_ready"
    SECONDARY_SIGNAL_SUPPORTS = "secondary_signal_supports"
    NO_MATERIAL_CHANGE = "no_material_change"


class ManageAction(str, Enum):
    """Atomic management actions, ranked by :data:`ACTION_RISK_ORDER`.

    ``CANCEL_RESTING`` is intentionally an orphan for now: it is not the default
    action of any of the Goal 3 21-situation table entries, so no policy in
    :mod:`auto_trade.manage.priority` produces it yet. It stays declared (and
    ranked) as the seam that 42j (MF6 resting-order conflict pair) will consume
    once resting-leg invalidation is wired.
    """

    FULL_EXIT = "full_exit"
    EXIT_ONLY = "exit_only"
    PROTECT_OR_EXIT = "protect_or_exit"
    REARM_PROTECTION = "rearm_protection"
    PARTIAL_EXIT = "partial_exit"
    CANCEL_RESTING = "cancel_resting"
    TIGHTEN_STOP = "tighten_stop"
    HOLD = "hold"
    ADD_PARTIAL = "add_partial"


class Priority(IntEnum):
    P0_SAFETY = 0
    P1_HARD_INVALIDATION = 1
    P2_FORCED_REDUCE = 2
    P3_PROFIT_PROTECT = 3
    P4_HOLD = 4
    P5_PLANNED_ADD = 5


@dataclass(frozen=True)
class SituationFact:
    situation: Situation
    observed_at: datetime
    evidence_refs: Tuple[str, ...]

    def __post_init__(self) -> None:
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        refs = tuple(value.strip() for value in self.evidence_refs if value.strip())
        if not refs or len(refs) != len(self.evidence_refs) or len(set(refs)) != len(refs):
            raise ValueError("evidence refs must be non-empty and unique")
        object.__setattr__(self, "evidence_refs", refs)


@dataclass(frozen=True)
class ManageDecision:
    decision_id: str
    position_id: str
    frame_id: str
    position_version: int
    situation: Situation
    action: ManageAction
    priority: Priority
    evidence_refs: Tuple[str, ...]
    suppressed_situations: Tuple[Situation, ...]


# Same-priority tie-break order (Goal 2 lattice: strongest risk reduction first).
# Single source of truth — imported by both priority.py (fact ranking) and
# llm.py (proposal-relaxation clamp) so the two never drift.
ACTION_RISK_ORDER = {
    ManageAction.FULL_EXIT: 0,
    ManageAction.EXIT_ONLY: 1,
    ManageAction.PROTECT_OR_EXIT: 2,
    ManageAction.PARTIAL_EXIT: 3,
    ManageAction.CANCEL_RESTING: 4,
    ManageAction.REARM_PROTECTION: 5,
    ManageAction.TIGHTEN_STOP: 6,
    ManageAction.HOLD: 7,
    ManageAction.ADD_PARTIAL: 8,
}


__all__ = [
    "ACTION_RISK_ORDER",
    "ManageAction",
    "ManageDecision",
    "Priority",
    "Situation",
    "SituationFact",
]
