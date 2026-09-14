"""Shared causal geometry contracts for closed-bar chart-pattern weapons."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from collections.abc import Mapping, Sequence
from typing import Callable, Optional, Tuple

from auto_trade.market_data.indicators import (  # re-export (relocated to observe organ)
    warmed_wilder_adx,
    warmed_wilder_atr,
    wilder_adx,
    wilder_adx_lookback,
    wilder_atr,
    wilder_lookback,
)
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.strategies.models import Side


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


def supertrend_lookback(period: int) -> int:
    """Fixed Supertrend policy: ten periods, never below ATR warm-up.

    This makes the result independent of arbitrary fetch depth; it does not
    claim that a path-dependent state is identical to infinite history.
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("Supertrend period must be an integer of at least two")
    return max(period * 10, wilder_lookback(period))


def warmed_supertrend(
    series: Sequence[CandleBar], period: int, multiplier: float
) -> Optional[Tuple[SuperTrendPoint, ...]]:
    """Supertrend on one policy suffix, independent of arbitrary fetched prefix depth."""
    required = supertrend_lookback(period)
    if len(series) < required:
        return None
    return supertrend(tuple(series)[-required:], period, multiplier)


def wilder_rsi(values: Sequence[float], period: int) -> Optional[float]:
    """Wilder's smoothed RSI at the last closed value.

    Extracted from the L4 weapon's local ``_wilder_rsi`` (byte-parity) so band-fade
    weapons reuse one RSI definition; L4 migrated onto this organ 2026-08-04 (T3 투어)
    and the local copy is gone.

    ZERO DISPERSION ABSTAINS (2026-09-05, quant audit P9). A window whose closes never move
    (halted alt, frozen feed, a stub series) has ``average_gain == average_loss == 0``: the
    RS ratio is 0/0, undefined. The byte-parity code answered ``100.0`` — the MAXIMUM
    overbought reading — so a dead tape read as the most extreme momentum the organ can
    report, and the six consumers' ``rsi >= 70`` / ``rsi <= 30`` branches judged on it.
    A flat window is now an ABSTAIN (``None``), matching every other organ in this tree
    (``observe/robust_stats.robust_zscore`` returns ``None`` at MAD 0). ``100.0`` is kept for
    the case it genuinely means — gains with NO losses at all in the window.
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
    if average_gain == 0 and average_loss == 0:
        return None  # no dispersion -> no reading (see the docstring's 2026-09-05 note)
    if average_loss == 0:
        return 100.0
    ratio = average_gain / average_loss
    return 100.0 - 100.0 / (1.0 + ratio)


def warmed_wilder_rsi(values: Sequence[float], period: int) -> Optional[float]:
    """RSI over the shared fixed warm-up suffix, independent of older fetch depth."""
    required = wilder_lookback(period)
    if len(values) < required:
        return None
    return wilder_rsi(tuple(values)[-required:], period)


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
#
# U9-c 시간 선언 (값 불변). 이 organ 의 창은 **시간**으로 선언하고 봉 수를 그 TF 로 파생한다
# (``horizons.bars_in``). 선언 TF = **H1**: 이 organ 의 판정 TF 는 설계 SSOT §3.4 가 H1 로 잠갔고
# (``manage/service.py`` "🔴 TF lock — ``htf_candles`` (H1) ONLY"), 그 근거가 된 support/resistance
# 연구도 1h/daily 에서 69% 판별을 측정했다(intraday ~31-35%).
#
# ⚠️ **선언된 결함(§3-J latent coupling, S2)**: 같은 organ 을 A6 가 M15 로도 부른다
# (``weapons/A6_breakdown_short_swing/detectors.py`` ``classify_approach_character(available_15m,
# …)``). 파생 봉 수는 두 호출부에서 같은 6/20 이므로 **거동은 종전과 바이트 동일**이지만, 그
# 6봉이 H1 에서는 6시간이고 M15 에서는 90분이다 — 같은 숫자가 두 시간을 뜻한다. 이것을 값으로
# 고치는 것(= M15 호출부를 6시간짜리 24봉으로 올리는 것)은 **전략 판정**이라 값 불변 슬라이스인
# U9-c 의 범위가 아니다. 숨기지 않고 여기 적어 둔다(§3-O⑤: 숨김은 해결이 아니다).
_APPROACH_TIMEFRAME = Timeframe.H1
_APPROACH_SPEED_SECONDS = 6 * 60 * 60     # 6h — approach_character.py:44 구 6봉 속도 창
_APPROACH_VOL_SECONDS = 20 * 60 * 60      # 20h — approach_character.py:45 구 20봉 볼륨 기준선
_APPROACH_BARS = bars_in(_APPROACH_SPEED_SECONDS, _APPROACH_TIMEFRAME)
_APPROACH_VOL_LOOKBACK = bars_in(_APPROACH_VOL_SECONDS, _APPROACH_TIMEFRAME)
_APPROACH_RSI_PERIOD = 14  # approach_character.py:46 _RSI_PERIOD (P 계급 — 봉단위 관례)
# Legacy algebraic minimum was 21; the current contract widens only the RSI prefix
# to the shared fixed Wilder warm-up while keeping the 6/20-bar decision windows.
_APPROACH_MIN_BARS = max(
    wilder_lookback(_APPROACH_RSI_PERIOD),
    _APPROACH_BARS + 1,
    _APPROACH_VOL_LOOKBACK + 1,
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

    ``None`` when there are fewer than ``_APPROACH_MIN_BARS`` (140 for the default
    RSI14) bars.  This is the legacy insufficient-data path widened by the shared
    fixed Wilder warm-up, surfaced explicitly rather than as a silent neutral.  The
    6-bar speed and 20-bar volume decision suffixes are unchanged.
    """
    if not isinstance(side, Side):
        raise ValueError("side must be Side")
    bars = tuple(series)
    if len(bars) < _APPROACH_MIN_BARS:
        return None
    closes = [bar.close for bar in bars]
    volumes = [bar.volume for bar in bars]
    rsi_value = warmed_wilder_rsi(closes, _APPROACH_RSI_PERIOD)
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
#
# U9-c 시간 선언 (값 불변). 선언 TF = **M15**: 이 organ 의 유일한 호출부가 A6 의 15m 레인이다
# (``weapons/A6_breakdown_short_swing/detectors.py`` ``short_bounce_vol_state(bars_15m[:-1], …)``)
# — 호출부가 하나뿐이라 선언 TF 에 모호함이 없다. 값은 구 리터럴과 동일하다.
_SHORT_BOUNCE_TIMEFRAME = Timeframe.M15
_SHORT_BOUNCE_MIN_SECONDS = 150 * 60      # 2.5h — reversal_candle.py:198 구 10봉 하한
_SHORT_BOUNCE_LONG_SECONDS = 5 * 60 * 60  # 5h — reversal_candle.py:203 구 20봉 평균
_SHORT_BOUNCE_SHORT_SECONDS = 75 * 60     # 75분 — reversal_candle.py:204 구 5봉 평균
_SHORT_BOUNCE_RECENT_SECONDS = 150 * 60   # 2.5h — reversal_candle.py:209 구 10봉 저가
_SHORT_BOUNCE_MIN_BARS = bars_in(_SHORT_BOUNCE_MIN_SECONDS, _SHORT_BOUNCE_TIMEFRAME)
_SHORT_BOUNCE_LONG_WINDOW = bars_in(_SHORT_BOUNCE_LONG_SECONDS, _SHORT_BOUNCE_TIMEFRAME)
_SHORT_BOUNCE_SHORT_WINDOW = bars_in(_SHORT_BOUNCE_SHORT_SECONDS, _SHORT_BOUNCE_TIMEFRAME)
_SHORT_BOUNCE_RECENT_WINDOW = bars_in(_SHORT_BOUNCE_RECENT_SECONDS, _SHORT_BOUNCE_TIMEFRAME)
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



