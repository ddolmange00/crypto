"""Manifest for the active A_pullback_swing weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import PullbackSwingBlueprint
from .detectors import PullbackStructureDetector, TrendContinuationQualityDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="A_pullback_swing",
    label="Trend pullback swing",
    family="trend_pullback",
    style="swing",
    detector_ids=("pullback_structure", "trend_continuation_quality"),
    blueprint_id="A_PULLBACK_SWING_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.TREND_MOMENTUM}
    ),
    state=StrategyState.ACTIVE,
    allowed_regimes=frozenset({MarketRegime.TREND}),
    candle_requirements=(
        CandleRequirement(Timeframe.M15, 3, 900.0, GapPolicy.REJECT),
        CandleRequirement(Timeframe.H1, 50, 3600.0, GapPolicy.REJECT),
    ),
    parameters={
        "minimum_structure_quality": 0.60,
        "pullback_level_tolerance_fraction": 0.003,
        "trend_fast_ema": 20.0,
        "trend_slow_ema": 50.0,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(PullbackStructureDetector(), TrendContinuationQualityDetector()),
    blueprint=PullbackSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
