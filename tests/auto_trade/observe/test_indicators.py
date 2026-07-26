"""Pure indicator organs shared by observe + strategy/manage layers.

Covers the two organs added for slice 42e (payoff structural trail source):
``wilder_atr`` (Wilder-smoothed ATR at the last closed bar) and the confirmed
swing-pivot detectors. The swing detectors carry the load-bearing *no-lookahead*
guard — a pivot is only confirmed once ``k`` future bars exist, so the newest
bars can never be a confirmed pivot yet.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.indicators import (
    DEFAULT_EMA_STACK_PERIODS,
    TREND_ATR_PERIOD,
    average_trade_size,
    bar_taker_delta,
    build_trend_facts,
    confirmed_swing_highs,
    confirmed_swing_lows,
    cumulative_volume_delta,
    ema_series,
    ema_stack,
    normalized_slope,
    wilder_atr,
)
from auto_trade.observe.models import CandleBar
from auto_trade.strategy import primitives
from auto_trade.weapons.BM1_momentum_burst_scalp import detectors as bm1_detectors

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


# --------------------------------------------------------- confirmed swings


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
    100.0 + 7.0 * math.sin(index / 3.0) + 0.37 * index for index in range(80)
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
    # No dual implementation: the strategy seam is the organ's last entry, exactly.
    assert primitives.ema(_EMA_CLOSES, period) == ema_series(_EMA_CLOSES, period)[-1]
    assert primitives.ema(_EMA_CLOSES, period) == _reference_sma_seed_ema(_EMA_CLOSES, period)[-1]


def test_strategy_primitives_ema_keeps_its_strict_window_contract():
    with pytest.raises(ValueError):
        primitives.ema(_EMA_CLOSES, 1)
    with pytest.raises(ValueError):
        primitives.ema(_EMA_CLOSES[:5], 9)


def test_bm1_private_indicator_duplicates_are_gone():
    # BM1 was the last weapon carrying its own EMA/ATR recursions; both now resolve to the organ.
    assert not hasattr(bm1_detectors, "_ema_series")
    assert not hasattr(bm1_detectors, "_wilder_atr")
    assert bm1_detectors.ema_series is ema_series
    assert bm1_detectors.wilder_atr is wilder_atr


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
    facts = build_trend_facts(ramp)

    closes = tuple(bar.close for bar in ramp)
    assert facts.ema_periods == DEFAULT_EMA_STACK_PERIODS
    assert facts.ema_values == ema_stack(closes, DEFAULT_EMA_STACK_PERIODS)
    assert facts.ema(9) == ema_series(closes, 9)[-1]
    assert facts.ema(50) is None  # 39 bars < 50
    assert facts.slope_lookback == TREND_ATR_PERIOD
    # 0.5 price/bar over the window's own ATR (TR is a constant 4.0 on this ramp).
    assert wilder_atr(ramp, TREND_ATR_PERIOD) == pytest.approx(4.0)
    assert facts.slope_atr_per_bar == pytest.approx(0.125)


def test_build_trend_facts_abstains_member_wise_on_a_bare_window():
    facts = build_trend_facts(_ATR_BARS)  # 5 bars

    assert facts.ema_values == (None,) * len(DEFAULT_EMA_STACK_PERIODS)
    assert facts.slope_atr_per_bar is None


def test_trend_facts_rejects_an_undeclared_ema_period():
    facts = build_trend_facts(_ATR_BARS)
    with pytest.raises(ValueError):
        facts.ema(200)
