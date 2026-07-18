"""klines row -> CandleBar converter (I-1a): closeTime normalization + fail-closed.

Binance ``/fapi/v1/klines`` rows carry ``closeTime = openTime + interval - 1ms``.
Mapping that wire value straight onto ``CandleBar.close_time`` makes the bar
one millisecond short of a full interval and one millisecond apart from the next
bar's open — which trips BOTH ``wrong_duration`` and ``gapped`` in the cadence
contract (observe/models.py:134-139). The converter therefore normalizes
``close_time = open_time + interval`` from the requested timeframe, never the wire
closeTime, and validates OHLC coherence / aware-tz / strict ordering fail-closed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.models import (
    CandleBar,
    Timeframe,
    candle_cadence_errors,
    timeframe_seconds,
)
from auto_trade.observe.sources.binance_rest import klines_to_candles


def _aligned_base_ms(timeframe: Timeframe) -> int:
    interval = timeframe_seconds(timeframe)
    base_s = (1_784_300_000 // interval) * interval
    return base_s * 1000


def _row(open_ms: int, interval_s: int, *, o=100.0, h=110.0, low=90.0, c=105.0, v=12.5, close_ms=None):
    if close_ms is None:
        # Real Binance wire value: openTime + interval - 1ms.
        close_ms = open_ms + interval_s * 1000 - 1
    return [
        open_ms,
        str(o),
        str(h),
        str(low),
        str(c),
        str(v),
        close_ms,
        "999999.9",  # quote asset volume (ignored)
        250,          # number of trades (ignored)
        "1.0",       # taker buy base (ignored)
        "1.0",       # taker buy quote (ignored)
        "0",         # unused field
    ]


def _series(timeframe: Timeframe, count: int):
    interval_s = timeframe_seconds(timeframe)
    base_ms = _aligned_base_ms(timeframe)
    return [_row(base_ms + i * interval_s * 1000, interval_s) for i in range(count)]


# ---------------------------------------------------------------------------
# closeTime normalization (the core reason this converter exists)
# ---------------------------------------------------------------------------


def test_close_time_is_normalized_to_open_time_plus_interval_not_wire_value() -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    open_ms = _aligned_base_ms(Timeframe.M5)
    wire_close_ms = open_ms + interval_s * 1000 - 1  # openTime + interval - 1ms

    (candle,) = klines_to_candles([_row(open_ms, interval_s, close_ms=wire_close_ms)], timeframe=Timeframe.M5)

    open_time = datetime.fromtimestamp(open_ms / 1000.0, tz=timezone.utc)
    assert candle.open_time == open_time
    # Not the wire closeTime (which is 1ms short) — full interval.
    assert candle.close_time == open_time + timedelta(seconds=interval_s)
    assert candle.close_time != datetime.fromtimestamp(wire_close_ms / 1000.0, tz=timezone.utc)


def test_normalized_series_has_no_cadence_errors() -> None:
    candles = klines_to_candles(_series(Timeframe.M5, 4), timeframe=Timeframe.M5)

    # gapped + wrong_duration would both fire if the wire closeTime were trusted.
    assert candle_cadence_errors(candles, Timeframe.M5) == ()


@pytest.mark.parametrize("timeframe", (Timeframe.M5, Timeframe.H4))
def test_converter_is_timeframe_agnostic(timeframe) -> None:
    interval_s = timeframe_seconds(timeframe)
    candles = klines_to_candles(_series(timeframe, 3), timeframe=timeframe)

    assert len(candles) == 3
    for candle in candles:
        assert (candle.close_time - candle.open_time).total_seconds() == interval_s
    assert candle_cadence_errors(candles, timeframe) == ()


def test_all_rows_including_the_forming_bar_are_returned() -> None:
    # The converter never drops the last (possibly still-forming) bar — watermark
    # truncation is the builder's job (builder.py:99-102), not the converter's.
    rows = _series(Timeframe.M5, 5)
    candles = klines_to_candles(rows, timeframe=Timeframe.M5)

    assert len(candles) == len(rows)


def test_empty_rows_yield_empty_series() -> None:
    assert klines_to_candles([], timeframe=Timeframe.M5) == ()


def test_returned_bars_are_timezone_aware_utc() -> None:
    (candle,) = klines_to_candles(_series(Timeframe.M5, 1), timeframe=Timeframe.M5)

    assert candle.open_time.tzinfo is timezone.utc
    assert candle.close_time.tzinfo is timezone.utc


# ---------------------------------------------------------------------------
# fail-closed: OHLC coherence, ordering, malformed rows
# ---------------------------------------------------------------------------


def test_incoherent_ohlc_fails_closed() -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    open_ms = _aligned_base_ms(Timeframe.M5)
    # high below close -> CandleBar coherence guard rejects it.
    bad = _row(open_ms, interval_s, h=100.0, c=105.0, low=90.0, o=95.0)

    with pytest.raises(ValueError):
        klines_to_candles([bad], timeframe=Timeframe.M5)


@pytest.mark.parametrize("bad_price", ("0", "-5", "nan", "inf", "garbage"))
def test_non_positive_or_nonfinite_price_fails_closed(bad_price) -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    open_ms = _aligned_base_ms(Timeframe.M5)
    row = _row(open_ms, interval_s)
    row[4] = bad_price  # close price

    with pytest.raises(ValueError):
        klines_to_candles([row], timeframe=Timeframe.M5)


@pytest.mark.parametrize("bad_open", (None, "garbage", -1, 0))
def test_invalid_open_timestamp_fails_closed(bad_open) -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    open_ms = _aligned_base_ms(Timeframe.M5)
    row = _row(open_ms, interval_s)
    row[0] = bad_open

    with pytest.raises(ValueError):
        klines_to_candles([row], timeframe=Timeframe.M5)


def test_seconds_scale_open_timestamp_fails_closed_not_decoded_to_1970() -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    open_ms = _aligned_base_ms(Timeframe.M5)
    row = _row(open_ms, interval_s)
    row[0] = open_ms // 1000  # seconds, not ms

    with pytest.raises(ValueError):
        klines_to_candles([row], timeframe=Timeframe.M5)


def test_overflow_open_timestamp_fails_closed_valueerror_not_overflow() -> None:
    # A finite but absurd ms (1.78e18) overflows datetime.fromtimestamp; the converter
    # must normalize it to the ValueError fail-closed contract, never leak the raw
    # OverflowError/OSError from _parse_epoch_ms.
    interval_s = timeframe_seconds(Timeframe.M5)
    open_ms = _aligned_base_ms(Timeframe.M5)
    row = _row(open_ms, interval_s)
    row[0] = int(1.78e18)

    with pytest.raises(ValueError):
        klines_to_candles([row], timeframe=Timeframe.M5)


def test_duplicate_open_time_fails_closed() -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    base_ms = _aligned_base_ms(Timeframe.M5)
    rows = [_row(base_ms, interval_s), _row(base_ms, interval_s)]

    with pytest.raises(ValueError):
        klines_to_candles(rows, timeframe=Timeframe.M5)


def test_decreasing_open_time_fails_closed() -> None:
    interval_s = timeframe_seconds(Timeframe.M5)
    base_ms = _aligned_base_ms(Timeframe.M5)
    rows = [
        _row(base_ms + interval_s * 1000, interval_s),
        _row(base_ms, interval_s),
    ]

    with pytest.raises(ValueError):
        klines_to_candles(rows, timeframe=Timeframe.M5)


@pytest.mark.parametrize("short_row", ([1_784_300_100_000, "1", "2", "0.5"], [], [1]))
def test_short_row_fails_closed(short_row) -> None:
    with pytest.raises(ValueError):
        klines_to_candles([short_row], timeframe=Timeframe.M5)


def test_unsupported_timeframe_cadence_is_rejected() -> None:
    # MO1 has no cadence-seconds mapping (observe/models.py:43-53) so a fixed
    # close_time cannot be derived -> fail-closed rather than guess.
    with pytest.raises(ValueError):
        timeframe_seconds(Timeframe.MO1)
    with pytest.raises(ValueError):
        klines_to_candles(_series(Timeframe.M5, 1), timeframe=Timeframe.MO1)


def test_returned_values_are_candlebar_instances() -> None:
    candles = klines_to_candles(_series(Timeframe.M5, 2), timeframe=Timeframe.M5)
    assert all(isinstance(candle, CandleBar) for candle in candles)
