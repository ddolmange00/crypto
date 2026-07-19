"""전략 패밀리 Z_extreme — counter-extreme fade (Z*)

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
    "Z_counter_extreme_fade": StrategySpec(
        strategy_id='Z_counter_extreme_fade',
        label='전략Z — counter-extreme fade (정비중: paper −12R, 국면조건 결합 업그레이드 대기)',
        engines=frozenset({'FearGreedExtreme', 'LongShortRatioExtreme', 'MaxPainPin'}),
        regime_condition=RegimeCond(),
        trade_style='scalp',
        state='DISABLED_MAINTENANCE',  # or STRATEGY_DISABLED_MAINTENANCE
        priority=40,
    ),
}

__all__ = ["STRATEGIES"]
