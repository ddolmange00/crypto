"""Manifest for the observe-only BM1_momentum_burst_scalp weapon (PASSIVE_OBSERVE)."""

from auto_trade.market_data.indicators import wilder_adx_lookback, wilder_lookback
from auto_trade.market_data.models import TREND_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.breakout.BM1_momentum_burst_scalp.detectors import (
    BM1_M15_HISTORY_DEFAULT,
    BM1_M15_HISTORY_SECONDS,
    BM1_ORIGIN_BARS_DEFAULT,
    BM1_VOLUME_BASELINE_BARS_DEFAULT,
    H1_HISTORY_DEFAULT,
)
from auto_trade.strategies.models import EvidenceGroup
from auto_trade.strategies.spec import (
    CandleRequirement,
    DerivedOrgan,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    GapPolicy,
    OrganRequirement,
    StrategyFamily,
    StrategySpec,
    StrategyState,
)

from .blueprint import MomentumBurstScalpBlueprint
from .detectors import MomentumBurstFlowDetector, MomentumBurstTrendDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="BM1_momentum_burst_scalp",
    family_id=FamilyId.BREAKOUT_ACCEPTANCE,
    variant_id="MOMENTUM_IMPULSE",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SCALP,
    location_type="NONE",
    trigger_type="IMPULSE",
    legacy_strategy_id="BM1_momentum_burst_scalp",
    label="Controlled M15 momentum impulse",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="momentum_burst_flow",
    mechanism=(
        "봉 형상 밴드 안에서 절제된 15m 임펄스는 흐름이 실릴 때 임펄스 방향으로 확장을 이어간다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=("bm1_m15_trend_momentum", "bm1_m15_volume_flow"),
    blueprint_id="BM1_MOMENTUM_BURST_SCALP_V1",
    required_evidence=frozenset(
        {EvidenceGroup.TREND_MOMENTUM, EvidenceGroup.VOLUME_FLOW}
    ),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    allowed_regimes=frozenset({MarketRegime.TREND}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            max(100, wilder_adx_lookback(14), wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="bm1_m15_history",
            lookback_seconds=BM1_M15_HISTORY_SECONDS,
            indicator_period_parameters=("bm1_adx_period", "bm1_atr_period"),
            trigger_excluded_indicator_parameters=("bm1_atr_period",),
        ),
        CandleRequirement(
            Timeframe.H1,
            H1_HISTORY_DEFAULT,
            3600.0,
            GapPolicy.REJECT,
            lookback_parameter="bm1_h1_history",
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("bm1_h1_ema_fast", "bm1_h1_ema_slow"),
        ),
    ),
    parameters={
        "bm1_m15_history": float(BM1_M15_HISTORY_DEFAULT),
        "bm1_h1_history": float(H1_HISTORY_DEFAULT),
        "bm1_h1_ema_fast": 20.0,
        "bm1_h1_ema_slow": 50.0,
        "bm1_macd_fast": 12.0,
        "bm1_macd_slow": 26.0,
        "bm1_macd_signal": 9.0,
        "bm1_stoch_period": 14.0,
        "bm1_stoch_smooth_k": 3.0,
        "bm1_stoch_smooth_d": 3.0,
        "bm1_stoch_low": 20.0,
        "bm1_stoch_high": 80.0,
        "bm1_adx_period": 14.0,
        "bm1_adx_minimum": 20.0,
        "bm1_volume_baseline_bars": float(BM1_VOLUME_BASELINE_BARS_DEFAULT),
        "bm1_rvol_minimum": 2.0,
        "bm1_rvol_maximum": 5.0,
        "bm1_origin_bars": float(BM1_ORIGIN_BARS_DEFAULT),
        "bm1_atr_period": 14.0,
        "bm1_min_trigger_range_atr": 1.0,
        "bm1_max_trigger_range_atr": 3.5,
        "bm1_min_body_ratio": 0.60,
        "bm1_max_counter_wick_ratio": 0.25,
        "bm1_stop_buffer_atr": 0.25,
        "bm1_reliability": 0.60,
        # 검출 strength 형상 — detectors.py 하드코드 0.55/0.25/50.0(추세)·0.55/0.45(플로우)
        # 승격(N9/N10, 2026-08-16). fingerprint 결정론 때문에 _Configuration 에는 넣지 않는다.
        "bm1_trend_strength_base": 0.55,
        "bm1_trend_strength_span": 0.25,
        "bm1_trend_adx_full_scale": 50.0,
        "bm1_flow_strength_base": 0.55,
        "bm1_flow_strength_span": 0.45,
        "bm1_ttl_seconds": 1800.0,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(MomentumBurstTrendDetector(), MomentumBurstFlowDetector()),
    blueprint=MomentumBurstScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
