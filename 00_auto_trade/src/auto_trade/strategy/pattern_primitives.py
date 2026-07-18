"""Shared causal geometry contracts for closed-bar chart-pattern weapons."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from collections.abc import Mapping, Sequence
from typing import Optional, Tuple

from auto_trade.observe.models import CandleBar, Timeframe
from auto_trade.strategy.models import Side


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _finite(value: float, name: str, *, positive: bool = False) -> None:
    if not math.isfinite(value) or (positive and value <= 0):
        suffix = " finite and positive" if positive else " finite"
        raise ValueError(f"{name} must be{suffix}")


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


class PatternPivotKind(str, Enum):
    HIGH = "high"
    LOW = "low"


class PatternLineRole(str, Enum):
    NECKLINE = "neckline"
    SUPPORT = "support"
    RESISTANCE = "resistance"


@dataclass(frozen=True)
class PatternPivot:
    kind: PatternPivotKind
    price: float
    bar_close_time: datetime
    confirmed_at: datetime
    source_index: int

    def __post_init__(self) -> None:
        if not isinstance(self.kind, PatternPivotKind):
            raise ValueError("pivot kind must be PatternPivotKind")
        _finite(self.price, "pivot price", positive=True)
        _aware(self.bar_close_time, "pivot bar_close_time")
        _aware(self.confirmed_at, "pivot confirmed_at")
        if self.confirmed_at < self.bar_close_time:
            raise ValueError("pivot confirmed_at cannot precede bar_close_time")
        if (
            isinstance(self.source_index, bool)
            or not isinstance(self.source_index, int)
            or self.source_index < 0
        ):
            raise ValueError("pivot source_index must be a non-negative integer")


@dataclass(frozen=True)
class PatternLine:
    role: PatternLineRole
    slope_per_bar: float
    intercept: float
    fit_start: datetime
    fit_end: datetime
    tolerance_price: float
    value_at_confirmation: float

    def __post_init__(self) -> None:
        if not isinstance(self.role, PatternLineRole):
            raise ValueError("pattern line role must be PatternLineRole")
        _finite(self.slope_per_bar, "pattern line slope")
        _finite(self.intercept, "pattern line intercept")
        _finite(self.tolerance_price, "pattern line tolerance", positive=True)
        _finite(
            self.value_at_confirmation,
            "pattern line value_at_confirmation",
            positive=True,
        )
        _aware(self.fit_start, "pattern line fit_start")
        _aware(self.fit_end, "pattern line fit_end")
        if self.fit_end < self.fit_start:
            raise ValueError("pattern line fit interval is reversed")

    def value_at(self, source_index: float) -> float:
        if isinstance(source_index, bool) or not isinstance(source_index, (int, float)):
            raise ValueError("pattern line source_index must be numeric")
        if not math.isfinite(float(source_index)) or source_index < 0:
            raise ValueError("pattern line source_index must be finite and non-negative")
        value = self.slope_per_bar * float(source_index) + self.intercept
        if not math.isfinite(value) or value <= 0:
            raise ValueError("pattern line projected value must be finite and positive")
        return value


@dataclass(frozen=True)
class PatternGeometry:
    pattern_type: str
    timeframe: Timeframe
    pivots: Tuple[PatternPivot, ...]
    neckline: PatternLine
    upper_line: Optional[PatternLine]
    lower_line: Optional[PatternLine]
    apex_index: Optional[float]
    formation_start: datetime
    formation_end: datetime
    break_bar_close_time: datetime
    atr_at_confirmation: float
    config_fingerprint: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "pattern_type",
            _text(self.pattern_type, "pattern_type"),
        )
        object.__setattr__(
            self,
            "config_fingerprint",
            _text(self.config_fingerprint, "config_fingerprint"),
        )
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("pattern timeframe must be Timeframe")
        pivots = tuple(self.pivots)
        if not pivots or any(not isinstance(item, PatternPivot) for item in pivots):
            raise ValueError("pattern geometry requires typed pivots")
        if len({(item.kind, item.source_index) for item in pivots}) != len(pivots):
            raise ValueError("pattern pivots must be unique")
        if not isinstance(self.neckline, PatternLine):
            raise ValueError("pattern geometry requires a typed neckline")
        for name in ("upper_line", "lower_line"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, PatternLine):
                raise ValueError("pattern boundary lines must be typed")
        if (self.upper_line is None) != (self.lower_line is None):
            raise ValueError("pattern boundary lines must be supplied together")
        if self.apex_index is not None:
            if self.upper_line is None or self.lower_line is None:
                raise ValueError("pattern apex requires both boundary lines")
            if (
                isinstance(self.apex_index, bool)
                or not isinstance(self.apex_index, (int, float))
                or not math.isfinite(float(self.apex_index))
                or self.apex_index <= max(item.source_index for item in pivots)
            ):
                raise ValueError("pattern apex must follow the causal formation pivots")
        _aware(self.formation_start, "pattern formation_start")
        _aware(self.formation_end, "pattern formation_end")
        _aware(self.break_bar_close_time, "pattern break_bar_close_time")
        if self.formation_end < self.formation_start:
            raise ValueError("pattern formation interval is reversed")
        if self.break_bar_close_time <= self.formation_end:
            raise ValueError("pattern break bar must close after formation_end")
        if any(
            pivot.bar_close_time < self.formation_start
            or pivot.bar_close_time > self.formation_end
            or pivot.confirmed_at > self.formation_end
            for pivot in pivots
        ):
            raise ValueError("pattern pivot lies outside the causal formation interval")
        _finite(
            self.atr_at_confirmation,
            "pattern atr_at_confirmation",
            positive=True,
        )
        object.__setattr__(self, "pivots", pivots)

    @property
    def fingerprint(self) -> str:
        def line_payload(line: Optional[PatternLine]):
            if line is None:
                return None
            return {
                "role": line.role.value,
                "slope": format(line.slope_per_bar, ".17g"),
                "intercept": format(line.intercept, ".17g"),
                "fit_start": line.fit_start.isoformat(),
                "fit_end": line.fit_end.isoformat(),
                "tolerance": format(line.tolerance_price, ".17g"),
                "confirmation": format(line.value_at_confirmation, ".17g"),
            }

        payload = {
            "pattern_type": self.pattern_type,
            "timeframe": self.timeframe.value,
            "pivots": [
                {
                    "kind": item.kind.value,
                    "price": format(item.price, ".17g"),
                    "bar_close_time": item.bar_close_time.isoformat(),
                    "confirmed_at": item.confirmed_at.isoformat(),
                    "source_index": item.source_index,
                }
                for item in self.pivots
            ],
            "neckline": line_payload(self.neckline),
            "upper_line": line_payload(self.upper_line),
            "lower_line": line_payload(self.lower_line),
            "apex_index": None
            if self.apex_index is None
            else format(float(self.apex_index), ".17g"),
            "formation_start": self.formation_start.isoformat(),
            "formation_end": self.formation_end.isoformat(),
            "break_bar_close_time": self.break_bar_close_time.isoformat(),
            "atr_at_confirmation": format(self.atr_at_confirmation, ".17g"),
            "config_fingerprint": self.config_fingerprint,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()


def wilder_atr(series: Sequence[CandleBar], period: int) -> Optional[float]:
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("ATR period must be an integer of at least two")
    if len(series) < period + 1:
        return None
    ranges = tuple(
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(series, series[1:])
    )
    value = sum(ranges[:period]) / period
    for item in ranges[period:]:
        value = ((period - 1) * value + item) / period
    return value if math.isfinite(value) and value > 0 else None


def _wilder_atr_series(series: Sequence[CandleBar], period: int) -> Tuple[float, ...]:
    """Per-bar Wilder ATR aligned with ``series[period:]``.

    Byte-parity port of the legacy Supertrend ATR series
    (``trade/strategy/engines/multi_tf/day_5m_signal.py::_wilder_atr_series``,
    :59-80): the first entry is the SMA of the first ``period`` true ranges and
    each later entry applies Wilder smoothing. ``()`` when there are fewer than
    ``period + 1`` bars. The true-range definition matches :func:`wilder_atr`.
    """
    if len(series) < period + 1:
        return ()
    ranges = tuple(
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(series, series[1:])
    )
    if len(ranges) < period:
        return ()
    value = sum(ranges[:period]) / period
    out = [value]
    for item in ranges[period:]:
        value = (value * (period - 1) + item) / period
        out.append(value)
    return tuple(out)


@dataclass(frozen=True)
class SuperTrendPoint:
    """One closed-bar Supertrend sample: the trailing line and the trend side."""

    line: float
    direction: Side

    def __post_init__(self) -> None:
        _finite(self.line, "supertrend line")
        if not isinstance(self.direction, Side):
            raise ValueError("supertrend direction must be Side")


def supertrend(
    series: Sequence[CandleBar], period: int, mult: float
) -> Optional[Tuple[SuperTrendPoint, ...]]:
    """Closed-bar Supertrend line + trend-direction series aligned with ``series[period:]``.

    Byte-parity port of the legacy Supertrend
    (``trade/strategy/engines/multi_tf/day_5m_signal.py::_supertrend``, :83-153),
    keeping the *final band lock*: on every bar after the first the upper band is
    only tightened downward unless the prior close broke it (and mirror for the
    lower band), so the trailing line does not whipsaw on a single bar. The trend
    is bootstrapped by ``close`` vs the first final upper band and then flips to
    short only when ``close`` closes below the final lower band (mirror for long).
    ``point.line`` is the final lower band while long and the final upper band
    while short, matching the legacy ``st_line`` used as the invalidation basis.

    The internal ATR series is Wilder-smoothed with ``period`` bars, evaluated on
    the confirmed (closed) input series; the flip is judged on the last confirmed
    bar, so there is no lookahead. ``None`` when there are fewer than
    ``period + 2`` bars (the legacy two-point minimum needed to observe a flip).
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("supertrend period must be an integer of at least two")
    if not math.isfinite(mult) or mult <= 0:
        raise ValueError("supertrend multiplier must be finite and positive")
    atrs = _wilder_atr_series(series, period)
    total = len(series)
    if not atrs or total < period + 2:
        return None
    points = []
    final_upper_prev: Optional[float] = None
    final_lower_prev: Optional[float] = None
    trend_prev = Side.LONG  # bootstrap guess, corrected by close-vs-band on the first bar
    for offset, atr_value in enumerate(atrs):
        bar_index = period + offset
        if bar_index >= total:
            break
        bar = series[bar_index]
        hl2 = (bar.high + bar.low) / 2.0
        basic_upper = hl2 + mult * atr_value
        basic_lower = hl2 - mult * atr_value
        if final_upper_prev is None:
            final_upper = basic_upper
            final_lower = basic_lower
        else:
            prev_close = series[bar_index - 1].close
            if basic_upper < final_upper_prev or prev_close > final_upper_prev:
                final_upper = basic_upper
            else:
                final_upper = final_upper_prev
            if basic_lower > final_lower_prev or prev_close < final_lower_prev:
                final_lower = basic_lower
            else:
                final_lower = final_lower_prev
        if offset == 0:
            direction = Side.LONG if bar.close >= final_upper else Side.SHORT
        elif trend_prev is Side.LONG:
            direction = Side.SHORT if bar.close < final_lower else Side.LONG
        else:
            direction = Side.LONG if bar.close > final_upper else Side.SHORT
        line = final_lower if direction is Side.LONG else final_upper
        points.append(SuperTrendPoint(line=line, direction=direction))
        final_upper_prev = final_upper
        final_lower_prev = final_lower
        trend_prev = direction
    return tuple(points)


