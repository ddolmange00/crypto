"""Manifest for the disabled L1_fvg_reclaim_day weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import FVGReclaimDayBlueprint
from .detectors import FVGReclaimDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L1_fvg_reclaim_day",
    label="Closed-candle FVG reclaim",
    family="level",
    style="day",
    detector_ids=("fvg_reclaim_structure",),
    blueprint_id="L1_FVG_RECLAIM_DAY_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    state=StrategyState.DISABLED_MAINTENANCE,
    disabled_reason=(
        "R1b-2 blocked: mark-only entry window conflicts with closed-bar evaluator contract"
    ),
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            7,
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="fvg_lookback",
            lookback_offset=4,
        ),
    ),
    parameters={
        "fvg_lookback": 8.0,
        "fvg_reliability": 0.72,
        "fvg_anchor_expiry_seconds": 14400.0,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(FVGReclaimDetector(),),
    blueprint=FVGReclaimDayBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
