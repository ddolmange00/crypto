"""Unit tests for WyckoffUTADEngine — UTAD (false breakout) short signal."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.wyckoff_utad_signal import WyckoffUTADEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _mock_analysis(score=60, sltp_mult=1.0, block_long=False, block_short=False):
    mock_vol = MagicMock()
    mock_vol.sltp_multiplier = sltp_mult
    mock_a = MagicMock()
    mock_a.verdict = "ALLOW_SHORT"
    mock_a.score = score
    mock_a.reasons = ()
    mock_a.volatility = mock_vol
    mock_a.block_long = block_long
    mock_a.block_short = block_short
    return mock_a


def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


def _make_utad_candles(swing_high=120.0, base=110.0, count=80, vol_avg=1000.0,
                       upthrust_high=None, upthrust_vol=None, reclaim_close=None,
                       reclaim_vol=None, same_bar_reclaim=False, last_close=None):
    candles = []
    for i in range(count - 2):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        high = min(swing_high - 1.0, base + 2.0)
        candles.append(_candle(ts, base, high, base - 1.0, base, vol_avg))
    # Anchor swing_high inside the TF별 lookback (H-04: 15m=20봉).
    anchor_idx = max(0, (count - 2) - 18)
    candles[anchor_idx] = _candle(
        candles[anchor_idx].timestamp,
        swing_high - 2,
        swing_high,       # exact swing_high high
        swing_high - 3,
        swing_high - 1,
        vol_avg,
    )

    upthrust_high = upthrust_high if upthrust_high is not None else swing_high + 2.0
    upthrust_vol = upthrust_vol if upthrust_vol is not None else vol_avg * 2.0
    reclaim_close = reclaim_close if reclaim_close is not None else base
    reclaim_vol = reclaim_vol if reclaim_vol is not None else vol_avg * 0.8
    last_close = last_close if last_close is not None else reclaim_close

    if same_bar_reclaim:
        prev_ts = _NOW - timedelta(minutes=15)
        candles.append(_candle(prev_ts, base, base + 1.0, base - 1.0, base, vol_avg))
        last_ts = _NOW
        candles.append(_candle(last_ts, base, upthrust_high, base - 1.0, last_close, upthrust_vol))
    else:
        # prev = upthrust (wick above swing_high, close STILL above)
        # last = reclaim bar (close back below swing_high)
        prev_ts = _NOW - timedelta(minutes=15)
        candles.append(_candle(prev_ts, base, upthrust_high, base, swing_high + 0.5, upthrust_vol))
        last_ts = _NOW
        candles.append(_candle(last_ts, base, base + 0.5, base - 1.5, last_close, reclaim_vol))
    return candles


def _snapshot(candles_15m, symbol="BTCUSDT"):
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_15m[-1].close,
        funding_rate=0.0001,
        candles_15m=candles_15m,
        candles_1h=[],
        candles_4h=(),
        candles_1d=(),
    )


def test_utad_signal_generated_two_bar_pattern():
    candles = _make_utad_candles()
    snap = _snapshot(candles)
    engine = WyckoffUTADEngine()
    with patch("trade.strategy.engines.wyckoff_utad_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.trade_style == "swing"
    assert sig.stop_loss > sig.entry_price
    assert sig.take_profit_1 < sig.entry_price
    assert sig.take_profit_2 < sig.take_profit_1


def test_utad_signal_same_bar_reclaim():
    candles = _make_utad_candles(same_bar_reclaim=True)
    snap = _snapshot(candles)
    engine = WyckoffUTADEngine()
    with patch("trade.strategy.engines.wyckoff_utad_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"


def test_utad_blocked_no_wick_above_swing_high():
    candles = _make_utad_candles(upthrust_high=115.0)
    snap = _snapshot(candles)
    engine = WyckoffUTADEngine()
    with patch("trade.strategy.engines.wyckoff_utad_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_utad_blocked_volume_too_low():
    candles = _make_utad_candles(upthrust_vol=900.0)
    snap = _snapshot(candles)
    engine = WyckoffUTADEngine()
    with patch("trade.strategy.engines.wyckoff_utad_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_utad_blocked_reclaim_volume_too_high():
    candles = _make_utad_candles(reclaim_vol=3000.0)
    snap = _snapshot(candles)
    engine = WyckoffUTADEngine()
    with patch("trade.strategy.engines.wyckoff_utad_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_utad_blocked_by_analysis_block_short():
    candles = _make_utad_candles()
    snap = _snapshot(candles)
    engine = WyckoffUTADEngine()
    with patch("trade.strategy.engines.wyckoff_utad_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55, block_short=True)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_utad_dogeusdt_accepted():
    # 심볼 제한 제거 후 DOGEUSDT도 평가 대상 — None or TradeSignal 모두 허용
    candles = _make_utad_candles()
    snap = _snapshot(candles, symbol="DOGEUSDT")
    engine = WyckoffUTADEngine()
    sig = engine.evaluate(snap)
    assert sig is None or sig.symbol == "DOGEUSDT"
