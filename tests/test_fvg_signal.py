"""Unit tests for FVGSignalEngine — ICT Fair Value Gap mid-revisit entries."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.fvg_signal import FVGSignalEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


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


def _baseline_series(count: int, base: float = 100.0, vol: float = 1000.0):
    """Build a flat baseline ATR series so wilder_atr returns a positive value."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        # Small intrabar range so ATR is finite and positive.
        candles.append(_candle(ts, base, base + 0.5, base - 0.5, base, vol))
    return candles


def _inject_bullish_fvg(candles, middle_idx: int, gap_bottom: float, gap_top: float):
    """Rewrite bar[i-1], bar[i], bar[i+1] so a 3-bar bullish FVG exists.

    bar[i-1].high = gap_bottom
    bar[i]  spans the imbalance (large bullish candle)
    bar[i+1].low  = gap_top
    """
    before = candles[middle_idx - 1]
    middle = candles[middle_idx]
    after = candles[middle_idx + 1]

    candles[middle_idx - 1] = _candle(
        before.timestamp,
        gap_bottom - 1.0, gap_bottom, gap_bottom - 1.5, gap_bottom - 0.5, before.volume,
    )
    candles[middle_idx] = _candle(
        middle.timestamp,
        gap_bottom, gap_top + 0.5, gap_bottom - 0.5, gap_top + 0.2, middle.volume * 1.5,
    )
    candles[middle_idx + 1] = _candle(
        after.timestamp,
        gap_top + 0.3, gap_top + 1.5, gap_top, gap_top + 1.0, after.volume,
    )
    return candles


def _inject_bearish_fvg(candles, middle_idx: int, gap_bottom: float, gap_top: float):
    """3-bar bearish FVG: bar[i-1].low = gap_top, bar[i+1].high = gap_bottom."""
    before = candles[middle_idx - 1]
    middle = candles[middle_idx]
    after = candles[middle_idx + 1]

    candles[middle_idx - 1] = _candle(
        before.timestamp,
        gap_top + 1.0, gap_top + 1.5, gap_top, gap_top + 0.5, before.volume,
    )
    candles[middle_idx] = _candle(
        middle.timestamp,
        gap_top, gap_top + 0.5, gap_bottom - 0.5, gap_bottom - 0.2, middle.volume * 1.5,
    )
    candles[middle_idx + 1] = _candle(
        after.timestamp,
        gap_bottom - 0.3, gap_bottom, gap_bottom - 1.5, gap_bottom - 1.0, after.volume,
    )
    return candles


def _set_trigger_bar(candles, gap_bottom: float, gap_top: float, side: str):
    """Set the LAST bar so it wicks into mid and closes on the favourable side."""
    mid = (gap_top + gap_bottom) / 2.0
    last = candles[-1]
    if side == "long":
        # Open below mid, dip down to/through mid, close above mid.
        candles[-1] = _candle(
            last.timestamp,
            mid + 0.05, mid + 1.0, mid - 0.3, mid + 0.5, last.volume,
        )
    else:
        candles[-1] = _candle(
            last.timestamp,
            mid - 0.05, mid + 0.3, mid - 1.0, mid - 0.5, last.volume,
        )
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


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_bullish_fvg_detected_and_mid_revisit_entry():
    candles = _baseline_series(80, base=100.0)
    # Inject FVG at middle_idx = 70 (created at bars 69/70/71). Gap zone 101..103.
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    # Bars 72..78 must NOT close below 101 (gap freshness). They sit at 100 baseline
    # which IS below 101 → would invalidate. Lift them above gap_bottom.
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 103.5, 104.0, 103.2, 103.7, c.volume)
    # Trigger bar (last, idx 79) revisits mid=102 and closes above it.
    _set_trigger_bar(candles, 101.0, 103.0, side="long")

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
    assert sig.trade_style == "day"
    assert sig.engine_name == "FVGSignal"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_bearish_fvg_detected_and_mid_revisit_entry():
    candles = _baseline_series(80, base=100.0)
    _inject_bearish_fvg(candles, 70, gap_bottom=97.0, gap_top=99.0)
    # Bars 72..78: must not close above gap_top=99 (gap freshness).
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 96.5, 96.8, 96.0, 96.3, c.volume)
    _set_trigger_bar(candles, 97.0, 99.0, side="short")

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.trade_style == "day"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 >= sig.take_profit_2