def wilder_adx(series: Sequence[CandleBar], period: int) -> Optional[float]:
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("ADX period must be an integer of at least two")
    if len(series) < 2 * period + 1:
        return None
    plus_dm = []
    minus_dm = []
    true_ranges = []
    for previous, current in zip(series, series[1:]):
        up = current.high - previous.high
        down = previous.low - current.low
        plus_dm.append(up if up > 0 and up > down else 0.0)
        minus_dm.append(down if down > 0 and down > up else 0.0)
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    smoothed_tr = sum(true_ranges[:period])
    smoothed_plus = sum(plus_dm[:period])
    smoothed_minus = sum(minus_dm[:period])
    dx_values = []
    for index in range(period, len(true_ranges)):
        smoothed_tr = smoothed_tr - smoothed_tr / period + true_ranges[index]
        smoothed_plus = smoothed_plus - smoothed_plus / period + plus_dm[index]
        smoothed_minus = smoothed_minus - smoothed_minus / period + minus_dm[index]
        if smoothed_tr <= 0:
            continue
        plus = 100.0 * smoothed_plus / smoothed_tr
        minus = 100.0 * smoothed_minus / smoothed_tr
        denominator = plus + minus
        dx_values.append(
            0.0 if denominator <= 0 else 100.0 * abs(plus - minus) / denominator
        )
    if len(dx_values) < period or smoothed_tr <= 0:
        return None
    value = sum(dx_values[:period]) / period
    for item in dx_values[period:]:
        value = ((period - 1) * value + item) / period
    return value if math.isfinite(value) else None