# ── 미러 detector 커널 (C1/C2 상하 대칭 쌍의 공용 기하) ──────────────────────────
#
# C1 의 double top/bottom · head&shoulders/inverse · rising/falling wedge 와 C2 의 bear/bull
# flag · descending/ascending triangle 은 **같은 기하를 가격축에서 뒤집은 것**이다(무기 파일의
# docstring 이 이미 "Price-axis mirror of ..." 라고 말한다). 종전에는 그 쌍이 각각 통째로
# 복제돼 있어 한쪽만 고친 판정이 다른 쪽에 안 닿는 이원화가 열려 있었다.
#
# 무엇을 여기로 옮기고 무엇을 무기에 남기나 (S08 §⑤(b) 처방 그대로):
#   * 여기(공용) = 부호·비교연산자만 다른 **기하 계산**. 축은 :class:`MirrorAxis` 하나로 받는다.
#   * 무기(남김) = ``detector_id`` · **abstain 가드 코드명**(census 계보 키) · ``parameter(...)``
#     다이얼 읽기(AST 인구조사 가시성) · 마지막 height/measured 가드(쌍마다 코드가 다르다) ·
#     ``PatternGeometry``/앵커/emit 조립.
# 커널은 가드 코드를 모른다: 실패는 :class:`MirrorReject` 의 **중립 key + margin** 으로 돌려주고,
# 무기가 그 key 를 자기 코드명으로 옮긴다(무기별 매핑 표는 커널의 ``*_REJECTS`` 전량을 덮어야
# 하며 그 전수성은 테스트가 잠근다).


