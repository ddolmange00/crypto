"""Pre-trade execution cost and capacity contract."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Tuple


class FeasibilityQuality(str, Enum):
    VALID = "valid"
    DEGRADED = "degraded"
    UNUSABLE = "unusable"


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _non_negative(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


def _unit(value: float, name: str) -> None:
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f"{name} must be in [0, 1]")


@dataclass(frozen=True)
class ExecutionFeasibility:
    scenario_id: str
    as_of: datetime
    expires_at: datetime
    liquidity_state: str
    spread_r: float
    expected_impact_r: float
    impact_tail_r: float
    fill_probability: float
    adverse_selection_r: float
    participation_cap: float
    capacity_notional: float
    assumed_notional: float
    latency_budget_ms: int
    gap_through_r: float
    cancel_risk: float
    quality: FeasibilityQuality
    provenance: Tuple[str, ...]
    #: 이 tail 들을 무차원으로 만든 **생산 분모**(quote, per-unit R). S03 (b) 봉합:
    #: ``spread_r``/``impact_tail_r``/``gap_through_r`` 는 전부 "가격 거리 / 이 값" 이므로, 금액으로
    #: 되돌릴 때는 **반드시 이 분모**를 곱해야 한다. 소비자가 자기 R(무장 스톱 거리)로 되곱하던
    #: 구 코드는 두 R 이 다른 만큼 비용을 틀리게 읽었다 — 실측 재현 5 배(01_flow_V3/06_risk/
    #: research.md S03 사전 지도 (b)). 필수 필드로 두어 어떤 생산자도 분모를 침묵시킬 수 없다.
    r_denominator_quote: float

    def __post_init__(self) -> None:
        if not self.scenario_id.strip() or not self.liquidity_state.strip():
            raise ValueError("feasibility identity must be non-empty")
        _aware(self.as_of, "as_of")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.as_of:
            raise ValueError("feasibility expires_at must be after as_of")
        for name in (
            "spread_r",
            "expected_impact_r",
            "impact_tail_r",
            "adverse_selection_r",
            "capacity_notional",
            "assumed_notional",
            "gap_through_r",
        ):
            _non_negative(getattr(self, name), name)
        for name in ("fill_probability", "participation_cap", "cancel_risk"):
            _unit(getattr(self, name), name)
        if self.latency_budget_ms < 0:
            raise ValueError("latency_budget_ms must be non-negative")
        if self.assumed_notional <= 0:
            raise ValueError("assumed_notional must be positive")
        if not math.isfinite(self.r_denominator_quote) or self.r_denominator_quote <= 0:
            # 침묵 금지: 분모 없이 무차원 비용을 실어 보내면 소비자가 자기 R 로 되곱는 옛
            # 이원화가 그대로 부활한다. UNUSABLE 산출도 분모를 싣는다(호출자가 이미 안다).
            raise ValueError("r_denominator_quote must be finite and positive")
        if self.capacity_notional > self.assumed_notional:
            raise ValueError("capacity cannot exceed the notional used for feasibility")
        provenance = tuple(value.strip() for value in self.provenance if value.strip())
        if not provenance:
            raise ValueError("feasibility provenance must be non-empty")
        object.__setattr__(self, "scenario_id", self.scenario_id.strip())
        object.__setattr__(self, "liquidity_state", self.liquidity_state.strip())
        object.__setattr__(self, "provenance", provenance)

    def usable(self, now: datetime) -> bool:
        _aware(now, "now")
        return (
            self.quality is FeasibilityQuality.VALID
            and self.as_of <= now <= self.expires_at
            and self.capacity_notional > 0
            and self.fill_probability > 0
        )

    @property
    def conservative_cost_tail_r(self) -> float:
        """보수적 집행 비용 tail — **``r_denominator_quote`` 단위의** 무차원 R 배수.

        **계약 범위(정직 — quant REFUTE S1-1 / Codex 2):** 이 tail 은 **진입 다리만** 덮는다.
        네 성분 전부가 진입측 book 에서 나온다(``scenario/feasibility_builder``): ``spread_r`` =
        touch 스프레드, ``impact_tail_r`` = 진입 방향 book walk(touch→VWAP)의 tail,
        ``adverse_selection_r``·``gap_through_r`` = 보수 상수. **청산 다리의 스프레드·impact 는
        여기 없다.** 왕복에서 이 tail 밖에 있는 비용(수수료 · 양 다리 지연 λ)은
        ``auto_trade.execution_costs.RoundTripCostRates`` 가 다리별로 소유하고
        ``risk.economic_geometry.solve_economic_geometry`` 가 ``cost_rates`` 로 따로 먹는다 —
        두 값을 합쳐야 왕복 비용이고, 어느 쪽도 두 번 계상되지 않는다.
        """
        return (
            self.spread_r
            + self.impact_tail_r
            + self.adverse_selection_r
            + self.gap_through_r
        )

    @property
    def touch_to_fill_cost_r(self) -> float:
        """**이미 adverse 터치 가격을 쥔** 소비자가 그 위에 더 낼 비용(무차원, 같은 분모).

        06 의 사이징 좌표는 승인 시점의 adverse top-of-book(LONG=best ask)이므로 스프레드는 그
        좌표에 **이미 지불돼 있다** — 거기에 전체 tail 을 더하면 스프레드를 두 번 계상한다. 반대로
        아무것도 더하지 않으면 "그 호가에서 실제로 체결되려면 book 을 얼마나 걸어야 하나"가
        사라져, 시장이 움직인 뒤 목표 산술에서 추가 impact 가 통째로 실종된다(Codex 반례: ref 100 ·
        스톱 95 · ask 103 · impact 1 · 목표 103.5 → 앵커 103 이면 순보상 +0.397 로 통과, 정직한
        104 에서는 -0.604). 그래서 스프레드를 뺀 나머지를 이 이름으로 분리한다.
        """
        return self.impact_tail_r + self.adverse_selection_r + self.gap_through_r

    @property
    def conservative_cost_tail_quote(self) -> float:
        """같은 tail 의 **금액**(quote). 소비자의 R 이 무엇이든 이 값은 하나다 (S03 (b))."""
        return self.conservative_cost_tail_r * self.r_denominator_quote

    @property
    def touch_to_fill_cost_quote(self) -> float:
        """터치 위 추가 체결비용의 **금액**(quote) — 같은 생산 분모로만 환산한다."""
        return self.touch_to_fill_cost_r * self.r_denominator_quote

    def cost_tail_r_for(self, denominator_quote: float) -> float:
        """``denominator_quote`` 를 1R 로 삼는 소비자가 읽어야 할 tail(무차원).

        엣지 LCB(``EdgeEstimate.net_lcb_after_execution_cost``)처럼 **R 단위**를 요구하는 소비자
        전용이다. 금액이 필요하면 ``conservative_cost_tail_quote`` 를 쓴다 — 두 경로 모두
        생산 분모를 거치므로 같은 물리량이다.
        """
        if not math.isfinite(denominator_quote) or denominator_quote <= 0:
            raise ValueError("denominator_quote must be finite and positive")
        return self.conservative_cost_tail_quote / denominator_quote


__all__ = ["ExecutionFeasibility", "FeasibilityQuality"]
