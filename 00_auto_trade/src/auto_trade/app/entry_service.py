"""Typed 05 -> 06 -> 07 effect-preparation application service."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Protocol

from auto_trade.entry.models import EntryIntent
from auto_trade.execute.approval import ApprovalConflict
from auto_trade.execute.models import (
    ApprovedOrder,
    OrderAction,
    OrderKind,
    build_approved_order,
)
from auto_trade.infra.effect_store import EffectOutcome
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.models import LegRole


class EffectPreparationPort(Protocol):
    def prepare(
        self,
        order: ApprovedOrder,
        reservation: RiskReservation,
    ) -> EffectOutcome: ...


class EntryPreparationAction(str, Enum):
    RISK_DENIED = "risk_denied"
    PREPARED = "prepared"
    REPLAY = "replay"


@dataclass(frozen=True)
class EntryPreparationResult:
    action: EntryPreparationAction
    decision: RiskDecision
    order: Optional[ApprovedOrder]
    effect: Optional[EffectOutcome]


def _client_order_id(intent: EntryIntent) -> str:
    identity = f"{intent.intent_id}|{intent.payload_digest}"
    return f"v3e-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"


class EntryPreparationService:
    def __init__(self, *, effect_store: EffectPreparationPort) -> None:
        self._effect_store = effect_store

    def prepare(
        self,
        *,
        intent: EntryIntent,
        edge: EdgeEstimate,
        feasibility: ExecutionFeasibility,
        portfolio: PortfolioRiskSnapshot,
        bracket: VenueBracket,
        limits: RiskLimits,
        now: datetime,
    ) -> EntryPreparationResult:
        decision = evaluate_entry_intent(
            intent,
            edge,
            feasibility,
            portfolio,
            bracket,
            limits,
            now,
        )
        if not decision.allowed:
            return EntryPreparationResult(
                EntryPreparationAction.RISK_DENIED,
                decision,
                None,
                None,
            )
        approval = decision.approval
        reservation = decision.reservation
        if approval is None or reservation is None:
            raise RuntimeError("allowed risk decision must carry approval and reservation")
        action = (
            OrderAction.ADD if intent.leg_role is LegRole.ADD else OrderAction.ENTRY
        )
        order = build_approved_order(
            intent=intent,
            approval=approval,
            action=action,
            order_kind=OrderKind.MARKET,
            client_order_id=_client_order_id(intent),
            quantity=approval.quantity,
        )
        try:
            outcome = self._effect_store.prepare(order, reservation)
        except ApprovalConflict as exc:
            if "risk cap exceeded" not in str(exc) and "margin cap exceeded" not in str(exc):
                raise
            return EntryPreparationResult(
                EntryPreparationAction.RISK_DENIED,
                RiskDecision(False, ("reservation_contention",)),
                None,
                None,
            )
        result_action = (
            EntryPreparationAction.PREPARED
            if outcome.acquired
            else EntryPreparationAction.REPLAY
        )
        return EntryPreparationResult(result_action, decision, order, outcome)


__all__ = [
    "EffectPreparationPort",
    "EntryPreparationAction",
    "EntryPreparationResult",
    "EntryPreparationService",
]