def wilder_rsi(values: Sequence[float], period: int) -> Optional[float]:
    """Wilder's smoothed RSI at the last closed value.

    Byte-parity with the L4 weapon's local ``_wilder_rsi`` (extracted here as a
    shared organ so band-fade weapons reuse one RSI definition). The L4 detector
    keeps its own copy for now; migrating it to this organ is a follow-up.
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("RSI period must be an integer of at least two")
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


@dataclass(frozen=True)
class BollingerBands:
    """Population-standard-deviation Bollinger band snapshot on a closed window.

    Parity organ for the legacy squeeze engine's ``_bollinger_bands``
    (``trade/strategy/engines/volatility_contraction.py:67-79``): ``middle`` is the
    simple mean of the last ``period`` closes and the deviation is the *population*
    standard deviation (variance divided by ``period``, not ``period - 1``).
    ``bandwidth`` is the normalized band span ``(upper - lower) / middle``. The
    legacy engine stored ``4 * num_std * std / middle`` (twice this normalized
    span); because the squeeze test is a scale-invariant ratio (``current <
    ratio * mean(history)``) the judgment is identical under either constant, so
    this organ keeps the mathematically clean normalized span (documented
    divergence, no behavior change). Distinct from the L4 weapon's local
    ``_bollinger`` (single-point ``AnchorBand``): L4 keeps its own copy for now;
    folding it onto this organ is a follow-up.
    """

    lower: float
    middle: float
    upper: float
    bandwidth: float

    def __post_init__(self) -> None:
        for name in ("lower", "middle", "upper", "bandwidth"):
            _finite(getattr(self, name), name)
        if not 0 < self.lower <= self.middle <= self.upper:
            raise ValueError("bollinger band must satisfy 0 < lower <= middle <= upper")
        if self.bandwidth < 0:
            raise ValueError("bollinger bandwidth must be non-negative")


def _bollinger_period(period: int) -> None:
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("bollinger period must be an integer of at least two")


def _bollinger_num_std(num_std: float) -> None:
    if not math.isfinite(num_std) or num_std <= 0:
        raise ValueError("bollinger num_std must be finite and positive")


def _bollinger_moments(window: Tuple[float, ...]) -> Optional[Tuple[float, float]]:
    middle = sum(window) / len(window)
    if not math.isfinite(middle) or middle <= 0:
        return None
    variance = sum((value - middle) ** 2 for value in window) / len(window)
    if variance < 0:
        variance = 0.0
    std = math.sqrt(variance)
    return middle, std


def bollinger_bands(
    closes: Sequence[float], period: int, num_std: float
) -> Optional[BollingerBands]:
    """Population-std Bollinger band over the last ``period`` closes.

    Returns ``None`` when there are fewer than ``period`` closes or the band is
    not finite/positive (a positive lower band is required to form a valid
    breakout reference).
    """
    _bollinger_period(period)
    _bollinger_num_std(num_std)
    if len(closes) < period:
        return None
    moments = _bollinger_moments(tuple(closes[-period:]))
    if moments is None:
        return None
    middle, std = moments
    lower = middle - num_std * std
    upper = middle + num_std * std
    bandwidth = (upper - lower) / middle
    if lower <= 0 or not all(math.isfinite(value) for value in (lower, upper, bandwidth)):
        return None
    return BollingerBands(lower, middle, upper, bandwidth)


def bollinger_bandwidth_series(
    closes: Sequence[float], period: int, num_std: float, count: int
) -> Optional[Tuple[float, ...]]:
    """The ``count`` most recent rolling normalized Bollinger bandwidths.

    ``bandwidth_k`` is ``2 * num_std * std / middle`` over
    ``closes[end - period:end]`` for ``end`` advancing across the final ``count``
    closes (the last element uses the full ``closes`` window). Used for the legacy
    squeeze ratio, where the current bandwidth is compared to the mean of the
    preceding history; unlike :func:`bollinger_bands` this needs only ``middle > 0``
    (a negative lower band still yields a valid span). ``None`` when there are
    fewer than ``period + count - 1`` closes or a window mean is non-positive.
    """
    _bollinger_period(period)
    _bollinger_num_std(num_std)
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("bandwidth series count must be a positive integer")
    total = len(closes)
    if total < period + count - 1:
        return None
    widths = []
    for offset in range(count):
        end = total - count + 1 + offset
        moments = _bollinger_moments(tuple(closes[end - period:end]))
        if moments is None:
            return None
        middle, std = moments
        widths.append(2.0 * num_std * std / middle)
    return tuple(widths)


def prior_window_mean_volume(
    series: Sequence[CandleBar], period: int
) -> Optional[float]:
    """Mean volume of the ``period`` closed bars immediately *before* the trigger.

    The trigger (last) bar is excluded by convention — a deliberate V3
    normalisation, not a byte-parity port. Excluding the burst bar stops it from
    inflating its own baseline (self-reference removed), giving a causal, standard
    relative-volume denominator; zero-volume bars are dropped. The window boundary
    matches ``multi_tf/_common.py::average_volume`` (:55-65), the sole parity
    source.

    This deliberately diverges from the legacy ``volatility_contraction.py``
    ``_avg_volume`` (:103-104), which averaged ``candles[-20:]`` with the trigger
    folded into the baseline. Net effect vs that legacy baseline: the
    volume-expansion gate is slightly *looser* here — a large break bar raised the
    legacy baseline along with itself, whereas excluding it keeps the baseline
    flat, so the same trigger volume clears the ``vol_mult`` multiple more easily.

    Deliberately distinct from ``strategy.primitives.median_volume`` (median over
    the *whole* window, trigger included); existing ``median_volume`` consumers
    are unchanged (no dual-sourcing). ``None`` when there are fewer than
    ``period + 1`` bars or the prior window carries no positive-volume bar.
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 1:
        raise ValueError("prior-window volume period must be a positive integer")
    if len(series) < period + 1:
        return None
    window = tuple(series[-1 - period:-1])
    volumes = [bar.volume for bar in window if bar.volume > 0]
    if not volumes:
        return None
    return sum(volumes) / len(volumes)


