"""Style-by-calibration-band sizing with a non-bypassable trade cap."""

from __future__ import annotations

import math
from dataclasses import dataclass

from auto_trade.risk.models import RiskLimits
from auto_trade.scenario.arbiter import OpportunityCandidate
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.strategy.models import Side


@dataclass(frozen=True)
class EdgeSizing:
    risk_fraction: float
    arming_state: str


def edge_sizing(edge: EdgeEstimate, limits: RiskLimits) -> EdgeSizing:
    try:
        base_r = limits.style_base_r[edge.style]
    except KeyError as exc:
        raise ValueError("edge style is not configured for risk") from exc
    if not edge.graduated:
        return EdgeSizing(
            min(limits.max_trade_risk_fraction, base_r),
            "bootstrap",
        )
    if not edge.economically_selectable(edge.cost_r_tail):
        return EdgeSizing(0.0, "armed_gated")
    multiplier = limits.tier_mult[edge.style][edge.calibration_band]
    return EdgeSizing(
        min(limits.max_trade_risk_fraction, base_r * multiplier),
        "armed_tiered",
    )


def provisional_risk_cash(
    edge: EdgeEstimate,
    *,
    equity: float,
    limits: RiskLimits,
) -> float:
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("equity must be finite and positive")
    return equity * edge_sizing(edge, limits).risk_fraction


def build_risk_budgeted_candidate(
    *,
    scenario_id: str,
    symbol: str,
    side: Side,
    thesis_key: str,
    correlation_cluster: str,
    liquidity_pool: str,
    capacity_claim_fraction: float,
    edge: EdgeEstimate,
    feasibility: ExecutionFeasibility,
    equity: float,
    limits: RiskLimits,
) -> OpportunityCandidate:
    """Build the 04 candidate through the 06-owned provisional sizer."""
    return OpportunityCandidate(
        scenario_id=scenario_id,
        symbol=symbol,
        side=side,
        thesis_key=thesis_key,
        correlation_cluster=correlation_cluster,
        liquidity_pool=liquidity_pool,
        provisional_risk_cash=provisional_risk_cash(
            edge,
            equity=equity,
            limits=limits,
        ),
        capacity_claim_fraction=capacity_claim_fraction,
        edge=edge,
        feasibility=feasibility,
    )


__all__ = [
    "EdgeSizing",
    "build_risk_budgeted_candidate",
    "edge_sizing",
    "provisional_risk_cash",
]
