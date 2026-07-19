"""전략 패밀리 R_research — 레인지·탐사·GEX (R*)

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
    "R_range_scalp": StrategySpec(
        strategy_id='R_range_scalp',
        label='전략R_range — 레인지 fade family 복합 번들(scalp)',
        engines=frozenset({'RangeBundle'}),
        regime_condition=RegimeCond(),
        trade_style='scalp',
        priority=45,
    ),
    "R_gex_reversal_scalp": StrategySpec(
        strategy_id='R_gex_reversal_scalp',
        label='전략R_gex — 딜러 GEX 만기 반전 fade(scout 측정)',
        engines=frozenset({'GEXReversal'}),
        regime_condition=RegimeCond(),
        trade_style='scalp',
        sizing_policy=SizingCond(grade_curve='scout_only'),
        priority=42,
    ),
    "R_research": StrategySpec(
        strategy_id='R_research',
        label='전략R — 탐사(무소속 신호 흡수, R-fire)',
        engines=frozenset(),  # catchall
        regime_condition=RegimeCond(),
        trade_style='scalp',
        sizing_policy=SizingCond(grade_curve='scout_only', max_concurrent=1),
        priority=10,
        is_catchall=True,
    ),
}

__all__ = ["STRATEGIES"]
