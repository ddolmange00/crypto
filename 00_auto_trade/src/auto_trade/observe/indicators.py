"""Layer-neutral pure indicator math — values only, no judgment/direction/policy.

This is the single home for the pure technical-analysis math that both the observe
layer (``observe/conditions.py`` regime facts) and the strategy layer (``weapons``)
share. Keeping it in ``observe`` preserves the strict ``strategy -> observe`` one-way
DAG demanded by the "value = observe / judgment = strategy" boundary rule
(``01_flow_V3/03_strategy/plan.md`` §S7-0): a pure indicator returns a *number*, never
a decision, so it belongs to the fact layer. ``strategy/pattern_primitives`` re-exports
:func:`wilder_adx` and :func:`wilder_atr` from here so existing weapon/test import paths
are byte-unchanged (single ATR/ADX home — no dual implementation).

Both organs are pure functions with no wall-clock, disk or mutable state — the same
closed-bar input always yields the same output (replay-deterministic).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Optional

from auto_trade.observe.models import CandleBar


def wilder_adx(series: Sequence[CandleBar], period: int) -> Optional[float]:
    """Wilder ADX at the last closed bar (byte-identical algorithm to the legacy
    ``trade/observe/analysis/indicators.py::adx`` value axis: same +DM/-DM/TR
    definition, Wilder SMA-init then EMA smoothing, DX then ADX). ``None`` when there
    are fewer than ``2 * period + 1`` bars or the smoothing degenerates.

    Relocated verbatim from ``strategy/pattern_primitives.py`` (Stage 3 slice 31,
    Option B): it is layer-neutral value math, so it now lives in the observe layer
    and ``pattern_primitives`` re-exports it. No behaviour change — the parity organ
    tests and every weapon that imports it keep passing unchanged.
    """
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


def wilder_atr(series: Sequence[CandleBar], period: int) -> Optional[float]:
    """Wilder Average True Range at the last closed bar (the single ATR SSOT).

    ``TR = max(high - low, |high - prev_close|, |low - prev_close|)`` per bar; the
    first ``period`` true ranges seed a simple mean (Wilder init), then Wilder EMA
    smoothing (``ATR = ((period - 1) * ATR + TR) / period``) — the identical
    smoothing style and ``period`` contract as :func:`wilder_adx`. This is the single
    home so the strategy weapons (``strategy/pattern_primitives`` re-exports it) and the
    08 payoff trail share one ATR definition (byte-identical, replay-deterministic).

    Closed-bar contract: ``series`` must contain only confirmed candles (sliced to the
    coherent watermark). ATR consumes the last bar, so passing an unclosed candle is a
    lookahead-class error.

    ``None`` when there are fewer than ``period + 1`` bars, or the smoothed ATR is not
    finite/positive (a zero-volatility window is not a usable buffer — the caller fails
    closed rather than trailing with a zero buffer). ``period`` below 2 raises.
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("ATR period must be an integer of at least two")
    if len(series) < period + 1:
        return None
    true_ranges = [
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(series, series[1:])
    ]
    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = ((period - 1) * atr + tr) / period
    return atr if math.isfinite(atr) and atr > 0 else None


def confirmed_swing_lows(
    series: Sequence[CandleBar], k: int
) -> tuple[tuple[int, float], ...]:
    """Confirmed pivot lows as ``(bar_index, pivot_low)`` in time order.

    Index ``i`` is a pivot low when ``low[i]`` is **strictly** below every one of the
    ``k`` bars on each side. Strictness means an equal-low neighbour abstains
    conservatively (a tie is not a pivot). A pivot is only *confirmed* once the ``k``
    right-hand bars exist (``i <= len - 1 - k``): this is the no-lookahead guarantee —
    the newest ``k`` bars can never be a confirmed pivot yet, so a live trail anchored
    on these values never peeks at unclosed structure. ``k`` below 1 raises.

    Closed-bar contract: ``series`` must be sliced to confirmed candles only (coherent
    watermark). Feeding an unclosed candle repaints the newest pivots and is a
    lookahead-class error for any downstream trail.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("swing pivot k must be an integer of at least one")
    n = len(series)
    pivots: list[tuple[int, float]] = []
    for i in range(k, n - k):
        pivot = series[i].low
        left = all(pivot < series[j].low for j in range(i - k, i))
        right = all(pivot < series[j].low for j in range(i + 1, i + 1 + k))
        if left and right:
            pivots.append((i, pivot))
    return tuple(pivots)


def confirmed_swing_highs(
    series: Sequence[CandleBar], k: int
) -> tuple[tuple[int, float], ...]:
    """Confirmed pivot highs as ``(bar_index, pivot_high)`` in time order.

    Mirror of :func:`confirmed_swing_lows`: ``high[i]`` strictly above every one of the
    ``k`` neighbours on each side, confirmed only when the ``k`` right bars exist
    (no lookahead). Ties abstain. ``k`` below 1 raises.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("swing pivot k must be an integer of at least one")
    n = len(series)
    pivots: list[tuple[int, float]] = []
    for i in range(k, n - k):
        pivot = series[i].high
        left = all(pivot > series[j].high for j in range(i - k, i))
        right = all(pivot > series[j].high for j in range(i + 1, i + 1 + k))
        if left and right:
            pivots.append((i, pivot))
    return tuple(pivots)