class MirrorAxis(str, Enum):
    """가격축 방향 — 미러 쌍의 커널에 부호와 비교 방향을 주는 유일한 인자.

    ``BEARISH`` = 천장형/이탈/SHORT(더블탑·H&S·상승쐐기·베어플래그·하락삼각), ``BULLISH`` =
    바닥형/돌파/LONG(그 미러). ``sign`` 은 "패턴이 노리는 방향"을 +1/-1 로 표현해 부등호를
    한 벌로 만든다.
    """

    BEARISH = "bearish"
    BULLISH = "bullish"

    @property
    def sign(self) -> float:
        return 1.0 if self is MirrorAxis.BEARISH else -1.0

    @property
    def side(self) -> Side:
        return Side.SHORT if self is MirrorAxis.BEARISH else Side.LONG

    @property
    def pivot_kind(self) -> PatternPivotKind:
        """패턴을 정의하는 극점 종류(더블탑의 두 고점 / 더블바텀의 두 저점)."""
        return (
            PatternPivotKind.HIGH
            if self is MirrorAxis.BEARISH
            else PatternPivotKind.LOW
        )

    @property
    def counter_kind(self) -> PatternPivotKind:
        """반대쪽 극점 종류(넥라인이 앉는 축)."""
        return (
            PatternPivotKind.LOW
            if self is MirrorAxis.BEARISH
            else PatternPivotKind.HIGH
        )

    def outermost(self, values: Sequence[float]) -> float:
        """패턴 방향에서 가장 바깥값 — 천장형은 최대, 바닥형은 최소."""
        return max(values) if self is MirrorAxis.BEARISH else min(values)

    def counter_value(self, bar: CandleBar) -> float:
        return bar.low if self is MirrorAxis.BEARISH else bar.high

    def counter_extreme_index(
        self, series: Sequence[CandleBar], start: int, end: int
    ) -> int:
        """``[start, end]`` 에서 넥라인이 앉는 봉 — 천장형은 최저 저가, 바닥형은 최고 고가."""
        span = range(start, end + 1)
        if self is MirrorAxis.BEARISH:
            return min(span, key=lambda index: series[index].low)
        return max(span, key=lambda index: series[index].high)

    def broke(self, close: float, boundary: float, tolerance: float) -> bool:
        """종가가 허용치를 넘어 경계를 **관통**했는가(천장형은 아래로, 바닥형은 위로)."""
        if self is MirrorAxis.BEARISH:
            return close < boundary - tolerance
        return close > boundary + tolerance

    def boundary_line(self, upper: PatternLine, lower: PatternLine) -> PatternLine:
        """가격이 뚫고 나가는 선(천장형=지지선, 바닥형=저항선)."""
        return lower if self is MirrorAxis.BEARISH else upper

    def counter_line(self, upper: PatternLine, lower: PatternLine) -> PatternLine:
        """무효화가 앉는 반대편 선."""
        return upper if self is MirrorAxis.BEARISH else lower


@dataclass(frozen=True)
class MirrorReject:
    """커널이 멈춘 지점 — **중립 key** 와 그 가드의 마진(문턱 가드일 때만)."""

    key: str
    margin: float | None = None

    def __post_init__(self) -> None:
        _text(self.key, "reject key")
        if self.margin is not None and not math.isfinite(float(self.margin)):
            raise ValueError("reject margin must be finite or None")


def directional_prior_trend(
    fit: Sequence[CandleBar],
    formation_start_index: int,
    *,
    rising: bool,
    lookback: int,
    min_move_atr: float,
    directional_step_fraction: float,
    atr: float,
) -> bool:
    """형성 구간 **앞**에 선언한 방향의 추세가 있었는가 (선행 상승/하락추세 한 벌).

    ``rising`` 은 **선행 추세 자신의 방향**이지 패턴 축이 아니다 — 반전형(C1 더블탑)은 선행
    상승을, 지속형(C2 베어플래그)은 선행 하락을 요구하므로 그 관계는 무기가 선언한다. 판정은
    부호 하나로 뒤집히는 같은 식이다(이동폭 ≥ ``min_move_atr × ATR`` ∧ 방향 스텝 비율 충족).
    """
    end = max(1, formation_start_index)
    start = end - lookback
    if start < 0:
        return False
    window = tuple(item.close for item in fit[start:end])
    if len(window) < lookback:
        return False
    sign = 1.0 if rising else -1.0
    steps = sum(sign * (right - left) > 0 for left, right in zip(window, window[1:]))
    required_steps = math.ceil((len(window) - 1) * directional_step_fraction)
    return (
        sign * (window[-1] - window[0]) >= min_move_atr * atr
        and steps >= required_steps
    )


