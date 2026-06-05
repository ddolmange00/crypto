"""Unit tests for WyckoffSpringEngine — Spring (false breakdown) long signal."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.scanner.market_data import Candle, MarketSnapshot
from engine.signal.wyckoff_spring_signal import WyckoffSpringEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _mock_analysis(score=60, sltp_mult=1.0, block_long=False, block_short=False):
    mock_vol = MagicMock()
    mock_vol.sltp_multiplier = sltp_mult
    mock_a = MagicMock()
    mock_a.verdict = "ALLOW_LONG"
    mock_a.score = score
    mock_a.reasons = ()
    mock_a.volatility = mock_vol
    mock_a.block_long = block_long
    mock_a.block_short = block_short
    return mock_a


def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


def _make_spring_candles(swing_low=100.0, base=110.0, count=80, vol_avg=1000.0,
                        spring_low=None, spring_vol=None, reclaim_close=None,
                        reclaim_vol=None, same_bar_reclaim=False, last_close=None):
    """Build a 15m series with a spring pattern in the last 1-2 bars."""
    candles = []
    # 78 baseline bars hovering at base, low never below swing_low
    for i in range(count - 2):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        # ensure low stays > swing_low so swing_low is determined by the floor we set
        low = max(swing_low + 1.0, base - 2.0)
        candles.append(_candle(ts, base, base + 1.0, low, base, vol_avg))

    # Place a guaranteed swing low inside the TF별 lookback window (H-04: 15m=20봉).
    # pattern window는 마지막 2봉, swing_end = count - 2 = 78.
    # 15m lookback=20이면 swing_start=58 → 인덱스 60에 배치.
    anchor_idx = max(0, (count - 2) - 18)
    candles[anchor_idx] = _candle(
        candles[anchor_idx].timestamp,
        swing_low + 2,
        swing_low + 3,
        swing_low,        # exact swing_low low
        swing_low + 1,
        vol_avg,
    )

    spring_low = spring_low if spring_low is not None else swing_low - 2.0
    spring_vol = spring_vol if spring_vol is not None else vol_avg * 2.0
    reclaim_close = reclaim_close if reclaim_close is not None else base
    reclaim_vol = reclaim_vol if reclaim_vol is not None else vol_avg * 0.8
    last_close = last_close if last_close is not None else reclaim_close

    if same_bar_reclaim:
        # Both pattern bars: prev = normal, last = spring with same-bar reclaim
        prev_ts = _NOW - timedelta(minutes=15)
        candles.append(_candle(prev_ts, base, base + 1.0, base - 1.0, base, vol_avg))
        last_ts = _NOW
        candles.append(_candle(last_ts, base, base + 1.0, spring_low, last_close, spring_vol))
    else:
        # prev = spring (wick below swing_low, close STILL below swing_low),
        # last = reclaim bar (close back above swing_low)
        prev_ts = _NOW - timedelta(minutes=15)
        candles.append(_candle(prev_ts, base, base + 1.0, spring_low, swing_low - 0.5, spring_vol))
        last_ts = _NOW
        candles.append(_candle(last_ts, base, base + 1.5, base - 0.5, last_close, reclaim_vol))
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


def test_spring_signal_generated_two_bar_pattern():
    candles = _make_spring_candles()
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
    assert sig.trade_style == "swing"
    assert sig.stop_loss < sig.entry_price
    assert sig.take_profit_1 > sig.entry_price
    assert sig.take_profit_2 > sig.take_profit_1


def test_spring_signal_same_bar_reclaim():
    candles = _make_spring_candles(same_bar_reclaim=True)
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"


def test_spring_blocked_no_wick_below_swing_low():
    candles = _make_spring_candles(spring_low=105.0)  # wick stays above swing_low
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_spring_blocked_volume_too_low():
    candles = _make_spring_candles(spring_vol=900.0)  # below 1.5× avg
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_spring_blocked_reclaim_volume_too_high():
    candles = _make_spring_candles(reclaim_vol=3000.0)  # higher than spring_vol
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_spring_blocked_by_analysis_block_long():
    candles = _make_spring_candles()
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55, block_long=True)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_spring_blocked_unsupported_symbol():
    candles = _make_spring_candles()
    snap = _snapshot(candles, symbol="DOGEUSDT")
    engine = WyckoffSpringEngine()
    sig = engine.evaluate(snap)
    assert sig is None


def test_spring_blocked_insufficient_candles():
    # 30봉만 — 엔진 최소 71봉 미달 → None
    candles = []
    for i in range(30):
        ts = _NOW - timedelta(minutes=15 * (30 - i))
        candles.append(_candle(ts, 110.0, 111.0, 109.0, 110.0, 1000.0))
    snap = _snapshot(candles)
    engine = WyckoffSpringEngine()
    with patch("engine.signal.wyckoff_spring_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55)):
        sig = engine.evaluate(snap)
    assert sig is None
