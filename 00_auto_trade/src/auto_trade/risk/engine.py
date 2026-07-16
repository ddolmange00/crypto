"""Deterministic min-combine evaluation for risk-increasing entry intents."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta

from auto_trade.entry.models import EntryIntent
from auto_trade.risk.edge_policy import edge_risk_fraction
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
from auto_trade.risk.units import risk_geometry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility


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
        or not edge.selectable(now)
    ):
        reasons.append("edge_not_selectable")
    if feasibility.scenario_id != intent.scenario_id or not feasibility.usable(now):
        reasons.append("execution_not_feasible")
    current_net_r_lcb = edge.net_lcb_after_execution_cost(
        feasibility.conservative_cost_tail_r
    )
    if current_net_r_lcb <= 0:
        reasons.append("edge_not_selectable_after_current_cost")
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
    heat = project_heat(portfolio)
    if heat.unknown_reason:
        reasons.append(heat.unknown_reason.split(":", 1)[0])
    if reasons:
        return _deny(*reasons)

    geometry = risk_geometry(
        entry_price=intent.entry_band.reference,
        stop_price=intent.invalidation.boundary,
        side=intent.side,
    )
    risk_fraction = edge_risk_fraction(current_net_r_lcb, limits)
    if risk_fraction <= 0:
        return _deny("edge_not_selectable")

    group_risk_cap_cash = portfolio.equity * risk_fraction
    target_risk_cash = group_risk_cap_cash * intent.allocation_frac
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
    remaining_heat_cash = max(
        0.0,
        portfolio.equity * limits.max_portfolio_heat_fraction - heat.risk_cash,
    )
    remaining_margin_cash = max(
        0.0,
        min(
            portfolio.available_balance,
            portfolio.equity * limits.max_total_margin_fraction - heat.initial_margin,
        ),
    )
    remaining_cluster_cash = max(
        0.0,
        portfolio.equity * limits.max_cluster_heat_fraction
        - heat.cluster_risk_cash.get(candidate_cluster, 0.0),
    )
    candidates = {
        "trade_risk": target_risk_cash / geometry.stop_fraction,
        "group_budget": remaining_group_risk_cash / geometry.stop_fraction,
        "edge_capacity": edge.capacity_notional,
        "execution_capacity": feasibility.capacity_notional,
        "portfolio_heat": remaining_heat_cash / geometry.stop_fraction,
        "cluster_heat": remaining_cluster_cash / geometry.stop_fraction,
        "symbol_notional": portfolio.equity * limits.max_symbol_notional_fraction,
        "venue_bracket": bracket.max_notional,
    }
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
    quantity = allowed_notional / geometry.entry_price
    risk_cash = quantity * geometry.stop_distance_quote
    margin_basis = min(portfolio.available_balance, remaining_margin_cash)
    if margin_basis <= 0:
        return _deny("margin_capacity_exhausted")
    leverage = max(1, math.ceil(allowed_notional / margin_basis))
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
        constraint_bindings=bindings,
        issued_at=now,
        expires_at=expiry,
        policy_version="edge-current-tail-lcb-group-budget-v3",
    )
    return RiskDecision(True, (), approval, reservation)


__all__ = ["evaluate_entry_intent"]
