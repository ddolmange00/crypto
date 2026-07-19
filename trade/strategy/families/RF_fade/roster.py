"""전략 패밀리 RF_fade — fade·평균회귀·괴리 (RF*)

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
    "RF1_band_fade_scalp": StrategySpec(
        strategy_id='RF1_band_fade_scalp',
        label='전략RF1 — Keltner/VWAP 밴드 평균회귀 fade 스캘프',
        engines=frozenset({'KeltnerRSI', 'VWAPBandReversion'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=45,
    ),
    "RF2_basis_cvd_fade_scalp": StrategySpec(
        strategy_id='RF2_basis_cvd_fade_scalp',
        label='전략RF2 — 베이시스/현물-선물 CVD 괴리 fade 스캘프',
        engines=frozenset({'BasisExtremeFade', 'SpotPerpCVD'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=45,
    ),
    "RF3_crowd_fade_scalp": StrategySpec(
        strategy_id='RF3_crowd_fade_scalp',
        label='전략RF3 — 군중·스마트머니 괴리 fade 스캘프',
        engines=frozenset({'CrowdFade'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=43,
    ),
    "RF4_funding_fade_scalp": StrategySpec(
        strategy_id='RF4_funding_fade_scalp',
        label='전략RF4 — 극단 펀딩 역추세 fade 스캘프',
        engines=frozenset({'FundingContrarian'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=43,
    ),
    "RF5_micro_fade_scalp": StrategySpec(
        strategy_id='RF5_micro_fade_scalp',
        label='전략RF5 — Tier1 마이크로구조(펀딩 클리프·OBI) 극단 fade 스캘프',
        engines=frozenset({'Tier1FundingCliff', 'Tier1OBIExtreme'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=43,
    ),
    "RF6_lsr_flat_funding_scalp": StrategySpec(
        strategy_id='RF6_lsr_flat_funding_scalp',
        label='전략RF6 — 롱숏비율 극단 + 펀딩 flat 포켓 fade 스캘프',
        engines=frozenset({'LongShortRatioFlatFunding'}),
        regime_condition=RegimeCond(vol_states=frozenset({'calm', 'normal'})),
        trade_style='scalp',
        priority=43,
    ),
}

__all__ = ["STRATEGIES"]