#: 커널이 낼 수 있는 중립 reject key 전량 — 무기 매핑표의 전수성 검사가 이 집합을 쓴다.
DOUBLE_PATTERN_REJECTS: frozenset[str] = frozenset(
    {
        "pivots_insufficient",
        "separation_below_min",
        "age_above_max",
        "pivots_not_equal",
        "no_prior_trend",
        "no_break",
    }
)


@dataclass(frozen=True)
class DoublePatternSolution:
    first: PatternPivot
    second: PatternPivot
    neckline_index: int
    neckline: float
    invalidation: float
    height: float
    line_tolerance: float


def solve_double_pattern(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    *,
    axis: MirrorAxis,
    atr: float,
    formation_lookback: int,
    pivot_width: int,
    min_separation: int,
    max_age: int,
    tolerance_atr: float,
    tolerance_fraction: float,
    neckline_tolerance_atr: float,
    prior_trend: Callable[[int], bool],
) -> MirrorReject | DoublePatternSolution:
    """더블 탑/바텀 — 같은 높이의 두 극점 + 넥라인 관통.

    ``height`` 는 축 방향 양수(넥라인에서 무효화 경계까지)이며, 목표(``measured``)와 그
    비양수 가드는 **무기가 소유한다**(쌍마다 가드 코드가 다르다).
    """
    start = max(0, len(fit) - formation_lookback)
    pivots = right_confirmed_pivots(
        fit, axis.pivot_kind, pivot_width, start_index=start
    )
    if len(pivots) < 2:
        return MirrorReject("pivots_insufficient")
    first, second = pivots[-2:]
    separation = second.source_index - first.source_index
    age = len(fit) - 1 - second.source_index
    if separation < min_separation:
        return MirrorReject(
            "separation_below_min",
            separation / min_separation if min_separation > 0 else None,
        )
    if age > max_age:
        return MirrorReject("age_above_max", max_age / age if age > 0 else None)
    tolerance = max(tolerance_atr * atr, tolerance_fraction * second.price)
    gap = abs(first.price - second.price)
    if gap > tolerance:
        return MirrorReject("pivots_not_equal", tolerance / gap if gap > 0 else None)
    if not prior_trend(first.source_index):
        return MirrorReject("no_prior_trend")
    neckline_index = axis.counter_extreme_index(
        fit, first.source_index, second.source_index
    )
    neckline = axis.counter_value(fit[neckline_index])
    line_tolerance = neckline_tolerance_atr * atr
    if not axis.broke(trigger.close, neckline, line_tolerance):
        return MirrorReject("no_break")
    invalidation = axis.outermost((first.price, second.price))
    return DoublePatternSolution(
        first=first,
        second=second,
        neckline_index=neckline_index,
        neckline=neckline,
        invalidation=invalidation,
        height=axis.sign * (invalidation - neckline),
        line_tolerance=line_tolerance,
    )


HEAD_SHOULDERS_REJECTS: frozenset[str] = frozenset(
    {
        "pivots_insufficient",
        "separation_below_min",
        "age_above_max",
        "head_not_beyond_shoulders",
        "shoulders_not_level",
        "no_prior_trend",
        "no_break",
    }
)


@dataclass(frozen=True)
class HeadShouldersSolution:
    left: PatternPivot
    head: PatternPivot
    right: PatternPivot
    counter_indices: tuple[int, int]
    neckline: float
    height: float
    line_tolerance: float


