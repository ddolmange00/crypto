"""Deterministic arbitration across competing scenario opportunities."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Iterable, Optional, Tuple

from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.strategy.models import Side

if TYPE_CHECKING:
    from auto_trade.risk.heat import HeatBudget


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
    provisional_risk_cash: float
    capacity_claim_fraction: float
    edge: EdgeEstimate
    feasibility: ExecutionFeasibility
    #: 06 이 이 후보를 승인할 때 **수량이 나눌 그 거리**(quote) = |사이징 좌표 − 무장 스톱|
    #: (S03 단일 R, ``risk.economic_geometry.sizing_risk_per_unit``). 랭킹의 비용은 이 자로
    #: 환산한다 — 04 가 생산 분모(논지 R) 단위로 랭킹하고 06 이 다른 자로 판정하면, 04 가 고른
    #: 순서와 06 이 실제로 승인하는 순서가 갈라진다(Codex REFUTE S1). ``None`` = 자를 모르는
    #: 조립(단위테스트·도구)이며 그때는 생산 분모 그대로 랭킹한다(종전 거동).
    risk_per_unit_quote: Optional[float] = None
    #: Request identity for multiple physical parents of one scenario. Evidence
    #: keeps its original scenario_id; legacy candidates use that id as the key.
    selection_key: Optional[str] = None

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
        if self.selection_key is not None:
            if not isinstance(self.selection_key, str) or not self.selection_key.strip():
                raise ValueError("selection_key must be non-empty text when provided")
            object.__setattr__(self, "selection_key", self.selection_key.strip())
        if self.edge.scenario_id != self.scenario_id or self.feasibility.scenario_id != self.scenario_id:
            raise ValueError("candidate edge/feasibility identity mismatch")
        if self.edge.side is not self.side:
            raise ValueError("candidate and edge side mismatch")
        if self.risk_per_unit_quote is not None and (
            not math.isfinite(self.risk_per_unit_quote) or self.risk_per_unit_quote <= 0
        ):
            # 0/비유한은 나누는 순간 비용을 무한대(또는 NaN)로 만들어 랭킹을 조용히 뒤집는다.
            raise ValueError("risk_per_unit_quote must be finite and positive when provided")
        if (
            not math.isfinite(self.provisional_risk_cash)
            or self.provisional_risk_cash < 0
        ):
            raise ValueError("provisional_risk_cash must be finite and non-negative")
        if (
            not math.isfinite(self.capacity_claim_fraction)
            or not 0 <= self.capacity_claim_fraction <= 1
        ):
            raise ValueError("capacity_claim_fraction must be in [0, 1]")

    @property
    def execution_cost_tail_r(self) -> float:
        """The same approval-R cost for both ranking and admission."""
        return (
            self.feasibility.conservative_cost_tail_r
            if self.risk_per_unit_quote is None
            else self.feasibility.cost_tail_r_for(self.risk_per_unit_quote)
        )


@dataclass(frozen=True)
class ArbitrationDecision:
    action: ArbitrationAction
    selected_scenario_ids: Tuple[str, ...]
    deferred_scenario_ids: Tuple[str, ...]
    reason: str
    selected_keys: Tuple[str, ...] = ()


class OpportunityArbiter:
    @staticmethod
    def _rank(candidate: OpportunityCandidate):
        capacity = candidate.feasibility.capacity_notional
        if candidate.edge.graduated:
            capacity = min(capacity, candidate.edge.capacity_notional)
        # S03: 비용을 **06 이 나눌 그 자**로 환산해 랭킹한다(후보가 자를 실어 왔을 때). 두 층이
        # 다른 R 단위로 같은 tail 을 읽으면 04 의 순위와 06 의 판정이 갈라진다.
        return (
            -candidate.edge.net_lcb_after_execution_cost(candidate.execution_cost_tail_r),
            -candidate.edge.net_r_mean,
            -capacity,
            candidate.scenario_id,
            candidate.selection_key or candidate.scenario_id,
        )

    def decide(
        self,
        candidates: Iterable[OpportunityCandidate],
        *,
        now: datetime,
        heat_budget: "HeatBudget",
    ) -> ArbitrationDecision:
        """Rank by net edge, then serialize the batch against the portfolio's budgets.

        S07 검수 (quant #7 / safety F6) — 이 순차 차감은 **후보 자기 위험액**(standalone cash)
        그대로다. S07 초안은 여기서 상관을 반영한 joint L2 증분으로 차감했으나 그것은
        ``HeatBudget`` 이 쓰는 노름(위험액의 **합**)과 다른 노름이었고, |ρ|<=1 에서 그 증분은 항상
        자기 현금 이하라 하드 예산을 **완화하는 방향으로만** 작동했다. 상관 규율은 이 축이 아니라
        06 사이징의 배분 캡(``risk.sizing`` 의 ``allocation_cap`` 후보)이 소유한다 — 그쪽은 수량을
        **줄이는 방향으로만** 물리므로 예산과 노름이 충돌하지 않는다.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        ordered = tuple(sorted(candidates, key=self._rank))
        if len({c.selection_key or c.scenario_id for c in ordered}) != len(ordered):
            raise ValueError("duplicate candidate selection identity")
        if not ordered:
            return ArbitrationDecision(ArbitrationAction.FLAT, (), (), "no_candidates", selected_keys=())
        if heat_budget.unknown_reason is not None:
            # CARRY the producer's own diagnosis. ``risk/heat.project_heat`` names exactly why the
            # budget is unknown (``portfolio_heat_unknown_stop:<position_id>`` — an open position
            # with no active protective STOP, or one whose stop already sits through the mark; or
            # ``portfolio_heat_unregistered_cluster:<id>``), and collapsing all of them to the bare
            # verdict destroyed the only evidence at the one surface that logs it. Live 2026-09-03:
            # 19 batch-wide defers whose cause is now unrecoverable because this line dropped it.
            # ``risk/engine`` and ``risk/management`` already carry the same string colon-prefixed,
            # so a reader splits on ':' for the class and keeps the tail for the instance.
            return ArbitrationDecision(
                ArbitrationAction.DEFER,
                (),
                tuple(sorted(candidate.scenario_id for candidate in ordered)),
                f"heat_budget_unavailable:{heat_budget.unknown_reason}",
                selected_keys=(),
            )

        deferred = []
        selectable = []
        for candidate in ordered:
            feasibility_deferred = (
                candidate.feasibility.quality is not FeasibilityQuality.VALID
                or not candidate.feasibility.as_of <= now <= candidate.feasibility.expires_at
            )
            edge_fresh = candidate.edge.fresh_and_matched(
                now,
                strategy_id=candidate.edge.strategy_id,
                scenario_id=candidate.scenario_id,
                side=candidate.side,
                style=candidate.edge.style,
            )
            if feasibility_deferred or not edge_fresh:
                deferred.append(candidate.scenario_id)
                continue
            if (
                candidate.feasibility.usable(now)
                and (
                    not candidate.edge.graduated
                    or candidate.edge.economically_selectable(
                        candidate.execution_cost_tail_r
                    )
                )
            ):
                selectable.append(candidate)

        if not selectable:
            if deferred:
                return ArbitrationDecision(
                    ArbitrationAction.DEFER,
                    (),
                    tuple(sorted(deferred)),
                    "candidate_data_or_capacity_degraded",
                    selected_keys=(),
                )
            return ArbitrationDecision(ArbitrationAction.FLAT, (), (), "no_positive_net_edge", selected_keys=())

        selected = []
        portfolio_remaining_cash = heat_budget.portfolio_remaining_cash
        pool_claims = {}
        cluster_remaining_cash = dict(heat_budget.cluster_remaining_cash)
        for candidate in selectable:
            same_thesis = any(item.thesis_key == candidate.thesis_key for item in selected)
            side_conflict = any(
                item.symbol == candidate.symbol and item.side is not candidate.side
                for item in selected
            )
            cluster_remaining = cluster_remaining_cash.get(
                candidate.correlation_cluster
            )
            next_pool_claim = pool_claims.get(candidate.liquidity_pool, 0.0) + candidate.capacity_claim_fraction
            if (
                same_thesis
                or side_conflict
                or cluster_remaining is None
                or candidate.provisional_risk_cash > portfolio_remaining_cash
                or candidate.provisional_risk_cash > cluster_remaining
                or next_pool_claim > 1.0
            ):
                deferred.append(candidate.scenario_id)
                continue
            selected.append(candidate)
            portfolio_remaining_cash -= candidate.provisional_risk_cash
            cluster_remaining_cash[candidate.correlation_cluster] = (
                cluster_remaining - candidate.provisional_risk_cash
            )
            pool_claims[candidate.liquidity_pool] = next_pool_claim

        if not selected:
            return ArbitrationDecision(
                ArbitrationAction.DEFER,
                (),
                tuple(sorted(deferred)),
                "portfolio_or_capacity_conflict",
                selected_keys=(),
            )
        action = ArbitrationAction.SELECT_ONE if len(selected) == 1 else ArbitrationAction.SELECT_SET
        return ArbitrationDecision(
            action,
            tuple(item.scenario_id for item in selected),
            tuple(sorted(set(deferred))),
            "selected_by_net_edge_capacity_and_portfolio_constraints",
            selected_keys=tuple(item.selection_key or item.scenario_id for item in selected),
        )


__all__ = [
    "ArbitrationAction",
    "ArbitrationDecision",
    "OpportunityArbiter",
    "OpportunityCandidate",
]
