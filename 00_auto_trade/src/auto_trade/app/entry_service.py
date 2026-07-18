"""Typed 05 -> 06 -> 07 effect-preparation application service."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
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
from auto_trade.infra.effect_store import (
    BindingTelemetryRecord,
    EffectOutcome,
    ReservationCapExceeded,
)
from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.scenario.edge import CellKey, EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.models import LegRole


class EffectPreparationPort(Protocol):
    def prepare(
        self,
        order: ApprovedOrder,
        reservation: RiskReservation,
    ) -> EffectOutcome: ...

    def append_binding_telemetry(self, record: BindingTelemetryRecord) -> None: ...


class EdgeCalibrationPort(Protocol):
    def lookup(
        self,
        cell_key: CellKey,
        now: datetime,
        *,
        scenario_id: str,
        liquidity_state: str,
        expires_at: datetime,
        capacity_notional: float,
    ) -> EdgeEstimate: ...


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
    def __init__(
        self,
        *,
        effect_store: EffectPreparationPort,
        calibration_store: EdgeCalibrationPort,
    ) -> None:
        self._effect_store = effect_store
        self._calibration_store = calibration_store

    def _record_binding(
        self,
        *,
        intent: EntryIntent,
        decision: str,
        reasons: tuple[str, ...],
        arming_state: str,
        observed_at: datetime,
    ) -> None:
        self._effect_store.append_binding_telemetry(
            BindingTelemetryRecord(
                cell_key=intent.cell_key,
                decision=decision,
                reasons=reasons,
                arming_state=arming_state,
                observed_at=observed_at,
            )
        )

    def prepare(
        self,
        *,
        intent: EntryIntent,
        feasibility: ExecutionFeasibility,
        portfolio: PortfolioRiskSnapshot,
        bracket: VenueBracket,
        limits: RiskLimits,
        now: datetime,
    ) -> EntryPreparationResult:
        edge = self._calibration_store.lookup(
            intent.cell_key,
            now,
            scenario_id=intent.scenario_id,
            liquidity_state=feasibility.liquidity_state,
            expires_at=max(
                min(intent.expires_at, feasibility.expires_at),
                now + timedelta(microseconds=1),
            ),
            capacity_notional=feasibility.capacity_notional,
        )
        decision = evaluate_entry_intent(
            intent,
            edge,
            feasibility,
            portfolio,
            bracket,
            limits,
            now,
        )
        try:
            evaluated_arming_state = edge_sizing(edge, limits).arming_state
        except ValueError:
            evaluated_arming_state = "unconfigured"
        if not decision.allowed:
            self._record_binding(
                intent=intent,
                decision="deny",
                reasons=decision.reasons,
                arming_state=evaluated_arming_state,
                observed_at=now,
            )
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
        except ReservationCapExceeded:
            # Capacity contention (group/portfolio/cluster cap full): a soft risk
            # denial, resolved via a typed exception rather than message sniffing.
            contention = RiskDecision(False, ("reservation_contention",))
            self._record_binding(
                intent=intent,
                decision="deny",
                reasons=contention.reasons,
                arming_state=approval.arming_state,
                observed_at=now,
            )
            return EntryPreparationResult(
                EntryPreparationAction.RISK_DENIED,
                contention,
                None,
                None,
            )
        except ApprovalConflict:
            # Integrity aborts must still leave a durable deny record
            # (구조확정 5: every deny is written before it surfaces).
            self._record_binding(
                intent=intent,
                decision="deny",
                reasons=("approval_conflict",),
                arming_state=approval.arming_state,
                observed_at=now,
            )
            raise
        result_action = (
            EntryPreparationAction.PREPARED
            if outcome.acquired
            else EntryPreparationAction.REPLAY
        )
        return EntryPreparationResult(result_action, decision, order, outcome)


__all__ = [
    "EdgeCalibrationPort",
    "EffectPreparationPort",
    "EntryPreparationAction",
    "EntryPreparationResult",
    "EntryPreparationService",
]
