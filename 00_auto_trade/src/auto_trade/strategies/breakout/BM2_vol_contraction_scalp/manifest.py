"""Manifest for the active BM2_vol_contraction_scalp weapon."""

from auto_trade.market_data.indicators import wilder_lookback
from auto_trade.market_data.models import (
    TREND_FACT_VERSION,
    MarketRegime,
    Timeframe,
)
from auto_trade.strategies.manifest import WeaponManifest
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

from .blueprint import VolatilityContractionScalpBlueprint
from .detectors import (
    BM2_DETECTION_TTL_BARS_DEFAULT,
    BM2_LOOKBACK_BARS_15M_DEFAULT,
    BM2_LOOKBACK_BARS_15M_SECONDS,
    BM2_SQUEEZE_LOOKBACK_DEFAULT,
    BM2_VOLUME_BASELINE_BARS_DEFAULT,
    EMA_FAST_1H_DEFAULT,
    EMA_SLOW_1H_DEFAULT,
    H1_HISTORY_DEFAULT,
    VolatilityContractionFlowDetector,
    VolatilityContractionStructureDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="BM2_vol_contraction_scalp",
    family_id=FamilyId.BREAKOUT_ACCEPTANCE,
    variant_id="SQUEEZE_RELEASE",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SCALP,
    location_type="BAND",
    trigger_type="SQUEEZE_RELEASE",
    legacy_strategy_id="BM2_vol_contraction_scalp",
    label="Bollinger squeeze breakout scalp",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="vol_contraction_flow",
    mechanism=(
        "볼린저 스퀴즈(변동성 수축)가 상위TF 정렬 방향으로 종가 돌파되고 볼륨이 확장되면 변동성 확장 구간이 된다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="scalp",
    detector_ids=("bm2_squeeze_breakout_structure", "bm2_squeeze_volume_expansion"),
    blueprint_id="BM2_VOL_CONTRACTION_SCALP_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}
    ),
    state=StrategyState.ACTIVE,
    # Legacy volatility_contraction.py carries no regime gate; direction is owned
    # by the detector's 1h EMA20/50 alignment. Excluding TREND contradicted the
    # long trigger's EMA20>EMA50 requirement (§3-J latent coupling), so
    # {RANGE, TRANSITION, TREND} is allowed and only UNKNOWN stays fail-closed
    # (session_20260718 slice21 lead call).
    allowed_regimes=frozenset(
        {MarketRegime.RANGE, MarketRegime.TRANSITION, MarketRegime.TREND}
    ),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            max(45, wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="bm2_lookback_bars_15m",
            lookback_seconds=BM2_LOOKBACK_BARS_15M_SECONDS,
            indicator_period_parameters=("bm2_rsi_period", "bm2_atr_period"),
            trigger_excluded_indicator_parameters=("bm2_atr_period",),
        ),
        CandleRequirement(
            Timeframe.H1,
            # EMA50 warm-up window (ema_lookback(50) = 150), not the legacy 52-bar "EMA50 seed"
            # minimum: the EMA organ computes on exactly that window and raises below it.
            H1_HISTORY_DEFAULT,
            3600.0,
            GapPolicy.REJECT,
            lookback_parameter="bm2_h1_history",
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("bm2_ema_fast_1h", "bm2_ema_slow_1h"),
        ),
    ),
    parameters={
        "bm2_lookback_bars_15m": float(BM2_LOOKBACK_BARS_15M_DEFAULT),
        "bm2_bb_period": 20.0,  # legacy _BB_PERIOD (:48)
        "bm2_bb_num_std": 2.0,  # legacy _BB_STD_MULT (:49)
        "bm2_squeeze_lookback": float(BM2_SQUEEZE_LOOKBACK_DEFAULT),  # legacy _bb_squeeze lookback (:82)
        "bm2_squeeze_ratio": 0.55,  # legacy _SQUEEZE_RATIO (:51)
        "bm2_volume_baseline_bars": float(BM2_VOLUME_BASELINE_BARS_DEFAULT),  # legacy _avg_volume period (:103)
        "bm2_volume_mult": 1.5,  # legacy _VOL_MULT (:52)
        "bm2_rsi_period": 14.0,  # legacy calc_rsi(closes, 14) (:147)
        "bm2_rsi_long_max": 78.0,  # legacy _RSI_LONG_MAX (:53)
        "bm2_rsi_short_min": 22.0,  # legacy _RSI_SHORT_MIN (:54)
        "bm2_ema_fast_1h": float(EMA_FAST_1H_DEFAULT),  # legacy ema_series(closes_1h, 20) (:151)
        "bm2_ema_slow_1h": float(EMA_SLOW_1H_DEFAULT),  # legacy ema_series(closes_1h, 50) (:152)
        "bm2_h1_history": float(H1_HISTORY_DEFAULT),  # = ema_lookback(slow EMA)
        "bm2_atr_period": 14.0,  # legacy wilder_atr(..., 14) (:156)
        # legacy per-symbol dict (:41-46) collapses to the missing-symbol default
        # 1.5; per-symbol divergence is calibration, not expressible as str->float.
        "bm2_atr_sl_mult": 1.5,
        "bm2_detection_ttl_bars": float(BM2_DETECTION_TTL_BARS_DEFAULT),
        "bm2_structure_reliability": 0.60,
        "bm2_flow_reliability": 0.62,
        # 검출 strength 형상 — detectors.py 하드코드 0.55/0.20/0.10(구조)·0.55/0.45(플로우)
        # 승격(N9/N10, 2026-08-16). fingerprint 결정론 때문에 _Config 에는 넣지 않는다.
        "bm2_structure_strength_base": 0.55,
        "bm2_structure_squeeze_weight": 0.20,
        "bm2_structure_excursion_weight": 0.10,
        "bm2_flow_strength_base": 0.55,
        "bm2_flow_strength_span": 0.45,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(
        VolatilityContractionStructureDetector(),
        VolatilityContractionFlowDetector(),
    ),
    blueprint=VolatilityContractionScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
