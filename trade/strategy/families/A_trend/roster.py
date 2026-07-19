"""전략 패밀리 A_trend — 추세 순방향 눌림·지속 (A*)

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
    "A_pullback_swing": StrategySpec(
        strategy_id='A_pullback_swing',
        label='전략A — 순국면 눌림목 스윙',
        engines=frozenset({'FibonacciPullback', 'SupportDipLong', 'TrendPullback', 'VWAPReclaim'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='swing',
        entry_condition=EntryCond(seq_modes=frozenset({'QUEUE_PULLBACK'}), min_rr=1.3),
        priority=60,
    ),
    "A2_cvd_divergence_swing": StrategySpec(
        strategy_id='A2_cvd_divergence_swing',
        label='전략A2 — CVD-가격 다이버전스 추세지속 스윙',
        engines=frozenset({'CVDDivergence'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='swing',
        priority=54,
    ),
    "A3_elliott_wave3_swing": StrategySpec(
        strategy_id='A3_elliott_wave3_swing',
        label='전략A3 — 엘리엇 3파 추세 스윙',
        engines=frozenset({'ElliottWave'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='swing',
        priority=54,
    ),
    "A4_mtf_confluence_swing": StrategySpec(
        strategy_id='A4_mtf_confluence_swing',
        label='전략A4 — 4H/1H 정렬 다중TF 컨플루언스 스윙',
        engines=frozenset({'MTFConfluenceSwing'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='swing',
        priority=54,
    ),
    "A5_htf_day_pullback": StrategySpec(
        strategy_id='A5_htf_day_pullback',
        label='전략A5 — 15m HTF 정렬 눌림목 데이',
        engines=frozenset({'Day15m'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='day',
        priority=52,
    ),
    "A6_breakdown_short_swing": StrategySpec(
        strategy_id='A6_breakdown_short_swing',
        label='전략A6 — 하락 이탈 숏(1h 하락추세 + 15m 데드캣)',
        engines=frozenset({'Breakdown'}),
        regime_condition=RegimeCond(trend_phase_alignment=True),
        trade_style='swing',
        priority=52,
    ),
}

__all__ = ["STRATEGIES"]