def vwap_sigma_band(
    series: Sequence[CandleBar], deviations: float
) -> Optional[Tuple[float, float, float]]:
    """Volume-weighted average price with a symmetric ``deviations``-sigma band.

    Returns ``(lower, vwap, upper)`` using the same weighted population-variance
    identity as the legacy ``compute_vwap`` (typical price = (H+L+C)/3, weight =
    volume, zero-volume bars skipped). ``None`` when the window carries no
    positive-volume bars or the band is not finite/positive.
    """
    if not math.isfinite(deviations) or deviations <= 0:
        raise ValueError("vwap band deviations must be finite and positive")
    typical_prices = []
    weights = []
    for bar in series:
        if bar.volume <= 0:
            continue
        typical_prices.append((bar.high + bar.low + bar.close) / 3.0)
        weights.append(bar.volume)
    total_weight = sum(weights)
    if not typical_prices or total_weight <= 0:
        return None
    vwap = sum(tp * w for tp, w in zip(typical_prices, weights)) / total_weight
    variance = (
        sum(w * (tp - vwap) ** 2 for tp, w in zip(typical_prices, weights)) / total_weight
    )
    if variance < 0:
        variance = 0.0
    sigma = math.sqrt(variance)
    lower = vwap - deviations * sigma
    upper = vwap + deviations * sigma
    if not all(math.isfinite(value) for value in (lower, vwap, upper)):
        return None
    if not 0 < lower <= vwap <= upper:
        return None
    return (lower, vwap, upper)


