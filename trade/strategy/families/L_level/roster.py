"""전략 패밀리 L_level — 레벨·갭·빗각·단기 MR (L*)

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
    "L1_fvg_reclaim_day": StrategySpec(
        strategy_id='L1_fvg_reclaim_day',
        label='전략L1 — FVG(공정가치갭) reclaim 데이',
        engines=frozenset({'FVGSignal'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='day',
        priority=48,
    ),
    "L3_trendline_bounce_day": StrategySpec(
        strategy_id='L3_trendline_bounce_day',
        label='전략L3 — 빗각 추세선 터치 반등 데이',
        engines=frozenset({'TrendlineBounce'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='day',
        priority=48,
    ),
    "L2_naked_poc_magnet_scalp": StrategySpec(
        strategy_id='L2_naked_poc_magnet_scalp',
        label='전략L2 — 미터치 POC 자석 회귀 스캘프',
        engines=frozenset({'NakedPOCRevisit'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=46,
    ),
    "L4_scalp3m_mr_scalp": StrategySpec(
        strategy_id='L4_scalp3m_mr_scalp',
        label='전략L4 — 3분 BB/RSI 평균회귀 스캘프',
        engines=frozenset({'Scalp3m'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=44,
    ),
}

__all__ = ["STRATEGIES"]
