"""Pure native-M3 evidence for L4 closed-band mean reversion."""

from __future__ import annotations

import math
import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Sequence

from auto_trade.levels.models import LevelRole
from auto_trade.observe.models import CandleBar, MarketOverlay, MarketRegime, Timeframe, gating_overlays
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.primitives import candles, clamp01, detection, integer_parameter, parameter, usable
from auto_trade.strategy.models import AnchorBand, AnchorKind, EvidenceGroup, MicroAnchor, Side, SignalDetection


_STRATEGY = "L4_scalp3m_mr_scalp"
_BLOCKED_OVERLAYS = frozenset(
    {
        MarketOverlay.VOL_SHOCK,
        MarketOverlay.LIQUIDITY_DROUGHT,
        MarketOverlay.LIQUIDATION_CASCADE,
        MarketOverlay.DERIVATIVE_DISLOCATION,
        MarketOverlay.CONTAGION,
        MarketOverlay.EVENT_WINDOW,
        MarketOverlay.DATA_DEGRADED,
        MarketOverlay.EXCHANGE_DEGRADED,
    }
)


def _bollinger(values: Sequence[float], period: int, deviations: float) -> Optional[AnchorBand]:
    if len(values) < period:
        return None
    window = tuple(values[-period:])
    middle = sum(window) / period
    variance = sum((value - middle) ** 2 for value in window) / period
    sigma = math.sqrt(variance)
    if not all(math.isfinite(value) and value > 0 for value in (middle, sigma)):
        return None
    return AnchorBand(middle - deviations * sigma, middle, middle + deviations * sigma)


def _wilder_rsi(values: Sequence[float], period: int) -> Optional[float]:
    if len(values) < period + 1:
        return None
    changes = tuple(current - previous for previous, current in zip(values, values[1:]))
    gains = tuple(max(change, 0.0) for change in changes)
    losses = tuple(max(-change, 0.0) for change in changes)
    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        average_gain = ((period - 1) * average_gain + gain) / period
        average_loss = ((period - 1) * average_loss + loss) / period
    if average_loss == 0:
        return 100.0
    ratio = average_gain / average_loss
    return 100.0 - 100.0 / (1.0 + ratio)


def _wilder_atr(series: Sequence[CandleBar], period: int) -> Optional[float]:
    if len(series) < period + 1:
        return None
    ranges = tuple(
        max(current.high - current.low, abs(current.high - previous.close), abs(current.low - previous.close))
        for previous, current in zip(series, series[1:])
    )
    value = sum(ranges[:period]) / period
    for item in ranges[period:]:
        value = ((period - 1) * value + item) / period
    return value if math.isfinite(value) and value > 0 else None


def _rejection(trigger: CandleBar, envelope: AnchorBand, side: Side, wick_ratio: float) -> bool:
    span = trigger.high - trigger.low
    if span <= 0:
        return False
    if side is Side.LONG:
        lower_wick = min(trigger.open, trigger.close) - trigger.low
        return (
            trigger.low < envelope.low
            and trigger.open > envelope.low
            and trigger.close > trigger.open
            and lower_wick / span >= wick_ratio
        )
    upper_wick = trigger.high - max(trigger.open, trigger.close)
    return (
        trigger.high > envelope.high
        and trigger.open < envelope.high
        and trigger.close < trigger.open
        and upper_wick / span >= wick_ratio
    )


def _directional_run(closes: Sequence[float], side: Side) -> int:
    run = 0
    for previous, current in reversed(tuple(zip(closes, closes[1:]))):
        continues = current < previous if side is Side.LONG else current > previous
        if not continues:
            break
        run += 1
    return run