def solve_head_shoulders(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    *,
    axis: MirrorAxis,
    atr: float,
    formation_lookback: int,
    pivot_width: int,
    min_separation: int,
    max_age: int,
    head_margin_atr: float,
    shoulder_tolerance_atr: float,
    shoulder_tolerance_fraction: float,
    neckline_tolerance_atr: float,
    prior_trend: Callable[[int], bool],
) -> MirrorReject | HeadShouldersSolution:
    """머리어깨형 / 역머리어깨형 — 축 방향으로 튀어나온 머리 + 수평 어깨 + 넥라인 관통."""
    start = max(0, len(fit) - formation_lookback)
    pivots = right_confirmed_pivots(
        fit, axis.pivot_kind, pivot_width, start_index=start
    )
    if len(pivots) < 3:
        return MirrorReject("pivots_insufficient")
    left, head, right = pivots[-3:]
    left_gap = head.source_index - left.source_index
    right_gap = right.source_index - head.source_index
    shoulder_age = len(fit) - 1 - right.source_index
    if left_gap < min_separation or right_gap < min_separation:
        return MirrorReject(
            "separation_below_min",
            min(left_gap, right_gap) / min_separation if min_separation > 0 else None,
        )
    if shoulder_age > max_age:
        return MirrorReject(
            "age_above_max", max_age / shoulder_age if shoulder_age > 0 else None
        )
    head_margin = head_margin_atr * atr
    if not (
        axis.sign * (head.price - left.price) > head_margin
        and axis.sign * (head.price - right.price) > head_margin
    ):
        head_excess = axis.sign * (
            head.price - axis.outermost((left.price, right.price))
        )
        return MirrorReject(
            "head_not_beyond_shoulders",
            head_excess / head_margin if head_margin > 0 else None,
        )
    shoulder_tolerance = max(
        shoulder_tolerance_atr * atr, shoulder_tolerance_fraction * head.price
    )
    shoulder_gap = abs(left.price - right.price)
    if shoulder_gap > shoulder_tolerance:
        return MirrorReject(
            "shoulders_not_level",
            shoulder_tolerance / shoulder_gap if shoulder_gap > 0 else None,
        )
    if not prior_trend(left.source_index):
        return MirrorReject("no_prior_trend")
    first_index = axis.counter_extreme_index(fit, left.source_index, head.source_index)
    second_index = axis.counter_extreme_index(
        fit, head.source_index, right.source_index
    )
    neckline = (
        axis.counter_value(fit[first_index]) + axis.counter_value(fit[second_index])
    ) / 2.0
    line_tolerance = neckline_tolerance_atr * atr
    if not axis.broke(trigger.close, neckline, line_tolerance):
        return MirrorReject("no_break")
    return HeadShouldersSolution(
        left=left,
        head=head,
        right=right,
        counter_indices=(first_index, second_index),
        neckline=neckline,
        height=axis.sign * (head.price - neckline),
        line_tolerance=line_tolerance,
    )


WEDGE_REJECTS: frozenset[str] = frozenset(
    {
        "pivots_insufficient",
        "line_unavailable",
        "no_wedge_slope",
        "apex_missing",
        "apex_behind_confirmation",
        "apex_beyond_horizon",
        "no_break",
        "lines_crossed",
        "no_prior_trend",
    }
)


@dataclass(frozen=True)
class WedgeSolution:
    highs: tuple[PatternPivot, ...]
    lows: tuple[PatternPivot, ...]
    upper: PatternLine
    lower: PatternLine
    apex_index: float
    boundary_at_break: float
    counter_at_break: float
    formation_start_index: int
    line_tolerance: float


