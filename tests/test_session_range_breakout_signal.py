from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.session_range_breakout_signal import (
    SessionRangeBreakoutSignalEngine,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED",
        "CRYPTO_SESSION_RANGE_BREAKOUT_START_UTC",
        "CRYPTO_SESSION_RANGE_BREAKOUT_END_UTC",
        "CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_START_UTC",
        "CRYPTO_SESSION_RANGE_BREAKOUT_TRADE_END_UTC",
        "CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT",
        "CRYPTO_SESSION_RANGE_BREAKOUT_MIN_ATR",
        "CRYPTO_SESSION_RANGE_BREAKOUT_MAX_ATR",
        "CRYPTO_SESSION_RANGE_BREAKOUT_BREAK_BPS",
        "CRYPTO_SESSION_RANGE_BREAKOUT_ATR_SL_MULT",
        "CRYPTO_SESSION_RANGE_BREAKOUT_RR_TARGET",
        "CRYPTO_SESSION_RANGE_BREAKOUT_RSI_LONG_MAX",
        "CRYPTO_SESSION_RANGE_BREAKOUT_RSI_SHORT_MIN",
    ):
        monkeypatch.delenv(key, raising=False)


def _analysis(*, block_long: bool = False, block_short: bool = False, score: int = 63):
    vol = MagicMock()
    vol.sltp_multiplier = 1.0
    out = MagicMock()
    out.block_long = block_long
    out.block_short = block_short
    out.score = score
    out.verdict = "ALLOW"
    out.reasons = ("test",)
    out.volatility = vol
    return out


def _trend_candles(direction: str) -> list[Candle]:
    base = datetime(2026, 5, 20, 0, 0, tzinfo=timezone.utc)
    rows: list[Candle] = []
    for idx in range(60):
        ts = base + timedelta(hours=idx)
        close = 95.0 + idx * 0.12 if direction == "long" else 105.0 - idx * 0.12
        rows.append(Candle(ts, close - 0.05, close + 0.25, close - 0.25, close, 1000.0))
    return rows


def _session_candles(
    direction: str,
    *,
    latest_hour: int = 7,
    latest_minute: int = 15,
    volume: float = 2400.0,
) -> list[Candle]:
    current_day = datetime(2026, 5, 25, 0, 0, tzinfo=timezone.utc)
    rows: list[Candle] = []

    prev_start = current_day - timedelta(hours=10)
    for idx in range(40):
        ts = prev_start + timedelta(minutes=15 * idx)
        close = 100.0 + (0.03 if idx % 2 == 0 else -0.03)
        rows.append(Candle(ts, close - 0.08, close + 0.25, close - 0.25, close, 1000.0))

    for idx in range(24):
        ts = current_day + timedelta(minutes=15 * idx)
        close = 100.0 + (0.08 if idx % 2 == 0 else -0.08)
        rows.append(Candle(ts, close - 0.05, 101.0, 99.0, close, 1000.0))

    for minute in (360, 375, 390, 405):
        ts = current_day + timedelta(minutes=minute)
        close = 100.2
        rows.append(Candle(ts, close - 0.05, close + 0.25, close - 0.25, close, 1000.0))

    ts = current_day + timedelta(hours=latest_hour, minutes=latest_minute)
    if direction == "long":
        close = 101.35
        rows.append(Candle(ts, close - 0.20, close + 0.35, close - 0.35, close, volume))
    else:
        close = 98.65
        rows.append(Candle(ts, close + 0.20, close + 0.35, close - 0.35, close, volume))
    return rows


def _snapshot(
    *,
    direction: str = "long",
    latest_hour: int = 7,
    latest_minute: int = 15,
    volume: float = 2400.0,
) -> MarketSnapshot:
    candles_15m = _session_candles(
        direction,
        latest_hour=latest_hour,
        latest_minute=latest_minute,
        volume=volume,
    )
    return MarketSnapshot(
        symbol="BTCUSDT",
        mark_price=candles_15m[-1].close,
        funding_rate=0.0,
        candles_15m=candles_15m,
        candles_1h=_trend_candles(direction),
    )


def _engine(**kwargs) -> SessionRangeBreakoutSignalEngine:
    defaults = {
        "enabled": True,
        "max_range_atr": 10.0,
        "rsi_long_max": 101.0,
        "rsi_short_min": 0.0,
    }
    defaults.update(kwargs)
    return SessionRangeBreakoutSignalEngine(**defaults)


def test_default_off(monkeypatch):
    # 정책 2026-06-07(OFF금지): 검증 엔진 default ON. 명시 0 일 때만 OFF.
    monkeypatch.delenv("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", raising=False)
    assert is_enabled() is True
    monkeypatch.setenv("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "0")
    assert is_enabled() is False
    assert SessionRangeBreakoutSignalEngine().evaluate(_snapshot()) is None


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "1")
    assert is_enabled() is True


def test_long_breakout_inside_trade_window():
    with (
        patch("trade.strategy.engines.session_range_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.session_range_breakout_signal.calc_rsi", return_value=55.0),
    ):
        sig = _engine().evaluate(_snapshot(direction="long"))

    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "SessionRangeBreakout"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 < sig.take_profit_2
    assert sig.analysis_score == 67


def test_short_breakout_inside_trade_window():
    with (
        patch("trade.strategy.engines.session_range_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.session_range_breakout_signal.calc_rsi", return_value=45.0),
    ):
        sig = _engine().evaluate(_snapshot(direction="short"))

    assert sig is not None
    assert sig.side == "short"
    assert sig.engine_name == "SessionRangeBreakout"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 > sig.take_profit_2


def test_no_signal_outside_trade_window():
    with (
        patch("trade.strategy.engines.session_range_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.session_range_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert _engine().evaluate(_snapshot(direction="long", latest_hour=6, latest_minute=45)) is None


def test_no_signal_when_volume_does_not_confirm():
    with (
        patch("trade.strategy.engines.session_range_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.session_range_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert _engine().evaluate(_snapshot(direction="long", volume=1100.0)) is None


def test_no_signal_when_range_atr_filter_rejects():
    with (
        patch("trade.strategy.engines.session_range_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.session_range_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert _engine(max_range_atr=0.5).evaluate(_snapshot(direction="long")) is None


def test_confluence_block_is_respected():
    with (
        patch(
            "trade.strategy.engines.session_range_breakout_signal.analyze_snapshot",
            return_value=_analysis(block_long=True),
        ),
        patch("trade.strategy.engines.session_range_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert _engine().evaluate(_snapshot(direction="long")) is None
