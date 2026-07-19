"""전략 패밀리 C_chart — 차트패턴 천장·하락지속 (C*)

``StrategySpec`` 로스터. 엔진 구현 = ``trade.strategy.engines.*`` (여기 복사 안 함).
병합: ``trade.strategy.families.all_family_strategies`` → ``strategies.STRATEGIES``.
"""
from __future__ import annotations

from trade.strategy.strategies import (
    EntryCond,
    RegimeCond,
    SizingCond,
    StrategySpec,
    STRATEGY_ACTIVE,
    STRATEGY_DISABLED_MAINTENANCE,
)

STRATEGIES: dict[str, StrategySpec] = {
    "C1_topping_reversal_swing": StrategySpec(
        strategy_id='C1_topping_reversal_swing',
        label='전략C1 — 천장 반전 차트패턴 스윙(더블탑·H&S·라이징웨지)',
        engines=frozenset({'DoubleTop', 'HeadAndShoulders', 'RisingWedge'}),
        regime_condition=RegimeCond(),
        trade_style='swing',
    ),
    "C2_bear_continuation_swing": StrategySpec(
        strategy_id='C2_bear_continuation_swing',
        label='전략C2 — 하락 지속 차트패턴 스윙(디센딩 트라이앵글·베어 플래그)',
        engines=frozenset({'BearFlag', 'DescendingTriangle'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='swing',
    ),
}

__all__ = ["STRATEGIES"]