def bar_taker_delta(bar: CandleBar) -> Optional[float]:
    """Signed taker (aggressor) volume of one bar: buys - sells, in base units.

    The exchange reports only the taker BUY share, so the sell share is the remainder
    of the bar's total volume: ``sells = volume - taker_buy_volume`` and therefore
    ``delta = taker_buy - sells = 2 * taker_buy_volume - volume``. The result is bounded
    by ``[-volume, +volume]`` (fully sell-side .. fully buy-side) because the model
    guarantees ``taker_buy_volume <= volume``.

    ``None`` when the source did not carry the taker aggregate — an unknown delta is
    absent, never 0.0 (0.0 is the real "perfectly balanced bar" reading).
    """
    if bar.taker_buy_volume is None:
        return None
    return 2.0 * bar.taker_buy_volume - bar.volume


def cumulative_volume_delta(bars: Sequence[CandleBar]) -> list[Optional[float]]:
    """Running sum of :func:`bar_taker_delta` over ``bars`` (CVD), aligned 1:1 to input.

    Entry ``i`` is the cumulative delta through bar ``i``. A bar whose delta is unknown
    breaks the sum irrecoverably — the missing term cannot be zero-filled without
    silently claiming balanced flow — so entry ``i`` and **every later entry** are
    ``None``. Restarting the accumulation after a hole would emit levels that look
    absolute but are not comparable to the pre-hole ones, which is the failure mode this
    rule exists to prevent.

    Pure and replay-deterministic; the caller owns the closed-bar slicing (feeding an
    unclosed bar repaints the newest CVD level and is a lookahead-class error).
    """
    running = 0.0
    broken = False
    series: list[Optional[float]] = []
    for bar in bars:
        delta = bar_taker_delta(bar)
        if delta is None:
            broken = True
        if broken:
            series.append(None)
            continue
        running += delta
        series.append(running)
    return series


def average_trade_size(bar: CandleBar) -> Optional[float]:
    """Mean executed size per trade in the bar (``volume / trade_count``), base units.

    Separates "one whale" from "a thousand retail clips" at identical volume.
    ``None`` when the trade count is absent or zero — a bar with no trades has no
    average size (never a division by zero, never a fabricated 0.0).
    """
    if bar.trade_count is None or bar.trade_count <= 0:
        return None
    return bar.volume / bar.trade_count


def hurst_exponent(
    series: Sequence[float], *, min_lag: int = 10, max_lag: int = 100
) -> Optional[float]:
    """Rescaled-range (R/S) Hurst exponent over a closed price series (H in [0, 1]).

    Byte-parity port of the legacy ``trade/observe/analysis/hurst.py::hurst_exponent``
    (:25-88): partition the series into ``lag``-length chunks for each lag, average the
    per-chunk rescaled range ``R/S``, and take the least-squares slope of
    ``log(R/S)`` vs ``log(lag)``; the slope is clamped to ``[0, 1]``. H > 0.55 =
    persistent/trending, H < 0.45 = mean-reverting, 0.45..0.55 = random walk.

    ``None`` when the data is insufficient (``n < 2 * max_lag`` or fewer than four
    usable lags/points) — surfaced explicitly so the caller fails closed rather than
    treating missing data as a value. The regime classifier calls this with an
    adaptive ``max_lag = min(50, max(1, n // 2))`` (legacy ``regime_classifier.py``
    :142-145): on a ~100-bar 1h window that yields lags 10..50, the short-window
    stabilisation the legacy adopted after the fixed ``max_lag=100`` default always
    returned ``None`` on live 100-bar candles.
    """
    n = len(series)
    if n < max_lag * 2:
        return None

    lags = list(range(min_lag, min(max_lag, n // 2) + 1))
    if len(lags) < 4:
        return None

    rs_values: list[float] = []
    log_lags: list[float] = []

    for lag in lags:
        chunks = [series[i:i + lag] for i in range(0, n - lag + 1, lag)]
        if not chunks:
            continue
        rs_chunk: list[float] = []
        for chunk in chunks:
            if len(chunk) < 2:
                continue
            mean = sum(chunk) / len(chunk)
            deviations = [x - mean for x in chunk]
            cumul = []
            s = 0.0
            for d in deviations:
                s += d
                cumul.append(s)
            rng = max(cumul) - min(cumul)
            variance = sum(d * d for d in deviations) / len(deviations)
            std = math.sqrt(variance) if variance > 0 else 0.0
            if std > 0 and rng > 0:
                rs_chunk.append(rng / std)
        if not rs_chunk:
            continue
        avg_rs = sum(rs_chunk) / len(rs_chunk)
        if avg_rs <= 0:
            continue
        rs_values.append(math.log(avg_rs))
        log_lags.append(math.log(lag))

    if len(rs_values) < 4:
        return None

    n_pts = len(rs_values)
    mean_x = sum(log_lags) / n_pts
    mean_y = sum(rs_values) / n_pts
    num = sum((log_lags[i] - mean_x) * (rs_values[i] - mean_y) for i in range(n_pts))
    den = sum((log_lags[i] - mean_x) ** 2 for i in range(n_pts))
    if den == 0:
        return None
    slope = num / den
    return max(0.0, min(1.0, slope))


__all__ = [
    "average_trade_size",
    "bar_taker_delta",
    "confirmed_swing_highs",
    "confirmed_swing_lows",
    "cumulative_volume_delta",
    "hurst_exponent",
    "wilder_adx",
    "wilder_atr",
]
