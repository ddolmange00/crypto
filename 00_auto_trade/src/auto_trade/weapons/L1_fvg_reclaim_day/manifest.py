"""Manifest for the active L1_fvg_reclaim_day weapon."""

from auto_trade.observe.indicators import wilder_lookback
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import (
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

from .blueprint import FVGReclaimDayBlueprint
from .detectors import (
    FVGReclaimDetector,
    FVG_LOOKBACK_DEFAULT,
    FVG_LOOKBACK_SECONDS,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L1_fvg_reclaim_day",
    family_id=FamilyId.FAILED_AUCTION_RECLAIM,
    variant_id="FVG_RECLAIM",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.DAY,
    location_type="FVG_EDGE",
    trigger_type="SWEEP_RECLAIM",
    legacy_strategy_id="L1_fvg_reclaim_day",
    label="Closed-candle FVG reclaim",
    family=StrategyFamily.STRUCTURE_RECLAIM_FAILED_BREAK,
    variant="fvg_reclaim",
    mechanism=(
        "미소진 FVG 를 이탈했다가 종가로 되찾으면 그 이탈이 실패였다는 뜻이고 가격은 되찾은 쪽으로 회귀한다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="day",
    detector_ids=("fvg_reclaim_structure",),
    blueprint_id="L1_FVG_RECLAIM_DAY_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    state=StrategyState.ACTIVE,
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            max(7, wilder_lookback(14)),
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="fvg_lookback",
            lookback_seconds=FVG_LOOKBACK_SECONDS,
            lookback_offset=4,
        ),
    ),
    parameters={
        "fvg_lookback": float(FVG_LOOKBACK_DEFAULT),
        "fvg_reliability": 0.72,
        # 검출 품질 형상 — detectors.py 하드코드 0.45/0.30/0.25 승격(N9/N10, 2026-08-16).
        "fvg_quality_base": 0.45,
        "fvg_quality_gap_share_weight": 0.30,
        "fvg_quality_reclaim_depth_weight": 0.25,
        "fvg_anchor_expiry_seconds": 14400.0,
        # 도면 트리거 대기(1봉=900s) — 종전 blueprint 하드코드를 SPEC 소유로 승격(N9/N10,
        # 2026-08-16). 레거시 값 그대로이며 blueprint 생성자로 주입된다.
        "fvg_entry_trigger_wait_seconds": 900.0,
        "fvg_ladder_add_wait_seconds": 900.0,
        "max_frame_age_seconds": 900.0,
    },
)


def _build_blueprint(spec: StrategySpec) -> FVGReclaimDayBlueprint:
    values = (
        spec.parameters["fvg_entry_trigger_wait_seconds"],
        spec.parameters["fvg_ladder_add_wait_seconds"],
    )
    if any(not float(value).is_integer() for value in values):
        raise ValueError("FVG trigger wait seconds must be whole seconds")
    return FVGReclaimDayBlueprint(
        entry_trigger_wait_seconds=int(values[0]),
        ladder_add_wait_seconds=int(values[1]),
    )


WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(FVGReclaimDetector(),),
    blueprint=_build_blueprint(SPEC),
    blueprint_factory=_build_blueprint,
    construction_bound_parameters=frozenset(
        {"fvg_entry_trigger_wait_seconds", "fvg_ladder_add_wait_seconds"}
    ),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
