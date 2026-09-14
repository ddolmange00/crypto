"""Manifest for the observe-only L3_trendline_bounce_day weapon (PASSIVE_OBSERVE)."""

from auto_trade.market_data.indicators import wilder_lookback
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup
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

from .blueprint import TrendlineBounceDayBlueprint
from .detectors import (
    TRENDLINE_LOOKBACK_DEFAULT,
    TRENDLINE_LOOKBACK_SECONDS,
    TRENDLINE_VOLUME_LOOKBACK_DEFAULT,
    TrendlineBounceDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L3_trendline_bounce_day",
    family_id=FamilyId.TREND_RESUME,
    variant_id="TRENDLINE_RETEST",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.DAY,
    location_type="TRENDLINE",
    trigger_type="CLOSE_RECLAIM",
    legacy_strategy_id="L3_trendline_bounce_day",
    label="Projected trendline bounce and retest",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="trendline_bounce",
    mechanism=(
        "투영 추세선 밴드에서 거부되고 볼륨이 받쳐 주면 그 추세선이 정의한 방향의 이동이 재개된다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="day",
    detector_ids=("trendline_bounce_structure",),
    blueprint_id="L3_TRENDLINE_BOUNCE_DAY_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    # 관측 전용 강등(2026-09-05 2렌즈 무기 감사): 활성 유지 근거 미확보 — 표본 축적 후 재판정.
    # 탐지·원장은 계속 남긴다(C8).
    state=StrategyState.PASSIVE_OBSERVE,
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            max(30, wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("trendline_atr_period",),
            trigger_excluded_indicator_parameters=("trendline_atr_period",),
            lookback_parameter="trendline_lookback",
            lookback_seconds=TRENDLINE_LOOKBACK_SECONDS,
            lookback_offset=1,
        ),
    ),
    parameters={
        "trendline_lookback": float(TRENDLINE_LOOKBACK_DEFAULT),
        "trendline_atr_period": 14.0,
        "trendline_swing_width": 3.0,
        "trendline_minimum_touches": 3.0,
        "trendline_slope_steps": 41.0,
        "trendline_fit_tolerance_atr": 0.5,
        "trendline_touch_tolerance_atr": 0.1,
        "trendline_reclaim_margin_atr": 0.25,
        "trendline_volume_lookback": float(TRENDLINE_VOLUME_LOOKBACK_DEFAULT),
        "trendline_volume_ratio": 1.2,
        "trendline_reliability": 0.60,
        # 검출 품질 형상 — detectors.py 하드코드 0.45/0.08/5/0.15/2.0 승격(N9/N10, 2026-08-16).
        "trendline_quality_base": 0.45,
        "trendline_quality_touch_weight": 0.08,
        "trendline_quality_touch_cap": 5.0,
        "trendline_quality_volume_weight": 0.15,
        "trendline_quality_volume_full_scale": 2.0,
        "trendline_anchor_expiry_seconds": 14400.0,
        "trendline_detection_ttl_seconds": 1800.0,
        # 도면 트리거 대기(1봉=900s) — 종전 blueprint 하드코드를 SPEC 소유로 승격(N9/N10,
        # 2026-08-16). 레거시 값 그대로이며 blueprint 생성자로 주입된다.
        "trendline_entry_trigger_wait_seconds": 900.0,
        "trendline_ladder_add_wait_seconds": 900.0,
        "max_frame_age_seconds": 900.0,
    },
)


def _build_blueprint(spec: StrategySpec) -> TrendlineBounceDayBlueprint:
    values = (
        spec.parameters["trendline_entry_trigger_wait_seconds"],
        spec.parameters["trendline_ladder_add_wait_seconds"],
    )
    if any(not float(value).is_integer() for value in values):
        raise ValueError("trendline trigger wait seconds must be whole seconds")
    return TrendlineBounceDayBlueprint(
        entry_trigger_wait_seconds=int(values[0]),
        ladder_add_wait_seconds=int(values[1]),
    )


WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(TrendlineBounceDetector(),),
    blueprint=_build_blueprint(SPEC),
    blueprint_factory=_build_blueprint,
    construction_bound_parameters=frozenset(
        {"trendline_entry_trigger_wait_seconds", "trendline_ladder_add_wait_seconds"}
    ),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
