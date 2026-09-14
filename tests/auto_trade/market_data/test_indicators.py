"""Pure indicator organs shared by observe + strategy/manage layers.

Covers the two organs added for slice 42e (payoff structural trail source):
``wilder_atr`` (Wilder-smoothed ATR at the last closed bar) and the confirmed
swing-pivot detectors. The swing detectors carry the load-bearing *no-lookahead*
guard — a pivot is only confirmed once ``k`` future bars exist, so the newest
bars can never be a confirmed pivot yet.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.indicators import (
    bar_flow_lookback,
    BAR_FLOW_MIN_SAMPLES,
    DEFAULT_EMA_STACK_PERIODS,
    TREND_ATR_PERIOD,
    average_trade_size,
    bar_delta_baseline_size,
    bar_delta_ratio,
    bar_delta_robust_z,
    bar_taker_delta,
    build_bar_flow_facts,
    build_trend_facts,
    confirmed_swing_highs,
    confirmed_swing_lows,
    cumulative_volume_delta,
    cvd_price_divergence,
    cvd_slope_per_bar,
    ema_series,
    ema_stack,
    warmed_ema_stack,
    normalized_slope,
    warmed_wilder_adx,
    warmed_wilder_atr,
    wilder_adx_lookback,
    wilder_atr,
    wilder_lookback,
)
from auto_trade.market_data.horizons import TREND_ANGLE, bars_for
from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.market_data import indicators as indicators_module
from auto_trade.strategies import primitives
from auto_trade.strategies.breakout.BM1_momentum_burst_scalp import detectors as bm1_detectors

BASE = datetime(2026, 7, 1, tzinfo=timezone.utc)


def _bar(index: int, *, open_: float, high: float, low: float, close: float) -> CandleBar:
    return CandleBar(
        open_time=BASE + timedelta(hours=index),
        close_time=BASE + timedelta(hours=index + 1),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=10.0,
    )


def _bar_lohi(index: int, low: float, high: float) -> CandleBar:
    mid = (low + high) / 2.0
    return _bar(index, open_=mid, high=high, low=low, close=mid)


# Hand-computed TR series (see below): TRs = [2, 2, 4, 3]
_ATR_BARS = (
    _bar(0, open_=100.0, high=101.0, low=99.0, close=100.0),
    _bar(1, open_=100.0, high=102.0, low=100.0, close=101.0),  # TR1 = max(2, 2, 0) = 2
    _bar(2, open_=101.0, high=103.0, low=101.0, close=102.0),  # TR2 = max(2, 2, 0) = 2
    _bar(3, open_=102.0, high=104.0, low=100.0, close=101.0),  # TR3 = max(4, 2, 2) = 4
    _bar(4, open_=101.0, high=102.0, low=99.0, close=100.0),   # TR4 = max(3, 1, 2) = 3
)


# ----------------------------------------------------------------- wilder_atr


def test_wilder_atr_period_two_wilder_smoothing():
    # SMA init over TR1,TR2 = 2; then Wilder EMA over TR3=4 -> 3, TR4=3 -> 3.
    assert wilder_atr(_ATR_BARS, 2) == pytest.approx(3.0)


def test_wilder_atr_period_three():
    # SMA init over TR1,TR2,TR3 = 8/3; then Wilder over TR4=3 -> (2*8/3 + 3)/3.
    assert wilder_atr(_ATR_BARS, 3) == pytest.approx((2 * (8 / 3) + 3) / 3)


def test_wilder_atr_period_four_is_plain_sma_seed():
    # Exactly period TRs available -> Wilder seed is the SMA, no further smoothing.
    assert wilder_atr(_ATR_BARS, 4) == pytest.approx((2 + 2 + 4 + 3) / 4)


def test_wilder_atr_insufficient_bars_returns_none():
    # period + 1 bars are required (period TRs). len(series) == period -> None.
    assert wilder_atr(_ATR_BARS[:2], 2) is None
    assert wilder_atr(_ATR_BARS, 5) is None  # need 6 bars for period 5


def test_wilder_atr_flat_series_returns_none():
    # Zero-volatility (all-equal OHLC) -> every true range 0 -> ATR 0 is not a usable
    # value; the organ returns None (parity with the pattern_primitives contract).
    flat = tuple(_bar(i, open_=100.0, high=100.0, low=100.0, close=100.0) for i in range(6))
    assert wilder_atr(flat, 2) is None


def test_wilder_atr_rejects_bad_period():
    # period < 2 raises (SSOT parity with the pattern_primitives / wilder_adx contract).
    for bad in (0, 1, -1, True):
        with pytest.raises(ValueError):
            wilder_atr(_ATR_BARS, bad)


def test_wilder_warmup_contract_bounds_single_stage_seed_and_is_conservative_for_adx() -> None:
    assert wilder_lookback(14) == 140
    assert wilder_adx_lookback(14) == 140
    assert (13.0 / 14.0) ** (68 - 1 - 14) < 0.02


def test_warmed_wilder_organs_are_prefix_independent() -> None:
    bars = tuple(
        _bar(i, open_=100.0 + i, high=102.0 + i, low=99.0 + i, close=101.0 + i)
        for i in range(100)
    )
    assert warmed_wilder_atr(bars[-139:], 14) is None
    bars = bars + tuple(
        _bar(i, open_=100.0 + i, high=102.0 + i, low=99.0 + i, close=101.0 + i)
        for i in range(100, 160)
    )
    assert warmed_wilder_adx(bars[-139:], 14) is None
    assert warmed_wilder_atr(bars, 14) == warmed_wilder_atr(bars[-140:], 14)
    assert warmed_wilder_adx(bars, 14) == warmed_wilder_adx(bars[-140:], 14)


# --------------------------------------------------------- confirmed swings


@pytest.fixture
def hurst_cache():
    cache = indicators_module._cached_hurst_exponent
    cache.cache_clear()
    yield cache
    cache.cache_clear()


def _hurst_closes():
    return tuple(100.0 + 0.2 * math.sin(i) + 0.001 * i for i in range(481))


@pytest.mark.parametrize("cap", (10, 20, 50, 100))
def test_hurst_cache_matches_raw_bits_and_reuses_fresh_returns(hurst_cache, cap):
    closes = _hurst_closes()
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    expected = indicators_module.hurst_exponent(returns, max_lag=cap)
    value = indicators_module.hurst_from_closes(list(closes), max_lag_cap=cap)
    assert (None if value is None else value.hex()) == (None if expected is None else expected.hex())
    fresh = tuple(float(str(value)) for value in closes)
    assert fresh == closes and all(a is not b for a, b in zip(fresh, closes))
    assert indicators_module.hurst_from_closes(fresh, max_lag_cap=cap) == value
    assert hurst_cache.cache_info().hits == 1 and hurst_cache.cache_info().misses == 1


def test_hurst_cache_distinguishes_return_and_lag_changes(hurst_cache):
    closes = _hurst_closes()
    for values, cap in ((closes, 20), (closes, 50), (closes[:-1] + (101.0,), 50)):
        returns = [math.log(b / a) for a, b in zip(values, values[1:])]
        expected = indicators_module.hurst_exponent(returns, max_lag=cap)
        assert indicators_module.hurst_from_closes(values, max_lag_cap=cap).hex() == expected.hex()
    assert hurst_cache.cache_info().misses == 3


def test_hurst_cache_preserves_short_flat_and_nonfinite_contract(hurst_cache, monkeypatch):
    for values in ((), (1.0,), (1.0, 2.0, 3.0), (100.0,) * 481):
        assert indicators_module.hurst_from_closes(values) is None
    assert hurst_cache.cache_info().currsize == 1  # only the flat, sufficiently long input
    raw = indicators_module.hurst_exponent
    seen = []

    def record(series, **kwargs):
        seen.append(tuple(series))
        return raw(series, **kwargs)

    monkeypatch.setattr(indicators_module, "hurst_exponent", record)
    values = (1.0,) * 480 + (float("inf"),)
    expected = raw([0.0] * 479 + [float("inf")], max_lag=50)
    assert indicators_module.hurst_from_closes(values) == expected
    assert len(seen) == 1 and math.isinf(seen[0][-1])
    assert hurst_cache.cache_info().currsize == 1


@pytest.mark.parametrize("cap", (True, False, 20.0, -1, 0, None))
def test_hurst_cache_preserves_existing_lag_contract(hurst_cache, cap):
    closes = _hurst_closes()
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    try:
        expected = indicators_module.hurst_exponent(returns, max_lag=min(cap, 240))
    except (TypeError, ValueError) as error:
        with pytest.raises(type(error)):
            indicators_module.hurst_from_closes(closes, max_lag_cap=cap)
    else:
        assert indicators_module.hurst_from_closes(closes, max_lag_cap=cap) == expected


def test_hurst_cache_is_bounded_and_eviction_preserves_values(hurst_cache):
    closes = _hurst_closes()
    for index in range(129):
        revised = closes[:-1] + (closes[-1] + index * 0.01,)
        returns = tuple(math.log(b / a) for a, b in zip(revised, revised[1:]))
        expected = indicators_module.hurst_exponent(returns, max_lag=50)
        assert indicators_module.hurst_from_closes(revised).hex() == expected.hex()
    assert hurst_cache.cache_info().currsize == hurst_cache.cache_info().maxsize == 128
    before = hurst_cache.cache_info()
    returns = tuple(math.log(b / a) for a, b in zip(closes, closes[1:]))
    assert indicators_module.hurst_from_closes(closes).hex() == indicators_module.hurst_exponent(returns, max_lag=50).hex()
    assert hurst_cache.cache_info().misses == before.misses + 1


def _low_series(lows):
    return tuple(_bar_lohi(i, low, low + 2.0) for i, low in enumerate(lows))


def _high_series(highs):
    return tuple(_bar_lohi(i, high - 2.0, high) for i, high in enumerate(highs))


def test_confirmed_swing_lows_time_ordered_pivots():
    series = _low_series([5, 3, 5, 4, 2, 4, 6])
    # k=1: i=1 (3 < 5,5) and i=4 (2 < 4,4). Newest bar (i=6) has no right neighbour.
    assert confirmed_swing_lows(series, 1) == ((1, 3.0), (4, 2.0))


def test_confirmed_swing_lows_strict_ties_abstain():
    # Equal-low neighbours are NOT strictly lower -> conservatively not a pivot.
    series = _low_series([5, 3, 3, 5])
    assert confirmed_swing_lows(series, 1) == ()


def test_confirmed_swing_lows_no_lookahead_on_newest_bar():
    # The global minimum sits on the LAST bar; without k future bars it must stay
    # unconfirmed (this is the anti-lookahead guarantee the trail depends on).
    series = _low_series([5, 4, 3, 4, 5, 2])
    result = confirmed_swing_lows(series, 2)
    assert result == ((2, 3.0),)
    assert all(index != 5 for index, _price in result)


def test_confirmed_swing_highs_mirror_no_lookahead():
    series = _high_series([3, 4, 5, 4, 3, 6])
    result = confirmed_swing_highs(series, 2)
    assert result == ((2, 5.0),)
    assert all(index != 5 for index, _price in result)


def test_confirmed_swing_highs_strict_ties_abstain():
    series = _high_series([3, 5, 5, 3])
    assert confirmed_swing_highs(series, 1) == ()


def test_confirmed_swings_reject_bad_k():
    series = _low_series([5, 3, 5])
    for bad in (0, -1, True):
        with pytest.raises(ValueError):
            confirmed_swing_lows(series, bad)
        with pytest.raises(ValueError):
            confirmed_swing_highs(series, bad)


def test_confirmed_swings_too_short_returns_empty():
    # n < 2k+1 -> no interior bar can be confirmed.
    series = _low_series([5, 3, 5, 4])
    assert confirmed_swing_lows(series, 2) == ()
    assert confirmed_swing_highs(_high_series([3, 5, 3, 4]), 2) == ()


# --------------------------------------------------- per-bar order-flow organs


def _flow_bar(index: int, *, volume: float, taker_buy=None, trades=None) -> CandleBar:
    return CandleBar(
        open_time=BASE + timedelta(hours=index),
        close_time=BASE + timedelta(hours=index + 1),
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.0,
        volume=volume,
        taker_buy_volume=taker_buy,
        trade_count=trades,
    )


def test_bar_taker_delta_is_buy_minus_sell_volume():
    # taker sells = volume - taker buys, so delta = 2 * taker_buy - volume.
    assert bar_taker_delta(_flow_bar(0, volume=10.0, taker_buy=7.0)) == pytest.approx(4.0)
    assert bar_taker_delta(_flow_bar(0, volume=10.0, taker_buy=3.0)) == pytest.approx(-4.0)
    assert bar_taker_delta(_flow_bar(0, volume=10.0, taker_buy=5.0)) == pytest.approx(0.0)


def test_bar_taker_delta_saturates_at_full_one_sided_volume():
    assert bar_taker_delta(_flow_bar(0, volume=10.0, taker_buy=10.0)) == pytest.approx(10.0)
    assert bar_taker_delta(_flow_bar(0, volume=10.0, taker_buy=0.0)) == pytest.approx(-10.0)
    assert bar_taker_delta(_flow_bar(0, volume=0.0, taker_buy=0.0)) == pytest.approx(0.0)


def test_bar_taker_delta_absent_when_the_source_did_not_carry_it():
    assert bar_taker_delta(_flow_bar(0, volume=10.0)) is None


def test_cumulative_volume_delta_runs_the_signed_sum():
    bars = (
        _flow_bar(0, volume=10.0, taker_buy=7.0),   # +4
        _flow_bar(1, volume=10.0, taker_buy=3.0),   # -4
        _flow_bar(2, volume=10.0, taker_buy=8.0),   # +6
    )

    assert cumulative_volume_delta(bars) == [
        pytest.approx(4.0),
        pytest.approx(0.0),
        pytest.approx(6.0),
    ]


def test_cumulative_volume_delta_is_unrecoverable_after_a_hole():
    # A cumulative sum with a missing term is not a cumulative sum: everything
    # from the gap onward is absent rather than silently zero-filled.
    bars = (
        _flow_bar(0, volume=10.0, taker_buy=7.0),
        _flow_bar(1, volume=10.0),  # source carried no taker volume
        _flow_bar(2, volume=10.0, taker_buy=8.0),
    )

    assert cumulative_volume_delta(bars) == [pytest.approx(4.0), None, None]


def test_cumulative_volume_delta_empty_series():
    assert cumulative_volume_delta(()) == []


def test_average_trade_size_divides_volume_by_trade_count():
    assert average_trade_size(_flow_bar(0, volume=10.0, trades=4)) == pytest.approx(2.5)
    assert average_trade_size(_flow_bar(0, volume=0.0, trades=4)) == pytest.approx(0.0)


@pytest.mark.parametrize("trades", (None, 0))
def test_average_trade_size_absent_without_a_positive_trade_count(trades):
    assert average_trade_size(_flow_bar(0, volume=10.0, trades=trades)) is None


# ─────────────── derived per-bar flow facts (DC-2: delta z / CVD slope / divergence) ───────────────
#
# The DC-1 organs above are the raw math; this block is the derived-fact layer the snapshot mounts.
# Every read must be (a) dimensionless (comparable across symbols/timeframes), (b) side-symmetric,
# and (c) ABSENT rather than fabricated when the taker aggregates are missing or the window is short.


def _delta_bar(index: int, *, delta: float, volume: float = 10.0, close: float = 100.0) -> CandleBar:
    """A bar whose taker delta is exactly ``delta`` (taker_buy = (volume + delta) / 2)."""
    return CandleBar(
        open_time=BASE + timedelta(hours=index),
        close_time=BASE + timedelta(hours=index + 1),
        open=close,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=volume,
        taker_buy_volume=(volume + delta) / 2.0,
    )


def test_bar_delta_ratio_is_the_dimensionless_taker_imbalance():
    assert bar_delta_ratio(_flow_bar(0, volume=10.0, taker_buy=7.0)) == pytest.approx(0.4)
    assert bar_delta_ratio(_flow_bar(0, volume=10.0, taker_buy=3.0)) == pytest.approx(-0.4)
    # Fully one-sided bars saturate at the +-1 bounds the model invariant guarantees.
    assert bar_delta_ratio(_flow_bar(0, volume=10.0, taker_buy=10.0)) == pytest.approx(1.0)
    assert bar_delta_ratio(_flow_bar(0, volume=10.0, taker_buy=0.0)) == pytest.approx(-1.0)
    # Scale invariance: the ratio of a 1000x larger bar with the same imbalance is identical.
    assert bar_delta_ratio(_flow_bar(0, volume=10000.0, taker_buy=7000.0)) == pytest.approx(0.4)


@pytest.mark.parametrize(
    "bar",
    (
        _flow_bar(0, volume=10.0),  # source carried no taker aggregate
        _flow_bar(0, volume=0.0, taker_buy=0.0),  # no traded volume -> no imbalance
    ),
)
def test_bar_delta_ratio_abstains_without_a_measurable_imbalance(bar):
    assert bar_delta_ratio(bar) is None


def _cycled_delta(index: int) -> float:
    """A +2 / -2 / 0 cycle: median 0 with a non-degenerate MAD of 2 at any window length >= 3."""
    return (2.0, -2.0, 0.0)[index % 3]


def test_bar_delta_robust_z_standardizes_the_newest_bar_against_the_earlier_ones():
    # 20 baseline bars on the +2/-2/0 cycle -> median 0, MAD 2 (sigma = 2 * 1.4826); newest delta +6.
    baseline = [_delta_bar(index, delta=_cycled_delta(index)) for index in range(20)]
    series = (*baseline, _delta_bar(20, delta=6.0))

    assert bar_delta_robust_z(series) == pytest.approx(6.0 / (2.0 * 1.4826))
    # Side symmetry: the mirrored tape yields the mirrored z.
    mirrored = tuple(
        _delta_bar(index, delta=-bar_taker_delta(bar)) for index, bar in enumerate(series)
    )
    assert bar_delta_robust_z(mirrored) == pytest.approx(-6.0 / (2.0 * 1.4826))


def test_bar_delta_robust_z_abstains_below_the_min_n_floor():
    # The floor is the tree's existing robust-z min-n (binance_rest _DIVERGENCE_MIN_SAMPLES), not new.
    assert BAR_FLOW_MIN_SAMPLES == 20
    thin = tuple(_delta_bar(index, delta=_cycled_delta(index)) for index in range(19)) + (
        _delta_bar(19, delta=6.0),
    )  # 19 baseline bars < 20

    assert bar_delta_robust_z(thin) is None
    # Only the floor blocked it: the same window standardizes once the floor admits 19 samples.
    assert bar_delta_robust_z(thin, min_samples=19) == pytest.approx(6.0 / (2.0 * 1.4826))


def test_bar_delta_robust_z_abstains_when_the_current_or_the_baseline_is_absent():
    baseline = [_delta_bar(index, delta=_cycled_delta(index)) for index in range(20)]
    # The newest bar carries no taker aggregate -> the read it standardizes does not exist.
    assert bar_delta_robust_z((*baseline, _flow_bar(20, volume=10.0))) is None
    # A dispersion-free baseline (MAD 0) has no z scale -> absent, never a divide-by-zero.
    flat = tuple(_delta_bar(index, delta=2.0) for index in range(20))
    assert bar_delta_robust_z((*flat, _delta_bar(20, delta=6.0))) is None
    assert bar_delta_robust_z(()) is None
    assert bar_delta_robust_z((_delta_bar(0, delta=1.0),)) is None


def test_bar_delta_baseline_size_is_the_sample_the_z_standardized_against():
    # The recorded sample size must be the z's ACTUAL sample: earlier bars with a known delta only.
    series = tuple(_delta_bar(index, delta=_cycled_delta(index)) for index in range(20)) + (
        _delta_bar(20, delta=6.0),
    )
    assert bar_delta_baseline_size(series) == 20
    assert bar_delta_robust_z(series) is not None  # 20 >= the min-n floor

    # A taker hole is skipped by BOTH the z and the count (they share one baseline definition), so the
    # count explains an abstention: 19 usable baseline bars < the floor of 20.
    holed = (*series[:5], _flow_bar(5, volume=10.0), *series[6:])
    assert bar_delta_baseline_size(holed) == 19
    assert bar_delta_robust_z(holed) is None
    assert bar_delta_robust_z(holed, min_samples=19) is not None

    # Degenerate windows have no baseline at all — 0, never a fabricated count.
    assert bar_delta_baseline_size(()) == 0
    assert bar_delta_baseline_size((_delta_bar(0, delta=1.0),)) == 0
    assert bar_delta_baseline_size(tuple(_flow_bar(i, volume=10.0) for i in range(30))) == 0


#: 아래 순수 함수 블록의 자체 창. 정책 지평(``bar_flow_lookback``)을 쓰지 않는 이유는 여기서
#: 재는 것이 "이 함수가 창을 어떻게 다루나"이지 "정책이 몇 봉을 고르나"가 아니기 때문이다 —
#: 정책 값을 넣으면 손으로 계산한 rank 기대값이 정책이 움직일 때마다 거짓이 된다.
CVD_WINDOW = 14


def test_cvd_slope_reads_in_mean_bar_volume_units_per_bar():
    # Constant +2 delta per bar on 10.0-volume bars: CVD climbs 2 per bar = 0.2 mean-bar-volumes.
    buying = tuple(_delta_bar(index, delta=2.0) for index in range(CVD_WINDOW))
    selling = tuple(_delta_bar(index, delta=-2.0) for index in range(CVD_WINDOW))
    balanced = tuple(_delta_bar(index, delta=0.0) for index in range(CVD_WINDOW))

    assert cvd_slope_per_bar(buying, lookback=CVD_WINDOW) == pytest.approx(0.2)
    assert cvd_slope_per_bar(selling, lookback=CVD_WINDOW) == pytest.approx(-0.2)
    assert cvd_slope_per_bar(balanced, lookback=CVD_WINDOW) == pytest.approx(0.0)
    # Dimensionless: a 1000x larger tape with the same imbalance reads the same slope.
    scaled = tuple(
        _delta_bar(index, delta=2000.0, volume=10000.0) for index in range(CVD_WINDOW)
    )
    assert cvd_slope_per_bar(scaled, lookback=CVD_WINDOW) == pytest.approx(0.2)


def test_cvd_slope_reads_only_the_lookback_window_so_the_slice_level_cannot_leak():
    # The CVD LEVEL is slice-relative (the running sum restarts at the slice); the slope is not, so a
    # longer prefix history must not move it.
    prefix = tuple(_delta_bar(index, delta=-5.0) for index in range(16))
    window = tuple(
        _delta_bar(16 + index, delta=2.0) for index in range(CVD_WINDOW)
    )

    assert cvd_slope_per_bar(prefix + window, lookback=CVD_WINDOW) == pytest.approx(cvd_slope_per_bar(window, lookback=CVD_WINDOW))


def test_cvd_slope_abstains_on_a_short_window_or_a_taker_hole():
    window = [_delta_bar(index, delta=2.0) for index in range(CVD_WINDOW)]
    assert cvd_slope_per_bar(tuple(window[:-1]), lookback=CVD_WINDOW) is None  # fewer than lookback bars
    holed = tuple(window[:-1]) + (_flow_bar(CVD_WINDOW - 1, volume=10.0),)
    assert cvd_slope_per_bar(holed, lookback=CVD_WINDOW) is None  # a hole makes the cumulative sum unrecoverable
    zero_volume = tuple(
        _delta_bar(index, delta=0.0, volume=0.0) for index in range(CVD_WINDOW)
    )
    assert cvd_slope_per_bar(zero_volume, lookback=CVD_WINDOW) is None  # no volume unit -> no dimensionless reading


def test_cvd_price_divergence_is_the_rank_gap_between_price_and_the_cvd():
    # Price closes at its window HIGH (rank 1.0) while the CVD peaked mid-window and faded: the
    # classic "new high unconfirmed by flow" reading, positive by construction.
    bars = []
    for index in range(7):
        bars.append(_delta_bar(index, delta=2.0, close=100.0 + index))
    for index in range(7, CVD_WINDOW):
        bars.append(_delta_bar(index, delta=-1.0, close=100.0 + index))
    # CVD: 2,4,..,14 then 13,12,..,7 -> min 2, max 14, last 7 -> rank 5/12; price rank 1.0.
    assert cvd_price_divergence(tuple(bars), lookback=CVD_WINDOW) == pytest.approx(1.0 - 5.0 / 12.0)

    # Mirror (price at its window LOW while the CVD held up) yields the mirrored sign.
    mirrored = [
        _delta_bar(index, delta=-bar_taker_delta(bar), close=200.0 - bar.close)
        for index, bar in enumerate(bars)
    ]
    assert cvd_price_divergence(tuple(mirrored), lookback=CVD_WINDOW) == pytest.approx(-(1.0 - 5.0 / 12.0))


def test_cvd_price_divergence_abstains_without_a_range_on_either_axis():
    flat_price = tuple(
        _delta_bar(index, delta=2.0 if index % 2 == 0 else -1.0, close=100.0)
        for index in range(CVD_WINDOW)
    )
    flat_cvd = tuple(
        _delta_bar(index, delta=0.0, close=100.0 + index) for index in range(CVD_WINDOW)
    )

    assert cvd_price_divergence(flat_price, lookback=CVD_WINDOW) is None
    assert cvd_price_divergence(flat_cvd, lookback=CVD_WINDOW) is None
    assert cvd_price_divergence(flat_price[:-1], lookback=CVD_WINDOW) is None  # short window


def test_build_bar_flow_facts_assembles_the_declared_reads_over_one_window():
    window = bar_flow_lookback(Timeframe.H1)
    series = tuple(
        _delta_bar(index, delta=_cycled_delta(index), close=100.0 + index)
        for index in range(window)
    ) + (_delta_bar(window, delta=6.0, close=100.0 + window),)
    facts = build_bar_flow_facts(series, tf=Timeframe.H1)

    # 플로우 지평은 이제 **정책**(``horizons.CVD_DIVERGENCE`` M)에서 온다 — 구 구현처럼 ATR
    # 기간(14)에 묶여 있지 않다. 그것이 1m 의 수급 순위를 14분짜리로 만들던 결박이었다.
    assert facts.lookback == window == 50 != TREND_ATR_PERIOD
    assert facts.delta_ratio == bar_delta_ratio(series[-1])
    assert facts.delta_z == bar_delta_robust_z(series, min_samples=BAR_FLOW_MIN_SAMPLES)
    assert facts.delta_z_baseline_bars == bar_delta_baseline_size(series) == window
    assert facts.cvd_slope == cvd_slope_per_bar(series, lookback=window)
    assert facts.divergence == cvd_price_divergence(series, lookback=window)
    assert facts.delta_z is not None and facts.cvd_slope is not None


def test_build_bar_flow_facts_abstains_member_wise_on_a_pre_dc1_window():
    # A window whose source carried no taker aggregates (or an empty one) is a well-formed fact with
    # every member absent — never a fabricated 0.0 flow reading.
    plain = tuple(_flow_bar(index, volume=10.0) for index in range(60))
    for facts in (
        build_bar_flow_facts(plain, tf=Timeframe.H1),
        build_bar_flow_facts((), tf=Timeframe.H1),
    ):
        assert facts.lookback == bar_flow_lookback(Timeframe.H1)
        assert facts.delta_ratio is None
        assert facts.delta_z is None
        assert facts.delta_z_baseline_bars == 0  # WHY the z is absent: it had no sample at all
        assert facts.cvd_slope is None
        assert facts.divergence is None


# ─────────────────── EMA stack + 빗각 organ (DC-4) ───────────────────
#
# The load-bearing property of this block is BYTE-IDENTITY: promoting the EMA to the observe
# organ must not move a single weapon's number. ``_reference_sma_seed_ema`` below is a verbatim
# copy of the two private recursions that existed before the promotion (``strategy/primitives
# .ema`` and ``weapons/BM1_momentum_burst_scalp/detectors._ema_series`` at 28cfbb51), so the
# equality assertions are exact (``==``), never ``approx``.

# Deterministic, non-monotone, non-round series (so a seeding or ordering slip cannot hide
# behind a coincidence like a perfect ramp).
_EMA_CLOSES = tuple(
    # 200 bars: enough for the seam's 3x warm-up window at the largest tested period (50).
    100.0 + 7.0 * math.sin(index / 3.0) + 0.37 * index for index in range(200)
)


def _reference_sma_seed_ema(values, period):
    """Verbatim pre-DC-4 recursion — the byte-identity golden for the shared organ."""
    alpha = 2.0 / (period + 1.0)
    result = [sum(values[:period]) / period]
    for value in values[period:]:
        result.append(alpha * value + (1.0 - alpha) * result[-1])
    return tuple(result)


@pytest.mark.parametrize("period", (2, 9, 12, 20, 21, 26, 50))
def test_ema_series_is_byte_identical_to_the_pre_promotion_recursion(period):
    assert ema_series(_EMA_CLOSES, period) == _reference_sma_seed_ema(_EMA_CLOSES, period)


def test_ema_series_abstains_before_the_seed_window_is_full():
    assert ema_series(_EMA_CLOSES[:8], 9) == ()
    assert ema_series((), 2) == ()
    assert len(ema_series(_EMA_CLOSES[:9], 9)) == 1


@pytest.mark.parametrize("period", (1, 0, -3, 2.5, True))
def test_ema_series_rejects_a_non_period(period):
    with pytest.raises(ValueError):
        ema_series(_EMA_CLOSES, period)


@pytest.mark.parametrize("period", (2, 9, 20, 21, 50))
def test_strategy_primitives_ema_delegates_to_the_observe_organ(period):
    # No dual implementation: the strategy seam is the organ's math over the seam's FIXED
    # warm-up window (quant S2-7, 2026-08-01) — exactly the last ema_lookback(period) closes.
    window = _EMA_CLOSES[-primitives.ema_lookback(period):]
    assert primitives.ema(_EMA_CLOSES, period) == ema_series(window, period)[-1]
    assert primitives.ema(_EMA_CLOSES, period) == _reference_sma_seed_ema(window, period)[-1]


@pytest.mark.parametrize("period", (2, 9, 20, 21, 50))
def test_strategy_primitives_ema_is_window_depth_independent(period):
    # THE reproducibility contract: supplying more history must not change the value
    # (live 264-bar snapshot vs a minimal replay window used to disagree — the skew).
    minimal = _EMA_CLOSES[-primitives.ema_lookback(period):]
    assert primitives.ema(_EMA_CLOSES, period) == primitives.ema(minimal, period)


def test_strategy_primitives_ema_keeps_its_strict_window_contract():
    with pytest.raises(ValueError):
        primitives.ema(_EMA_CLOSES, 1)
    with pytest.raises(ValueError):
        primitives.ema(_EMA_CLOSES[:5], 9)
    # Under-warmed window (>= period but < 3x period) is now a configuration error too.
    with pytest.raises(ValueError):
        primitives.ema(_EMA_CLOSES[: 2 * 9], 9)


def test_bm1_private_indicator_duplicates_are_gone():
    # BM1 was the last weapon carrying its own EMA/ATR recursions; both now resolve to the organ.
    assert not hasattr(bm1_detectors, "_ema_series")
    assert not hasattr(bm1_detectors, "_wilder_atr")
    assert bm1_detectors.ema_series is ema_series
    assert bm1_detectors.warmed_wilder_atr is warmed_wilder_atr


def test_ema_stack_aligns_to_its_periods_and_abstains_per_member():
    values = _EMA_CLOSES[:25]
    assert ema_stack(values, (9, 20, 21, 50)) == (
        ema_series(values, 9)[-1],
        ema_series(values, 20)[-1],
        ema_series(values, 21)[-1],
        None,  # 50-bar EMA is not seeded on a 25-bar window
    )


def test_ema_stack_default_periods_cover_every_live_consumer_pair():
    # 9/21 = manage/evidence conviction pair; 20/50 = the weapons' HTF trend pair.
    assert DEFAULT_EMA_STACK_PERIODS == (9, 20, 21, 50)
    assert ema_stack(_EMA_CLOSES) == ema_stack(_EMA_CLOSES, DEFAULT_EMA_STACK_PERIODS)


@pytest.mark.parametrize("periods", ((), (20, 9), (9, 9), (1, 9), (9, 21.0)))
def test_ema_stack_rejects_an_unordered_or_degenerate_period_set(periods):
    with pytest.raises(ValueError):
        ema_stack(_EMA_CLOSES, periods)


def test_normalized_slope_is_dimensionless_under_price_scaling():
    base = normalized_slope(_EMA_CLOSES, 3.5, 14)
    assert base is not None
    for factor in (2.0, 8.0, 1024.0, 0.125):  # exact binary rescalings -> exact equality
        scaled = normalized_slope(
            tuple(value * factor for value in _EMA_CLOSES), 3.5 * factor, 14
        )
        assert scaled == base
    decimal = normalized_slope(
        tuple(value * 1000.0 for value in _EMA_CLOSES), 3.5 * 1000.0, 14
    )
    assert decimal == pytest.approx(base)


def test_normalized_slope_reads_in_atr_per_bar_units():
    ramp = tuple(100.0 + 0.5 * index for index in range(20))
    assert normalized_slope(ramp, 4.0, 14) == pytest.approx(0.125)  # 0.5/bar over a 4.0 ATR


def test_normalized_slope_is_side_symmetric_and_zero_on_a_flat_tape():
    up = tuple(100.0 + index for index in range(20))
    down = tuple(reversed(up))
    assert normalized_slope(up, 2.0, 14) == pytest.approx(-normalized_slope(down, 2.0, 14))
    assert normalized_slope((100.0,) * 20, 2.0, 14) == 0.0


@pytest.mark.parametrize("atr", (None, 0.0, -1.0, float("nan"), float("inf")))
def test_normalized_slope_abstains_without_a_volatility_unit(atr):
    assert normalized_slope(_EMA_CLOSES, atr, 14) is None


def test_normalized_slope_abstains_on_a_short_window():
    assert normalized_slope(_EMA_CLOSES[:13], 2.0, 14) is None


@pytest.mark.parametrize("lookback", (1, 0, -2, 14.0, True))
def test_normalized_slope_rejects_a_non_lookback(lookback):
    with pytest.raises(ValueError):
        normalized_slope(_EMA_CLOSES, 2.0, lookback)


def test_build_trend_facts_carries_the_stack_and_the_slope_of_the_window():
    ramp = tuple(_bar(index, open_=c - 1.0, high=c + 2.0, low=c - 2.0, close=c)
                 for index, c in enumerate(100.0 + 0.5 * i for i in range(39)))
    facts = build_trend_facts(ramp, tf=Timeframe.H1)

    closes = tuple(bar.close for bar in ramp)
    assert facts.ema_periods == DEFAULT_EMA_STACK_PERIODS
    assert facts.ema_values == warmed_ema_stack(closes, DEFAULT_EMA_STACK_PERIODS)
    assert facts.ema(9) == ema_series(closes, 9)[-1]
    assert facts.ema(50) is None  # 39 bars < 50
    # ``slope_lookback`` 은 **정책 M 지평이 요구하는 봉 수**(H1 = 10일 = 240봉)이지 ATR 기간이
    # 아니다. 39봉짜리 창이라고 이 숫자가 39 로 줄지 않는다 — 줄이면 "10일 추세"라는 선언이
    # 거짓이 되고, 그것이 구 14봉 결함의 형태다.
    assert facts.slope_lookback == bars_for(TREND_ANGLE[Timeframe.H1][1], Timeframe.H1) == 240
    assert facts.slope_lookback != TREND_ATR_PERIOD
    assert facts.angle("M").status == "insufficient_history"
    assert facts.angle("M").window.bars_available == 39
    # The fixed Wilder suffix needs 140 bars; a shorter frame abstains instead of publishing a
    # fetch-depth-dependent normalization.
    assert wilder_atr(ramp, TREND_ATR_PERIOD) == pytest.approx(4.0)
    assert facts.slope_atr_per_bar is None


def test_trend_facts_carry_stable_prior_prefix_and_trigger_sensitive_latest_ema():
    series = tuple(
        _bar(index, open_=close - 1.0, high=close + 2.0, low=close - 2.0, close=close)
        for index, close in enumerate(_EMA_CLOSES)
    )
    changed_last = replace(
        series[-1],
        open=series[-1].open + 25.0,
        high=series[-1].high + 25.0,
        low=series[-1].low + 25.0,
        close=series[-1].close + 25.0,
    )
    first = build_trend_facts(series, tf=Timeframe.H1, ema_periods=(20, 50))
    second = build_trend_facts((*series[:-1], changed_last), tf=Timeframe.H1, ema_periods=(20, 50))

    assert first.prior_ema_values == second.prior_ema_values
    assert first.ema_values != second.ema_values
    assert first.ema(20, cutoff_policy="prior_prefix") == second.ema(
        20, cutoff_policy="prior_prefix"
    )


def test_build_trend_facts_abstains_member_wise_on_a_bare_window():
    facts = build_trend_facts(_ATR_BARS, tf=Timeframe.H1)  # 5 bars

    assert facts.ema_values == (None,) * len(DEFAULT_EMA_STACK_PERIODS)
    assert facts.slope_atr_per_bar is None


def test_trend_facts_rejects_an_undeclared_ema_period():
    facts = build_trend_facts(_ATR_BARS, tf=Timeframe.H1)
    with pytest.raises(ValueError):
        facts.ema(200)
