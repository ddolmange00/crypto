"""Manifest for the active S_sweep_reversal_swing weapon."""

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

from .blueprint import SweepReversalSwingBlueprint
from .detectors import RangeEdgeSweepDetector, SweepReclaimQualityDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="S_sweep_reversal_swing",
    family_id=FamilyId.FAILED_AUCTION_RECLAIM,
    variant_id="RANGE_EDGE_SWEEP",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SWING,
    location_type="RANGE_EDGE",
    trigger_type="SWEEP_RECLAIM",
    legacy_strategy_id="S_sweep_reversal_swing",
    label="Range liquidity sweep reversal",
    family=StrategyFamily.STRUCTURE_RECLAIM_FAILED_BREAK,
    variant="liquidity_sweep_reclaim",
    mechanism=(
        "레인지 엣지의 유동성 스윕이 곧바로 리클레임되면 돌파가 아니라 실패한 돌파이고 레인지 안으로 회귀한다."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="swing",
    detector_ids=("range_edge_sweep", "sweep_reclaim_quality"),
    blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.EXECUTION_LIQUIDITY}
    ),
    state=StrategyState.ACTIVE,
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(Timeframe.M15, 22, 900.0, GapPolicy.REJECT),
    ),
    parameters={
        "minimum_reclaim_quality": 0.65,
        "sweep_min_depth_fraction": 0.001,
        "sweep_max_depth_fraction": 0.04,
        "sweep_volume_ratio": 1.5,
        "sweep_min_rejection_wick_ratio": 0.45,
        # 후보 순위 두께 패널티 · 강도/품질 혼합 가중 · 깊이 포화 스케일 · reclaim reliability —
        # detectors.py 하드코드 0.10·0.60/0.40·0.35/0.35/0.30·0.02·0.74 승격
        # (N9/N10, 2026-08-16). 깊이 스케일은 두 식이 공유하는 단일 소스다.
        "sweep_thickness_penalty_weight": 0.10,
        "sweep_level_strength_weight": 0.60,
        "sweep_depth_weight": 0.40,
        "sweep_depth_full_scale": 0.02,
        "sweep_quality_volume_weight": 0.35,
        "sweep_quality_wick_weight": 0.35,
        "sweep_quality_depth_weight": 0.30,
        "sweep_reclaim_reliability": 0.74,
        "sweep_detection_ttl_seconds": 4500.0,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(RangeEdgeSweepDetector(), SweepReclaimQualityDetector()),
    blueprint=SweepReversalSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