def directional_reversal_pattern(series: Sequence[CandleBar], side: Side) -> bool:
    """Legacy directional reversal-candle judgment at the last closed bar.

    Parity port of the legacy VWAP band-fade gate
    (``trade/strategy/engines/vwap_band_reversion_signal.py::_directional_reversal``
    over ``trade/observe/analysis/reversal_candle.py::detect_reversal_candles``):
    fires when the last bar completes at least one directional pattern for the
    given side — hammer / pin bar / engulfing / three-bar star (mirrored for
    shorts as shooting star / bearish pin / bearish engulfing / evening star).
    Doji and inside-bar are direction-ambiguous and are excluded as evidence,
    not applied as a veto (a hammer that is also an inside bar still fires).
    Requires at least three closed bars, matching the legacy minimum.
    """
    if not isinstance(side, Side):
        raise ValueError("side must be Side")
    bars = tuple(series)
    if len(bars) < 3:
        return False
    first, previous, trigger = bars[-3], bars[-2], bars[-1]
    body = abs(trigger.close - trigger.open)
    full_range = trigger.high - trigger.low
    lower_shadow = min(trigger.close, trigger.open) - trigger.low
    upper_shadow = trigger.high - max(trigger.close, trigger.open)
    prev_body_hi = max(previous.open, previous.close)
    prev_body_lo = min(previous.open, previous.close)
    star_middle_small = (
        abs(previous.close - previous.open) < (previous.high - previous.low) * 0.3
    )
    if side is Side.LONG:
        if full_range > 0:
            # Hammer: lower shadow >= 2x body, upper shadow <= 0.5x body.
            if body > 0 and lower_shadow >= 2 * body and upper_shadow <= body * 0.5:
                return True
            # Bullish pin bar: lower shadow >= 60% of range, upper shadow <= 20%.
            if lower_shadow >= full_range * 0.60 and upper_shadow <= full_range * 0.20:
                return True
        # Bullish engulfing: bull body wraps the prior bear body.
        if (
            trigger.close > trigger.open
            and previous.close < previous.open
            and trigger.open <= prev_body_lo
            and trigger.close >= prev_body_hi
        ):
            return True
        # Morning star: bear + small middle + bull closing above the first body midpoint.
        return (
            first.close < first.open
            and star_middle_small
            and trigger.close > trigger.open
            and trigger.close > (first.open + first.close) / 2
        )
    if full_range > 0:
        # Shooting star: upper shadow >= 2x body, lower shadow <= 0.5x body.
        if body > 0 and upper_shadow >= 2 * body and lower_shadow <= body * 0.5:
            return True
        # Bearish pin bar: upper shadow >= 60% of range, lower shadow <= 20%.
        if upper_shadow >= full_range * 0.60 and lower_shadow <= full_range * 0.20:
            return True
    # Bearish engulfing: bear body wraps the prior bull body.
    if (
        trigger.close < trigger.open
        and previous.close > previous.open
        and trigger.open >= prev_body_hi
        and trigger.close <= prev_body_lo
    ):
        return True
    # Evening star: bull + small middle + bear closing below the first body midpoint.
    return (
        first.close > first.open
        and star_middle_small
        and trigger.close < trigger.open
        and trigger.close < (first.open + first.close) / 2
    )


