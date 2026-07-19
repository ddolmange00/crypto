"""Pure indicator organs shared by observe + strategy/manage layers.

Covers the two organs added for slice 42e (payoff structural trail source):
``wilder_atr`` (Wilder-smoothed ATR at the last closed bar) and the confirmed
swing-pivot detectors. The swing detectors carry the load-bearing *no-lookahead*
guard — a pivot is only confirmed once ``k`` future bars exist, so the newest
bars can never be a confirmed pivot yet.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    wilder_atr,
)
from auto_trade.observe.models import CandleBar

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
