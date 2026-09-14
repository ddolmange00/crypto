"""Layer-neutral pure indicator math — values only, no judgment/direction/policy.

This is the single home for the pure technical-analysis math that both the observe
layer (``observe/conditions.py`` regime facts) and the strategy layer (``weapons``)
share. Keeping it in ``observe`` preserves the strict ``strategy -> observe`` one-way
DAG demanded by the "value = observe / judgment = strategy" boundary rule
(``01_flow_V3/03_strategy/plan.md`` §S7-0): a pure indicator returns a *number*, never
a decision, so it belongs to the fact layer. ``strategy/pattern_primitives`` re-exports
:func:`wilder_adx` and :func:`wilder_atr` from here so existing weapon/test import paths
are byte-unchanged (single ATR/ADX home — no dual implementation).

Every organ is a pure function with no wall-clock, disk or mutable state — the same
closed-bar input always yields the same output (replay-deterministic).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache
from typing import Optional, Tuple

from auto_trade.market_data.horizons import (
    CVD_DIVERGENCE,
    POLICY_VERSION as HORIZON_POLICY_VERSION,
    ROLE_MEDIUM,
    TREND_ANGLE,
    Z_BASELINE_SAMPLES,
    bars_for,
)
from auto_trade.market_data.models import (
    BarFlowFacts,
    CandleBar,
    RangeVolFacts,
    Timeframe,
    TrendFacts,
)
from auto_trade.market_data.regression import REGRESSION_VERSION, trend_angle_readings
from auto_trade.market_data.robust_stats import robust_zscore


# Recursive Wilder organs need more than their algebraic minimum (period+1, or
# 2*period+1 for ADX).  ``WILDER_SEED_RESIDUAL_MAX`` bounds the *initial SMA
# weight* in a single Wilder smoothing; it is not a claim that the nonlinear
# indicator output has at most two-percent error versus infinite history.
WILDER_SEED_RESIDUAL_MAX = 0.02
WILDER_WARMUP_PERIODS = 10
INDICATOR_WARMUP_CONTRACT_VERSION = "wilder10p-supertrend10p-v1"


def _wilder_seed_updates(period: int) -> int:
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("Wilder period must be an integer of at least two")
    decay = (period - 1.0) / period
    return math.ceil(math.log(WILDER_SEED_RESIDUAL_MAX) / math.log(decay))


def wilder_lookback(period: int) -> int:
    """Conservative fixed RSI/ATR convergence depth.

    Ten periods is the shared policy; the analytical initial-SMA-weight bound
    remains a floor for unusual periods.
    """
    return max(
        period + 1 + _wilder_seed_updates(period),
        WILDER_WARMUP_PERIODS * period,
    )


def wilder_adx_lookback(period: int) -> int:
    """Conservative fixed depth for ADX's nonlinear two-stage smoothing.

    ADX is not a single linear Wilder recursion: smoothed DM/TR feed a ratio,
    then DX is smoothed again.  Ten periods is therefore a deterministic
    convergence policy, not an output-error guarantee.
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("Wilder period must be an integer of at least two")
    return max(2 * period + 1, WILDER_WARMUP_PERIODS * period)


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
    values = wilder_atr_series(series, period)
    return values[-1] if values else None


def wilder_atr_series(
    series: Sequence[CandleBar], period: int
) -> Tuple[Optional[float], ...]:
    """:func:`wilder_atr` at EVERY bar, aligned 1:1 to ``series`` (the ATR definition's one home).

    Entry ``i`` equals ``wilder_atr(series[: i + 1], period)`` exactly — same Wilder seed (the mean
    of the first ``period`` true ranges), same smoothing recurrence, same order of operations — so
    a consumer that needs the ATR's own history (U4 kinetics) never re-implements the recurrence
    and cannot drift from the scalar the rest of the tree reads. ``None`` before the seed is
    complete, and for any bar whose smoothed ATR is not finite/positive (a zero-volatility window
    is not a usable buffer, the same fail-closed stance :func:`wilder_atr` has always taken).

    Linear in the window length: the whole point is that ranking/differentiating an ATR history no
    longer costs a quadratic re-derivation per bar.
    """
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("ATR period must be an integer of at least two")
    bars = tuple(series)
    if len(bars) < period + 1:
        return tuple(None for _ in bars)
    true_ranges = [
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(bars, bars[1:])
    ]
    # Index alignment: ``true_ranges[j]`` belongs to bar ``j + 1`` (a TR needs the previous close),
    # so the seed (mean of the first ``period`` TRs) is the ATR OF BAR ``period`` — exactly the
    # first bar ``wilder_atr`` would accept.
    values: list[Optional[float]] = [None] * len(bars)
    atr = sum(true_ranges[:period]) / period
    values[period] = atr if math.isfinite(atr) and atr > 0 else None
    for offset, tr in enumerate(true_ranges[period:], start=period + 1):
        atr = ((period - 1) * atr + tr) / period
        values[offset] = atr if math.isfinite(atr) and atr > 0 else None
    return tuple(values)


def warmed_wilder_atr(series: Sequence[CandleBar], period: int) -> Optional[float]:
    """ATR over the shared fixed warm-up suffix, independent of older fetch depth."""
    required = wilder_lookback(period)
    if len(series) < required:
        return None
    return wilder_atr(tuple(series)[-required:], period)


def warmed_wilder_adx(series: Sequence[CandleBar], period: int) -> Optional[float]:
    """ADX over the shared fixed warm-up suffix, independent of older fetch depth."""
    required = wilder_adx_lookback(period)
    if len(series) < required:
        return None
    return wilder_adx(tuple(series)[-required:], period)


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


#: Anis & Lloyd's exact expression uses a Gamma ratio that the authors replace with its asymptotic
#: form above this length; both branches are the SAME curve to ~0.2% at the crossover (실측
#: 2026-08-10: rel. diff 2.2e-3 at n=340), so the switch is a numerical convenience, not a policy.
_ANIS_LLOYD_EXACT_MAX_LENGTH = 340