@dataclass(frozen=True)
class Scalp3mMeanReversionDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {
            AnchorKind.BOLLINGER_ENVELOPE.value,
            AnchorKind.REJECTION_BODY.value,
            AnchorKind.PRIOR_STOP.value,
        }
    )
    detector_id: str = "scalp3m_closed_band_rejection"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(context, "max_frame_age_seconds", 180.0, lower=0.0, upper=360.0)
        if not usable(context, regimes=frozenset({MarketRegime.RANGE}), max_age_seconds=max_age):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return None

        bb_period = integer_parameter(context, "scalp3m_bb_period", 20, lower=10, upper=100)
        rsi_period = integer_parameter(context, "scalp3m_rsi_period", 14, lower=5, upper=50)
        atr_period = integer_parameter(context, "scalp3m_atr_period", 14, lower=5, upper=50)
        minimum = max(bb_period + 1, rsi_period + 1, atr_period + 2)
        lookback = integer_parameter(context, "scalp3m_lookback_bars", 26, lower=1, upper=500)
        if lookback < minimum:
            raise DetectorConfigurationError("scalp3m lookback is shorter than configured indicators")
        available = candles(context, Timeframe.M3, lookback)
        if available is None:
            return None
        series = available[-lookback:]
        prior, trigger = series[:-1], series[-1]
        deviations = parameter(context, "scalp3m_bb_std", 2.0, lower=0.5, upper=5.0)
        envelope = _bollinger(tuple(bar.close for bar in prior), bb_period, deviations)
        atr = _wilder_atr(prior, atr_period)
        rsi = _wilder_rsi(tuple(bar.close for bar in series), rsi_period)
        if envelope is None or atr is None or rsi is None:
            return None

        rsi_low = parameter(context, "scalp3m_rsi_low", 30.0, lower=0.0, upper=50.0)
        rsi_high = parameter(context, "scalp3m_rsi_high", 70.0, lower=50.0, upper=100.0)
        if not 0 < rsi_low < rsi_high < 100:
            raise DetectorConfigurationError("scalp3m RSI thresholds must be ordered")
        wick_ratio = parameter(context, "scalp3m_min_wick_ratio", 0.30, lower=0.0, upper=1.0)
        max_range_atr = parameter(context, "scalp3m_max_trigger_range_atr", 2.5, lower=0.0, upper=10.0)
        max_directional_run = integer_parameter(
            context, "scalp3m_max_directional_run", 5, lower=1, upper=20
        )
        trigger_range_atr = (trigger.high - trigger.low) / atr
        if trigger_range_atr > max_range_atr:
            return None

        if rsi < rsi_low and _rejection(trigger, envelope, Side.LONG, wick_ratio):
            side = Side.LONG
            excursion_atr = (envelope.low - trigger.low) / atr
        elif rsi > rsi_high and _rejection(trigger, envelope, Side.SHORT, wick_ratio):
            side = Side.SHORT
            excursion_atr = (trigger.high - envelope.high) / atr
        else:
            return None
        if excursion_atr <= 0:
            return None

        directional_run = _directional_run(tuple(bar.close for bar in prior), side)
        if directional_run > max_directional_run:
            return None

        stop_buffer_atr = parameter(context, "scalp3m_stop_buffer_atr", 0.15, lower=0.0, upper=1.0)
        reliability = parameter(context, "scalp3m_reliability", 0.55, lower=0.0, upper=1.0)
        buffer = atr * stop_buffer_atr
        config = {
            "timeframe": Timeframe.M3.value,
            "lookback": lookback,
            "bb_period": bb_period,
            "bb_std": deviations,
            "rsi_period": rsi_period,
            "rsi_low": rsi_low,
            "rsi_high": rsi_high,
            "atr_period": atr_period,
            "wick_ratio": wick_ratio,
            "max_trigger_range_atr": max_range_atr,
            "max_directional_run": max_directional_run,
            "stop_buffer_atr": stop_buffer_atr,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        config_fingerprint = hashlib.sha256(
            json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        expires_at = trigger.close_time + timedelta(minutes=6)
        if expires_at <= context.evaluated_at:
            return None
        envelope_anchor = MicroAnchor(
            anchor_id=(
                f"{context.snapshot.symbol}:m3-bb:{prior[-bb_period].open_time.isoformat()}:"
                f"{prior[-1].close_time.isoformat()}:{bb_period}:{deviations:.12g}:"
                f"{envelope.low:.12g}:{envelope.mid:.12g}:{envelope.high:.12g}:"
                f"{config_fingerprint[:16]}"
            ),
            kind=AnchorKind.BOLLINGER_ENVELOPE,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=envelope,
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_native_m3_population_bb:trigger_excluded",
            observed_at=prior[-bb_period].open_time,
            confirmed_at=prior[-1].close_time,
            expires_at=expires_at,
        )
        body_anchor = MicroAnchor(
            anchor_id=f"{envelope_anchor.anchor_id}:rejection:{trigger.close_time.isoformat()}",
            kind=AnchorKind.REJECTION_BODY,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=AnchorBand(min(trigger.open, trigger.close), trigger.close, max(trigger.open, trigger.close)),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_native_m3_band_reentry:mid=confirmation_close",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        if side is Side.LONG:
            stop_band = AnchorBand(trigger.low - buffer, trigger.low, trigger.low)
            stop_role = LevelRole.SUPPORT
        else:
            stop_band = AnchorBand(trigger.high, trigger.high, trigger.high + buffer)
            stop_role = LevelRole.RESISTANCE
        stop_anchor = MicroAnchor(
            anchor_id=f"{envelope_anchor.anchor_id}:stop:{trigger.close_time.isoformat()}",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=stop_role,
            band=stop_band,
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source=f"closed_native_m3_rejection_extreme:prior_atr_buffer={stop_buffer_atr:.12g}",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        strength = clamp01(0.50 + 0.15 * min(excursion_atr, 1.0) + 0.10 * (1.0 - trigger_range_atr / max_range_atr))
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=reliability,
            facts={
                "event": "closed_native_m3_rejection_back_inside_frozen_bollinger_envelope",
                "band_window_excludes_trigger": True,
                "timeframe": Timeframe.M3.value,
                "config_fingerprint": config_fingerprint,
                "lookback": lookback,
                "bb_period": bb_period,
                "bb_std": deviations,
                "rsi_period": rsi_period,
                "rsi_low": rsi_low,
                "rsi_high": rsi_high,
                "rsi": rsi,
                "atr_period": atr_period,
                "atr": atr,
                "minimum_wick_ratio": wick_ratio,
                "max_trigger_range_atr": max_range_atr,
                "trigger_range_atr": trigger_range_atr,
                "max_directional_run": max_directional_run,
                "directional_run": directional_run,
                "excursion_atr": excursion_atr,
                "stop_buffer_atr": stop_buffer_atr,
                "trigger_open_time": trigger.open_time.isoformat(),
                "trigger_close_time": trigger.close_time.isoformat(),
                "trigger_open": trigger.open,
                "trigger_high": trigger.high,
                "trigger_low": trigger.low,
                "trigger_close": trigger.close,
            },
            reason="native 3m closed rejection returns inside a trigger-excluded range envelope",
            anchor_id=None,
            micro_anchors=(envelope_anchor, body_anchor, stop_anchor),
            invalidation_hint="the rejection extreme fails beyond its prior-ATR noise buffer",
            ttl_seconds=360,
            expires_at=expires_at,
        )


__all__ = ["Scalp3mMeanReversionDetector"]