# ── Approach-character classification organ (legacy support/resistance study) ──
_APPROACH_BARS = 6  # approach_character.py:44 _APPROACH_BARS — 6-bar speed window
_APPROACH_VOL_LOOKBACK = 20  # approach_character.py:45 _VOL_LOOKBACK
_APPROACH_RSI_PERIOD = 14  # approach_character.py:46 _RSI_PERIOD
# approach_character.py:47 _MIN_CANDLES = max(RSI+1, APPROACH_BARS+1, VOL_LOOKBACK+1) = 21.
_APPROACH_MIN_BARS = max(
    _APPROACH_RSI_PERIOD + 1, _APPROACH_BARS + 1, _APPROACH_VOL_LOOKBACK + 1
)
_APPROACH_SPEED_SHARP_PCT = 3.0  # approach_character.py:43 |6-bar move| >= 3% is sharp
_APPROACH_VOL_PANIC = 2.0  # approach_character.py:41 vol ratio >= 2x is panic
_APPROACH_VOL_CALM = 1.3  # approach_character.py:42 vol ratio < 1.3x is orderly
_APPROACH_RSI_OVERSOLD = 30.0  # approach_character.py:37 support panic RSI < 30
_APPROACH_RSI_OVERBOUGHT = 70.0  # approach_character.py:38 resistance panic RSI >= 70
_APPROACH_RSI_CALM_LO = 45.0  # approach_character.py:39 support orderly RSI >= 45
_APPROACH_RSI_CALM_HI = 55.0  # approach_character.py:40 resistance orderly RSI <= 55
_APPROACH_CHARACTERS = frozenset({"panic", "orderly", "neutral"})
_APPROACH_PREDICTS = frozenset({"break", "hold", "ambiguous"})
_APPROACH_APPROACHING = frozenset({"support", "resistance"})


@dataclass(frozen=True)
class ApproachCharacter:
    """Closed-bar approach-character classification (panic vs orderly vs neutral).

    Parity port of the legacy directional-approach classifier
    (``trade/observe/analysis/approach_character.py::classify_approach_character``,
    :50-140): a 6-bar price-speed, the last bar's volume ratio and Wilder RSI(14)
    decide whether price *approached* the nearest structure in an orderly (holds)
    or panic (breaks) manner, and ``thesis_aligned`` records whether the predicted
    post-approach direction agrees with the entry ``side``. The empirical
    thresholds are the legacy support/resistance study values (not tuned here).

    Volume convention is deliberately distinct from
    :func:`prior_window_mean_volume`: the ratio denominator is the *plain mean* of
    the 20 bars before the trigger (``volumes[-21:-1]``) with zero-volume bars
    *kept* (approach_character.py:84-86), whereas ``prior_window_mean_volume``
    drops zero-volume bars. Both exclude the trigger; the zero-drop difference is
    intentional and mirrors the legacy study, so this is not a dual source.
    """

    rsi: float
    vol_ratio: float
    approach_speed_pct: float
    approaching: str
    character: str
    predicts: str
    thesis_aligned: Optional[bool]

    def __post_init__(self) -> None:
        _finite(self.rsi, "approach rsi")
        _finite(self.vol_ratio, "approach vol_ratio")
        _finite(self.approach_speed_pct, "approach speed")
        if self.approaching not in _APPROACH_APPROACHING:
            raise ValueError("approach approaching must be support or resistance")
        if self.character not in _APPROACH_CHARACTERS:
            raise ValueError("approach character must be panic, orderly or neutral")
        if self.predicts not in _APPROACH_PREDICTS:
            raise ValueError("approach predicts must be break, hold or ambiguous")
        if self.thesis_aligned is not None and not isinstance(self.thesis_aligned, bool):
            raise ValueError("approach thesis_aligned must be a bool or None")