@lru_cache(maxsize=512)
def anis_lloyd_expected_rs(length: int) -> float:
    """``E[R/S]_n`` for an i.i.d. series of ``length`` n — the R/S null under H = 1/2.

    Anis & Lloyd (1976), in the corrected form Couillard & Davison (2005) Physica A 348:404-418
    publish:

        n <= 340:  E[R/S]_n = [Γ((n−1)/2) / (√π · Γ(n/2))] · Σ_{r=1}^{n−1} √((n−r)/r)
        n >  340:  E[R/S]_n = [1 / √(nπ/2)]               · Σ_{r=1}^{n−1} √((n−r)/r)

    ⚠️ The summand is ``√((n−r)/r)``. A widely-circulated PDF text extraction of Kristoufek
    (arXiv:1201.3511) mangles the subscript into ``√((n−1)/i)``; the form above is the one that
    reproduces the paper's own table, which is why the table check is a contract test rather than a
    comment. The Gamma ratio is evaluated through ``lgamma`` so a long window cannot overflow.

    WHY THIS EXISTS: the raw R/S estimator is upward-biased in finite samples. At the live window
    (n=268, lags 10..50) the i.i.d. Gaussian median was **0.584**, not 0.5, while
    ``observe/conditions.py`` compared it against literature thresholds written for an unbiased
    estimator — so ``H < 0.45`` (RANGE) was arithmetically unreachable and the RANGE-only weapons
    (L4, RF1) could never fire. Live evidence: RANGE 0 frames out of 239.

    ⚠️ Do NOT swap this for the Peters (1994) ``(n − 0.5)/n`` variant that ships as the default in
    common PyPI R/S packages: 실측(2026-08-10) it overshoots in the other direction (i.i.d. median
    0.4753 at n=268) and is further from the paper's simulated truth at BOTH ends of our lag grid
    (m=10: 0.4582 vs truth 0.4805; m=50: 0.8885 vs 0.8928).
    """
    if isinstance(length, bool) or not isinstance(length, int) or length < 2:
        raise ValueError("R/S expected-value length must be an integer of at least two")
    tail = math.fsum(math.sqrt((length - r) / r) for r in range(1, length))
    if length <= _ANIS_LLOYD_EXACT_MAX_LENGTH:
        factor = math.exp(
            math.lgamma((length - 1) / 2.0)
            - 0.5 * math.log(math.pi)
            - math.lgamma(length / 2.0)
        )
    else:
        factor = 1.0 / math.sqrt(length * math.pi / 2.0)
    return factor * tail


