"""Deterministic min-combine evaluation for risk-increasing entry intents."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Optional

from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.entry.models import EntryIntent
from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.heat import project_heat
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    ReservationState,
    RiskApproval,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.risk.sizing import (
    ACTIVE_RESERVATION_STATES,
    SizingTrace,
    resolve_leg_sizing,
)
from auto_trade.risk.units import fill_risk_drift, risk_geometry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.geometry_primitives.structural_target import (
    StructuralTargetPolicy,
    target_reward_fraction,
)
from auto_trade.scenario.models import LegRole
from auto_trade.strategy.models import Side


#: Passive reservation 의 deadline 뒤 여유(초) — maker deadline(=claim 시 accepted_at +
#: max_wait)이 승인 시계(now) 기준 max_wait 보다 근소하게 늦게 시작하고, 만료 후 fallback
#: 재검증·잔여 처리도 reservation 이 살아 있어야 하므로(§③ 부분체결과 reservation) entry
#: tick(5s)·collector poll(10s 기본) 수 회를 덮는 고정 여유를 더한다. 이 값은 cap 점유
#: 시간의 상한을 늘릴 뿐 판정 입력이 아니다 — 실제 종결은 deadline/terminal 처리가 앞선다.
_PASSIVE_RESERVATION_GRACE = timedelta(seconds=30)


def _deny(*reasons: str) -> RiskDecision:
    return RiskDecision(False, tuple(reasons))


def _identity(prefix: str, *parts: object) -> str:
    raw = "|".join(str(part) for part in parts)
    return f"{prefix}-{hashlib.sha256(raw.encode()).hexdigest()[:24]}"


def _source_digest(value: object) -> str:
    payload = json.dumps(
        asdict(value), sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def evaluate_entry_intent(
    intent: EntryIntent,
    edge: EdgeEstimate,
    feasibility: ExecutionFeasibility,
    portfolio: PortfolioRiskSnapshot,
    bracket: VenueBracket,
    limits: RiskLimits,
    now: datetime,
    *,
    sizing_trace: Optional[SizingTrace] = None,
    execution_plan: Optional[EntryExecutionPlan] = None,
) -> RiskDecision:
    """Approve or deny one 05 entry intent (deterministic min-combine).

    ``sizing_trace`` (P2-D0-b) is an optional write-only capture the caller hands in so the
    min-combine's candidate map / winner / outcome survive the return for the durable 06 verdict plane
    (``learn/risk_decisions.py``). It is never read here and never reaches a branch, so the judgment
    is byte-identical with or without it. Reasons themselves need no trace: they are already the
    returned :class:`RiskDecision`'s own content.

    ``execution_plan`` (maker E) — 05 resolver 의 resolved 집행 계획. ``None``/TAKER 는 기존
    거동과 byte-identical. PASSIVE_THEN_TAKER 만 reservation/approval TTL 을 resting 예산에
    묶는다(아래 expiry 주석) — 판정(min-combine·게이트)은 경로와 무관하게 동일하다.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    reasons = []
    if intent.payload_digest != expected_entry_intent_payload_digest(intent):
        reasons.append("intent_payload_digest_mismatch")
    active_reservation_states = ACTIVE_RESERVATION_STATES
    if now < intent.created_at or now > intent.expires_at:
        reasons.append("intent_stale")
    if (
        edge.scenario_id != intent.scenario_id
        or edge.strategy_id != intent.strategy_id
        or edge.side is not intent.side
    ):
        reasons.append("edge_not_selectable")
    if edge.style != intent.style:
        reasons.append("edge_style_mismatch")
    if edge.cell_key != intent.cell_key:
        reasons.append("edge_cell_key_mismatch")
    if not edge.fresh_and_matched(
        now,
        strategy_id=intent.strategy_id,
        scenario_id=intent.scenario_id,
        side=intent.side,
        style=intent.style,
    ):
        reasons.append("edge_not_selectable")
    if intent.style not in limits.style_base_r:
        reasons.append("risk_style_unconfigured")
    if feasibility.scenario_id != intent.scenario_id or not feasibility.usable(now):
        reasons.append("execution_not_feasible")
    current_net_r_lcb = edge.net_lcb_after_execution_cost(
        feasibility.conservative_cost_tail_r
    )
    if edge.graduated:
        if current_net_r_lcb <= 0:
            reasons.append("edge_not_selectable_after_current_cost")
        if edge.capacity_notional <= 0:
            reasons.append("edge_capacity_unavailable")
    if portfolio.as_of > now:
        reasons.append("portfolio_snapshot_from_future")
    elif (now - portfolio.as_of).total_seconds() > limits.max_portfolio_age_seconds:
        reasons.append("portfolio_snapshot_stale")
    if portfolio.protection_debt_quantity > 0:
        reasons.append("protection_debt")
    if any(
        reservation.intent_id == intent.intent_id
        and reservation.intent_payload_digest == intent.payload_digest
        and reservation.state in active_reservation_states
        for reservation in portfolio.reservations
    ):
        reasons.append("intent_already_reserved")
    # Setup dedup — port of V2 duplicate_position_guard
    # (trade/risk/duplicate_position_guard.py:84-109 side-agnostic same-symbol blocker +
    # :158-199 scale-in carve-out, which only exempts a *same-side parent*). A LEG1 is the
    # primary, independent entry of a setup: if the symbol already carries an open position
    # (any side) or a foreign-scenario active reservation, this is a second *independent*
    # setup stacking on one symbol (portfolio heat alone would otherwise permit ~6 stacks)
    # — deny. A same-group reservation is this setup's own other leg, so it is exempt (the
    # group carve-out). LEG2/ADD are planned follow-on legs, but the follow-on role alone
    # is not a licence to stack: they are exempt only with own-setup attribution — a
    # same-group active reservation, or a *same-direction* open position (V2 :187-198
    # same-side parent). A LEG2/ADD with no parent, or one facing an opposite-direction
    # position, is an independent stack wearing a follow-on role, so it is denied exactly
    # like a LEG1 (V2 no_parent_position / opposite_side_open). The deny reason is
    # auto-recorded as BindingTelemetry by the entry service (app/entry_service.py:143-150).
    same_symbol_position = any(
        position.symbol == intent.symbol for position in portfolio.positions
    )
    foreign_group_reservation = any(
        reservation.symbol == intent.symbol
        and reservation.group_id != intent.reservation_group_id
        and reservation.state in active_reservation_states
        for reservation in portfolio.reservations
    )
    if intent.leg_role is LegRole.LEG1:
        if same_symbol_position or foreign_group_reservation:
            reasons.append("symbol_position_exists")
    else:
        own_group_reservation = any(
            reservation.symbol == intent.symbol
            and reservation.group_id == intent.reservation_group_id
            and reservation.state in active_reservation_states
            for reservation in portfolio.reservations
        )
        same_side_parent_position = any(
            position.symbol == intent.symbol and position.side is intent.side
            for position in portfolio.positions
        )
        if not (own_group_reservation or same_side_parent_position):
            reasons.append("symbol_position_exists")
    if portfolio.kill_entries:
        reasons.append("kill_entries")
    if intent.symbol not in portfolio.allowed_symbols:
        reasons.append("symbol_not_allowed")
    candidate_cluster = portfolio.correlation_clusters.get(intent.symbol)
    if candidate_cluster is None:
        reasons.append("correlation_cluster_unknown")
    if portfolio.daily_pnl <= -(portfolio.equity * limits.max_daily_loss_fraction):
        reasons.append("daily_loss_limit")
    if not bracket.usable(
        now, version=portfolio.bracket_version, symbol=intent.symbol
    ):
        reasons.append("venue_bracket_unusable")
    heat = project_heat(portfolio, limits)
    if heat.unknown_reason:
        reasons.append(heat.unknown_reason.split(":", 1)[0])
    if reasons:
        return _deny(*reasons)

    # FINAL TARGET FEE FLOOR (defence in depth). Materialization protects newly-created
    # candidates, but durable scenarios/intents may predate that policy and are intentionally
    # deserialized without rewriting their evidence. 06 is the last universal risk-increase gate,
    # and already owns the resolved runtime fee through ``limits``. Re-check here so a restart can
    # never revive an old sub-fee target.
    #
    # The entry estimate is adverse in two independent ways: the worst edge of the declared band,
    # and the current feasibility tail converted back from R into quote-price distance. Taking the
    # worse of those two covers a fresh book that has moved past the birth-frame band without
    # pretending the eventual fill is known. Targetless signal-exit policies have no price target
    # to test and continue through the existing hard-stop/edge gates.
    if intent.payoff.targets:
        entry_reference = intent.entry_band.reference
        risk_per_unit = abs(entry_reference - intent.invalidation.boundary)
        execution_tail_price = feasibility.conservative_cost_tail_r * risk_per_unit
        if intent.side is Side.LONG:
            adverse_entry = max(
                intent.entry_band.high,
                entry_reference + execution_tail_price,
            )
            target_near_edge = intent.payoff.targets[0].band.low
        else:
            adverse_entry = min(
                intent.entry_band.low,
                entry_reference - execution_tail_price,
            )
            target_near_edge = intent.payoff.targets[0].band.high
        target_policy = StructuralTargetPolicy(
            round_trip_fee_fraction=limits.round_trip_fee_fraction,
            max_cost_to_reward=limits.max_entry_cost_r,
        )
        if target_reward_fraction(
            entry_price=adverse_entry,
            target_near_edge=target_near_edge,
            side=intent.side,
        ) < target_policy.min_target_reward_fraction:
            return _deny("target_reward_under_fee_floor")

    # PROTECTIVE STOP FROM THE SIZE POLICY (대표님 2026-07-21 — sizing direction inverted).
    # The thesis invalidation stays on the intent (it governs THESIS death in 08 manage) but it is no
    # longer the mechanical stop: driving the stop from it let a tight invalidation buy an enormous
    # notional and then die to ordinary noise. Position size is now the policy variable and the stop
    # width follows: ``stop_fraction = risk_fraction / target_notional_fraction``. Feeding THAT into
    # the unchanged ``quantity = risk_cash / stop_distance`` reproduces the target notional exactly,
    # so every cap below still applies on top (as a safety net, not the binding constraint).
    # ``edge_sizing`` is pure, so calling it here and again inside ``resolve_leg_sizing`` is
    # consistent by construction (one formula, no forked risk fraction).
    policy_risk_fraction = edge_sizing(edge, limits).risk_fraction
    if policy_risk_fraction <= 0:
        return _deny("edge_not_selectable")
    if limits.target_notional_fraction <= 0:
        return _deny("notional_policy_unusable")
    policy_stop_fraction = policy_risk_fraction / limits.target_notional_fraction
    if not math.isfinite(policy_stop_fraction) or not 0 < policy_stop_fraction < 1:
        return _deny("notional_policy_unusable")
    entry_reference = intent.entry_band.reference
    # WIDER OF THE TWO. The policy stop is a FLOOR, not a replacement: a razor-thin thesis
    # invalidation must not buy a huge position (the 2026-07-21 disaster), but a thesis whose
    # invalidation sits FARTHER away must not be stopped out while it is still valid either — that
    # is the very "좋은 자리인데 스탑이 가까워 바로 털린다" failure, just from the other side. Taking
    # the max honours both: the floor caps the position (notional = risk/stop <= the policy target,
    # so the policy notional becomes a CEILING), and a wide invalidation simply sizes smaller.
    invalidation_fraction = (
        abs(entry_reference - intent.invalidation.boundary) / entry_reference
    )
    stop_fraction = max(policy_stop_fraction, invalidation_fraction)
    if not math.isfinite(stop_fraction) or not 0 < stop_fraction < 1:
        return _deny("notional_policy_unusable")
    protective_stop = (
        entry_reference * (1.0 - stop_fraction)
        if intent.side is Side.LONG
        else entry_reference * (1.0 + stop_fraction)
    )
    geometry = risk_geometry(
        entry_price=entry_reference,
        stop_price=protective_stop,
        side=intent.side,
    )
    # A passive limit is known before 06 approves quantity, unlike a later taker fill.
    # Apply the same unit-risk multiple used by the fill-time gate now: accepting a
    # resting price that already exceeds the cap would knowingly reserve too much risk,
    # and the tape consumer cannot reject that fill after it becomes durable fact.
    if (
        execution_plan is not None
        and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
        and execution_plan.limit_price is not None
        and fill_risk_drift(
            fill_price=execution_plan.limit_price,
            stop_price=protective_stop,
            budgeted_risk_per_unit=geometry.stop_distance_quote,
        )
        > limits.max_fill_risk_drift
    ):
        return _deny("passive_limit_risk_drift_exceeded")
    # STRUCTURAL FEE FLOOR — deny a trade whose round trip costs more than
    # ``limits.max_entry_cost_r`` of the risk it takes. Sizing is risk_cash / stop_distance, so the
    # cost in R is fee_fraction / stop_fraction and is independent of risk_cash: a stop tighter than
    # ``round_trip_fee_fraction / max_entry_cost_r`` cannot pay for its own execution no matter how
    # the position is sized. This is pure geometry, so unlike ``economically_selectable`` (skipped for
    # ungraduated cells) it protects the BOOTSTRAP phase — the window where the account is funding the
    # very data the calibration needs. See RiskLimits.max_entry_cost_r for the live post-mortem.
    if limits.round_trip_fee_fraction > 0 and limits.max_entry_cost_r > 0:
        entry_cost_r = limits.round_trip_fee_fraction / geometry.stop_fraction
        if entry_cost_r > limits.max_entry_cost_r:
            return _deny("entry_cost_over_fee_floor")
    resolved = resolve_leg_sizing(
        geometry=geometry,
        symbol=intent.symbol,
        allocation_frac=intent.allocation_frac,
        reservation_group_id=intent.reservation_group_id,
        candidate_cluster=candidate_cluster,
        edge=edge,
        feasibility=feasibility,
        portfolio=portfolio,
        bracket=bracket,
        limits=limits,
        heat=heat,
        capacity_exhausted_reason="risk_capacity_exhausted",
        trace=sizing_trace,
    )
    if isinstance(resolved, str):
        return _deny(resolved)

    reservation_id = _identity(
        "reservation", intent.intent_id, intent.payload_digest, portfolio.version
    )
    if (
        execution_plan is not None
        and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    ):
        # PASSIVE reservation TTL (maker E — 설계 §③ "승인된 passive max-wait 까지 reservation
        # expiry 를 묶는다"). taker 의 5초 캡은 "승인 입력(edge/feasibility)의 신선도 안에서
        # 즉시 체결"을 강제하는 시계인데, resting maker 는 **설계상** 그 신선도 창 밖까지
        # 기다리는 주문이다 — edge/feasibility/bracket 만료를 min 에 남기면 예산이 항상 그
        # 창(기본 30s)으로 잘려 다이얼이 무의미해진다. 신선도는 승인 시점에 이미 소비된
        # 결정 입력이고, resting 기간의 안전은 fill-time 재검증(밴드·drift·kill·invalidation)
        # 과 deadline terminal 처리가 소유한다. intent TTL 은 상위 시계라 남긴다(resolver 가
        # 잔여 TTL > 예산을 보장하므로 통상 비구속).
        expiry = min(
            intent.expires_at,
            now
            + timedelta(seconds=execution_plan.max_wait_seconds)
            + _PASSIVE_RESERVATION_GRACE,
        )
    else:
        expiry = min(
            intent.expires_at,
            edge.expires_at,
            feasibility.expires_at,
            bracket.expires_at,
            now + timedelta(seconds=5),
        )
    reservation = RiskReservation(
        reservation_id=reservation_id,
        group_id=intent.reservation_group_id,
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        portfolio_version=portfolio.version,
        version=1,
        symbol=intent.symbol,
        side=intent.side,
        correlation_cluster=candidate_cluster,
        risk_cash=resolved.risk_cash,
        notional=resolved.notional,
        initial_margin=resolved.initial_margin,
        state=ReservationState.RESERVED,
        created_at=now,
        expires_at=expiry,
        allocation_frac=intent.allocation_frac,
        group_risk_cap_cash=resolved.group_risk_cap_cash,
        portfolio_risk_cap_cash=resolved.portfolio_risk_cap_cash,
        cluster_risk_cap_cash=resolved.cluster_risk_cap_cash,
        portfolio_margin_cap_cash=resolved.portfolio_margin_cap_cash,
    )
    approval = RiskApproval(
        approval_id=_identity("approval", reservation_id, intent.payload_digest),
        intent_id=intent.intent_id,
        intent_payload_digest=intent.payload_digest,
        portfolio_version=portfolio.version,
        kill_epoch=portfolio.kill_epoch,
        bracket_version=portfolio.bracket_version,
        health_version=portfolio.health_version,
        reservation_id=reservation_id,
        reservation_version=reservation.version,
        edge_digest=_source_digest(edge),
        feasibility_digest=_source_digest(feasibility),
        symbol=intent.symbol,
        side=intent.side,
        leg_id=intent.leg_id,
        approved_entry_price=geometry.entry_price,
        stop_price=geometry.stop_price,
        quantity=resolved.quantity,
        notional=resolved.notional,
        risk_cash=resolved.risk_cash,
        leverage=resolved.leverage,
        initial_margin=resolved.initial_margin,
        arming_state=resolved.arming_state,
        constraint_bindings=resolved.bindings,
        issued_at=now,
        expires_at=expiry,
        policy_version="style-band-edge-gated-heat-budget-v4",
    )
    return RiskDecision(True, (), approval, reservation)


__all__ = ["evaluate_entry_intent"]
