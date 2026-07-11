from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.crowded_squeeze_signal import (
    CrowdedSqueezeSignalEngine,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_CROWDED_SQUEEZE_ENABLED",
        "CRYPTO_CROWDED_SQUEEZE_FUNDING_ABS",
        "CRYPTO_CROWDED_SQUEEZE_OI_MIN_PCT",
        "CRYPTO_CROWDED_SQUEEZE_LONG_LSR_MIN",
        "CRYPTO_CROWDED_SQUEEZE_SHORT_LSR_MAX",
        "CRYPTO_CROWDED_SQUEEZE_VOL_MULT",
        "CRYPTO_CROWDED_SQUEEZE_ATR_SL_MULT",
        "CRYPTO_CROWDED_SQUEEZE_RR_TARGET",
    ):
        monkeypatch.delenv(key, raising=False)


def _analysis(*, block_long: bool = False, block_short: bool = False, score: int = 62):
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


def _candles(direction: str) -> list[Candle]:
    now = datetime(2026, 5, 25, 8, 0, tzinfo=timezone.utc)
    rows: list[Candle] = []
    for idx in range(58):
        ts = now - timedelta(minutes=15 * (60 - idx))
        close = 100.0 + (0.08 if idx % 2 == 0 else -0.08)
        rows.append(Candle(ts, close, close + 0.25, close - 0.25, close, 1000.0))
    if direction == "long":
        prev = Candle(now - timedelta(minutes=15), 99.7, 100.1, 99.4, 99.8, 950.0)
        last = Candle(now, 99.9, 102.2, 99.8, 101.8, 2400.0)
    else:
        prev = Candle(now - timedelta(minutes=15), 100.3, 100.6, 99.9, 100.2, 950.0)
        last = Candle(now, 100.1, 100.2, 97.7, 98.2, 2400.0)
    rows.extend([prev, last])
    return rows


def _snapshot(
    *,
    direction: str = "long",
    funding_rate: float = -0.0005,
    long_short_ratio: float = 0.72,
    open_interest_change_pct: float | None = 3.0,
) -> MarketSnapshot:
    candles = _candles(direction)
    return MarketSnapshot(
        symbol="BTCUSDT",
        mark_price=candles[-1].close,
        funding_rate=funding_rate,
        candles_15m=candles,
        candles_1h=candles,
        long_short_ratio=long_short_ratio,
        open_interest_change_pct=open_interest_change_pct,
    )


def test_default_off(monkeypatch):
    # 정책 2026-06-07(OFF금지): 검증 엔진 default ON. 명시 0 일 때만 OFF.
    monkeypatch.delenv("CRYPTO_CROWDED_SQUEEZE_ENABLED", raising=False)
    assert is_enabled() is True
    monkeypatch.setenv("CRYPTO_CROWDED_SQUEEZE_ENABLED", "0")
    assert is_enabled() is False
    assert CrowdedSqueezeSignalEngine().evaluate(_snapshot()) is None


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROWDED_SQUEEZE_ENABLED", "1")
    assert is_enabled() is True


def test_long_signal_requires_short_crowd_and_price_confirmation():
    snap = _snapshot(direction="long")
    engine = CrowdedSqueezeSignalEngine(enabled=True, rsi_long_max=100.0)

    with patch("trade.strategy.engines.crowded_squeeze_signal.analyze_snapshot", return_value=_analysis()):
        sig = engine.evaluate(snap)

    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "CrowdedSqueeze"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 < sig.take_profit_2
    assert sig.analysis_score == 67


def test_short_signal_requires_long_crowd_and_price_confirmation():
    snap = _snapshot(
        direction="short",
        funding_rate=0.0005,
        long_short_ratio=1.35,
    )
    engine = CrowdedSqueezeSignalEngine(enabled=True, rsi_short_min=0.0)

    with patch("trade.strategy.engines.crowded_squeeze_signal.analyze_snapshot", return_value=_analysis()):
        sig = engine.evaluate(snap)

    assert sig is not None
    assert sig.side == "short"
    assert sig.engine_name == "CrowdedSqueeze"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 > sig.take_profit_2


def test_no_signal_when_only_price_breaks_without_crowd_inputs():
    snap = _snapshot(direction="long", funding_rate=-0.0005, long_short_ratio=1.05)
    engine = CrowdedSqueezeSignalEngine(enabled=True, rsi_long_max=100.0)

    with patch("trade.strategy.engines.crowded_squeeze_signal.analyze_snapshot", return_value=_analysis()):
        assert engine.evaluate(snap) is None


def test_no_signal_without_oi_expansion():
    snap = _snapshot(direction="long", open_interest_change_pct=None)
    engine = CrowdedSqueezeSignalEngine(enabled=True, rsi_long_max=100.0)

    with patch("trade.strategy.engines.crowded_squeeze_signal.analyze_snapshot", return_value=_analysis()):
        assert engine.evaluate(snap) is None


def test_no_signal_without_lsr_or_funding_context():
    engine = CrowdedSqueezeSignalEngine(enabled=True, rsi_long_max=100.0)

    with patch("trade.strategy.engines.crowded_squeeze_signal.analyze_snapshot", return_value=_analysis()):
        assert engine.evaluate(_snapshot(direction="long", long_short_ratio=None)) is None
        assert engine.evaluate(_snapshot(direction="long", long_short_ratio=0.0)) is None
        assert engine.evaluate(_snapshot(direction="long", funding_rate=None)) is None


def test_confluence_block_is_respected():
    snap = _snapshot(direction="long")
    engine = CrowdedSqueezeSignalEngine(enabled=True, rsi_long_max=100.0)

    with patch(
        "trade.strategy.engines.crowded_squeeze_signal.analyze_snapshot",
        return_value=_analysis(block_long=True),
    ):
        assert engine.evaluate(snap) is None
