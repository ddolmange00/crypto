"""전략 패밀리 SW_second_entry — 2차 진입 (SW*)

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
    "SW1_albrooks_2nd_entry_day": StrategySpec(
        strategy_id='SW1_albrooks_2nd_entry_day',
        label='전략SW1 — AlBrooks 2차 진입(손절 후 재진입)',
        engines=frozenset({'AlBrooks2ndEntry'}),
        regime_condition=RegimeCond(),
        trade_style='day',
        priority=47,
    ),
}

__all__ = ["STRATEGIES"]
