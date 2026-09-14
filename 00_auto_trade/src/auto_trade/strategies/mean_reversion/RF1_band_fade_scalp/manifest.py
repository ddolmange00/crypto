"""Manifest for the observe-only RF1_band_fade_scalp weapon (PASSIVE_OBSERVE)."""

from auto_trade.market_data.indicators import wilder_adx_lookback
from auto_trade.market_data.models import TREND_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
from auto_trade.strategies.primitives import ema_lookback
from auto_trade.strategies.spec import (
    CandleRequirement,
    DerivedOrgan,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    GapPolicy,
    OrganCutoffPolicy,
    OrganRequirement,
    StrategyFamily,
    StrategySpec,
    StrategyState,
)

from .blueprint import BandFadeReversionBlueprint
from .detectors import (
    DETECTION_TTL_BARS,
    KeltnerRsiBandReentryDetector,
    RF1_LOOKBACK_BARS_DEFAULT,
    RF1_LOOKBACK_BARS_SECONDS,
    VwapSigmaBandReversionDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# The Keltner middle is an EMA warmed over exactly ``ema_lookback(period)`` bars
# (strategy/primitives.py:94) and raises below that; +1 because the trigger bar is excluded from
# the band input. This exceeds ``rf1_lookback_bars`` (the analysis window every other indicator
# keeps), so it — not the lookback dial — sizes the declared M15 requirement.
_KELTNER_PERIOD = 20
_KELTNER_EMA_BARS = ema_lookback(_KELTNER_PERIOD) + 1
_M15_REQUIRED_BARS = max(_KELTNER_EMA_BARS, wilder_adx_lookback(14) + 1)

SPEC = StrategySpec(
    strategy_id="RF1_band_fade_scalp",
    family_id=FamilyId.VALUE_REVERSION,
    variant_id="KELTNER_VWAP",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SCALP,
    location_type="BAND",
    trigger_type="BAND_REENTRY",
    legacy_strategy_id="RF1_band_fade_scalp",
    label="Range band-fade scalp (Keltner/RSI re-entry + VWAP sigma reversion)",
    family=StrategyFamily.STRUCTURE_RECLAIM_FAILED_BREAK,
    variant="keltner_vwap_band_fade",
    mechanism=(
        "켈트너/VWAP ±2σ 밴드 밖 확장이 소진되어 밴드 안으로 재진입하면 그 확장은 실패이고 기준가로 회귀한다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=(
        "rf1_keltner_rsi_band_reentry",
        "rf1_vwap_sigma_band_reversion",
    ),
    blueprint_id="RF1_BAND_FADE_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    allowed_regimes=frozenset({MarketRegime.RANGE}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            _M15_REQUIRED_BARS,
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=(
                "rf1_keltner_atr_period",
                "rf1_rsi_period",
                "rf1_vwap_adx_period",
                "rf1_vwap_atr_period",
            ),
            trigger_excluded_indicator_parameters=(
                "rf1_keltner_atr_period",
                "rf1_rsi_period",
                "rf1_vwap_adx_period",
                "rf1_vwap_atr_period",
            ),
            lookback_parameter="rf1_lookback_bars",
            lookback_seconds=RF1_LOOKBACK_BARS_SECONDS,
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.M15,
            frozenset(),
            TREND_FACT_VERSION,
            cutoff_policy=OrganCutoffPolicy.PRIOR_PREFIX,
            ema_period_parameters=("rf1_keltner_period",),
        ),
    ),
    parameters={
        "rf1_lookback_bars": float(RF1_LOOKBACK_BARS_DEFAULT),
        "rf1_keltner_period": float(_KELTNER_PERIOD),
        "rf1_keltner_atr_period": 14.0,
        "rf1_keltner_multiplier": 2.0,
        "rf1_rsi_period": 14.0,
        "rf1_rsi_low": 30.0,
        "rf1_rsi_high": 70.0,
        "rf1_keltner_stop_buffer_atr": 1.0,
        "rf1_keltner_reliability": 0.55,
        # RSI 중앙선 문턱 + strength 형상 + 검출 수명(봉) — detectors.py 하드코드 50.0·
        # 0.50/0.15(켈트너·VWAP 공통 shape)·DETECTION_TTL_BARS 승격(N9/N10, 2026-08-16).
        # fingerprint 되는 config 딕트에는 넣지 않는다(앵커 식별자 결정론).
        "rf1_rsi_midline": 50.0,
        "rf1_keltner_strength_base": 0.50,
        "rf1_keltner_strength_span": 0.15,
        "rf1_detection_ttl_bars": float(DETECTION_TTL_BARS),
        "rf1_vwap_deviations": 2.0,
        "rf1_vwap_adx_period": 14.0,
        "rf1_vwap_adx_max": 20.0,
        "rf1_vwap_min_band_half_pct": 0.0015,
        "rf1_vwap_climax_mult": 2.0,
        "rf1_vwap_vol_avg_period": 20.0,
        "rf1_vwap_atr_period": 14.0,
        "rf1_vwap_stop_buffer_atr": 0.5,
        "rf1_vwap_reliability": 0.55,
        "rf1_vwap_strength_base": 0.50,
        "rf1_vwap_strength_span": 0.15,
        "max_frame_age_seconds": 180.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(KeltnerRsiBandReentryDetector(), VwapSigmaBandReversionDetector()),
    blueprint=BandFadeReversionBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
