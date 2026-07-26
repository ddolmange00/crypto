"""Manifest for the active A5_htf_day_pullback weapon."""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup
from auto_trade.strategy.spec import CandleRequirement, GapPolicy, StrategySpec, StrategyState

from .blueprint import HtfDayPullbackBlueprint
from .detectors import HtfDayPullbackStructureDetector, HtfTrendAlignmentDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="A5_htf_day_pullback",
    label="HTF-aligned 15m pullback continuation (day)",
    family="trend_pullback",
    style="day",
    detector_ids=("a5_pullback_breakout_structure", "a5_htf_trend_alignment"),
    blueprint_id="A5_HTF_DAY_PULLBACK_V1",
    required_evidence=frozenset(
        {EvidenceGroup.STRUCTURE, EvidenceGroup.TREND_MOMENTUM}
    ),
    state=StrategyState.ACTIVE,
    # Legacy day_15m_signal.py carries no regime gate; {TREND, TRANSITION} maps
    # its 1h EMA trend-alignment premise (session_20260718 slice21 lead call).
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    candle_requirements=(
        CandleRequirement(
            Timeframe.M15,
            30,  # legacy _MIN_BARS_15M (day_15m_signal.py:52)
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="a5_lookback_bars_15m",
        ),
        CandleRequirement(
            Timeframe.H1,
            50,  # legacy _MIN_BARS_1H (day_15m_signal.py:53); EMA50 seed
            3600.0,
            GapPolicy.REJECT,
        ),
    ),
    parameters={
        "a5_lookback_bars_15m": 30.0,
        "a5_ema_fast_15m": 20.0,  # legacy _EMA_FAST_15M (:49)
        "a5_atr_period": 14.0,  # legacy _ATR_PERIOD (:46)
        # WPN-1: replaces the legacy fixed 1.00% band (_DEFAULT_PULLBACK_TOL, :44). That
        # constant is a record of what legacy did, not a justification: 1% of price is
        # 2~4x a 15m ATR14, so the "did it retrace to the mean" test admitted 98.1% of
        # break bars (2026-07-27 replay, 1500 bars x 6 core symbols). 0.5 ATR is the
        # measured median retrace distance at a break bar, i.e. the Raschke/Brooks
        # "average touch" meaning, and admits 48.4%.
        "a5_pullback_tolerance_atr": 0.5,
        "a5_atr_stop_buffer": 0.5,  # legacy _ATR_SL_BUFFER (:47)
        "a5_detection_ttl_bars": 4.0,
        "a5_structure_reliability": 0.62,
        "a5_ema_fast_1h": 20.0,  # legacy _EMA_FAST_1H (:50)
        "a5_ema_slow_1h": 50.0,  # legacy _EMA_SLOW_1H (:51)
        "a5_atr_period_1h": 14.0,  # WPN-1 trend-strength unit (matches the 15m ATR period)
        # WPN-1 trend-strength floor in 1h ATR units. Legacy had no such gate — the EMA
        # ordering alone was "trend". Live A5 firings had a median gap of 0.35 ATR.
        "a5_htf_min_separation_atr": 1.0,
        "a5_trend_reliability": 0.72,
        "max_frame_age_seconds": 900.0,
    },
)
WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(HtfDayPullbackStructureDetector(), HtfTrendAlignmentDetector()),
    blueprint=HtfDayPullbackBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
