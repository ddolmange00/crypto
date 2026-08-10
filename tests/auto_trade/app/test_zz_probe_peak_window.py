"""TEMPORARY adversarial probe — delete after the review."""

from datetime import timedelta

import pytest

from auto_trade.observe.models import CandleBar, Timeframe
from auto_trade.strategy.models import Side

from tests.auto_trade.app.test_manage_execution import (
    _WATERMARK,
    _manage_pipeline,
    _mark_snapshot,
)
from tests.auto_trade.app.test_exit_execution import (
    _EXIT_NOW,
    _open_bracketed_position,
)
from tests.auto_trade.scan_fixtures import BASE


def _m3_window_wick_on_oldest(*, wick_high: float, close: float):
    from auto_trade.manage.evidence import MANAGE_CANDLE_WINDOW_BARS

    count = MANAGE_CANDLE_WINDOW_BARS
    series = []
    for index in range(count):
        end = _WATERMARK - timedelta(minutes=3 * (count - 1 - index))
        oldest = index == 0
        series.append(
            CandleBar(
                open_time=end - timedelta(minutes=3),
                close_time=end,
                open=close,
                high=wick_high if oldest else close,
                low=close,
                close=close,
                volume=10.0,
            )
        )
    return tuple(series)


def test_probe_peak_folds_bars_from_before_the_position_existed(tmp_path):
    assembled, intent, _coid, _ = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    assert position.position_side is Side.LONG

    print("first_fill_at =", position.first_fill_at)
    print("entry =", position.average_entry_price)
    print("initial_risk_cash =", position.initial_risk_cash)
    print("initial_quantity =", position.initial_quantity)

    window = _m3_window_wick_on_oldest(wick_high=69000.0, close=64000.0)
    print("oldest bar close_time =", window[0].close_time)
    print("newest bar close_time =", window[-1].close_time)

    snap = _mark_snapshot(
        intent.symbol,
        64000.0,
        extra_candles={Timeframe.M3: window},
    )
    print("snapshot m3 bars =", len(snap.candles.get(Timeframe.M3, ())))
    print("raw window max high =", max(c.high for c in window))
    print("snap max high =", max(c.high for c in snap.candles[Timeframe.M3]))
    print("snap first bar =", snap.candles[Timeframe.M3][0])
    print("snap last bar =", snap.candles[Timeframe.M3][-1])
    pipeline = _manage_pipeline(assembled)
    print("closed_candles =", len(pipeline._closed_candles(snap)))
    cc = pipeline._closed_candles(snap)
    print("cc len", len(cc), "cc max high", max(c.high for c in cc), "cc min low", min(c.low for c in cc))
    print("side", position.position_side, position.position_side is Side.LONG)
    print("extreme =", pipeline._closed_favorable_extreme(snap, position))
    assembled.snapshot_registry.publish(snap)
    pipeline.run_once(_EXIT_NOW)

    peak = assembled.effect_store.read_open_protective_positions()[0].peak_favorable_price
    print("PEAK =", peak)
    assert peak == pytest.approx(69000.0)
