"""Manifest for the C1 topping-reversal weapon."""

from auto_trade.market_data.indicators import wilder_lookback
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
from auto_trade.strategies.breakout.C1_topping_reversal_swing.blueprint import ToppingReversalSwingBlueprint
from auto_trade.strategies.breakout.C1_topping_reversal_swing.detectors import (
    DoubleBottomStructureDetector,
    DoubleTopStructureDetector,
    FallingWedgeStructureDetector,
    HeadShouldersStructureDetector,
    InverseHeadShouldersStructureDetector,
    PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT,
    PATTERN_FORMATION_LOOKBACK_DEFAULT,
    PATTERN_FORMATION_LOOKBACK_SECONDS,
    PRIOR_UPTREND_LOOKBACK_DEFAULT,
    RisingWedgeStructureDetector,
)
from auto_trade.strategies.breakout.C1_topping_reversal_swing.evaluators import (
    INVALIDATION_EVALUATORS,
    TRIGGER_EVALUATORS,
)


SPEC = StrategySpec(
    strategy_id="C1_topping_reversal_swing",
    family_id=FamilyId.BREAKOUT_ACCEPTANCE,
    variant_id="REVERSAL_PATTERN_BREAK",
    evidence_role=EvidenceRole.CONTEXT,
    execution_profile=ExecutionProfile.SWING,
    location_type="STRUCTURE",
    trigger_type="NONE",
    legacy_strategy_id="C1_topping_reversal_swing",
    label="Direction-symmetric reversal chart patterns",
    family=StrategyFamily.STRUCTURE_RECLAIM_FAILED_BREAK,
    variant="reversal_pattern_retest",
    mechanism=(
        "쌍봉·헤드앤숄더·웻지의 넥라인 이탈 후 리테스트는 추세 지속의 실패를 패턴 어휘로 표현한 것이다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="swing",
    detector_ids=(
        "c1_double_top_structure",
        "c1_head_shoulders_structure",
        "c1_rising_wedge_structure",
        "c1_double_bottom_structure",
        "c1_inverse_head_shoulders_structure",
        "c1_falling_wedge_structure",
    ),
    blueprint_id="C1_TOPPING_REVERSAL_SWING_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    supported_sides=frozenset({Side.LONG, Side.SHORT}),
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    field_requirements=(),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            minimum_bars=max(60, wilder_lookback(14) + 1),
            max_close_age_seconds=900.0,
            gap_policy=GapPolicy.REJECT,
            indicator_period_parameters=("pattern_atr_period",),
            trigger_excluded_indicator_parameters=("pattern_atr_period",),
            lookback_parameter="pattern_formation_lookback",
            lookback_seconds=PATTERN_FORMATION_LOOKBACK_SECONDS,
            lookback_offset=15,
        ),
    ),
    parameters={
        "pattern_formation_lookback": float(PATTERN_FORMATION_LOOKBACK_DEFAULT),
        "pattern_pivot_width": 3.0,
        "pattern_atr_period": 14.0,
        "prior_uptrend_lookback": float(PRIOR_UPTREND_LOOKBACK_DEFAULT),
        "prior_trend_min_move_atr": 0.5,
        "prior_directional_step_fraction": 0.60,
        "pattern_neckline_tolerance_atr": 0.05,
        "pattern_anchor_ttl_seconds": 4500.0,
        "pattern_detection_ttl_seconds": 4500.0,
        "pattern_reliability": 0.60,
        # 확정 패턴 strength — detectors.py 하드코드 0.78 승격(N9/N10, 2026-08-16).
        "pattern_strength": 0.78,
        "max_frame_age_seconds": 900.0,
        "c1_double_min_separation": 5.0,
        "c1_double_max_age": 40.0,
        "c1_double_tolerance_atr": 1.0,
        "c1_double_tolerance_fraction": 0.015,
        "c1_head_min_separation": 4.0,
        "c1_head_max_age": 45.0,
        "c1_head_margin_atr": 0.5,
        "c1_shoulder_tolerance_atr": 1.2,
        "c1_shoulder_tolerance_fraction": 0.02,
        "c1_wedge_slope_threshold_atr": 0.03,
        "pattern_apex_max_horizon_bars": float(PATTERN_APEX_MAX_HORIZON_BARS_DEFAULT),
    },
)

WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(
        DoubleTopStructureDetector(),
        HeadShouldersStructureDetector(),
        RisingWedgeStructureDetector(),
        DoubleBottomStructureDetector(),
        InverseHeadShouldersStructureDetector(),
        FallingWedgeStructureDetector(),
    ),
    blueprint=ToppingReversalSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
