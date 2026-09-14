"""Manifest for the C2 direction-symmetric continuation weapon."""

from auto_trade.market_data.indicators import wilder_adx_lookback
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup, Side
from auto_trade.strategies.spec import (
    CandleRequirement,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    GapPolicy,
    StrategyFamily,
    StrategySpec,
    StrategyState,
)
from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.blueprint import BearContinuationSwingBlueprint
from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.detectors import (
    AscendingTriangleStructureDetector,
    BearFlagStructureDetector,
    BullFlagStructureDetector,
    C2_FLAG_BARS_DEFAULT,
    C2_FLAG_POLE_BARS_DEFAULT,
    DescendingTriangleStructureDetector,
    PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT,
    PATTERN_FORMATION_LOOKBACK_DEFAULT,
    PATTERN_FORMATION_LOOKBACK_SECONDS,
    PRIOR_DOWNTREND_LOOKBACK_DEFAULT,
)
from auto_trade.strategies.trend_resume.C2_bear_continuation_swing.evaluators import (
    INVALIDATION_EVALUATORS,
    TRIGGER_EVALUATORS,
)


SPEC = StrategySpec(
    strategy_id="C2_bear_continuation_swing",
    family_id=FamilyId.TREND_RESUME,
    variant_id="CONTINUATION_PATTERN",
    evidence_role=EvidenceRole.CONTEXT,
    execution_profile=ExecutionProfile.SWING,
    location_type="STRUCTURE",
    trigger_type="NONE",
    legacy_strategy_id="C2_bear_continuation_swing",
    label="Direction-symmetric continuation chart patterns",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="continuation_pattern_retest",
    mechanism=(
        "플래그·삼각수렴 같은 지속 패턴의 이탈 후 리테스트는 직전 추세의 재개를 패턴 어휘로 표현한 것이다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="swing",
    detector_ids=(
        "c2_bear_flag_structure",
        "c2_descending_triangle_structure",
        "c2_bull_flag_structure",
        "c2_ascending_triangle_structure",
    ),
    blueprint_id="C2_BEAR_CONTINUATION_SWING_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    supported_sides=frozenset({Side.LONG, Side.SHORT}),
    allowed_regimes=frozenset({MarketRegime.TREND}),
    field_requirements=(),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            minimum_bars=max(55, wilder_adx_lookback(14) + 1),
            max_close_age_seconds=900.0,
            gap_policy=GapPolicy.REJECT,
            indicator_period_parameters=("pattern_atr_period", "c2_adx_period"),
            trigger_excluded_indicator_parameters=("pattern_atr_period", "c2_adx_period"),
            lookback_parameter="pattern_formation_lookback",
            lookback_seconds=PATTERN_FORMATION_LOOKBACK_SECONDS,
            lookback_offset=10,
        ),
    ),
    parameters={
        "pattern_formation_lookback": float(PATTERN_FORMATION_LOOKBACK_DEFAULT),
        "pattern_pivot_width": 3.0,
        "pattern_atr_period": 14.0,
        "c2_adx_period": 14.0,
        "c2_adx_min": 20.0,
        "prior_downtrend_lookback": float(PRIOR_DOWNTREND_LOOKBACK_DEFAULT),
        "prior_trend_min_move_atr": 0.5,
        "prior_directional_step_fraction": 0.60,
        "pattern_neckline_tolerance_atr": 0.05,
        "pattern_anchor_ttl_seconds": 4500.0,
        "pattern_detection_ttl_seconds": 4500.0,
        "pattern_reliability": 0.60,
        # 확정 패턴 strength — detectors.py 하드코드 0.78 승격(N9/N10, 2026-08-16).
        "pattern_strength": 0.78,
        "max_frame_age_seconds": 900.0,
        "c2_flag_pole_bars": float(C2_FLAG_POLE_BARS_DEFAULT),
        "c2_flag_bars": float(C2_FLAG_BARS_DEFAULT),
        "c2_flag_pole_min_atr": 2.5,
        "c2_flag_max_range_atr": 1.5,
        "c2_flag_parallel_tolerance_atr": 0.10,
        "c2_triangle_support_slope_atr": 0.05,
        "c2_triangle_resistance_slope_atr": 0.05,
        "c2_triangle_low_tolerance_atr": 0.20,
        "pattern_apex_max_horizon_bars": float(PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT),
    },
)

WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(
        BearFlagStructureDetector(),
        DescendingTriangleStructureDetector(),
        BullFlagStructureDetector(),
        AscendingTriangleStructureDetector(),
    ),
    blueprint=BearContinuationSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
