"""Deterministic min-combine evaluation for risk-increasing entry intents."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta

from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.entry.models import EntryIntent
from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.heat import project_heat
from auto_trade.risk.liquidation import isolated_stop_leverage_cap
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    ReservationState,
    RiskApproval,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.risk.units import quantity_from_risk, risk_from_quantity, risk_geometry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.models import LegRole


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
) -> RiskDecision:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    reasons = []
    if intent.payload_digest != expected_entry_intent_payload_digest(intent):
        reasons.append("intent_payload_digest_mismatch")
    active_reservation_states = {
        ReservationState.RESERVED,
        ReservationState.PARTIALLY_CONSUMED,
        ReservationState.RELEASE_PENDING,
        ReservationState.UNKNOWN_RECONCILE,
    }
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
    if portfolio.drawdown_fraction >= limits.max_drawdown_fraction:
        reasons.append("drawdown_limit")
    if not bracket.usable(
        now, version=portfolio.bracket_version, symbol=intent.symbol
    ):
        reasons.append("venue_bracket_unusable")
    heat = project_heat(portfolio, limits)
    if heat.unknown_reason:
        reasons.append(heat.unknown_reason.split(":", 1)[0])
    if reasons:
        return _deny(*reasons)

    geometry = risk_geometry(
        entry_price=intent.entry_band.reference,
        stop_price=intent.invalidation.boundary,
        side=intent.side,
    )
    sizing = edge_sizing(edge, limits)
    risk_fraction = sizing.risk_fraction
    if risk_fraction <= 0:
        return _deny("edge_not_selectable")

    group_risk_cap_cash = portfolio.equity * risk_fraction
    target_quantity, target_notional = quantity_from_risk(
        equity=portfolio.equity,
        risk_fraction=risk_fraction * intent.allocation_frac,
        geometry=geometry,
    )
    existing_group_risk_cash = sum(
        reservation.risk_cash
        for reservation in portfolio.reservations
        if reservation.group_id == intent.reservation_group_id
        and reservation.state in active_reservation_states
    )
    remaining_group_risk_cash = max(
        0.0, group_risk_cap_cash - existing_group_risk_cash
    )
    position_risk_cash = sum(position.risk_cash or 0.0 for position in portfolio.positions)
    position_margin_cash = sum(position.initial_margin for position in portfolio.positions)
    position_cluster_risk_cash = sum(
        position.risk_cash or 0.0
        for position in portfolio.positions
        if position.correlation_cluster == candidate_cluster
    )
    portfolio_reservation_cap_cash = max(
        0.0,
        portfolio.equity * limits.max_portfolio_heat_fraction - position_risk_cash,
    )
    cluster_reservation_cap_cash = max(
        0.0,
        portfolio.equity * limits.max_cluster_heat_fraction
        - position_cluster_risk_cash,
    )
    portfolio_margin_reservation_cap_cash = max(
        0.0,
        min(
            portfolio.available_balance,
            portfolio.equity * limits.max_total_margin_fraction - position_margin_cash,
        ),
    )
    remaining_heat_cash = heat.portfolio_remaining_cash
    remaining_margin_cash = max(
        0.0,
        min(
            portfolio.available_balance,
            portfolio.equity * limits.max_total_margin_fraction
            - heat.initial_margin_cash,
        ),
    )
    remaining_cluster_cash = heat.cluster_remaining_cash[candidate_cluster]
    if remaining_group_risk_cash > 0:
        _, remaining_group_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=remaining_group_risk_cash / portfolio.equity,
            geometry=geometry,
        )
    else:
        remaining_group_notional = 0.0
    if remaining_heat_cash > 0:
        _, remaining_heat_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=remaining_heat_cash / portfolio.equity,
            geometry=geometry,
        )
    else:
        remaining_heat_notional = 0.0
    if remaining_cluster_cash > 0:
        _, remaining_cluster_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=remaining_cluster_cash / portfolio.equity,
            geometry=geometry,
        )
    else:
        remaining_cluster_notional = 0.0
    active_same_symbol_notional = sum(
        position.quantity * position.mark_price
        for position in portfolio.positions
        if position.symbol == intent.symbol
    ) + sum(
        reservation.notional
        for reservation in portfolio.reservations
        if reservation.symbol == intent.symbol
        and reservation.state in active_reservation_states
    )
    remaining_symbol_notional = max(
        0.0,
        portfolio.equity * limits.max_symbol_notional_fraction
        - active_same_symbol_notional,
    )
    candidates = {
        "trade_risk": target_notional,
        "group_budget": remaining_group_notional,
        "execution_capacity": feasibility.capacity_notional,
        "portfolio_heat": remaining_heat_notional,
        "cluster_heat": remaining_cluster_notional,
        "symbol_notional": remaining_symbol_notional,
        "venue_bracket": max(
            0.0, bracket.max_notional - active_same_symbol_notional
        ),
    }
    if edge.graduated:
        candidates["edge_capacity"] = edge.capacity_notional
    non_margin_notional_cap = min(candidates.values())
    safe_leverage = isolated_stop_leverage_cap(
        geometry=geometry,
        bracket=bracket,
        max_leverage=limits.max_leverage,
        notional_cap=non_margin_notional_cap,
        available_margin_cash=remaining_margin_cash,
        liquidation_buffer_fraction=limits.liquidation_buffer_fraction,
    )
    if safe_leverage < 1:
        return _deny("liquidation_buffer_unavailable")
    candidates["margin_capacity"] = remaining_margin_cash * safe_leverage
    allowed_notional = min(candidates.values())
    if not math.isfinite(allowed_notional) or allowed_notional <= 0:
        return _deny("risk_capacity_exhausted")
    bindings = tuple(
        name
        for name, value in candidates.items()
        if math.isclose(value, allowed_notional, rel_tol=1e-9, abs_tol=1e-12)
    )
    allowed_risk_fraction = (
        allowed_notional * geometry.stop_fraction / portfolio.equity
    )
    quantity, allowed_notional = quantity_from_risk(
        equity=portfolio.equity,
        risk_fraction=allowed_risk_fraction,
        geometry=geometry,
    )
    risk_cash = risk_from_quantity(quantity, geometry)
    margin_basis = remaining_margin_cash
    if margin_basis <= 0:
        return _deny("margin_capacity_exhausted")
    raw_leverage = allowed_notional / margin_basis
    if math.isclose(raw_leverage, round(raw_leverage), rel_tol=1e-12, abs_tol=1e-12):
        raw_leverage = float(round(raw_leverage))
    if raw_leverage > safe_leverage and not math.isclose(
        raw_leverage, safe_leverage, rel_tol=1e-12, abs_tol=1e-12
    ):
        return _deny("liquidation_buffer_unavailable")
    leverage = max(1, min(safe_leverage, math.ceil(raw_leverage)))
    if leverage > safe_leverage:
        return _deny("liquidation_buffer_unavailable")
    initial_margin = allowed_notional / leverage

    reservation_id = _identity(
        "reservation", intent.intent_id, intent.payload_digest, portfolio.version
    )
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
        risk_cash=risk_cash,
        notional=allowed_notional,
        initial_margin=initial_margin,
        state=ReservationState.RESERVED,
        created_at=now,
        expires_at=expiry,
        allocation_frac=intent.allocation_frac,
        group_risk_cap_cash=group_risk_cap_cash,
        portfolio_risk_cap_cash=portfolio_reservation_cap_cash,
        cluster_risk_cap_cash=cluster_reservation_cap_cash,
        portfolio_margin_cap_cash=portfolio_margin_reservation_cap_cash,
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
        quantity=quantity,
        notional=allowed_notional,
        risk_cash=risk_cash,
        leverage=leverage,
        initial_margin=initial_margin,
        arming_state=sizing.arming_state,
        constraint_bindings=bindings,
        issued_at=now,
        expires_at=expiry,
        policy_version="style-band-edge-gated-heat-budget-v4",
    )
    return RiskDecision(True, (), approval, reservation)


__all__ = ["evaluate_entry_intent"]
