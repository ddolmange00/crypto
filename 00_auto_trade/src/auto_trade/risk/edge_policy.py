"""Style-by-calibration-band sizing with a non-bypassable trade cap."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from auto_trade.risk.models import RiskLimits
from auto_trade.scenario.arbiter import OpportunityCandidate
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.strategy.models import Side


@dataclass(frozen=True)
class EdgeSizing:
    risk_fraction: float
    arming_state: str


def edge_sizing(
    edge: EdgeEstimate,
    limits: RiskLimits,
    *,
    execution_cost_tail_r: float = 0.0,
) -> EdgeSizing:
    """Risk fraction + arming state for one edge, priced against THIS book's execution tail.

    ``execution_cost_tail_r`` is the 04 feasibility tail
    (``ExecutionFeasibility.conservative_cost_tail_r`` = spread + impact_tail + adverse_selection +
    gap_through). Before it existed here the gate passed the edge's OWN ``cost_r_tail`` back into
    ``economically_selectable``, which takes ``max(self.cost_r_tail, execution_cost_tail_r)`` — so
    the max always resolved to the edge's own historical cost and the book in front of us never
    entered sizing at all (a self-referential gate: "is this edge worth taking against its own
    past cost?"). Every risk-increasing caller now hands in the live tail; the default ``0.0``
    reproduces the old judgement exactly for callers that hold no feasibility (the max keeps
    ``cost_r_tail``), so it is a byte-identical fallback, not a silent relaxation.
    """
    if (
        isinstance(execution_cost_tail_r, bool)
        or not isinstance(execution_cost_tail_r, (int, float))
        or not math.isfinite(execution_cost_tail_r)
        or execution_cost_tail_r < 0
    ):
        # Fail loud rather than size on garbage — a NaN would make every comparison below False
        # and silently arm a cell the tail should have gated (same contract as
        # ``resolve_leg_sizing``'s ``size_multiplier`` check).
        raise ValueError("execution_cost_tail_r must be finite and non-negative")
    try:
        base_r = limits.style_base_r[edge.style]
    except KeyError as exc:
        raise ValueError("edge style is not configured for risk") from exc
    if not edge.graduated:
        return EdgeSizing(
            min(limits.max_trade_risk_fraction, base_r),
            "bootstrap",
        )
    # No local ``max`` — ``economically_selectable`` already prices the worse of the two tails, and
    # duplicating it here would fork the definition.
    if not edge.economically_selectable(execution_cost_tail_r):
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
    """Pre-arbitration risk claim — deliberately priced WITHOUT the execution tail.

    Its only production caller is :func:`build_risk_budgeted_candidate` (04 candidate assembly),
    whose output is a heat CLAIM, not an approval: the arbiter re-tests the same candidate with
    the live tail (``scenario/arbiter`` ranks and selects on ``net_lcb_after_execution_cost(
    feasibility.conservative_cost_tail_r)``), and 06 re-derives the fraction with the tail wired
    in before any order exists. Charging the tail here as well would only change which candidates
    reserve heat while queueing, which is a separate judgement about arbitration fairness.
    """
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
    allocation_frac: float = 1.0,
    # S03: 06 이 수량을 나눌 그 거리(|사이징 좌표 − 무장 스톱|). arbiter 가 비용을 이 자로
    # 환산해 랭킹하므로 04 와 06 이 같은 단위를 쓴다. ``None`` = 종전 거동(생산 분모 랭킹).
    risk_per_unit_quote: Optional[float] = None,
) -> OpportunityCandidate:
    """Build the 04 candidate through the 06-owned provisional sizer.

    ``allocation_frac`` = the firing leg's share of the scenario's risk budget — the SAME
    factor 06 applies at sizing (``risk/engine.py`` x ``intent.allocation_frac``). A
    full-risk provisional claim for a half-allocation leg would charge heat at 2x what 06
    will actually approve and starve legitimate candidates at arbitration (codex REFUTE
    S1, 2026-08-05); LEG2 doubly so, since LEG1's risk already sits in portfolio heat.
    """
    if not math.isfinite(allocation_frac) or not 0 < allocation_frac <= 1:
        raise ValueError("allocation_frac must be in (0, 1]")
    return OpportunityCandidate(
        scenario_id=scenario_id,
        symbol=symbol,
        side=side,
        thesis_key=thesis_key,
        correlation_cluster=correlation_cluster,
        liquidity_pool=liquidity_pool,
        provisional_risk_cash=allocation_frac
        * provisional_risk_cash(
            edge,
            equity=equity,
            limits=limits,
        ),
        capacity_claim_fraction=capacity_claim_fraction,
        edge=edge,
        feasibility=feasibility,
        risk_per_unit_quote=risk_per_unit_quote,
    )


__all__ = [
    "EdgeSizing",
    "build_risk_budgeted_candidate",
    "edge_sizing",
    "provisional_risk_cash",
]