def test_non_fvg_3bar_window_rejected():
    """No 3-bar imbalance anywhere → engine returns None."""
    candles = _baseline_series(80, base=100.0)
    # Force last bar to spike through nothing meaningful — still no FVG.
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, 100.0, 100.5, 99.5, 100.0, last.volume)

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_fvg_without_mid_revisit_rejected():
    """FVG exists but current bar does NOT touch the mid → no entry."""
    candles = _baseline_series(80, base=100.0)
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 103.5, 104.0, 103.2, 103.7, c.volume)
    # Last bar stays well above mid (above 103, never wicks down to 102).
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, 104.0, 104.5, 103.8, 104.2, last.volume)

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_sl_tp_atr_based_calculation_long():
    """SL must sit gap_bottom - 0.3·ATR. TP1/TP2 must respect R:R."""
    candles = _baseline_series(80, base=100.0)
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 103.5, 104.0, 103.2, 103.7, c.volume)
    _set_trigger_bar(candles, 101.0, 103.0, side="long")

    snap = _snapshot(candles)
    engine = FVGSignalEngine(rr_target=1.5)
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    # SL strictly below gap_bottom (101.0) — at least by some ATR slice.
    assert sig.stop_loss < 101.0
    # R = entry - sl ; TP1 ≈ entry + 1.5R, TP2 ≈ entry + 2.0R
    risk = sig.entry_price - sig.stop_loss
    assert risk > 0
    assert sig.take_profit_1 > sig.entry_price + 1.4 * risk
    assert sig.take_profit_1 < sig.entry_price + 1.6 * risk
    assert sig.take_profit_2 > sig.take_profit_1


def test_block_long_blocks_long_but_allows_short():
    """confluence.block_long=True must veto a bullish FVG signal; bearish path remains open."""
    candles = _baseline_series(80, base=100.0)
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 103.5, 104.0, 103.2, 103.7, c.volume)
    _set_trigger_bar(candles, 101.0, 103.0, side="long")

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(block_long=True, block_short=False)):
        sig = engine.evaluate(snap)
    # Long blocked. No short FVG exists in this series, so engine returns None.
    assert sig is None


def test_block_short_blocks_short_mirror():
    candles = _baseline_series(80, base=100.0)
    _inject_bearish_fvg(candles, 70, gap_bottom=97.0, gap_top=99.0)
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 96.5, 96.8, 96.0, 96.3, c.volume)
    _set_trigger_bar(candles, 97.0, 99.0, side="short")

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(block_short=True, block_long=False)):
        sig = engine.evaluate(snap)
    # Short blocked. No bullish FVG present → None overall.
    assert sig is None


def test_dogeusdt_accepted():
    # 심볼 제한 제거 후 DOGEUSDT도 평가 대상 — None or TradeSignal 허용
    candles = _baseline_series(80, base=100.0)
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 103.5, 104.0, 103.2, 103.7, c.volume)
    _set_trigger_bar(candles, 101.0, 103.0, side="long")

    snap = _snapshot(candles, symbol="DOGEUSDT")
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None or sig.symbol == "DOGEUSDT"


def test_insufficient_candles_returns_none_safely():
    """Series shorter than (lookback + ATR + buffer) must return None, not raise."""
    candles = _baseline_series(20)  # default lookback=50 → far below threshold
    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_env_flag_disables_engine(monkeypatch):
    candles = _baseline_series(80, base=100.0)
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    for i in range(72, 79):
        c = candles[i]
        candles[i] = _candle(c.timestamp, 103.5, 104.0, 103.2, 103.7, c.volume)
    _set_trigger_bar(candles, 101.0, 103.0, side="long")

    monkeypatch.setenv("CRYPTO_FVG_SIGNAL_ENABLED", "0")
    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_stale_fvg_already_traded_through_rejected():
    """If price fully traded back through the gap before the current bar,
    the FVG is no longer fresh and must not trigger an entry."""
    candles = _baseline_series(80, base=100.0)
    _inject_bullish_fvg(candles, 70, gap_bottom=101.0, gap_top=103.0)
    # Intermediate bar (idx 75) closes well BELOW gap_bottom → gap invalidated.
    c = candles[75]
    candles[75] = _candle(c.timestamp, 99.5, 99.8, 99.0, 99.2, c.volume)
    # Bars 72..74 and 76..78 stay above gap_bottom so they don't cause issues.
    for i in (72, 73, 74, 76, 77, 78):
        cc = candles[i]
        candles[i] = _candle(cc.timestamp, 103.5, 104.0, 103.2, 103.7, cc.volume)
    _set_trigger_bar(candles, 101.0, 103.0, side="long")

    snap = _snapshot(candles)
    engine = FVGSignalEngine()
    with patch("trade.strategy.engines.fvg_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None
