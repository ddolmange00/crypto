"""Manifest for the observe-only BM3_day5m_transition_day weapon (PASSIVE_OBSERVE)."""

from auto_trade.market_data.models import TREND_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
from auto_trade.strategies.pattern_primitives import supertrend_lookback, wilder_lookback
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

from .blueprint import Day5mTransitionBlueprint
from .detectors import (
    BM3_DETECTION_TTL_BARS_DEFAULT,
    BM3_LOOKBACK_BARS_5M_DEFAULT,
    BM3_LOOKBACK_BARS_5M_SECONDS,
    EMA_FAST_1H_DEFAULT,
    EMA_SLOW_1H_DEFAULT,
    H1_HISTORY_DEFAULT,
    SupertrendFlipStructureDetector,
    SupertrendFlipVolumeDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="BM3_day5m_transition_day",
    family_id=FamilyId.BREAKOUT_ACCEPTANCE,
    variant_id="REGIME_TRANSITION",
    evidence_role=EvidenceRole.CONTEXT,
    execution_profile=ExecutionProfile.DAY,
    location_type="NONE",
    trigger_type="NONE",
    legacy_strategy_id="BM3_day5m_transition_day",
    label="5m Supertrend transition (day)",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="supertrend_flip_flow",
    mechanism=(
        "5m 슈퍼트렌드 전환이 1h EMA 정렬과 볼륨 확장을 동반하면 그 방향으로 새 확장 구간이 열린다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="day",
    detector_ids=("bm3_supertrend_flip_structure", "bm3_flip_volume_expansion"),
    blueprint_id="BM3_DAY5M_TRANSITION_DAY_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}
    ),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    # Legacy day_5m_signal.py carries no regime gate; the chop gate suppresses
    # flat-EMA (RANGE-like) 1h states, so {TREND, TRANSITION} maps its Supertrend
    # trend-flip premise and RANGE/UNKNOWN stay fail-closed (session_20260718 s21).
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        # First-class M5 requirement (first weapon to consume 5m): a missing 5m
        # series is fail-closed (no legacy 15m silent fallback). Supply is wired —
        # _derive_fetch_limits unions active candle_requirements (app/scan.py) and
        # replay serves 5m via DEFAULT_KLINE_INTERVALS. (Stale "Stage 3" wording
        # removed 2026-08-16.)
        CandleRequirement(
            Timeframe.M5,
            # BM3's detector needs ST10/prior ATR10; every materialized scenario also
            # captures an ATR14 birth charter from this same M5 judgment window.
            max(
                40,
                supertrend_lookback(10),
                wilder_lookback(10) + 1,
                wilder_lookback(14),
            ),
            300.0,
            GapPolicy.REJECT,
            lookback_parameter="bm3_lookback_bars_5m",
            lookback_seconds=BM3_LOOKBACK_BARS_5M_SECONDS,
            indicator_period_parameters=("bm3_st_period",),
            trigger_excluded_indicator_parameters=("bm3_st_period",),
        ),
        CandleRequirement(
            Timeframe.H1,
            # EMA50 warm-up window (ema_lookback(50) = 150) + chop ATR14 (legacy _common.py):
            # the EMA organ computes on exactly that window and raises below it, so the legacy
            # 52-bar seed minimum no longer supplies a usable EMA50.
            H1_HISTORY_DEFAULT,
            3600.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("bm3_chop_atr_period",),
            lookback_parameter="bm3_h1_history",
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("bm3_ema_fast_1h", "bm3_ema_slow_1h"),
        ),
    ),
    parameters={
        "bm3_lookback_bars_5m": float(BM3_LOOKBACK_BARS_5M_DEFAULT),
        "bm3_st_period": 10.0,  # legacy _DEFAULT_ST_PERIOD (day_5m_signal.py:51)
        "bm3_st_mult": 3.0,  # legacy _DEFAULT_ST_MULT (:52)
        "bm3_vol_period": 10.0,  # legacy _VOL_LOOKBACK (:55)
        "bm3_vol_mult": 1.2,  # legacy _DEFAULT_VOL_MULT (:53)
        "bm3_ema_fast_1h": float(EMA_FAST_1H_DEFAULT),  # legacy _HTF_EMA_FAST (_common.py:73)
        "bm3_ema_slow_1h": float(EMA_SLOW_1H_DEFAULT),  # legacy _HTF_EMA_SLOW (_common.py:74)
        "bm3_h1_history": float(H1_HISTORY_DEFAULT),  # = ema_lookback(slow EMA)
        "bm3_chop_atr_period": 14.0,  # legacy htf_chop atr_period (_common.py:116)
        "bm3_chop_min_sep_atr": 0.5,  # legacy htf_chop min_sep_atr (_common.py:113)
        "bm3_detection_ttl_bars": float(BM3_DETECTION_TTL_BARS_DEFAULT),
        "bm3_structure_reliability": 0.60,
        "bm3_flow_reliability": 0.62,
        # 검출 strength 형상 + 레거시 SL 버퍼 — detectors.py 하드코드 0.55/0.20·0.55/0.45·0.5
        # 승격(N9/N10, 2026-08-16). fingerprint 결정론 때문에 _Config 에는 넣지 않는다.
        "bm3_structure_strength_base": 0.55,
        "bm3_structure_strength_span": 0.20,
        "bm3_flow_strength_base": 0.55,
        "bm3_flow_strength_span": 0.45,
        "bm3_stop_buffer_atr": 0.5,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(
        SupertrendFlipStructureDetector(),
        SupertrendFlipVolumeDetector(),
    ),
    blueprint=Day5mTransitionBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
