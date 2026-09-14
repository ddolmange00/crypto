"""Typed 05 -> 06 -> 07 effect-preparation application service."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Callable, Optional, Protocol

from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
from auto_trade.entry.models import EntryIntent
from auto_trade.execution_costs import RoundTripCostRates
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.passive_measurement import PassiveMeasurementSpec
from auto_trade.execution.models import (
    ApprovedOrder,
    OrderAction,
    OrderKind,
    build_approved_order,
)
from auto_trade.storage.effect_store import (
    BindingTelemetryRecord,
    EffectOutcome,
    EntrySetupTerminalConflict,
    ReservationCapExceeded,
)
from auto_trade.research.learn.risk_decisions import (
    RiskDecisionRecord,
    RiskLane,
    RiskVerdict,
)
from auto_trade.risk.economic_geometry import (
    DEFAULT_ENTRY_GEOMETRY_POLICY,
    EntryGeometryPolicy,
)
from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.joint_allocation import AllocationBinding
from auto_trade.risk.models import (
    CampaignRiskCapacity,
    PortfolioRiskSnapshot,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.risk.sizing import SizingTrace
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.setup.feasibility import ExecutionFeasibility
from auto_trade.setup.models import LegRole

logger = logging.getLogger(__name__)


class EffectPreparationPort(Protocol):
    def prepare(
        self,
        order: ApprovedOrder,
        reservation: RiskReservation,
        *,
        passive_measurement_spec: PassiveMeasurementSpec | None = None,
        campaign_cost_rates: RoundTripCostRates | None = None,
        campaign_unpaid_entry_book_quote: float | None = None,
    ) -> EffectOutcome: ...

    def append_binding_telemetry(self, record: BindingTelemetryRecord) -> None: ...


class RiskDecisionSink(Protocol):
    """The durable 06 verdict plane (``learn/risk_decisions.SqliteRiskDecisionStore``)."""

    def record(self, record: RiskDecisionRecord, **kwargs) -> bool: ...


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
    execution_plan: Optional[EntryExecutionPlan] = None
    passive_measurement_spec: PassiveMeasurementSpec | None = None


def _client_order_id(intent: EntryIntent) -> str:
    identity = f"{intent.intent_id}|{intent.payload_digest}"
    return f"v3e-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"


def _campaign_cost_arguments(decision: RiskDecision, limits: RiskLimits) -> dict:
    """Persist the same unpaid entry coordinate priced by the pure risk gate."""
    approval, geometry = decision.approval, decision.geometry
    if not decision.allowed or approval is None or geometry is None:
        raise ValueError("campaign cost binding requires an approved economic geometry")
    direction = 1.0 if approval.side.value == "long" else -1.0
    return dict(campaign_cost_rates=limits.cost_rates,
                campaign_unpaid_entry_book_quote=max(
                    0.0, direction * (geometry.adverse_entry - approval.approved_entry_price)))


class EntryPreparationService:
    def __init__(
        self,
        *,
        effect_store: EffectPreparationPort,
        calibration_store: EdgeCalibrationPort,
        # P2-D0-b durable 06 verdict plane. Optional so every existing construction (tests, a boot
        # whose evidence sink could not be opened) stays byte-identical: None = no verdict capture,
        # never a changed decision.
        risk_decision_store: Optional[RiskDecisionSink] = None,
    ) -> None:
        self._effect_store = effect_store
        self._calibration_store = calibration_store
        self._risk_decision_store = risk_decision_store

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

    def _record_risk_decision(
        self,
        *,
        intent: EntryIntent,
        decision: RiskDecision,
        trace: SizingTrace,
        arming_state: str,
        now: datetime,
        book_received_at: Optional[datetime],
        prepared_record: Optional[RiskDecisionRecord] = None,
        capture_expectation: object = None,
        capture_preopened: bool = False,
    ) -> None:
        """Persist THIS 06 verdict (P2-D0-b). Fail-soft, never a judgment input.

        Called for both outcomes, so the plane holds the approvals AND the denials — the deny reason
        list plus the min-combine candidate map the sizing would otherwise have discarded. A store
        fault degrades to a logged warning: an evidence append must never turn a legitimate entry into
        a crash.

        ``book_received_at`` is the receive clock of the depth snapshot the caller built ``feasibility``
        from (``None`` when the caller has no book — a direct/unit construction). ``available_at`` is
        ``max(now, book_received_at)``, because a book received AFTER this tick's ``now`` means the
        verdict consumed knowledge that only existed later (codex S0). The quote fetched alongside that
        depth carries no local receive clock (``BookTickerQuote`` has an exchange ``event_time`` only)
        and is fetched BEFORE the depth in the one production assembler
        (``app/entry_execution.py:_prepare_and_claim``), so the depth's receive time dominates both
        reads.
        """
        store = self._risk_decision_store
        if store is None:
            return
        record = prepared_record or self._risk_decision_record(
            intent=intent,
            decision=decision,
            trace=trace,
            arming_state=arming_state,
            now=now,
            book_received_at=book_received_at,
        )
        try:
            if capture_preopened:
                store.record(
                    record,
                    capture_expectation=capture_expectation,
                    open_capture=False,
                )
            else:
                store.record(record)
        except Exception:  # noqa: BLE001 — an evidence append never blocks an entry decision
            logger.warning(
                "risk-decision capture failed for intent=%s", intent.intent_id, exc_info=True
            )

    @staticmethod
    def _risk_decision_record(
        *,
        intent: EntryIntent,
        decision: RiskDecision,
        trace: SizingTrace,
        arming_state: str,
        now: datetime,
        book_received_at: Optional[datetime],
    ) -> RiskDecisionRecord:
        approval = decision.approval
        return RiskDecisionRecord(
            lane=RiskLane.ENTRY,
            verdict=RiskVerdict.ALLOWED if decision.allowed else RiskVerdict.DENY,
            symbol=intent.symbol,
            side=intent.side,
            cell_key=intent.cell_key,
            intent_id=intent.intent_id,
            decision_id=intent.decision_id,
            scenario_id=intent.scenario_id,
            evaluated_at=now,
            available_at=now if book_received_at is None else max(now, book_received_at),
            reasons=decision.reasons,
            intent_payload_digest=intent.payload_digest,
            leg_id=intent.leg_id,
            approval_id=None if approval is None else approval.approval_id,
            reservation_id=None if approval is None else approval.reservation_id,
            arming_state=arming_state,
            policy_version=None if approval is None else approval.policy_version,
            sizing_outcome=trace.outcome,
            sizing_candidates=trace.candidates,
            bindings=trace.bindings,
            quantity=None if approval is None else approval.quantity,
            notional=None if approval is None else approval.notional,
            risk_cash=None if approval is None else approval.risk_cash,
            leverage=None if approval is None else approval.leverage,
            initial_margin=None if approval is None else approval.initial_margin,
            # S03: 판정을 만든 경제기하를 **거부 행에도** 싣는다 — 캡 해제 census 의 분모는
            # "통과한 거래"가 아니라 "평가된 좌표 전부"다. 옛 정책 재현(``baseline.would_deny``)이
            # 같은 행에 있어야 신규 통과·신규 거부·공통 통과를 셀 수 있다.
            geometry_json=(
                None
                if decision.geometry is None
                else json.dumps(
                    decision.geometry.as_payload(), sort_keys=True, separators=(",", ":")
                )
            ),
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
        # Receive clock of the depth snapshot ``feasibility`` was built from — the PIT availability
        # bound for this verdict (see ``_record_risk_decision``). Optional so a direct construction
        # (tests) needs no book; production always passes it.
        book_received_at: Optional[datetime] = None,
        # maker E: 05 resolver 의 resolved 집행 계획. None/TAKER = 현행 MARKET 경로
        # byte-identical. PASSIVE_THEN_TAKER 는 post-only LIMIT 주문 + resting 예산에 묶인
        # reservation TTL 로 승인된다(risk/engine 의 passive expiry 절 참조).
        execution_plan: Optional[EntryExecutionPlan] = None,
        execution_plan_resolver: Optional[Callable[[float], EntryExecutionPlan]] = None,
        passive_measurement_spec_factory: Optional[
            Callable[[ApprovedOrder, Optional[EntryExecutionPlan]], Optional[PassiveMeasurementSpec]]
        ] = None,
        # E-4: 승인 시점 adverse top-of-book(LONG=best ask / SHORT=best bid). 이 서비스는
        # book 을 읽지 않으므로 순수 통로다 — ``None``(직접 구성·테스트·퇴화 호가)이면 06 이
        # E-1 밴드 far-edge 로 폴백해 종전과 byte-identical 이다.
        sizing_reference: Optional[float] = None,
        # S03: reclaim 허용영역 스팬을 소유한 기하 정책(등록 다이얼
        # ``entry.reclaim_region_span_mult``). 이 서비스는 값을 해석하지 않고 통로로만 쓴다 —
        # composition root 가 진입 tick·04 게이트·06 에 **같은 객체**를 주입해야 세 지점의 영역이
        # 갈라지지 않는다.
        geometry_policy: EntryGeometryPolicy = DEFAULT_ENTRY_GEOMETRY_POLICY,
        # S07 (R4 §2-c): the joint allocation THIS candidate was admitted under, read by the entry
        # lane off the intent's own durable stamp (``scenario_store.read_allocation_stamp``). Its
        # ``allocated_r`` becomes a sizing CEILING in 06 and its identity is stamped on the approval
        # for the fill-time re-check. ``None`` = no allocation context (a management path, a unit
        # scope, a gate that published nothing) — no ceiling, and nothing to compare.
        allocation_binding: Optional[AllocationBinding] = None,
    ) -> EntryPreparationResult:
        capacity_reader = getattr(self._effect_store, "read_campaign_risk_capacity", None)
        # One read for BOTH route passes. None returned by the real port means
        # explicitly unattributed legacy, never a demonstrably new campaign.
        campaign_capacity = (None if capacity_reader is None else capacity_reader(
            scenario_id=intent.scenario_id, symbol=intent.symbol, side=intent.side,
            as_of=now, portfolio_version=portfolio.version, rates=limits.cost_rates,
            exclude_client_order_id=_client_order_id(intent),
        ))
        if campaign_capacity is not None and type(campaign_capacity) is not CampaignRiskCapacity:
            raise TypeError("campaign reader must return CampaignRiskCapacity or None")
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
        sizing_trace = SizingTrace()
        decision = evaluate_entry_intent(
            intent,
            edge,
            feasibility,
            portfolio,
            bracket,
            limits,
            now,
            sizing_trace=sizing_trace,
            execution_plan=None if execution_plan_resolver is not None else execution_plan,
            sizing_reference=sizing_reference,
            geometry_policy=geometry_policy,
            allocation_binding=allocation_binding,
            campaign_capacity=campaign_capacity,
        )
        if decision.allowed and execution_plan_resolver is not None:
            if decision.approval is None:
                raise RuntimeError("allowed sizing preview requires an approval")
            quantity = decision.approval.quantity
            execution_plan = execution_plan_resolver(quantity)
            if not isinstance(execution_plan, EntryExecutionPlan):
                raise TypeError("execution_plan_resolver must return EntryExecutionPlan")
            # Both passes retain the same capacity and evidence. A confirmed
            # passive price can change the geometry; the full gate must still
            # approve the quantity the route's cost comparison evaluated.
            sizing_trace = SizingTrace()
            decision = evaluate_entry_intent(
                intent, edge, feasibility, portfolio, bracket, limits, now,
                sizing_trace=sizing_trace, execution_plan=execution_plan,
                sizing_reference=sizing_reference, geometry_policy=geometry_policy,
                allocation_binding=allocation_binding,
                campaign_capacity=campaign_capacity,
            )
            if decision.allowed and (decision.approval is None or decision.approval.quantity != quantity):
                if campaign_capacity is None:
                    raise RuntimeError("execution route changed the quantity used for cost comparison")
                # A confirmed passive price can need a smaller campaign size.
                # Its comparison was for another quantity; neither mint that
                # approval nor resize it after approval to fit the preview.
                decision = RiskDecision(False, ("campaign_execution_quantity_changed",),
                                        geometry=decision.geometry)
        try:
            # Same tail 06 sized against — a verdict record whose ``arming_state`` was computed
            # against a different cost than the decision would be a lying audit trail. S03: 06 은
            # 생산 분모의 tail 을 **이 거래의 단일 R**(= 수량이 나누는 거리)로 환산해 먹으므로,
            # 감사 기록도 그 환산값을 읽는다 — 생산자 R 그대로 읽으면 그 주석이 금지한 "다른
            # 비용으로 계산된 감사 기록"이 된다(quant REFUTE S2-2). 기하가 없으면(퇴화 입력으로
            # 판정 전 거부) 생산 분모 tail 이 유일하게 존재하는 값이다.
            geometry = decision.geometry
            arming_tail_r = (
                feasibility.cost_tail_r_for(geometry.risk_per_unit_quote)
                if geometry is not None and geometry.risk_per_unit_quote > 0
                else feasibility.conservative_cost_tail_r
            )
            evaluated_arming_state = edge_sizing(
                edge, limits, execution_cost_tail_r=arming_tail_r
            ).arming_state
        except ValueError:
            evaluated_arming_state = "unconfigured"
        if not decision.allowed:
            # A DENY ends this intent's tick work: nothing downstream can be delayed by the append, so
            # it is written BEFORE the verdict surfaces (구조확정 5 / audit §4.3, unchanged).
            self._record_risk_decision(
                intent=intent,
                decision=decision,
                trace=sizing_trace,
                arming_state=evaluated_arming_state,
                now=now,
                book_received_at=book_received_at,
            )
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
        risk_record = self._risk_decision_record(
            intent=intent,
            decision=decision,
            trace=sizing_trace,
            arming_state=evaluated_arming_state,
            now=now,
            book_received_at=book_received_at,
        )
        capture_preopened = False
        capture_expectation = None
        if self._risk_decision_store is not None and hasattr(
            self._risk_decision_store, "begin_capture"
        ):
            capture_preopened = True
            try:
                capture_expectation = self._risk_decision_store.begin_capture(risk_record)
            except Exception:  # evidence accounting is fail-soft, but never reopened after effect
                logger.warning(
                    "risk capture expectation failed before effect intent=%s",
                    intent.intent_id,
                    exc_info=True,
                )
        action = (
            OrderAction.ADD if intent.leg_role is LegRole.ADD else OrderAction.ENTRY
        )
        # maker E: 경로 분기는 여기 한 곳뿐이다 — resolver 의 resolved plan 이 PASSIVE 를
        # 선언한 ENTRY 만 post-only LIMIT 로 조립하고, 그 외(None/TAKER/ADD 레인)는 기존
        # MARKET 하드코딩과 byte-identical. ADD 는 이번 슬라이스에서 항상 taker 유지(설계
        # §① — ADD 는 fresh MARKET 재승인 계약).
        passive = (
            execution_plan is not None
            and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
            and action is OrderAction.ENTRY
        )
        order = build_approved_order(
            intent=intent,
            approval=approval,
            action=action,
            order_kind=OrderKind.LIMIT if passive else OrderKind.MARKET,
            client_order_id=_client_order_id(intent),
            quantity=approval.quantity,
            limit_price=execution_plan.limit_price if passive else None,
            post_only=passive,
            execution_route=(
                EntryExecutionRoute.PASSIVE_THEN_TAKER
                if passive
                else EntryExecutionRoute.TAKER
            ),
            # S12 census (§3-O 소비자 배선): 이 주문이 왜 이 경로인가를 주문 사실에 찍는다 —
            # resolver 사유(하드 거절 라벨 또는 비교 결과) + 비교가 실제로 돌았다면 그 항별
            # 수치·미측정 표기. taker 로 간 비교도 남아야 "언제 maker 가 졌나"를 셀 수 있고,
            # 하드 거절 사유도 남아야 "왜 비교조차 안 했나"를 셀 수 있다. ``None`` plan(ADD
            # 레인·관리 주문)은 빈 문자열 = 저장 NULL.
            execution_cost_basis=(
                ""
                if execution_plan is None
                else ",".join(
                    tuple(execution_plan.reasons)
                    + (
                        ()
                        if execution_plan.comparison is None
                        else execution_plan.comparison.basis
                    )
                )
            ),
        )
        measurement_spec = (
            None if passive_measurement_spec_factory is None
            else passive_measurement_spec_factory(order, execution_plan)
        )
        try:
            outcome = self._effect_store.prepare(
                order, reservation,
                **({} if measurement_spec is None else {"passive_measurement_spec": measurement_spec}),
                **({} if campaign_capacity is None else _campaign_cost_arguments(decision, limits)),
            )
        except EntrySetupTerminalConflict as conflict:
            if hasattr(self._effect_store, "record_post_risk_disposition"):
                try:
                    self._effect_store.record_post_risk_disposition(
                        order, reason=conflict.reason, available_at=now
                    )
                except Exception:
                    logger.warning("post-risk declaration disposition failed", exc_info=True)
            self._record_binding(
                intent=intent, decision="deny", reasons=(conflict.reason,),
                arming_state=approval.arming_state, observed_at=now,
            )
            return EntryPreparationResult(
                EntryPreparationAction.RISK_DENIED,
                RiskDecision(False, (conflict.reason,)), None, None,
            )
        except ReservationCapExceeded:  # noqa: B012 — see the finally below (records, never returns)
            if hasattr(self._effect_store, "record_post_risk_disposition"):
                try:
                    self._effect_store.record_post_risk_disposition(
                        order, reason="reservation_contention", available_at=now
                    )
                except Exception:
                    logger.warning("post-risk contention capture failed", exc_info=True)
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
            if hasattr(self._effect_store, "record_post_risk_disposition"):
                try:
                    self._effect_store.record_post_risk_disposition(
                        order, reason="approval_conflict", available_at=now
                    )
                except Exception:
                    logger.warning("post-risk conflict capture failed", exc_info=True)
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
        finally:
            # An ALLOWED verdict is recorded AFTER the effect-preparation attempt (codex S1): the
            # measured 2-5ms commit must not sit between the judgment and the durable effect, where a
            # lock stall would move the book the fill then reads. ``finally`` covers every exit
            # (prepared / replay / contention / integrity abort) so the approval is written exactly
            # once on all of them — the 06 verdict WAS "allowed" even when 07 then refused, and 07's
            # own disposition lives in the effect store (this plane's boundary). A crash inside the
            # prepare window can lose this row while the effect exists; that direction is the safe one
            # (the effect store still holds approval_id / quantity), and the loss is what the
            # completeness manifest is for.
            self._record_risk_decision(
                intent=intent,
                decision=decision,
                trace=sizing_trace,
                arming_state=evaluated_arming_state,
                now=now,
                book_received_at=book_received_at,
                prepared_record=risk_record,
                capture_expectation=capture_expectation,
                capture_preopened=capture_preopened,
            )
        result_action = (
            EntryPreparationAction.PREPARED
            if outcome.acquired
            else EntryPreparationAction.REPLAY
        )
        return EntryPreparationResult(
            result_action, decision, order, outcome, execution_plan, measurement_spec,
        )


__all__ = [
    "EdgeCalibrationPort",
    "EffectPreparationPort",
    "EntryPreparationAction",
    "EntryPreparationResult",
    "EntryPreparationService",
    "RiskDecisionSink",
]
