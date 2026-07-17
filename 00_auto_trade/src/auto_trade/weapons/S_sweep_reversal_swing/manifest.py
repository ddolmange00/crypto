"""Manifest for the disabled S_sweep_reversal_swing weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import SweepReversalSwingBlueprint
from .detectors import RangeEdgeSweepDetector, SweepReclaimQualityDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="S_sweep_reversal_swing",
    label="Range liquidity sweep reversal",
    family="liquidity_reversal",
    style="swing",
    detector_ids=("range_edge_sweep", "sweep_reclaim_quality"),
    blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.EXECUTION_LIQUIDITY}
    ),
    state=StrategyState.DISABLED_MAINTENANCE,
    disabled_reason=(
        "R1b-2 blocked: M15 sweep-reclaim sequence conflicts with H1 TriggerSpec "
        "and lacks post-scenario event boundary"
    ),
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