def classify_approach_character(
    series: Sequence[CandleBar], side: Side
) -> Optional[ApproachCharacter]:
    """Classify how price approached the nearest structure on the closed bar.

    ``None`` when there are fewer than ``_APPROACH_MIN_BARS`` (21) bars — the
    legacy insufficient-data path (approach_character.py:68-69), surfaced
    explicitly rather than as a silent neutral. The RSI is Wilder-smoothed, matching
    the legacy ``technical.rsi`` (SMA init then Wilder roll) reused as
    :func:`wilder_rsi`.
    """
    if not isinstance(side, Side):
        raise ValueError("side must be Side")
    bars = tuple(series)
    if len(bars) < _APPROACH_MIN_BARS:
        return None
    closes = [bar.close for bar in bars]
    volumes = [bar.volume for bar in bars]
    rsi_value = wilder_rsi(closes, _APPROACH_RSI_PERIOD)
    if rsi_value is None:
        return None
    prior_close = closes[-1 - _APPROACH_BARS]  # closes[-7] with _APPROACH_BARS = 6
    approach_speed_pct = 100.0 * (closes[-1] - prior_close) / prior_close
    # Plain mean of the 20 pre-trigger bars, zero-volume bars kept (see docstring).
    window = volumes[-1 - _APPROACH_VOL_LOOKBACK:-1]
    vol_avg = sum(window) / len(window) if window else 0.0
    vol_ratio = volumes[-1] / vol_avg if vol_avg > 0 else 1.0

    approaching = "support" if approach_speed_pct < 0 else "resistance"
    sharp = abs(approach_speed_pct) >= _APPROACH_SPEED_SHARP_PCT
    if approaching == "support":
        panic = vol_ratio >= _APPROACH_VOL_PANIC and sharp and rsi_value < _APPROACH_RSI_OVERSOLD
        orderly = (
            vol_ratio < _APPROACH_VOL_CALM and not sharp and rsi_value >= _APPROACH_RSI_CALM_LO
        )
    else:  # resistance mirror (approach_character.py:97-98; >=70 vs <30 asymmetry kept)
        panic = vol_ratio >= _APPROACH_VOL_PANIC and sharp and rsi_value >= _APPROACH_RSI_OVERBOUGHT
        orderly = (
            vol_ratio < _APPROACH_VOL_CALM and not sharp and rsi_value <= _APPROACH_RSI_CALM_HI
        )

    if panic:
        character, predicts = "panic", "break"
    elif orderly:
        character, predicts = "orderly", "hold"
    else:
        character, predicts = "neutral", "ambiguous"

    if predicts == "hold":
        post_dir = "up" if approaching == "support" else "down"
    elif predicts == "break":
        post_dir = "down" if approaching == "support" else "up"
    else:
        post_dir = None
    if post_dir is None:
        thesis_aligned: Optional[bool] = None
    else:
        thesis_aligned = (post_dir == "up" and side is Side.LONG) or (
            post_dir == "down" and side is Side.SHORT
        )
    return ApproachCharacter(
        rsi=rsi_value,
        vol_ratio=vol_ratio,
        approach_speed_pct=approach_speed_pct,
        approaching=approaching,
        character=character,
        predicts=predicts,
        thesis_aligned=thesis_aligned,
    )


# ── Short dead-cat volume-decay organ (legacy eval_short_setup_quality) ────────
_SHORT_BOUNCE_MIN_BARS = 10  # reversal_candle.py:198 len(candles) < 10 -> not healthy
_SHORT_BOUNCE_LONG_WINDOW = 20  # reversal_candle.py:203 avg20 = sum(vols[-20:]) / min(20, n)
_SHORT_BOUNCE_SHORT_WINDOW = 5  # reversal_candle.py:204 avg5 = sum(vols[-5:]) / 5
_SHORT_BOUNCE_RECENT_WINDOW = 10  # reversal_candle.py:209 min(close[-10:])
_SHORT_BOUNCE_DECAY_PCT = -10.0  # reversal_candle.py:213 healthy when vol_pct <= -10%
_SHORT_BOUNCE_FACTOR = 1.02  # reversal_candle.py:210 bouncing = price > recent_low * 1.02


@dataclass(frozen=True)
class ShortBounceVolState:
    """Short-setup volume-decay judgment for a dead-cat bounce.

    Parity port of the legacy volume half of
    ``trade/observe/analysis/reversal_candle.py::eval_short_setup_quality``
    (:196-224): a bounce (last close > the 10-bar low by 1.02x) is *healthy* for a
    short only when the recent 5-bar average volume has decayed at least 10% below
    the 20-bar average (a weak, low-conviction bounce); a non-bouncing (still
    falling) leg is healthy unconditionally. The volume averages are
    trigger-*included* (``vols[-20:]`` / ``vols[-5:]``) — the legacy convention —
    which is deliberately distinct from the trigger-excluded
    :func:`prior_window_mean_volume`; here the averages describe the bounce itself,
    so the trigger belongs in the window.
    """

    vol_pct: float
    bouncing: bool
    healthy: bool

    def __post_init__(self) -> None:
        _finite(self.vol_pct, "short bounce vol_pct")
        if not isinstance(self.bouncing, bool) or not isinstance(self.healthy, bool):
            raise ValueError("short bounce flags must be bool")


