"""Risk-reduction priority lattice for concurrent management facts."""

from __future__ import annotations

import hashlib

from auto_trade.manage.models import (
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
    SituationFact,
)


_POLICY = {
    Situation.LIQUIDATION_IMMINENT: (Priority.P0_SAFETY, ManageAction.FULL_EXIT),
    Situation.EXCHANGE_DEGRADED_WITH_POSITION: (
        Priority.P0_SAFETY,
        ManageAction.PROTECT_OR_EXIT,
    ),
    Situation.PROTECTION_DEBT: (Priority.P0_SAFETY, ManageAction.REARM_PROTECTION),
    Situation.KILL_EXIT_REQUIRED: (Priority.P1_HARD_INVALIDATION, ManageAction.FULL_EXIT),
    Situation.STRUCTURAL_INVALIDATION: (
        Priority.P1_HARD_INVALIDATION,
        ManageAction.FULL_EXIT,
    ),
    Situation.THESIS_DISQUALIFIER_FIRED: (
        Priority.P1_HARD_INVALIDATION,
        ManageAction.FULL_EXIT,
    ),
    Situation.SCENARIO_EXPIRED: (Priority.P2_FORCED_REDUCE, ManageAction.FULL_EXIT),
    Situation.ADVERSE_LIQUIDITY_SHIFT: (
        Priority.P2_FORCED_REDUCE,
        ManageAction.PARTIAL_EXIT,
    ),
    Situation.REVERSAL_EVIDENCE: (Priority.P2_FORCED_REDUCE, ManageAction.EXIT_ONLY),
    Situation.TP1_REACHED: (Priority.P3_PROFIT_PROTECT, ManageAction.PARTIAL_EXIT),
    Situation.BREAKEVEN_EARNED: (Priority.P3_PROFIT_PROTECT, ManageAction.TIGHTEN_STOP),
    Situation.EXHAUSTION_GIVEBACK: (
        Priority.P3_PROFIT_PROTECT,
        ManageAction.TIGHTEN_STOP,
    ),
    Situation.TIME_BUDGET_EXHAUSTED: (
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
    ),
    Situation.TREND_ALIVE: (Priority.P4_HOLD, ManageAction.HOLD),
    Situation.HEALTHY_PULLBACK: (Priority.P4_HOLD, ManageAction.HOLD),
    Situation.EVENT_WINDOW_APPROACHING: (
        Priority.P3_PROFIT_PROTECT,
        ManageAction.TIGHTEN_STOP,
    ),
    Situation.REGIME_TRANSITION: (
        Priority.P3_PROFIT_PROTECT,
        ManageAction.PARTIAL_EXIT,
    ),
    Situation.PLANNED_LADDER_READY: (Priority.P5_PLANNED_ADD, ManageAction.ADD_PARTIAL),
    Situation.PYRAMID_PROOF_READY: (Priority.P5_PLANNED_ADD, ManageAction.ADD_PARTIAL),
    Situation.SECONDARY_SIGNAL_SUPPORTS: (Priority.P5_PLANNED_ADD, ManageAction.ADD_PARTIAL),
    Situation.NO_MATERIAL_CHANGE: (Priority.P4_HOLD, ManageAction.HOLD),
}

_ACTION_RISK_ORDER = {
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


def resolve_manage_action(
    position_id: str,
    frame_id: str,
    position_version: int,
    facts: tuple[SituationFact, ...],
) -> ManageDecision:
    position_id = position_id.strip()
    frame_id = frame_id.strip()
    if not position_id or not frame_id or position_version < 0:
        raise ValueError("position/frame identity and version are required")
    facts = tuple(facts)
    if not facts:
        raise ValueError("at least one management fact is required")
    situations = [fact.situation for fact in facts]
    if len(set(situations)) != len(situations):
        raise ValueError("duplicate management situation")

    ranked = sorted(
        facts,
        key=lambda fact: (
            int(_POLICY[fact.situation][0]),
            _ACTION_RISK_ORDER[_POLICY[fact.situation][1]],
            fact.situation.value,
        ),
    )
    selected = ranked[0]
    priority, action = _POLICY[selected.situation]
    suppressed = tuple(sorted((fact.situation for fact in ranked[1:]), key=lambda item: item.value))
    identity = "|".join(
        (
            position_id,
            frame_id,
            str(position_version),
            ",".join(sorted(item.value for item in situations)),
            selected.situation.value,
            action.value,
        )
    )
    decision_id = f"manage-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"
    return ManageDecision(
        decision_id=decision_id,
        position_id=position_id,
        frame_id=frame_id,
        position_version=position_version,
        situation=selected.situation,
        action=action,
        priority=priority,
        evidence_refs=selected.evidence_refs,
        suppressed_situations=suppressed,
    )


__all__ = ["resolve_manage_action"]
