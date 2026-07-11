"""Unit tests for Day15mSignalEngine — HTF align + 15m pullback + breakout."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.day_15m_signal import Day15mSignalEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


def _mock_analysis(score=60, sltp_mult=1.0, block_long=False, block_short=False, verdict="ALLOW_LONG"):
    mock_vol = MagicMock()
    mock_vol.sltp_multiplier = sltp_mult
    mock_a = MagicMock()
    mock_a.verdict = verdict
    mock_a.score = score
    mock_a.reasons = ()
    mock_a.volatility = mock_vol
    mock_a.block_long = block_long
    mock_a.block_short = block_short
    return mock_a


def _snapshot(candles_15m, candles_1h, symbol="BTCUSDT"):
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_15m[-1].close,
        funding_rate=0.0001,
        candles_15m=candles_15m,
        candles_1h=candles_1h,
    )


def _htf_bull_1h(count: int = 60, base: float = 100.0, step: float = 0.3):
    """1h candles trending up — ema20 > ema50."""
    out = []
    for i in range(count):
        ts = _NOW - timedelta(hours=count - i)
        p = base + i * step
        out.append(_candle(ts, p - 0.2, p + 0.4, p - 0.3, p, 5000.0))
    return out


def _htf_bear_1h(count: int = 60, base: float = 120.0, step: float = 0.3):
    out = []
    for i in range(count):
        ts = _NOW - timedelta(hours=count - i)
        p = base - i * step
        out.append(_candle(ts, p + 0.2, p + 0.4, p - 0.3, p, 5000.0))
    return out


def _build_bull_pullback_breakout_15m():
    """15m series: long ramp at price ~115 (matching HTF bull), then a
    pullback bar near EMA(20)-15m, then a breakout trigger bar."""
    candles = []
    # 40 ramp-up bars 110→117
    for i in range(40):
        ts = _NOW - timedelta(minutes=15 * (42 - i))
        p = 110.0 + i * 0.175
        candles.append(_candle(ts, p - 0.1, p + 0.3, p - 0.3, p, 2000.0))
    # bar[-2] pullback CLOSE near EMA20-15m (which is ~115).
    # bar[-2] is built so its CLOSE is at 115 and HIGH at 115.5 (low pivot).
    ts_prev = _NOW - timedelta(minutes=15)
    candles.append(_candle(ts_prev, 116.5, 116.7, 114.5, 115.0, 2200.0))
    # last bar: breakout — close > prev.high (116.7) AND > EMA20
    ts = _NOW
    candles.append(_candle(ts, 115.5, 118.5, 115.2, 118.0, 3000.0))
    return candles


def _build_bear_pullback_breakdown_15m():
    candles = []
    for i in range(40):
        ts = _NOW - timedelta(minutes=15 * (42 - i))
        p = 110.0 - i * 0.175
        candles.append(_candle(ts, p + 0.1, p + 0.3, p - 0.3, p, 2000.0))
    ts_prev = _NOW - timedelta(minutes=15)
    candles.append(_candle(ts_prev, 103.5, 105.5, 103.3, 105.0, 2200.0))
    ts = _NOW
    candles.append(_candle(ts, 104.5, 104.8, 101.5, 102.0, 3000.0))
    return candles


def test_bull_htf_align_pullback_breakout_long():
    candles_15m = _build_bull_pullback_breakout_15m()
    candles_1h = _htf_bull_1h()
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "Day15m"
    assert sig.trade_style == "day"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_bear_htf_align_pullback_breakdown_short():
    candles_15m = _build_bear_pullback_breakdown_15m()
    candles_1h = _htf_bear_1h()
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60, verdict="ALLOW_SHORT")):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 >= sig.take_profit_2


def test_htf_misaligned_rejects_long():
    """1h is bear but 15m shows bull pattern — engine refuses entry."""
    candles_15m = _build_bull_pullback_breakout_15m()
    candles_1h = _htf_bear_1h()  # bear HTF
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    # HTF bear → engine looks for short signal but 15m has no breakdown.
    assert sig is None


def test_no_pullback_no_signal():
    """HTF aligned but 15m bar[-2] is far from EMA(20) → pullback condition fails."""
    candles_1h = _htf_bull_1h()
    candles_15m = []
    for i in range(40):
        ts = _NOW - timedelta(minutes=15 * (42 - i))
        p = 110.0 + i * 0.175
        candles_15m.append(_candle(ts, p - 0.1, p + 0.3, p - 0.3, p, 2000.0))
    # bar[-2] WELL ABOVE ema20 (no pullback)
    ts_prev = _NOW - timedelta(minutes=15)
    candles_15m.append(_candle(ts_prev, 130.0, 131.0, 129.5, 130.5, 2200.0))
    ts = _NOW
    candles_15m.append(_candle(ts, 131.0, 132.0, 130.5, 131.5, 3000.0))
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_atr_based_sl_long():
    candles_15m = _build_bull_pullback_breakout_15m()
    candles_1h = _htf_bull_1h()
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine(rr_target=2.0)
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    risk = sig.entry_price - sig.stop_loss
    assert risk > 0
    assert sig.take_profit_1 == pytest.approx(sig.entry_price + 2.0 * risk, rel=1e-6)
    assert sig.take_profit_2 == pytest.approx(sig.entry_price + 3.5 * risk, rel=1e-6)


def test_block_long_vetos_bull_signal():
    candles_15m = _build_bull_pullback_breakout_15m()
    candles_1h = _htf_bull_1h()
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(block_long=True)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_env_flag_disables(monkeypatch):
    candles_15m = _build_bull_pullback_breakout_15m()
    candles_1h = _htf_bull_1h()
    monkeypatch.setenv("CRYPTO_DAY_15M_ENABLED", "0")
    snap = _snapshot(candles_15m, candles_1h)
    engine = Day15mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_15m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None
