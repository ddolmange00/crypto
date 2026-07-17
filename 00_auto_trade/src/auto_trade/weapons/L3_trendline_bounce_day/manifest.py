"""Manifest for the disabled L3_trendline_bounce_day weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import TrendlineBounceDayBlueprint
from .detectors import TrendlineBounceDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L3_trendline_bounce_day",
    label="Projected trendline bounce and retest",
    family="level",
    style="day",
    detector_ids=("trendline_bounce_structure",),
    blueprint_id="L3_TRENDLINE_BOUNCE_DAY_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    state=StrategyState.DISABLED_MAINTENANCE,
    disabled_reason=(
        "R1b-2 blocked: next-index retest timing absent from evaluator input"
    ),
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            30,
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="trendline_lookback",
            lookback_offset=1,
        ),
    ),
    parameters={
        "trendline_lookback": 40.0,
        "trendline_atr_period": 14.0,
        "trendline_swing_width": 3.0,
        "trendline_minimum_touches": 3.0,
        "trendline_slope_steps": 41.0,
        "trendline_fit_tolerance_atr": 0.5,
        "trendline_touch_tolerance_atr": 0.1,
        "trendline_reclaim_margin_atr": 0.25,
        "trendline_volume_lookback": 20.0,
        "trendline_volume_ratio": 1.2,
        "trendline_reliability": 0.60,
        "trendline_anchor_expiry_seconds": 14400.0,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(TrendlineBounceDetector(),),
    blueprint=TrendlineBounceDayBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
