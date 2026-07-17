"""Manifest for the disabled B_breakout_day weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import BreakoutDayBlueprint
from .detectors import BreakoutAcceptanceDetector, BreakoutFlowQualityDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="B_breakout_day",
    label="Accepted breakout retest",
    family="breakout",
    style="day",
    detector_ids=("breakout_acceptance", "breakout_flow_quality"),
    blueprint_id="B_BREAKOUT_DAY_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.VOLUME_FLOW}
    ),
    state=StrategyState.DISABLED_MAINTENANCE,
    disabled_reason=(
        "R1b-2 blocked: M15 breakout event conflicts with H1 TriggerSpec "
        "and lacks post-scenario bar boundary"
    ),
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(Timeframe.M15, 23, 900.0, GapPolicy.REJECT),
    ),
    parameters={
        "minimum_acceptance_quality": 0.65,
        "breakout_retest_tolerance_fraction": 0.003,
        "breakout_max_close_extension_fraction": 0.02,
        "breakout_volume_ratio": 1.5,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(BreakoutAcceptanceDetector(), BreakoutFlowQualityDetector()),
    blueprint=BreakoutDayBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
