"""IMP-060: native low-TF candle selection + 15m fallback.

Verifies that scalp_1m/3m and day_5m engines prefer their native
`snapshot.candles_*` slot when populated, but fall back to
`candles_15m` when the low-TF slot is empty (StaticMarketDataClient /
backtest simulator path).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.scalp_1m_signal import Scalp1mSignalEngine
from trade.strategy.engines.multi_tf.scalp_3m_signal import Scalp3mSignalEngine
from trade.strategy.engines.multi_tf.day_5m_signal import Day5mSignalEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _candles(count: int, base: float = 100.0, vol: float = 1000.0):
    return [
        Candle(_NOW - timedelta(minutes=i), base, base + 0.4, base - 0.4, base, vol)
        for i in range(count, 0, -1)
    ]


def _snap(**overrides) -> MarketSnapshot:
    defaults = dict(
        symbol="BTCUSDT",
        mark_price=100.0,
        funding_rate=0.0,
        candles_15m=_candles(60, base=100.0),
        candles_1h=_candles(60, base=100.0),
    )
    defaults.update(overrides)
    return MarketSnapshot(**defaults)


def test_scalp_1m_uses_native_when_present():
    native = _candles(50, base=200.0)
    snap = _snap(candles_1m=native)
    engine = Scalp1mSignalEngine()
    assert list(engine._select_candles(snap)) == native


def test_scalp_1m_falls_back_to_15m_when_empty():
    snap = _snap()  # candles_1m default ()
    engine = Scalp1mSignalEngine()
    assert list(engine._select_candles(snap)) == list(snap.candles_15m)


def test_scalp_3m_uses_native_when_present():
    native = _candles(50, base=300.0)
    snap = _snap(candles_3m=native)
    engine = Scalp3mSignalEngine()
    assert list(engine._select_candles(snap)) == native


def test_scalp_3m_falls_back_to_15m_when_empty():
    snap = _snap()
    engine = Scalp3mSignalEngine()
    assert list(engine._select_candles(snap)) == list(snap.candles_15m)


def test_day_5m_uses_native_when_present():
    native = _candles(50, base=400.0)
    snap = _snap(candles_5m=native)
    engine = Day5mSignalEngine()
    assert list(engine._select_candles(snap)) == native


def test_day_5m_falls_back_to_15m_when_empty():
    snap = _snap()
    engine = Day5mSignalEngine()
    assert list(engine._select_candles(snap)) == list(snap.candles_15m)


def test_market_snapshot_defaults_low_tf_to_empty():
    snap = MarketSnapshot(
        symbol="BTCUSDT",
        mark_price=100.0,
        funding_rate=0.0,
        candles_15m=_candles(10),
        candles_1h=_candles(10),
    )
    assert snap.candles_1m == ()
    assert snap.candles_3m == ()
    assert snap.candles_5m == ()
