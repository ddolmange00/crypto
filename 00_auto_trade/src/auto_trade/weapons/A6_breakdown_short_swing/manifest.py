"""Manifest for the active A6_breakdown_short_swing weapon (first H4 requirement).

``candle_requirements`` declares the H4 timeframe for the first time in the
arsenal: the 4h clear-uptrend block (legacy breakdown_signal.py:162-171) needs a
4h EMA20/EMA50, so this weapon owns the H4 contract. The 4h producer is not yet
wired in Observe — that supply is deferred to Stage 3 (mirroring the M5 pattern in
BM3). Until it is wired, the requirement gate emits ``required_candles_insufficient:4h``
and the detector fails closed; there is deliberately no silent fallback.

Thresholds are the *live* YAML cells (config/profiles/tier_thresholds.yaml), not
the engine fallback constants (breakdown_signal.py:43-46), which are a dead
resolver-failure path the slice brief forbids porting.
"""

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.observe.sources.binance_rest import SOURCE_NAME
from auto_trade.strategy.manifest import WeaponManifest
from auto_trade.strategy.models import EvidenceGroup, Side
from auto_trade.strategy.spec import (
    CandleRequirement,
    FieldValueKind,
    GapPolicy,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)

from .blueprint import BreakdownShortSwingBlueprint
from .detectors import BreakdownShortStructureDetector
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


SPEC = StrategySpec(
    strategy_id="A6_breakdown_short_swing",
    label="Dead-cat breakdown short (1h downtrend + 15m EMA20 rejection)",
    family="trend_breakdown",
    style="swing",
    detector_ids=("a6_breakdown_short_structure",),
    blueprint_id="A6_BREAKDOWN_SHORT_SWING_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    state=StrategyState.ACTIVE,
    supported_sides=frozenset({Side.SHORT}),
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    field_requirements=(
        StrategyFieldRequirement(
            name="funding_rate",
            allowed_sources=frozenset({SOURCE_NAME}),
            max_event_age_seconds=180.0,
            max_receive_age_seconds=180.0,
            value_kind=FieldValueKind.NUMBER,
        ),
    ),
    candle_requirements=(
        # Legacy minimum bars; freshness = one closed bar of each timeframe.
        CandleRequirement(
            Timeframe.M15,
            50,
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="a6_lookback_bars_15m",
        ),
        CandleRequirement(
            Timeframe.H1,
            50,
            3600.0,
            GapPolicy.REJECT,
            lookback_parameter="a6_lookback_bars_1h",
        ),
        # First H4 declaration in the arsenal — needed for the 4h EMA20/50 gate.
        # Producer supply deferred to Stage 3; fails closed until then.
        CandleRequirement(
            Timeframe.H4,
            50,
            14400.0,
            GapPolicy.REJECT,
            lookback_parameter="a6_lookback_bars_4h",
        ),
    ),
    parameters={
        "a6_max_funding_rate": 0.0005,  # breakdown_signal.py:88 max_funding_rate (current mode)
        "a6_ema_period_15m": 20.0,  # :146 ema_series(closes_15m, 20)
        "a6_ema_period_1h": 20.0,  # :121 ema_series(closes_1h, 20)
        "a6_ema_fast_4h": 20.0,  # :165 ema20_4h
        "a6_ema_slow_4h": 50.0,  # :166 ema50_4h
        "a6_atr_period": 14.0,  # :224 wilder_atr(..., 14)
        "a6_rsi_period": 14.0,  # :158 calc_rsi(closes_15m, 14)
        # tier_thresholds.yaml:57 btc.scalp.neutral.ema_pullback_pct = 1.00% (live cell;
        # entry is a single scalp-cell lookup, breakdown_signal.py:126-139). The engine
        # fallback _DEFAULT_EMA_PULLBACK_PCT = 2.50 (:43) is a dead path, not ported.
        "a6_pullback_tolerance_fraction": 0.0100,
        # tier_thresholds.yaml:56 btc.scalp.neutral.rsi_short[0] = 30 (live cell).
        "a6_rsi_short_min": 30.0,
        # tier_thresholds.yaml:59,105 btc.{scalp,swing}.neutral.atr_sl_mult = 1.50 (both
        # neutral cells; only the "off" regime is 1.80). The slice brief cited "1.80",
        # but that value is the engine fallback _DEFAULT_ATR_SL_MULT_SWING (:45), whose
        # own comment mislabels it as btc.swing.neutral; porting the fallback is what the
        # brief's doctrine forbids, so the live neutral cell (1.50) is used. Flagged to
        # the lead for confirmation.
        "a6_atr_sl_mult": 1.50,
        "a6_lookback_bars_15m": 50.0,
        "a6_lookback_bars_1h": 50.0,
        "a6_lookback_bars_4h": 50.0,
        "a6_detection_ttl_bars": 5.0,  # 5 * 900s = 4500s swing patience (C1/C2 mirror)
        "a6_reliability": 0.60,  # C2 bear-family mirror (pattern_reliability 0.60)
        "max_frame_age_seconds": 900.0,  # A5/C1/C2 swing frame dial
    },
)

WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(BreakdownShortStructureDetector(),),
    blueprint=BreakdownShortSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