def solve_wedge(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    *,
    axis: MirrorAxis,
    atr: float,
    formation_lookback: int,
    pivot_width: int,
    slope_threshold_atr: float,
    apex_max_horizon_bars: int,
    neckline_tolerance_atr: float,
    prior_trend: Callable[[int], bool],
) -> MirrorReject | WedgeSolution:
    """상승쐐기 / 하락쐐기 — 두 선이 같은 방향으로 기울고 수렴하다 경계를 관통.

    선의 **순서**(지지선 기울기 > 저항선 기울기)와 교차 가드(위 선이 아래 선 위)는 축에
    무관하다 — 상승쐐기의 "지지가 더 가파르게 오른다"와 하락쐐기의 "저항이 더 가파르게
    내린다"는 같은 부등식이다.
    """
    start = max(0, len(fit) - formation_lookback)
    highs = right_confirmed_pivots(
        fit, PatternPivotKind.HIGH, pivot_width, start_index=start
    )
    lows = right_confirmed_pivots(
        fit, PatternPivotKind.LOW, pivot_width, start_index=start
    )
    if len(highs) < 3 or len(lows) < 3:
        return MirrorReject("pivots_insufficient")
    highs = highs[-4:]
    lows = lows[-4:]
    line_tolerance = neckline_tolerance_atr * atr
    upper = fit_pattern_line(
        highs,
        PatternLineRole.RESISTANCE,
        fit_start=fit[start].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=line_tolerance,
        confirmation_index=len(fit),
    )
    lower = fit_pattern_line(
        lows,
        PatternLineRole.SUPPORT,
        fit_start=fit[start].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=line_tolerance,
        confirmation_index=len(fit),
    )
    if upper is None or lower is None:
        return MirrorReject("line_unavailable")
    threshold = slope_threshold_atr * atr
    if not (
        axis.sign * upper.slope_per_bar > threshold
        and axis.sign * lower.slope_per_bar > threshold
        and lower.slope_per_bar > upper.slope_per_bar
    ):
        # 기울기 다이얼만 비율을 갖는다(선의 ORDERING 은 문턱이 아니다). 두 선이 다 놓치면
        # 구속하는(가장 작은) 비율을 보고한다.
        slope_ratios = [
            axis.sign * slope / threshold
            for slope in (upper.slope_per_bar, lower.slope_per_bar)
            if threshold > 0 and axis.sign * slope <= threshold
        ]
        return MirrorReject(
            "no_wedge_slope", min(slope_ratios) if slope_ratios else None
        )
    apex = pattern_apex_index(upper, lower)
    apex_horizon_limit = len(fit) - 1 + apex_max_horizon_bars
    if apex is None or apex <= len(fit) - 1 or apex > apex_horizon_limit:
        # 선이 수렴하지 않거나, 확정봉 뒤에서 / 지평 다이얼 너머에서 수렴한다.
        # 지평 다이얼만 비율을 갖는다 — 나머지 두 원인은 부재다.
        apex_distance = apex - (len(fit) - 1) if apex is not None else 0.0
        return MirrorReject(
            "apex_missing"
            if apex is None
            else "apex_behind_confirmation"
            if apex <= len(fit) - 1
            else "apex_beyond_horizon",
            (
                apex_max_horizon_bars / apex_distance
                if apex is not None
                and apex > apex_horizon_limit
                and apex_distance > 0
                else None
            ),
        )
    boundary_at_break = axis.boundary_line(upper, lower).value_at(len(fit))
    counter_at_break = axis.counter_line(upper, lower).value_at(len(fit))
    if not axis.broke(trigger.close, boundary_at_break, line_tolerance):
        return MirrorReject("no_break")
    if upper.value_at(len(fit)) <= lower.value_at(len(fit)):
        return MirrorReject("lines_crossed")
    formation_start_index = min(highs[0].source_index, lows[0].source_index)
    if not prior_trend(formation_start_index):
        return MirrorReject("no_prior_trend")
    return WedgeSolution(
        highs=highs,
        lows=lows,
        upper=upper,
        lower=lower,
        apex_index=apex,
        boundary_at_break=boundary_at_break,
        counter_at_break=counter_at_break,
        formation_start_index=formation_start_index,
        line_tolerance=line_tolerance,
    )


FLAG_REJECTS: frozenset[str] = frozenset(
    {
        "window_below_minimum",
        "no_prior_trend",
        "pole_below_min",
        "flag_range_above_max",
        "line_unavailable",
        "flag_not_counter_trend",
        "lines_not_parallel",
        "no_break",
    }
)


@dataclass(frozen=True)
class FlagSolution:
    pole_start: int
    pole_end: int
    flag_start: int
    pole_length: float
    upper: PatternLine
    lower: PatternLine
    neckline: float
    invalidation: float
    line_tolerance: float


def flag_edge_pivots(
    fit: Sequence[CandleBar], flag_start: int, kind: PatternPivotKind
) -> tuple[PatternPivot, ...]:
    """깃발의 두 끝 봉을 선 적합용 pivot 으로 — 깃발은 pivot 탐색이 아니라 구간 양끝이다."""
    confirmation_index = len(fit) - 1
    return tuple(
        PatternPivot(
            kind=kind,
            price=fit[index].high if kind is PatternPivotKind.HIGH else fit[index].low,
            bar_close_time=fit[index].close_time,
            confirmed_at=fit[confirmation_index].close_time,
            source_index=index,
        )
        for index in (flag_start, len(fit) - 1)
    )


