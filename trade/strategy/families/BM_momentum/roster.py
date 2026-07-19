"""전략 패밀리 BM_momentum — 모멘텀·변동성·플로우 (BM*)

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
    "BM1_momentum_burst_scalp": StrategySpec(
        strategy_id='BM1_momentum_burst_scalp',
        label='전략BM1 — MACD/Stoch/거래량 모멘텀 버스트 스캘프',
        engines=frozenset({'MomentumBurst'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='scalp',
    ),
    "BM2_vol_contraction_scalp": StrategySpec(
        strategy_id='BM2_vol_contraction_scalp',
        label='전략BM2 — 변동성 수축→확장 돌파 스캘프',
        engines=frozenset({'VolatilityContraction'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
    ),
    "BM3_day5m_transition_day": StrategySpec(
        strategy_id='BM3_day5m_transition_day',
        label='전략BM3 — 5분 Supertrend 추세전환 데이',
        engines=frozenset({'Day5m'}),
        regime_condition=RegimeCond(vol_states=frozenset({'elevated', 'normal'})),
        trade_style='day',
    ),
    "BM4_funding_flow_scalp": StrategySpec(
        strategy_id='BM4_funding_flow_scalp',
        label='전략BM4 — 중립 펀딩 + OI 확장 돌파 스캘프',
        engines=frozenset({'FundingFlow'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='scalp',
        priority=48,
    ),
    "BM5_crowded_squeeze_scalp": StrategySpec(
        strategy_id='BM5_crowded_squeeze_scalp',
        label='전략BM5 — 군중 쏠림 + 스퀴즈 돌파 스캘프',
        engines=frozenset({'CrowdedSqueeze'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=48,
    ),
    "BM6_liquidity_gap_scalp": StrategySpec(
        strategy_id='BM6_liquidity_gap_scalp',
        label='전략BM6 — 유동성 갭 회귀/돌파 스캘프',
        engines=frozenset({'LiquidityGap'}),
        regime_condition=RegimeCond(vol_states=frozenset({'elevated', 'normal'})),
        trade_style='scalp',
        priority=46,
    ),
    "BM7_1m_momentum_scalp": StrategySpec(
        strategy_id='BM7_1m_momentum_scalp',
        label='전략BM7 — 1분 EMA/Stoch + ALMA 모멘텀 스캘프',
        engines=frozenset({'Scalp1m', 'Scalp1mAlma'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='scalp',
        priority=46,
    ),
}

__all__ = ["STRATEGIES"]