def hurst_exponent(
    series: Sequence[float], *, min_lag: int = 10, max_lag: int = 100
) -> Optional[float]:
    """Rescaled-range (R/S) Hurst exponent over an **increment (return) series** (H in [0, 1]).

    ⚠️ Feed increments (log returns), NOT price levels: a price series is the *integral*
    of its increments, and R/S on an integrated series saturates at H≈1 regardless of the
    underlying dynamics (2026-08-02 calibration: synthetic random-walk / mean-reverting /
    trending PRICE levels all scored 1.000/1.000/0.991 — zero discrimination — while their
    increments scored 0.567/0.330/0.819, the textbook directions). The legacy port carried
    this misuse and pinned live H at exactly 1.0.

    Algorithm: partition the series into ``lag``-length chunks for each lag, average the per-chunk
    rescaled range ``R/S``, subtract the i.i.d. null ``log E[R/S]_lag``
    (:func:`anis_lloyd_expected_rs`), take the least-squares slope of the residual against
    ``log(lag)``, and return ``H = 0.5 + slope`` clamped to ``[0, 1]``.

    The subtraction is the ANIS-LLOYD FINITE-SAMPLE CORRECTION and it is what makes the returned
    number mean what the name says. Without it (the legacy byte-parity port of
    ``trade/observe/analysis/hurst.py``:25-88) this returned the raw slope, whose i.i.d. expectation
    at our lag grid is ~0.586, not 0.5. 실측 2026-08-10, i.i.d. Gaussian n=268, 600 draws:
    raw median 0.5844 -> corrected 0.4981. At a FIXED lag grid the correction is a pure constant
    shift (lags 10..50 -> exactly 0.0863, MC sd 5e-17), but the grid is adaptive
    (``max_lag = min(50, n // 2)``), so a hardcoded offset would be silently wrong on a short
    window while this follows the grid. It also leaves the variance untouched — see
    ``observe/conditions.py``, which sizes its regime band from the estimator's own null sigma
    rather than from literature constants, because location was only half the defect.

    H is now on the textbook scale: 0.5 = random walk, > 0.5 persistent/trending,
    < 0.5 mean-reverting. The regime BAND is the classifier's business, not this organ's.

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
        rs_values.append(math.log(avg_rs) - math.log(anis_lloyd_expected_rs(lag)))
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
    return max(0.0, min(1.0, 0.5 + slope))


def hurst_from_closes(
    closes: Sequence[float], *, max_lag_cap: int = 50
) -> Optional[float]:
    """The ONE blessed way to read a Hurst exponent off a close series.

    :func:`hurst_exponent` takes INCREMENTS. Handing it price levels is a category error that does
    not raise — a price path is the integral of its increments, so R/S saturates at H≈1 whatever the
    underlying dynamics (2026-08-02 실측: synthetic random-walk / mean-reverting / trending PRICE
    levels scored 1.000/1.000/0.991 = zero discrimination). ``observe/conditions.py`` was fixed for
    this in 2026-08-02 but ``manage/evidence.py`` kept feeding closes until 2026-08-10, where the
    resulting quality term sat at exactly 1.0 for 300/300 draws — a dead constant wearing the name
    of a measurement. A shared entry point is why that can no longer happen in a third place:
    conversion and lag policy live here, not at each call site.

    ``max_lag_cap`` bounds the adaptive grid the same way the legacy classifier did
    (``max_lag = min(cap, n // 2)``). ``None`` whenever the window cannot support the estimate.
    """
    returns = [
        math.log(closes[index] / closes[index - 1])
        for index in range(1, len(closes))
        if closes[index - 1] > 0 and closes[index] > 0
    ]
    if len(returns) < 4:
        return None
    max_lag = min(max_lag_cap, max(1, len(returns) // 2))
    # Key the math's actual log-return input, after the existing conversion.
    # Other lag types/nonfinite inputs keep the original raw behavior.
    if type(max_lag) is int and all(math.isfinite(value) for value in returns):
        value = _cached_hurst_exponent(tuple(returns), max_lag)
    else:
        value = hurst_exponent(returns, max_lag=max_lag)
    if value is None or not math.isfinite(value):
        return None
    return value


@lru_cache(maxsize=128)
def _cached_hurst_exponent(returns: Tuple[float, ...], max_lag: int) -> Optional[float]:
    """Bounded reuse of the unchanged R/S calculation; no frame/decision caching."""
    return hurst_exponent(returns, max_lag=max_lag)


# ─────────────────────────── EMA stack + 빗각 (DC-4) ───────────────────────────
#
# ONE EMA definition for the whole tree. Seeding = simple mean of the first ``period``
# values (the same SMA-init style :func:`wilder_atr`/:func:`wilder_adx` use), then the
# standard ``alpha = 2/(period + 1)`` exponential update. This is not a new dialect: it is
# the convention the seven EMA-consuming weapons already shared through
# ``strategy/primitives.ema`` (A_pullback_swing, A5, A6, BM2, BM3, RF1, RF4), so promoting
# it here *removes* the two remaining private recursions (``strategy/primitives.ema`` now
# delegates; BM1's local ``_ema_series`` is deleted) instead of adding a third.
#
# Deliberately NOT folded in (documented at its site): ``manage/evidence.py::_ema_last``
# seeds at ``values[0]`` and updates as ``ema += alpha * (value - ema)``. That differs from
# the above in BOTH the seed and the (algebraically equal, numerically different) update
# form, and it is pinned to V2 conviction parity — folding it in would silently move the
# soft conviction score, which this promotion's byte-preservation contract forbids.

# The declared stack = the union of the EMA periods live consumers actually read, so a
# consumer never has to recompute one off-contract:
#   9, 21  — manage/evidence.py ManageEvidenceConfig.ema_fast/ema_slow (V2
#            conviction_from_candles directional-momentum pair).
#   20, 50 — the HTF trend pair every trend weapon declares (A_pullback_swing
#            trend_fast_ema/trend_slow_ema, A5/A6/BM1/BM2/BM3 h1 fast/slow, RF4
#            rf4_ema_fast_period/rf4_ema_slow_period — all defaulted 20/50).
DEFAULT_EMA_STACK_PERIODS: Tuple[int, ...] = (9, 20, 21, 50)
EMA_WARMUP_FACTOR = 3

# ATR 기간 — **변동성 단위**이지 추세 지평이 아니다(P 계급, ``horizons.PER_BAR_CONVENTIONS["atr"]``
# 에 등록). 2026-09-13 이전에는 이 상수가 빗각의 lookback 도 겸했다: "분자와 분모를 같은 창에서
# 재려면 slope 창 = ATR 창" 이라는 이유였는데, 그 결과 전 TF 의 빗각이 14봉이 되어 1m 에서는
# 14분짜리 조각을 추세라 불렀다(대표님 지적). 두 창의 의미가 다르다는 것이 교정의 요지다 —
# 분모(변동성 단위)는 봉단위 관례로 남고, 분자(추세)는 ``horizons.TREND_ANGLE`` 의 **시간**
# 지평에서 온다. 14 는 Wilder 표준이며 다른 소비자(conditions ``_ADX_PERIOD``,
# ManageEvidenceConfig.atr_period, PayoffConfig)와 같은 값이다.
TREND_ATR_PERIOD = 14


def _validate_ema_period(period: int) -> None:
    if isinstance(period, bool) or not isinstance(period, int) or period < 2:
        raise ValueError("EMA period must be an integer of at least two")


def ema_series(values: Sequence[float], period: int) -> Tuple[float, ...]:
    """SMA-seeded EMA over ``values``, one entry per update (last entry = current EMA).

    The single EMA recursion of the tree (see the block comment above). Returns ``()``
    when the window is shorter than ``period`` — an EMA that has not been seeded yet is
    *absent*, never a partially-seeded number. ``period`` below 2 raises (parity with the
    :func:`wilder_atr` / :func:`wilder_adx` period contract).

    Closed-bar contract: the caller owns the slicing; feeding an unclosed bar's close
    repaints the newest EMA entry and is a lookahead-class error downstream.
    """
    _validate_ema_period(period)
    if len(values) < period:
        return ()
    alpha = 2.0 / (period + 1.0)
    result = [sum(values[:period]) / period]
    for value in values[period:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return tuple(result)


def ema_stack(
    values: Sequence[float], periods: Sequence[int] = DEFAULT_EMA_STACK_PERIODS
) -> Tuple[Optional[float], ...]:
    """Current EMA for each of ``periods``, aligned 1:1 to it (``None`` = window too short).

    ``periods`` must be strictly ascending (fast -> slow): the ordering *is* the stack
    contract, so a caller reading ``stack[0]`` as "the fast EMA" can never be silently
    handed the slow one. Values only — whether a stack is "bullishly ordered" is a
    judgment and belongs to the strategy layer.
    """
    ordered = tuple(periods)
    if not ordered:
        raise ValueError("EMA stack must declare at least one period")
    for period in ordered:
        _validate_ema_period(period)
    if any(left >= right for left, right in zip(ordered, ordered[1:])):
        raise ValueError("EMA stack periods must be strictly ascending (fast to slow)")
    resolved: list[Optional[float]] = []
    for period in ordered:
        series = ema_series(values, period)
        resolved.append(series[-1] if series else None)
    return tuple(resolved)


def ema_lookback(period: int) -> int:
    """Fixed suffix length shared by observation facts and strategy consumers."""
    _validate_ema_period(period)
    return period * EMA_WARMUP_FACTOR


def warmed_ema(values: Sequence[float], period: int) -> Optional[float]:
    """SMA-seeded EMA over exactly the final three periods, or ``None`` below that floor."""
    required = ema_lookback(period)
    if len(values) < required:
        return None
    return ema_series(tuple(values)[-required:], period)[-1]


def warmed_ema_stack(
    values: Sequence[float], periods: Sequence[int] = DEFAULT_EMA_STACK_PERIODS
) -> Tuple[Optional[float], ...]:
    """Depth-invariant current EMA for each strictly ordered declared period."""
    ordered = tuple(periods)
    if not ordered:
        raise ValueError("EMA stack must declare at least one period")
    for period in ordered:
        _validate_ema_period(period)
    if any(left >= right for left, right in zip(ordered, ordered[1:])):
        raise ValueError("EMA stack periods must be strictly ascending (fast to slow)")
    return tuple(warmed_ema(values, period) for period in ordered)


def normalized_slope(
    values: Sequence[float], atr: Optional[float], lookback: int
) -> Optional[float]:
    """빗각 — least-squares slope per bar over the last ``lookback`` values, in ATR units.

    ``slope_per_bar / ATR`` is **dimensionless**: scaling every price by ``k`` scales both
    the fitted slope and the ATR by ``k``, so the reading is invariant to the instrument's
    price level and comparable across symbols *and* across timeframes (each timeframe's own
    ATR is its own bar-volatility unit). This is the convention C2 already applies inline
    (``weapons/C2_bear_continuation_swing/detectors.py:566-570`` compares
    ``abs(line.slope_per_bar)`` against ``c2_triangle_*_slope_atr * atr``); promoting it
    gives the regime axes (ADX/Hurst = direction-free strength) a signed direction axis.

    ``None`` when the window is short, when ``atr`` is absent/non-positive (no volatility
    unit -> no dimensionless reading, the same fail-closed stance as :func:`wilder_atr`),
    or when the fit degenerates. ``lookback`` below 2 raises.
    """
    if isinstance(lookback, bool) or not isinstance(lookback, int) or lookback < 2:
        raise ValueError("slope lookback must be an integer of at least two")
    if atr is None or not math.isfinite(atr) or atr <= 0:
        return None
    if len(values) < lookback:
        return None
    window = tuple(values[-lookback:])
    mean_x = (lookback - 1) / 2.0
    mean_y = sum(window) / lookback
    variance = sum((index - mean_x) ** 2 for index in range(lookback))
    if variance <= 0:
        return None
    slope = (
        sum((index - mean_x) * (window[index] - mean_y) for index in range(lookback))
        / variance
    )
    value = slope / atr
    return value if math.isfinite(value) else None


def build_trend_facts(
    series: Sequence[CandleBar],
    *,
    tf: Timeframe,
    ema_periods: Sequence[int] = DEFAULT_EMA_STACK_PERIODS,
    atr_period: int = TREND_ATR_PERIOD,
) -> TrendFacts:
    """The per-timeframe direction facts of one closed-bar window (values only).

    Assembles :func:`ema_stack` over the closes and the policy's S/M/L 빗각
    (:func:`observe.regression.trend_angle_readings`) over the SAME window, with that window's
    own :func:`wilder_atr` as the volatility unit. Every component abstains independently
    (``None``), so a short window yields a well-formed fact with absent members rather than a
    raise — the caller decides what an absent member means.

    ``tf`` 는 선택이 아니다. 지평이 **시간**으로 선언되므로 봉 수는 TF 로 나눠야 나오고, TF 를
    모르면 "이 창이 무슨 지평인지"를 말할 수 없다. 정책에 행이 없는 TF 는 여기서 ``KeyError`` 로
    닫힌다(:func:`observe.regression.trend_angles` 와 같은 규율 — 없는 지평을 보간하지 않는다).

    ``slope_lookback``/``slope_atr_per_bar`` 는 **M 지평**을 싣는다(모델 docstring 참조):
    lookback 은 그 지평이 이 TF 에서 *요구하는* 봉 수이고, 창이 모자라면 값만 기권한다.
    """
    closes = tuple(bar.close for bar in series)
    medium = TREND_ANGLE[tf][1]
    readings = trend_angle_readings(
        series, tf=tf, atr=warmed_wilder_atr(series, atr_period)
    )
    medium_reading = next(
        reading for reading in readings if reading.role == ROLE_MEDIUM
    )
    return TrendFacts(
        ema_periods=tuple(ema_periods),
        ema_values=warmed_ema_stack(closes, ema_periods),
        prior_ema_values=warmed_ema_stack(closes[:-1], ema_periods),
        # 요구 봉 수 — 보유량이 아니다. 창이 짧다고 이 숫자를 줄이면 그 순간 지평 선언이 거짓이 된다.
        slope_lookback=bars_for(medium, tf),
        slope_atr_per_bar=(
            None if medium_reading.angle is None else medium_reading.angle.slope_atr_per_bar
        ),
        angles=readings,
        timeframe=tf.value,
        # 정책 표 버전 **+ 회귀 구현 판**. 표만 묶으면 K_UI·HAC 규칙이 바뀌어도 정체성이
        # 그대로라 숫자만 조용히 움직인다(A4 검수 지적 2 — 값이 움직이면 정체성도 움직여야 한다).
        horizon_policy_version=f"{HORIZON_POLICY_VERSION}+{REGRESSION_VERSION}",
    )


# ──────────── 봉단위 taker delta / CVD derived facts (DC-2) ────────────
#
# DC-1 gave the tree the raw per-bar organs (:func:`bar_taker_delta`, :func:`cumulative_volume_delta`)
# with no consumer. This block is their derived-fact layer: the readings 08 (and any future 03 organ)
# needs, standardized so they are comparable across symbols and timeframes. It reads the SAME kline
# response the OHLCV came from, so it costs zero extra requests — and unlike the 5m-bucket
# ``/futures/data/takerlongshortRatio`` series the 42i-h flow reader consumes, it is BAR-ALIGNED and
# available on the very first frame (no exchange aggregation lag, no rolling-history min-n wait for
# the ratio itself).
#
# Two horizons, both inherited rather than invented (0-A: no fabricated magnitude):
#   * the slope / divergence lookback = 정책 ``horizons.CVD_DIVERGENCE`` 의 M 지평
#     (:func:`bar_flow_lookback`). 2026-09-13 이전에는 :data:`TREND_ATR_PERIOD` 였다 — "가격 드리프트와
#     플로우 드리프트를 한 창에서 재려면 같은 lookback" 이라는 이유였지만, 그 결과 두 창이 함께
#     14봉에 묶여 1m 에서 14분짜리 수급 순위를 냈다. 지평은 이제 정책 표가 소유하고, 가격 축과
#     플로우 축은 각자의 정책 지평(TREND_ANGLE / CVD_DIVERGENCE)에서 온다;
#   * the delta z baseline = the WHOLE supplied closed window (deliberately wider): a z is a POINT
#     read of the newest bar against its own distribution, so it wants every sample available, and
#     the min-n floor below — not a window length — decides whether it is trustworthy at all.
def bar_flow_lookback(tf: Timeframe) -> int:
    """이 TF 의 CVD/다이버전스 창(봉) = 정책 :data:`horizons.CVD_DIVERGENCE` 의 **M 지평**.

    R3 §3 은 "고정 14 금지, 20/50/100 봉 또는 빗각 S/M/L" 이라고 못박았다. 구 구현은
    ``BAR_FLOW_LOOKBACK = TREND_ATR_PERIOD`` 였고, 그래서 1m 의 수급 순위가 14분짜리였다.
    정책에 행이 없는 TF 는 ``KeyError`` 로 닫힌다(없는 지평을 지어내지 않는다).
    """
    return bars_for(CVD_DIVERGENCE[tf][1], tf)
# Minimum baseline bars before a robust delta z is trustworthy. NOT a new dial: it is the floor the
# tree's other robust-z consumers already fixed (``observe/sources/binance_rest.py``
# ``_DIVERGENCE_MIN_SAMPLES = 20``, ``app/flow_reader.py`` ``*_min_samples``). Below it the z is
# ABSENT — no z without a real distribution.
BAR_FLOW_MIN_SAMPLES = 20


def bar_delta_ratio(bar: CandleBar) -> Optional[float]:
    """Taker imbalance of one bar = ``bar_taker_delta / volume`` in ``[-1, +1]``, or ``None``.

    Dimensionless (a share of the bar's own traded volume), so a BTC bar and an XRP bar are directly
    comparable and the reading needs no history at all beyond the one bar. ``None`` when the source
    carried no taker aggregate or the bar traded zero volume (no volume -> no imbalance, never a
    division by zero).
    """
    delta = bar_taker_delta(bar)
    if delta is None or bar.volume <= 0:
        return None
    ratio = delta / bar.volume
    # The model invariant (``taker_buy_volume <= volume``) already bounds this to [-1, +1]; the clamp
    # only absorbs float rounding at the fully one-sided extremes so the bounded fact contract holds
    # exactly. It can never mask a real out-of-band reading, because one cannot be constructed.
    return max(-1.0, min(1.0, ratio))


def _baseline_deltas(series: Sequence[CandleBar]) -> list:
    """The known taker deltas of every bar STRICTLY BEFORE the newest one (the z's baseline sample).

    One definition shared by :func:`bar_delta_robust_z` and :func:`bar_delta_baseline_size`, so the
    recorded sample size can never disagree with the sample the z actually standardized against.
    Unknown / non-finite deltas are skipped (an unknown bar carries no distribution information; a
    zero-fill would shrink the scale).
    """
    return [
        delta
        for delta in (bar_taker_delta(bar) for bar in tuple(series)[:-1])
        if delta is not None and math.isfinite(delta)
    ]


def bar_delta_baseline_size(series: Sequence[CandleBar]) -> int:
    """How many earlier bars :func:`bar_delta_robust_z` standardizes the newest delta against.

    The z's sample size, recorded beside the z itself: window lengths differ per timeframe and per
    deployed arsenal, so a z is only poolable with another z of comparable baseline size, and the size
    is unrecoverable after the frame is gone. ``0`` for an empty/one-bar window or one with no taker
    aggregates at all.
    """
    return len(_baseline_deltas(series))


def bar_delta_robust_z(
    series: Sequence[CandleBar], *, min_samples: int = BAR_FLOW_MIN_SAMPLES
) -> Optional[float]:
    """Robust z of the NEWEST bar's taker delta against the strictly-earlier bars' deltas.

    Uses the ONE robust-z SSOT (:func:`~auto_trade.market_data.robust_stats.robust_zscore`: median + MAD,
    outlier-robust) over the baseline of every EARLIER bar whose delta is known — the current bar is
    never part of its own baseline (the "z before record" ordering the divergence producer and the
    42i-h flow reader already use). ``None`` when the newest delta is unknown, the baseline is shorter
    than ``min_samples`` (min-n gate), or the baseline has no dispersion (MAD 0 -> z undefined).

    Bars with a missing delta are SKIPPED from the baseline rather than zero-filled: an unknown bar
    carries no information about the distribution, while a fabricated 0.0 would shrink its scale.
    """
    bars = tuple(series)
    if len(bars) < 2:
        return None
    return robust_zscore(
        bar_taker_delta(bars[-1]), _baseline_deltas(bars), min_samples=min_samples
    )


def _flow_window(
    series: Sequence[CandleBar], lookback: int
) -> Optional[Tuple[Tuple[CandleBar, ...], Tuple[float, ...]]]:
    """The last ``lookback`` bars plus their CVD series, or ``None`` when unreadable.

    The CVD is computed over the SLICE, so its absolute level is slice-relative — which is exactly why
    only offset-invariant reads (a slope, a min-max rank) are derived from it below and the level
    itself is never exposed. Slicing (instead of running the sum from the window's first bar) also
    keeps an OLD taker hole from poisoning every later reading (DC-1's cumulative sum is
    unrecoverable after a hole, by design). ``None`` when the window is short or any bar inside it
    lacks the taker aggregate.
    """
    if isinstance(lookback, bool) or not isinstance(lookback, int) or lookback < 2:
        raise ValueError("bar flow lookback must be an integer of at least two")
    bars = tuple(series)[-lookback:]
    if len(bars) < lookback:
        return None
    cvd = cumulative_volume_delta(bars)
    if any(value is None for value in cvd):
        return None
    return bars, tuple(float(value) for value in cvd)


def cvd_slope_per_bar(
    series: Sequence[CandleBar], *, lookback: int
) -> Optional[float]:
    """빗각 of the flow: least-squares CVD slope per bar in mean-bar-volume units, or ``None``.

    Reuses the ONE least-squares slope organ (:func:`normalized_slope`) with the window's own mean bar
    volume as the normalizing unit — the volume-dimension counterpart of the price 빗각's ATR unit, so
    the reading is dimensionless ("net aggressor volume gained per bar, in typical-bars") and
    comparable across symbols and timeframes. ``None`` when the window is short, a taker hole makes the
    CVD unreadable, or the window traded no volume (no unit -> no dimensionless reading).
    """
    window = _flow_window(series, lookback)
    if window is None:
        return None
    bars, cvd = window
    volumes = [bar.volume for bar in bars]
    return normalized_slope(cvd, sum(volumes) / len(volumes), lookback)


def _range_rank(values: Sequence[float]) -> Optional[float]:
    """Min-max position of the LAST value inside its own window, in ``[0, 1]``, or ``None``.

    ``None`` when the window has no range (every value equal): a rank inside a zero-width range is
    undefined, and reporting 0.0 or 0.5 would invent a position that the data does not carry.
    """
    low = min(values)
    high = max(values)
    if not math.isfinite(low) or not math.isfinite(high) or high <= low:
        return None
    return (values[-1] - low) / (high - low)


def cvd_price_divergence(
    series: Sequence[CandleBar], *, lookback: int
) -> Optional[float]:
    """``price_rank - cvd_rank`` over the last ``lookback`` bars, in ``[-1, +1]``, or ``None``.

    Each rank is the min-max position of the series' LAST value inside its own window (closes for
    price, cumulative volume delta for flow), so the gap answers "did price finish at an extreme the
    flow did not follow?" as a CONTINUOUS reading rather than a thresholded boolean:

    * ``+1``  price closed at its window HIGH while the CVD closed at its window LOW (a high with no
      aggressor support — the textbook bearish CVD divergence);
    * ``-1``  the mirror (a low the sellers did not confirm);
    * ``0``   both sit at the same relative position (confirmation, in either direction).

    Deliberately rank-based: it needs no distribution, no threshold and no invented magnitude, and it
    is exactly the "새 고점/저점 갱신 vs CVD 미갱신" comparison on a closing basis. Whether a given gap
    is actionable is a judgment for 03/08 (this layer produces values, never decisions). ``None`` when
    the window is short, the CVD is unreadable, or either axis has no range.
    """
    window = _flow_window(series, lookback)
    if window is None:
        return None
    bars, cvd = window
    price_rank = _range_rank([bar.close for bar in bars])
    cvd_rank = _range_rank(cvd)
    if price_rank is None or cvd_rank is None:
        return None
    return price_rank - cvd_rank


def build_bar_flow_facts(
    series: Sequence[CandleBar],
    *,
    tf: Timeframe,
    lookback: Optional[int] = None,
    min_samples: int = BAR_FLOW_MIN_SAMPLES,
) -> BarFlowFacts:
    """The per-timeframe order-flow facts of one closed-bar window (values only).

    Assembles the four reads above over the SAME window. Every member abstains independently
    (``None``), so a short window or a source that carried no taker aggregate yields a well-formed
    fact with absent members rather than a raise — the caller decides what an absent member means.

    ``lookback`` 은 기본적으로 정책이 정한다(:func:`bar_flow_lookback`). 명시 인자는 테스트/연구
    호출용이며, 그 값도 ``BarFlowFacts.lookback`` 에 그대로 기록되므로 어떤 창으로 잰 값인지는
    사실 안에서 항상 읽을 수 있다.
    """
    bars = tuple(series)
    lookback = bar_flow_lookback(tf) if lookback is None else lookback
    return BarFlowFacts(
        lookback=lookback,
        delta_ratio=bar_delta_ratio(bars[-1]) if bars else None,
        delta_z=bar_delta_robust_z(bars, min_samples=min_samples),
        # Recorded unconditionally (even when the z abstained): it is the z's sample size, the
        # precondition for pooling z values across timeframes/deployments later.
        delta_z_baseline_bars=bar_delta_baseline_size(bars),
        cvd_slope=cvd_slope_per_bar(bars, lookback=lookback),
        divergence=cvd_price_divergence(bars, lookback=lookback),
    )


# ──────────── OHLC 레인지 변동성 — Garman-Klass / Rogers-Satchell (S1a) ────────────
#
# A close-to-close volatility throws away the high and the low — the two prices that carry most of a
# bar's path. The OHLC RANGE estimators put them back: Garman-Klass (1980) is far more efficient than
# the close-to-close estimator at the same sample size, and Rogers-Satchell (1991) is its drift-robust
# sibling (its terms cancel a trending mean, which GK's do not — so the pair read together separates
# "wide because it is swinging" from "wide because it is travelling").
#
# Their classic weakness does NOT apply here: both estimators are blind to an overnight/weekend GAP
# (an intraday range cannot see a jump that happened while the venue was shut), which is why equity
# desks distrust them. A crypto perpetual tapes continuously — one bar's close IS the next bar's open —
# so the gap term they omit is structurally absent. Sun & Kristoufek (2025) measured exactly this on
# Binance 5m bars across five coins and found GK ahead of every GARCH specification they tested
# (research basis for this slice; the readings below are recorded before anything consumes them).
#
# Values only, like every organ above: this block says HOW WIDE the bars are, never what to do about
# it — sizing/gating judgments belong to 06/03.


def midrank_percentile(values: Sequence[float], target: float) -> float:
    """Midrank percentile (0..100) of ``target`` within ``values``.

    ``100 * (below + equal / 2) / n`` — ties split their rank, so an exact duplicate of the target
    neither pushes it a full rank up nor drops it a full rank down. Relocated VERBATIM from
    ``observe/conditions.py::_percentile_rank`` (itself a parity port of the legacy
    ``vol_state.py`` :62-69) so the VOL_SHOCK hysteresis and the range-vol percentile below share ONE
    definition instead of two copies that can drift; ``conditions`` now imports it and its behaviour
    is byte-unchanged.

    Deliberately NOT the same statistic as ``robust_stats.percentile_rank`` (fraction AT-OR-BELOW, in
    ``[0, 1]``), which is why this keeps a distinct name: the two answer different questions and a
    caller must never be handed one believing it is the other.

    An empty ``values`` yields 50.0 — the legacy contract, preserved byte-identically. Every caller
    gates on a min-sample floor first, so that branch is a defensive floor, not a reading.
    """
    if not values:
        return 50.0
    below = sum(1 for value in values if value < target)
    equal = sum(1 for value in values if value == target)
    return 100.0 * (below + equal / 2.0) / len(values)


# (2·ln2 − 1) — the Garman-Klass close-open weight. A derived mathematical constant of the estimator
# (Garman & Klass 1980), not a tunable dial.
_GK_CLOSE_OPEN_WEIGHT = 2.0 * math.log(2.0) - 1.0

# The smoothing horizon is NOT a free dial: it is the SAME Wilder window every other volatility read in
# the tree already uses (:data:`TREND_ATR_PERIOD`, which ``observe/conditions.py`` fixes independently
# as ``_ATR_PERIOD = 14`` for the ATR% series). 계급은 **P**(봉단위 관례)이고 소유자는
# ``horizons.PER_BAR_CONVENTIONS["atr"]`` 이다 — 지평이 아니므로 TF 로 스케일하지 않는다(R3 §3).
RANGE_VOL_PERIOD = TREND_ATR_PERIOD
# 백분위의 사전분포 창은 **시간이 아니라 표본 수**다(S 계급): R3 §4 "percentile/z-score 최소 100,
# 안정성에는 250 권고". 그래서 TF 로 나누지 않고 정책의 표본 선언
# (:data:`horizons.Z_BASELINE_SAMPLES` 하한 = 100)을 그대로 읽는다 — 초로 환산하면 "1m 의 100봉"과
# "4h 의 100봉"이 다른 표본 신뢰도를 가진 척하게 되고, 그것이 S 계급을 H 계급으로 오분류하는 사고다.
# 값은 구 리터럴 100(legacy ``vol_state.py`` :33, ``conditions._VOL_LOOKBACK``)과 동일하며,
# ``conditions`` 도 같은 정책 상수를 읽으므로 두 곳이 갈라질 수 없다(``test_range_vol`` 가 잠근다).
RANGE_VOL_BASELINE = Z_BASELINE_SAMPLES[0]
RANGE_VOL_MIN_SAMPLES = 20


def garman_klass_variance(bar: CandleBar) -> Optional[float]:
    """Garman-Klass variance of ONE bar: ``0.5·ln(H/L)² − (2·ln2 − 1)·ln(C/O)²``.

    In squared log-return units, so it is dimensionless and directly comparable across symbols and
    price levels. Never negative: the :class:`~auto_trade.market_data.models.CandleBar` invariants
    (``models.py`` :191-197) guarantee finite POSITIVE OHLC with ``H >= max(O, C)`` and
    ``L <= min(O, C)``, hence ``ln(H/L) >= |ln(C/O)|``, and ``0.5u² − 0.386u² > 0`` for every ``u > 0``
    — so both logs are defined and the result cannot come out below zero or non-finite for a
    well-formed bar.

    ``0.0`` is a REAL reading, not an absence: a bar with ``H == L`` (the invariants then force
    ``O == C == H == L``) genuinely had zero range volatility, and the same "0.0 ≠ unknown" rule the
    flow facts carry (``models.py`` :326-327) applies here — an absent reading is ``None``. The
    ``None`` branch is therefore a fail-closed guard against a malformed/non-finite input rather than
    an expected outcome.
    """
    high_low = math.log(bar.high / bar.low)
    close_open = math.log(bar.close / bar.open)
    value = 0.5 * high_low * high_low - _GK_CLOSE_OPEN_WEIGHT * close_open * close_open
    return value if math.isfinite(value) and value >= 0.0 else None


def rogers_satchell_variance(bar: CandleBar) -> Optional[float]:
    """Rogers-Satchell variance of ONE bar: ``ln(H/C)·ln(H/O) + ln(L/C)·ln(L/O)``.

    Same units and the same non-negativity guarantee as :func:`garman_klass_variance`, by the same
    invariants: ``H`` is the greatest OHLC value so both factors of the first product are ``>= 0``,
    and ``L`` is the least so both factors of the second are ``<= 0`` — each product is therefore
    non-negative. Unlike GK it is unbiased under a non-zero drift, which is why the pair is recorded
    together: their gap IS the drift information.

    ``0.0`` is a real zero-range reading; ``None`` is the fail-closed guard for a non-finite result.
    """
    value = math.log(bar.high / bar.close) * math.log(bar.high / bar.open) + math.log(
        bar.low / bar.close
    ) * math.log(bar.low / bar.open)
    return value if math.isfinite(value) and value >= 0.0 else None


def _range_variances(series: Sequence[CandleBar]) -> Tuple[Tuple[float, float], ...]:
    """``(GK, RS)`` variance per bar, keeping only bars where BOTH readings are usable.

    ONE shared window for both axes, so a single ``samples`` count is exact for each of them and a
    consumer can never read a GK smoothed over more bars than the RS beside it. A bar is dropped only
    when an estimator abstains — unreachable for a well-formed bar (see the invariant proofs above) —
    the same "skip what is not usable" stance ``conditions._atr_pct_series`` takes.
    """
    pairs = []
    for bar in series:
        gk = garman_klass_variance(bar)
        rs = rogers_satchell_variance(bar)
        if gk is None or rs is None:
            continue
        pairs.append((gk, rs))
    return tuple(pairs)


def _range_vol(variances: Sequence[float]) -> float:
    """``sqrt(mean(variance))`` of one window = its per-bar volatility in log-return units.

    The single smoothing definition of this block (the rolling series and the current reading both go
    through it), so the value a percentile ranks and the value a consumer reads can never be two
    different statistics.
    """
    return math.sqrt(sum(variances) / len(variances))


def _rolling_range_vol(variances: Sequence[float], period: int) -> Tuple[float, ...]:
    """:func:`_range_vol` at every bar that has a FULL ``period`` window, oldest -> newest.

    The percentile ranks the current smoothed reading against earlier SMOOTHED readings — like against
    like. Ranking a 14-bar mean against single-bar variances would compare two different noise levels
    and read as an inflated percentile.
    """
    return tuple(
        _range_vol(variances[end - period:end])
        for end in range(period, len(variances) + 1)
    )


def build_range_vol_facts(
    series: Sequence[CandleBar],
    *,
    period: int = RANGE_VOL_PERIOD,
    baseline: int = RANGE_VOL_BASELINE,
    min_samples: int = RANGE_VOL_MIN_SAMPLES,
) -> RangeVolFacts:
    """The per-timeframe OHLC range-volatility facts of one closed-bar window (values only).

    Smooths both estimators over the newest ``period`` bars and ranks the GK reading against its own
    prior ``baseline`` smoothed readings (the current one EXCLUDED — a value is never part of its own
    baseline, the same ordering :func:`bar_delta_robust_z` uses). Every member abstains independently
    (``None``), so a short window is a well-formed fact with absent members rather than a raise.
    """
    for name, value, floor in (
        ("period", period, 2),
        ("baseline", baseline, 1),
        ("min_samples", min_samples, 1),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < floor:
            raise ValueError(f"range vol {name} must be an integer of at least {floor}")

    pairs = _range_variances(series)
    window = pairs[-period:]
    samples = len(window)
    # A partial window has no smoothed reading at all (a 3-bar "14-bar mean" is a different statistic
    # wearing the same name), so both estimators abstain together and ``samples`` records how far short
    # the window fell — the same "record WHY it abstained" stance as ``delta_z_baseline_bars``.
    gk_vol = _range_vol([gk for gk, _rs in window]) if samples >= period else None
    rs_vol = _range_vol([rs for _gk, rs in window]) if samples >= period else None

    rolling = _rolling_range_vol([gk for gk, _rs in pairs], period)
    prior = rolling[:-1][-baseline:]
    gk_pct = None
    if (
        gk_vol is not None
        and len(prior) >= min_samples
        # A prior with no dispersion carries no position information: a midrank inside a zero-width
        # distribution would report 50 (or 0/100) as if the reading sat somewhere in a spread. Same
        # fail-closed stance as ``_range_rank`` (no rank without a range) and ``robust_zscore``
        # (no z without a MAD).
        and max(prior) > min(prior)
    ):
        gk_pct = midrank_percentile(prior, gk_vol)
    return RangeVolFacts(
        gk_vol=gk_vol,
        rs_vol=rs_vol,
        gk_pct=gk_pct,
        samples=samples,
        baseline_bars=len(prior),
    )


__all__ = [
    "bar_flow_lookback",
    "BAR_FLOW_MIN_SAMPLES",
    "DEFAULT_EMA_STACK_PERIODS",
    "EMA_WARMUP_FACTOR",
    "RANGE_VOL_BASELINE",
    "RANGE_VOL_MIN_SAMPLES",
    "RANGE_VOL_PERIOD",
    "TREND_ATR_PERIOD",
    "average_trade_size",
    "bar_delta_baseline_size",
    "bar_delta_ratio",
    "bar_delta_robust_z",
    "bar_taker_delta",
    "build_bar_flow_facts",
    "build_range_vol_facts",
    "build_trend_facts",
    "ema_lookback",
    "confirmed_swing_highs",
    "confirmed_swing_lows",
    "cumulative_volume_delta",
    "cvd_price_divergence",
    "cvd_slope_per_bar",
    "ema_series",
    "ema_stack",
    "warmed_ema",
    "warmed_ema_stack",
    "garman_klass_variance",
    "anis_lloyd_expected_rs",
    "hurst_exponent",
    "hurst_from_closes",
    "midrank_percentile",
    "normalized_slope",
    "rogers_satchell_variance",
    "WILDER_SEED_RESIDUAL_MAX",
    "WILDER_WARMUP_PERIODS",
    "INDICATOR_WARMUP_CONTRACT_VERSION",
    "warmed_wilder_adx",
    "warmed_wilder_atr",
    "wilder_adx",
    "wilder_adx_lookback",
    "wilder_atr",
    "wilder_atr_series",
    "wilder_lookback",
]
