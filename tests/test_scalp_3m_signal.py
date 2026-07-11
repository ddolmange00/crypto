"""Unit tests for Scalp3mSignalEngine — BB mean-reversion + RSI extreme."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.scalp_3m_signal import Scalp3mSignalEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


def _mock_analysis(score=55, sltp_mult=1.0, block_long=False, block_short=False, verdict="ALLOW_LONG"):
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


def _snapshot(candles_15m, symbol="BTCUSDT"):
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_15m[-1].close,
        funding_rate=0.0001,
        candles_15m=candles_15m,
        candles_1h=[],
    )


def _build_bb_lower_touch_series():
    """Series where the LAST bar wicks the lower BB and RSI(14) is below 35.

    Shape: 30 flat bars at 100 (BB centred at 100, narrow stdev), then
    a 8-bar steady decline pulling RSI < 35, and the final bar wicks the
    LB then closes back above LB.
    """
    candles = []
    base_vol = 1000.0
    for i in range(35):
        ts = _NOW - timedelta(minutes=15 * (45 - i))
        candles.append(_candle(ts, 100.0, 100.4, 99.6, 100.0, base_vol))
    for k in range(8):
        p = 100.0 - (k + 1) * 0.6
        ts = _NOW - timedelta(minutes=15 * (10 - k))
        candles.append(_candle(ts, p + 0.2, p + 0.3, p - 0.3, p, base_vol))
    # Two more strong down bars to drive RSI low
    for k in range(2):
        p = 95.2 - (k + 1) * 0.8
        ts = _NOW - timedelta(minutes=15 * (2 - k))
        candles.append(_candle(ts, p + 0.3, p + 0.4, p - 0.4, p, base_vol))
    # Last bar: dip well below lower BB then rejection — close back above lower BB.
    ts = _NOW
    candles.append(_candle(ts, 93.5, 95.0, 90.0, 94.5, base_vol * 2.0))
    return candles


def _build_bb_upper_touch_series():
    """Mirror: rising series, last bar spikes above upper BB then closes back below."""
    candles = []
    base_vol = 1000.0
    for i in range(35):
        ts = _NOW - timedelta(minutes=15 * (45 - i))
        candles.append(_candle(ts, 100.0, 100.4, 99.6, 100.0, base_vol))
    for k in range(8):
        p = 100.0 + (k + 1) * 0.6
        ts = _NOW - timedelta(minutes=15 * (10 - k))
        candles.append(_candle(ts, p - 0.2, p + 0.3, p - 0.3, p, base_vol))
    for k in range(2):
        p = 104.8 + (k + 1) * 0.8
        ts = _NOW - timedelta(minutes=15 * (2 - k))
        candles.append(_candle(ts, p - 0.3, p + 0.4, p - 0.4, p, base_vol))
    ts = _NOW
    candles.append(_candle(ts, 106.5, 110.0, 105.0, 105.5, base_vol * 2.0))
    return candles


def test_bb_lower_touch_rsi_oversold_long():
    candles = _build_bb_lower_touch_series()
    snap = _snapshot(candles)
    engine = Scalp3mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is not None, "BB lower touch + RSI < 35 should fire long"
    assert sig.side == "long"
    assert sig.engine_name == "Scalp3m"
    assert sig.trade_style == "scalp"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2
    # IMP-329: 3m rsi_room 강도 emit → setup_quality 가 generic 15m RSI 대신 사용 →
    # cond_sat 측정봉 정합 통과(3m 극단신호인데 15m 중립이라 0.49 오차단되던 문제 해소).
    assert sig.setup_conditions and "rsi_room" in sig.setup_conditions
    from engine.execute.execution.setup_quality_gate import condition_satisfaction, cond_min
    assert condition_satisfaction(sig, snap) >= cond_min()


def test_bb_upper_touch_rsi_overbought_short():
    candles = _build_bb_upper_touch_series()
    snap = _snapshot(candles)
    engine = Scalp3mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55, verdict="ALLOW_SHORT")):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 >= sig.take_profit_2


def test_band_touch_without_rsi_extreme_rejected():
    """Lower band touch but RSI not below 35 → no signal."""
    candles = _build_bb_lower_touch_series()
    # Replace the deep down bars with shallower so RSI stays mid.
    snap = _snapshot(candles)
    # Force RSI above ceiling by passing a tight rsi_low to the engine.
    engine = Scalp3mSignalEngine(rsi_low=1.0)  # impossible RSI floor
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_atr_sl_calculation_long():
    candles = _build_bb_lower_touch_series()
    snap = _snapshot(candles)
    engine = Scalp3mSignalEngine(rr_target=1.5)
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is not None
    risk = sig.entry_price - sig.stop_loss
    assert risk > 0
    assert sig.take_profit_1 == pytest.approx(sig.entry_price + 1.5 * risk, rel=1e-6)
    assert sig.take_profit_2 == pytest.approx(sig.entry_price + 2.5 * risk, rel=1e-6)


def test_block_long_vetos_long_signal():
    candles = _build_bb_lower_touch_series()
    snap = _snapshot(candles)
    engine = Scalp3mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(block_long=True)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_flat_series_no_signal():
    candles = []
    for i in range(50):
        ts = _NOW - timedelta(minutes=15 * (50 - i))
        candles.append(_candle(ts, 100.0, 100.3, 99.7, 100.0, 1000.0))
    snap = _snapshot(candles)
    engine = Scalp3mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_env_flag_disables(monkeypatch):
    candles = _build_bb_lower_touch_series()
    monkeypatch.setenv("CRYPTO_SCALP_3M_ENABLED", "0")
    snap = _snapshot(candles)
    engine = Scalp3mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_3m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None
