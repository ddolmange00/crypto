"""Manifest for the L2_naked_poc_magnet_scalp weapon."""

from auto_trade.observe.indicators import wilder_lookback
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import NakedPocMagnetScalpBlueprint
from .detectors import NakedPocMagnetDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="L2_naked_poc_magnet_scalp",
    label="Untouched UTC-session POC magnet",
    family="level",
    style="scalp",
    detector_ids=("naked_poc_magnet_reversal",),
    blueprint_id="L2_NAKED_POC_MAGNET_SCALP_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    state=StrategyState.ACTIVE,
    allowed_regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(Timeframe.H1, 264, 3600.0, GapPolicy.REJECT),
        CandleRequirement(
            Timeframe.M15,
            wilder_lookback(14),
            900.0,
            GapPolicy.REJECT,
            indicator_period_parameters=("npoc_atr_period",),
        ),
    ),
    parameters={
        "npoc_atr_period": 14.0,
        "npoc_min_distance_atr": 0.30,
        "npoc_max_distance_atr": 1.50,
        "npoc_min_reversal_wick_ratio": 0.35,
        "npoc_reliability": 0.55,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(NakedPocMagnetDetector(),),
    blueprint=NakedPocMagnetScalpBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
