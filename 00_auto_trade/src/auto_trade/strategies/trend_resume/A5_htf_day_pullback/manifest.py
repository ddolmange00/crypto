"""Manifest for the active A5_htf_day_pullback weapon."""

from auto_trade.market_data.indicators import wilder_lookback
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

from .blueprint import HtfDayPullbackBlueprint
from .detectors import (
    DETECTION_TTL_BARS,
    LOOKBACK_15M_BARS,
    LOOKBACK_15M_SECONDS,
    HtfDayPullbackStructureDetector,
    HtfTrendAlignmentDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# EMA warm-up windows (strategy/primitives.py:94). The organ computes an EMA on exactly
# ``ema_lookback(period)`` observations and raises below that, so both declared windows are
# derived from the helper instead of from the legacy period-length minimums — those made the
# "EMA20/EMA50" plain SMAs whose value moved with the fetched depth. The 15m window carries the
# +1 for the trigger bar its EMA input excludes; the 15m lookback dial (the ATR/geometry window)
# stays at the legacy 30.
_EMA_FAST_15M = 20
_EMA_FAST_1H = 20
_EMA_SLOW_1H = 50
_M15_EMA_BARS = ema_lookback(_EMA_FAST_15M) + 1
_M15_REQUIRED_BARS = max(_M15_EMA_BARS, wilder_lookback(14) + 1)
_H1_EMA_BARS = ema_lookback(_EMA_SLOW_1H)

SPEC = StrategySpec(
    strategy_id="A5_htf_day_pullback",
    family_id=FamilyId.TREND_RESUME,
    variant_id="EMA_PULLBACK_BREAK",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.DAY,
    location_type="EMA20",
    trigger_type="PREVIOUS_BAR_BREAK",
    legacy_strategy_id="A5_htf_day_pullback",
    label="HTF-aligned 15m pullback continuation (day)",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="htf_day_pullback",
    mechanism=(
        "1h EMA20/50 이 정렬된 추세에서 15m EMA20 되돌림이 끝나는 종가 돌파는 상위TF 방향의 지속 구간이다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="day",
    detector_ids=("a5_pullback_breakout_structure", "a5_htf_trend_alignment"),
    blueprint_id="A5_HTF_DAY_PULLBACK_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.TREND_MOMENTUM}
    ),
    state=StrategyState.ACTIVE,
    # Legacy day_15m_signal.py carries no regime gate; {TREND, TRANSITION} maps
    # its 1h EMA trend-alignment premise (session_20260718 slice21 lead call).
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            _M15_REQUIRED_BARS,
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="a5_lookback_bars_15m",
            indicator_period_parameters=("a5_atr_period",),
            trigger_excluded_indicator_parameters=("a5_atr_period",),
            lookback_seconds=LOOKBACK_15M_SECONDS,
        ),
        CandleRequirement(
            Timeframe.H1,
            _H1_EMA_BARS,  # was legacy _MIN_BARS_1H 50 (day_15m_signal.py:53)
            3600.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("a5_atr_period_1h",),
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.M15,
            frozenset(),
            TREND_FACT_VERSION,
            cutoff_policy=OrganCutoffPolicy.PRIOR_PREFIX,
            ema_period_parameters=("a5_ema_fast_15m",),
        ),
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("a5_ema_fast_1h", "a5_ema_slow_1h"),
        ),
    ),
    parameters={
        # ATR/geometry window (legacy _MIN_BARS_15M :52) — detectors 의 시간 선언에서 파생(= 30봉).
        "a5_lookback_bars_15m": float(LOOKBACK_15M_BARS),
        "a5_ema_fast_15m": float(_EMA_FAST_15M),  # legacy _EMA_FAST_15M (:49)
        "a5_atr_period": 14.0,  # legacy _ATR_PERIOD (:46)
        # WPN-1: replaces the legacy fixed 1.00% band (_DEFAULT_PULLBACK_TOL, :44). That
        # constant is a record of what legacy did, not a justification: 1% of price is
        # 2~4x a 15m ATR14, so the "did it retrace to the mean" test admitted 98.1% of
        # break bars (2026-07-27 replay, 1500 bars x 6 core symbols). 0.5 ATR is the
        # measured median retrace distance at a break bar, i.e. the Raschke/Brooks
        # "average touch" meaning, and admits 48.4%.
        "a5_pullback_tolerance_atr": 0.5,
        "a5_atr_stop_buffer": 0.5,  # legacy _ATR_SL_BUFFER (:47)
        "a5_detection_ttl_bars": float(DETECTION_TTL_BARS),
        "a5_structure_reliability": 0.62,
        # 검출 strength 형상 — detectors.py 하드코드 0.55/0.20 승격(N9/N10, 2026-08-16).
        "a5_structure_strength_base": 0.55,
        "a5_structure_strength_span": 0.20,
        "a5_ema_fast_1h": float(_EMA_FAST_1H),  # legacy _EMA_FAST_1H (:50)
        "a5_ema_slow_1h": float(_EMA_SLOW_1H),  # legacy _EMA_SLOW_1H (:51)
        "a5_atr_period_1h": 14.0,  # WPN-1 trend-strength unit (matches the 15m ATR period)
        # WPN-1 trend-strength floor in 1h ATR units. Legacy had no such gate — the EMA
        # ordering alone was "trend". Live A5 firings had a median gap of 0.35 ATR.
        "a5_htf_min_separation_atr": 1.0,
        "a5_trend_reliability": 0.72,
        # 추세 strength 형상 — detectors.py 하드코드 0.55/0.30/0.04 승격(N9/N10, 2026-08-16).
        "a5_trend_strength_base": 0.55,
        "a5_trend_strength_span": 0.30,
        "a5_trend_separation_full_scale": 0.04,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(HtfDayPullbackStructureDetector(), HtfTrendAlignmentDetector()),
    blueprint=HtfDayPullbackBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