def solve_flag(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    *,
    axis: MirrorAxis,
    atr: float,
    prior_lookback: int,
    pole_bars: int,
    flag_bars: int,
    pole_min_atr: float,
    max_range_atr: float,
    parallel_tolerance_atr: float,
    neckline_tolerance_atr: float,
    prior_trend: Callable[[int], bool],
) -> MirrorReject | FlagSolution:
    """베어 / 불 플래그 — 축 방향의 깃대 + 역방향으로 기운 평행 깃발 + 경계 관통."""
    flag_start = len(fit) - flag_bars
    pole_start = flag_start - pole_bars
    pole_end = flag_start - 1
    if pole_start < prior_lookback:
        return MirrorReject("window_below_minimum")
    if not prior_trend(pole_start):
        return MirrorReject("no_prior_trend")
    pole_length = axis.sign * (fit[pole_start].close - fit[pole_end].close)
    pole_minimum = pole_min_atr * atr
    if pole_length < pole_minimum:
        return MirrorReject(
            "pole_below_min", pole_length / pole_minimum if pole_minimum > 0 else None
        )
    flag = fit[flag_start:]
    flag_range = max(item.high for item in flag) - min(item.low for item in flag)
    flag_range_limit = max_range_atr * atr
    if flag_range > flag_range_limit:
        return MirrorReject(
            "flag_range_above_max",
            flag_range_limit / flag_range if flag_range > 0 else None,
        )
    line_tolerance = neckline_tolerance_atr * atr
    upper = fit_pattern_line(
        flag_edge_pivots(fit, flag_start, PatternPivotKind.HIGH),
        PatternLineRole.RESISTANCE,
        fit_start=fit[flag_start].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=line_tolerance,
        confirmation_index=len(fit),
    )
    lower = fit_pattern_line(
        flag_edge_pivots(fit, flag_start, PatternPivotKind.LOW),
        PatternLineRole.SUPPORT,
        fit_start=fit[flag_start].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=line_tolerance,
        confirmation_index=len(fit),
    )
    if upper is None or lower is None:
        return MirrorReject("line_unavailable")
    if axis.sign * upper.slope_per_bar < 0 or axis.sign * lower.slope_per_bar < 0:
        return MirrorReject("flag_not_counter_trend")
    slope_gap = abs(upper.slope_per_bar - lower.slope_per_bar)
    parallel_tolerance = parallel_tolerance_atr * atr
    if slope_gap > parallel_tolerance:
        return MirrorReject(
            "lines_not_parallel",
            parallel_tolerance / slope_gap if slope_gap > 0 else None,
        )
    neckline = axis.boundary_line(upper, lower).value_at(len(fit))
    invalidation = axis.counter_line(upper, lower).value_at(len(fit))
    if axis.sign * (invalidation - neckline) <= 0 or not axis.broke(
        trigger.close, neckline, line_tolerance
    ):
        return MirrorReject("no_break")
    return FlagSolution(
        pole_start=pole_start,
        pole_end=pole_end,
        flag_start=flag_start,
        pole_length=pole_length,
        upper=upper,
        lower=lower,
        neckline=neckline,
        invalidation=invalidation,
        line_tolerance=line_tolerance,
    )


TRIANGLE_REJECTS: frozenset[str] = frozenset(
    {
        "pivots_insufficient",
        "sloping_side_not_directional",
        "flat_side_not_flat",
        "no_prior_trend",
        "line_unavailable",
        "flat_line_not_flat",
        "sloping_line_not_directional",
        "apex_out_of_horizon",
        "no_break",
    }
)


@dataclass(frozen=True)
class TriangleSolution:
    highs: tuple[PatternPivot, ...]
    lows: tuple[PatternPivot, ...]
    upper: PatternLine
    lower: PatternLine
    apex_index: float
    formation_start_index: int
    neckline: float
    invalidation: float
    height: float
    line_tolerance: float


