"""Deterministic arbitration across competing scenario opportunities."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Iterable, Tuple

from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategy.models import Side


class ArbitrationAction(str, Enum):
    SELECT_ONE = "select_one"
    SELECT_SET = "select_set"
    DEFER = "defer"
    FLAT = "flat"


@dataclass(frozen=True)
class OpportunityCandidate:
    scenario_id: str
    symbol: str
    side: Side
    thesis_key: str
    correlation_cluster: str
    liquidity_pool: str
    marginal_heat: float
    capacity_claim_fraction: float
    edge: EdgeEstimate
    feasibility: ExecutionFeasibility

    def __post_init__(self) -> None:
        for name in (
            "scenario_id",
            "symbol",
            "thesis_key",
            "correlation_cluster",
            "liquidity_pool",
        ):
            value = getattr(self, name).strip()
            if not value:
                raise ValueError(f"{name} must be non-empty")
            object.__setattr__(self, name, value.upper() if name == "symbol" else value)
        if self.edge.scenario_id != self.scenario_id or self.feasibility.scenario_id != self.scenario_id:
            raise ValueError("candidate edge/feasibility identity mismatch")
        if self.edge.side is not self.side:
            raise ValueError("candidate and edge side mismatch")
        if not math.isfinite(self.marginal_heat) or not 0 <= self.marginal_heat <= 1:
            raise ValueError("marginal_heat must be in [0, 1]")
        if (
            not math.isfinite(self.capacity_claim_fraction)
            or not 0 <= self.capacity_claim_fraction <= 1
        ):
            raise ValueError("capacity_claim_fraction must be in [0, 1]")


@dataclass(frozen=True)
class ArbitrationDecision:
    action: ArbitrationAction
    selected_scenario_ids: Tuple[str, ...]
    deferred_scenario_ids: Tuple[str, ...]
    reason: str


class OpportunityArbiter:
    def __init__(
        self,
        *,
        max_portfolio_heat: float,
        max_cluster_heat: float | None = None,
    ) -> None:
        if not math.isfinite(max_portfolio_heat) or not 0 < max_portfolio_heat <= 1:
            raise ValueError("max_portfolio_heat must be in (0, 1]")
        self._max_heat = max_portfolio_heat
        cluster_cap = max_portfolio_heat if max_cluster_heat is None else max_cluster_heat
        if not math.isfinite(cluster_cap) or not 0 < cluster_cap <= max_portfolio_heat:
            raise ValueError("max_cluster_heat must be in (0, max_portfolio_heat]")
        self._max_cluster_heat = cluster_cap

    @staticmethod
    def _rank(candidate: OpportunityCandidate):
        capacity = min(
            candidate.edge.capacity_notional,
            candidate.feasibility.capacity_notional,
        )
        return (
            -candidate.edge.net_lcb_after_execution_cost(
                candidate.feasibility.conservative_cost_tail_r
            ),
            -candidate.edge.net_r_mean,
            -capacity,
            candidate.scenario_id,
        )

    def decide(
        self, candidates: Iterable[OpportunityCandidate], *, now: datetime
    ) -> ArbitrationDecision:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        ordered = tuple(sorted(candidates, key=self._rank))
        if not ordered:
            return ArbitrationDecision(ArbitrationAction.FLAT, (), (), "no_candidates")

        deferred = []
        selectable = []
        for candidate in ordered:
            feasibility_deferred = (
                candidate.feasibility.quality is not FeasibilityQuality.VALID
                or not candidate.feasibility.as_of <= now <= candidate.feasibility.expires_at
            )
            edge_stale = not candidate.edge.calibrated_at <= now <= candidate.edge.expires_at
            if feasibility_deferred or edge_stale:
                deferred.append(candidate.scenario_id)
                continue
            current_net_lcb = candidate.edge.net_lcb_after_execution_cost(
                candidate.feasibility.conservative_cost_tail_r
            )
            if (
                candidate.edge.selectable(now)
                and candidate.feasibility.usable(now)
                and current_net_lcb > 0
            ):
                selectable.append(candidate)

        if not selectable:
            if deferred:
                return ArbitrationDecision(
                    ArbitrationAction.DEFER,
                    (),
                    tuple(sorted(deferred)),
                    "candidate_data_or_capacity_degraded",
                )
            return ArbitrationDecision(ArbitrationAction.FLAT, (), (), "no_positive_net_edge")

        selected = []
        heat = 0.0
        pool_claims = {}
        cluster_heat = {}
        for candidate in selectable:
            same_thesis = any(item.thesis_key == candidate.thesis_key for item in selected)
            side_conflict = any(
                item.symbol == candidate.symbol and item.side is not candidate.side
                for item in selected
            )
            next_heat = heat + candidate.marginal_heat
            next_cluster_heat = (
                cluster_heat.get(candidate.correlation_cluster, 0.0)
                + candidate.marginal_heat
            )
            next_pool_claim = pool_claims.get(candidate.liquidity_pool, 0.0) + candidate.capacity_claim_fraction
            if (
                same_thesis
                or side_conflict
                or next_heat > self._max_heat
                or next_cluster_heat > self._max_cluster_heat
                or next_pool_claim > 1.0
            ):
                deferred.append(candidate.scenario_id)
                continue
            selected.append(candidate)
            heat = next_heat
            cluster_heat[candidate.correlation_cluster] = next_cluster_heat
            pool_claims[candidate.liquidity_pool] = next_pool_claim

        if not selected:
            return ArbitrationDecision(
                ArbitrationAction.DEFER,
                (),
                tuple(sorted(deferred)),
                "portfolio_or_capacity_conflict",
            )
        action = ArbitrationAction.SELECT_ONE if len(selected) == 1 else ArbitrationAction.SELECT_SET
        return ArbitrationDecision(
            action,
            tuple(item.scenario_id for item in selected),
            tuple(sorted(set(deferred))),
            "selected_by_net_edge_capacity_and_portfolio_constraints",
        )


__all__ = [
    "ArbitrationAction",
    "ArbitrationDecision",
    "OpportunityArbiter",
    "OpportunityCandidate",
]