def short_bounce_vol_state(
    series: Sequence[CandleBar], price: float
) -> Optional[ShortBounceVolState]:
    """Judge whether a short dead-cat bounce is healthy on the closed bar.

    ``None`` when there are fewer than ``_SHORT_BOUNCE_MIN_BARS`` (10) bars — the
    legacy silent ``healthy=False`` default (reversal_candle.py:198-199), surfaced
    explicitly here so the caller fails closed rather than treating missing data as
    a healthy setup.
    """
    _finite(price, "short bounce price", positive=True)
    bars = tuple(series)
    if len(bars) < _SHORT_BOUNCE_MIN_BARS:
        return None
    count = len(bars)
    volumes = [bar.volume for bar in bars]
    avg_long = sum(volumes[-_SHORT_BOUNCE_LONG_WINDOW:]) / min(_SHORT_BOUNCE_LONG_WINDOW, count)
    avg_short = sum(volumes[-_SHORT_BOUNCE_SHORT_WINDOW:]) / _SHORT_BOUNCE_SHORT_WINDOW
    vol_pct = (avg_short / avg_long - 1.0) * 100.0 if avg_long > 0 else 0.0
    recent_low = min(bar.close for bar in bars[-_SHORT_BOUNCE_RECENT_WINDOW:])
    bouncing = price > recent_low * _SHORT_BOUNCE_FACTOR
    healthy = (vol_pct <= _SHORT_BOUNCE_DECAY_PCT) if bouncing else True
    return ShortBounceVolState(vol_pct=vol_pct, bouncing=bouncing, healthy=healthy)


def right_confirmed_pivots(
    series: Sequence[CandleBar],
    kind: PatternPivotKind,
    width: int,
    *,
    start_index: int = 0,
    end_index: Optional[int] = None,
) -> Tuple[PatternPivot, ...]:
    if not isinstance(kind, PatternPivotKind):
        raise ValueError("pivot kind must be PatternPivotKind")
    if isinstance(width, bool) or not isinstance(width, int) or width < 1:
        raise ValueError("pivot width must be a positive integer")
    end = len(series) if end_index is None else end_index
    if not 0 <= start_index <= end <= len(series):
        raise ValueError("pivot search bounds are invalid")
    values = tuple(
        bar.high if kind is PatternPivotKind.HIGH else bar.low for bar in series
    )
    found = []
    lower = max(start_index + width, width)
    upper = min(end - width, len(series) - width)
    for index in range(lower, upper):
        center = values[index]
        neighbours = values[index - width:index] + values[index + 1:index + width + 1]
        is_pivot = (
            all(center > value for value in neighbours)
            if kind is PatternPivotKind.HIGH
            else all(center < value for value in neighbours)
        )
        if is_pivot:
            found.append(
                PatternPivot(
                    kind=kind,
                    price=center,
                    bar_close_time=series[index].close_time,
                    confirmed_at=series[index + width].close_time,
                    source_index=index,
                )
            )
    return tuple(found)


def fit_pattern_line(
    pivots: Sequence[PatternPivot],
    role: PatternLineRole,
    *,
    fit_start: datetime,
    fit_end: datetime,
    tolerance_price: float,
    confirmation_index: int,
) -> Optional[PatternLine]:
    points = tuple(pivots)
    if len(points) < 2:
        return None
    mean_x = sum(item.source_index for item in points) / len(points)
    mean_y = sum(item.price for item in points) / len(points)
    variance = sum((item.source_index - mean_x) ** 2 for item in points)
    if variance <= 0:
        return None
    slope = sum(
        (item.source_index - mean_x) * (item.price - mean_y) for item in points
    ) / variance
    intercept = mean_y - slope * mean_x
    return PatternLine(
        role=role,
        slope_per_bar=slope,
        intercept=intercept,
        fit_start=fit_start,
        fit_end=fit_end,
        tolerance_price=tolerance_price,
        value_at_confirmation=slope * confirmation_index + intercept,
    )


def pattern_apex_index(
    upper_line: PatternLine,
    lower_line: PatternLine,
) -> Optional[float]:
    denominator = upper_line.slope_per_bar - lower_line.slope_per_bar
    if abs(denominator) <= 1e-15:
        return None
    value = (lower_line.intercept - upper_line.intercept) / denominator
    return value if math.isfinite(value) else None


def pattern_config_fingerprint(parameters: Mapping[str, float], names: Sequence[str]) -> str:
    payload = {}
    for name in sorted(set(names)):
        value = parameters[name]
        if not math.isfinite(float(value)):
            raise ValueError("pattern configuration must contain finite numbers")
        payload[name] = format(float(value), ".17g")
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


__all__ = [
    "ApproachCharacter",
    "BollingerBands",
    "PatternGeometry",
    "PatternLine",
    "PatternLineRole",
    "PatternPivot",
    "PatternPivotKind",
    "ShortBounceVolState",
    "SuperTrendPoint",
    "bollinger_bands",
    "bollinger_bandwidth_series",
    "classify_approach_character",
    "directional_reversal_pattern",
    "fit_pattern_line",
    "pattern_apex_index",
    "pattern_config_fingerprint",
    "prior_window_mean_volume",
    "right_confirmed_pivots",
    "short_bounce_vol_state",
    "supertrend",
    "vwap_sigma_band",
    "wilder_adx",
    "wilder_atr",
    "wilder_rsi",
]