def solve_triangle(
    fit: Sequence[CandleBar],
    trigger: CandleBar,
    *,
    axis: MirrorAxis,
    atr: float,
    formation_lookback: int,
    pivot_width: int,
    flat_tolerance_atr: float,
    flat_slope_atr: float,
    directional_slope_atr: float,
    apex_max_horizon_bars: int,
    neckline_tolerance_atr: float,
    prior_trend: Callable[[int], bool],
) -> MirrorReject | TriangleSolution:
    """하락삼각 / 상승삼각 — 축 방향으로 기우는 한 변 + 수평인 반대 변 + 경계 관통."""
    start = max(0, len(fit) - formation_lookback)
    highs = right_confirmed_pivots(
        fit, PatternPivotKind.HIGH, pivot_width, start_index=start
    )
    lows = right_confirmed_pivots(
        fit, PatternPivotKind.LOW, pivot_width, start_index=start
    )
    if len(highs) < 3 or len(lows) < 3:
        return MirrorReject("pivots_insufficient")
    highs = highs[-4:]
    lows = lows[-4:]
    sloping_pivots = highs if axis is MirrorAxis.BEARISH else lows
    flat_pivots = lows if axis is MirrorAxis.BEARISH else highs
    if not all(
        axis.sign * (left.price - right.price) > 0
        for left, right in zip(sloping_pivots, sloping_pivots[1:])
    ):
        return MirrorReject("sloping_side_not_directional")
    flat_spread = max(item.price for item in flat_pivots) - min(
        item.price for item in flat_pivots
    )
    flat_tolerance = flat_tolerance_atr * atr
    if flat_spread > flat_tolerance:
        return MirrorReject(
            "flat_side_not_flat",
            flat_tolerance / flat_spread if flat_spread > 0 else None,
        )
    formation_start_index = min(highs[0].source_index, lows[0].source_index)
    if not prior_trend(formation_start_index):
        return MirrorReject("no_prior_trend")
    line_tolerance = neckline_tolerance_atr * atr
    upper = fit_pattern_line(
        highs,
        PatternLineRole.RESISTANCE,
        fit_start=fit[formation_start_index].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=line_tolerance,
        confirmation_index=len(fit),
    )
    lower = fit_pattern_line(
        lows,
        PatternLineRole.SUPPORT,
        fit_start=fit[formation_start_index].close_time,
        fit_end=fit[-1].close_time,
        tolerance_price=line_tolerance,
        confirmation_index=len(fit),
    )
    if upper is None or lower is None:
        return MirrorReject("line_unavailable")
    # 삼각형은 쐐기·플래그와 달리 **평평한 변**이 가격이 뚫는 경계다(하락삼각 = 수평 지지
    # 이탈, 상승삼각 = 수평 저항 돌파) — 기우는 변이 무효화를 쥔다.
    flat_line = axis.boundary_line(upper, lower)
    sloping_line = axis.counter_line(upper, lower)
    flat_limit = flat_slope_atr * atr
    directional_limit = directional_slope_atr * atr
    if abs(flat_line.slope_per_bar) >= flat_limit:
        return MirrorReject(
            "flat_line_not_flat",
            flat_limit / abs(flat_line.slope_per_bar)
            if flat_line.slope_per_bar
            else None,
        )
    if axis.sign * sloping_line.slope_per_bar > -directional_limit:
        # 기우는 변의 **진행률**에 대한 최소측: 축 방향으로 최소 ``directional_limit``/봉.
        return MirrorReject(
            "sloping_line_not_directional",
            -axis.sign * sloping_line.slope_per_bar / directional_limit
            if directional_limit > 0
            else None,
        )
    apex = pattern_apex_index(upper, lower)
    latest_pivot = max(item.source_index for item in highs + lows)
    apex_horizon_limit = len(fit) - 1 + apex_max_horizon_bars
    if apex is None or apex <= latest_pivot or apex > apex_horizon_limit:
        # 지평 다이얼만 비율을 갖는다 — 부재하거나 뒤로 수렴하는 apex 는 문턱 미달이 아니다.
        apex_distance = apex - (len(fit) - 1) if apex is not None else 0.0
        return MirrorReject(
            "apex_out_of_horizon",
            (
                apex_max_horizon_bars / apex_distance
                if apex is not None
                and apex > apex_horizon_limit
                and apex_distance > 0
                else None
            ),
        )
    neckline = flat_line.value_at(len(fit))
    invalidation = sloping_line.value_at(len(fit))
    if axis.sign * (invalidation - neckline) <= 0 or not axis.broke(
        trigger.close, neckline, line_tolerance
    ):
        return MirrorReject("no_break")
    return TriangleSolution(
        highs=highs,
        lows=lows,
        upper=upper,
        lower=lower,
        apex_index=apex,
        formation_start_index=formation_start_index,
        neckline=neckline,
        invalidation=invalidation,
        height=max(item.price for item in highs) - min(item.price for item in lows),
        line_tolerance=line_tolerance,
    )


__all__ = [
    "ApproachCharacter",
    "BollingerBands",
    "DOUBLE_PATTERN_REJECTS",
    "DoublePatternSolution",
    "FLAG_REJECTS",
    "FlagSolution",
    "HEAD_SHOULDERS_REJECTS",
    "HeadShouldersSolution",
    "MirrorAxis",
    "MirrorReject",
    "PatternGeometry",
    "PatternLine",
    "PatternLineRole",
    "PatternPivot",
    "PatternPivotKind",
    "ShortBounceVolState",
    "SuperTrendPoint",
    "TRIANGLE_REJECTS",
    "TriangleSolution",
    "WEDGE_REJECTS",
    "WedgeSolution",
    "bollinger_bands",
    "bollinger_bandwidth_series",
    "classify_approach_character",
    "directional_prior_trend",
    "directional_reversal_pattern",
    "fit_pattern_line",
    "flag_edge_pivots",
    "pattern_apex_index",
    "pattern_config_fingerprint",
    "prior_window_mean_volume",
    "right_confirmed_pivots",
    "short_bounce_vol_state",
    "solve_double_pattern",
    "solve_flag",
    "solve_head_shoulders",
    "solve_triangle",
    "solve_wedge",
    "supertrend",
    "supertrend_lookback",
    "vwap_sigma_band",
    "warmed_supertrend",
    "warmed_wilder_adx",
    "warmed_wilder_atr",
    "warmed_wilder_rsi",
    "wilder_adx",
    "wilder_adx_lookback",
    "wilder_atr",
    "wilder_lookback",
    "wilder_rsi",
]
