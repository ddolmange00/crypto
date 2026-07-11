from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.donchian_volume_breakout_signal import (
    DonchianVolumeBreakoutSignalEngine,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_DONCHIAN_VOLUME_ENABLED",
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK",
        "CRYPTO_DONCHIAN_VOLUME_VOL_MULT",
        "CRYPTO_DONCHIAN_VOLUME_ATR_SL_MULT",
        "CRYPTO_DONCHIAN_VOLUME_RR_TARGET",
        "CRYPTO_DONCHIAN_VOLUME_RSI_LONG_MAX",
        "CRYPTO_DONCHIAN_VOLUME_RSI_SHORT_MIN",
    ):
        monkeypatch.delenv(key, raising=False)


def _analysis(*, block_long: bool = False, block_short: bool = False, score: int = 64):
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


def _trend_candles(direction: str, count: int = 60, minutes: int = 60) -> list[Candle]:
    now = datetime(2026, 5, 25, 9, 0, tzinfo=timezone.utc)
    rows: list[Candle] = []
    for idx in range(count):
        ts = now - timedelta(minutes=minutes * (count - idx))
        if direction == "long":
            close = 95.0 + idx * 0.12
        else:
            close = 105.0 - idx * 0.12
        rows.append(Candle(ts, close - 0.05, close + 0.25, close - 0.25, close, 1000.0))
    return rows


def _breakout_candles(
    direction: str,
    *,
    volume: float = 2400.0,
    close_break: bool = True,
) -> list[Candle]:
    now = datetime(2026, 5, 25, 9, 0, tzinfo=timezone.utc)
    rows: list[Candle] = []
    for idx in range(59):
        ts = now - timedelta(minutes=15 * (60 - idx))
        if direction == "long":
            close = 100.0 + idx * 0.02
        else:
            close = 104.0 - idx * 0.02
        rows.append(Candle(ts, close - 0.05, close + 0.25, close - 0.25, close, 1000.0))

    if direction == "long":
        upper = max(c.high for c in rows[-20:])
        close = upper + 0.55 if close_break else upper - 0.01
        last = Candle(now, close - 0.20, upper + 0.75, close - 0.35, close, volume)
    else:
        lower = min(c.low for c in rows[-20:])
        close = lower - 0.55 if close_break else lower + 0.01
        last = Candle(now, close + 0.20, close + 0.35, lower - 0.75, close, volume)
    rows.append(last)
    return rows


def _snapshot(
    *,
    direction: str = "long",
    volume: float = 2400.0,
    close_break: bool = True,
) -> MarketSnapshot:
    candles_15m = _breakout_candles(direction, volume=volume, close_break=close_break)
    return MarketSnapshot(
        symbol="BTCUSDT",
        mark_price=candles_15m[-1].close,
        funding_rate=0.0,
        candles_15m=candles_15m,
        candles_1h=_trend_candles(direction),
    )


def test_default_off(monkeypatch):
    # 정책 2026-06-07(OFF금지): 검증 엔진 default ON. 명시 0 일 때만 OFF.
    monkeypatch.delenv("CRYPTO_DONCHIAN_VOLUME_ENABLED", raising=False)
    assert is_enabled() is True
    monkeypatch.setenv("CRYPTO_DONCHIAN_VOLUME_ENABLED", "0")
    assert is_enabled() is False
    assert DonchianVolumeBreakoutSignalEngine().evaluate(_snapshot()) is None


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_DONCHIAN_VOLUME_ENABLED", "1")
    assert is_enabled() is True


def test_long_breakout_requires_prior_channel_close_break_and_volume():
    engine = DonchianVolumeBreakoutSignalEngine(enabled=True, rsi_long_max=101.0)

    with (
        patch("trade.strategy.engines.donchian_volume_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.donchian_volume_breakout_signal.calc_rsi", return_value=55.0),
    ):
        sig = engine.evaluate(_snapshot(direction="long"))

    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "DonchianVolumeBreakout"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 < sig.take_profit_2
    assert sig.analysis_score == 68


def test_short_breakout_requires_prior_channel_close_break_and_volume():
    engine = DonchianVolumeBreakoutSignalEngine(enabled=True, rsi_short_min=0.0)

    with (
        patch("trade.strategy.engines.donchian_volume_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.donchian_volume_breakout_signal.calc_rsi", return_value=45.0),
    ):
        sig = engine.evaluate(_snapshot(direction="short"))

    assert sig is not None
    assert sig.side == "short"
    assert sig.engine_name == "DonchianVolumeBreakout"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 > sig.take_profit_2


def test_no_signal_when_volume_does_not_confirm_breakout():
    engine = DonchianVolumeBreakoutSignalEngine(enabled=True, rsi_long_max=101.0)

    with (
        patch("trade.strategy.engines.donchian_volume_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.donchian_volume_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert engine.evaluate(_snapshot(direction="long", volume=1100.0)) is None


def test_no_signal_when_latest_wicks_but_close_does_not_break_channel():
    engine = DonchianVolumeBreakoutSignalEngine(enabled=True, rsi_long_max=101.0)

    with (
        patch("trade.strategy.engines.donchian_volume_breakout_signal.analyze_snapshot", return_value=_analysis()),
        patch("trade.strategy.engines.donchian_volume_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert engine.evaluate(_snapshot(direction="long", close_break=False)) is None


def test_confluence_block_is_respected():
    engine = DonchianVolumeBreakoutSignalEngine(enabled=True, rsi_long_max=101.0)

    with (
        patch(
            "trade.strategy.engines.donchian_volume_breakout_signal.analyze_snapshot",
            return_value=_analysis(block_long=True),
        ),
        patch("trade.strategy.engines.donchian_volume_breakout_signal.calc_rsi", return_value=55.0),
    ):
        assert engine.evaluate(_snapshot(direction="long")) is None
