"""Tests for LongShortRatioExtremeEngine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.long_short_ratio_signal import LongShortRatioExtremeEngine

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_BASE = 65_000.0


# ── 캔들 헬퍼 ─────────────────────────────────────────────────────────────────

def _make_flat_candles(base: float, count: int, minutes: int) -> list:
    """ADX 낮은(횡보) 캔들: 가격이 거의 변하지 않음."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=minutes * (count - i))
        # 가격 변동을 최소화하여 ADX < 28 보장
        close = base * (1.0 + 0.0002 * (i % 5 - 2))
        candles.append(
            Candle(ts, close * 0.9995, close * 1.001, close * 0.999, close, 500.0)
        )
    return candles


def _make_trend_candles_1h(base: float, count: int = 60) -> list:
    """ADX 높은(강한 추세) 1h 캔들."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(hours=(count - i))
        close = base * (0.92 + 0.1 * i / max(count - 1, 1))
        candles.append(
            Candle(ts, close * 0.999, close * 1.003, close * 0.997, close, 1000.0)
        )
    return candles


def _make_snapshot(
    lsr: float | None,
    *,
    candles_15m=None,
    candles_1h=None,
    symbol: str = "BTCUSDT",
) -> MarketSnapshot:
    """LSR만 바꾸는 스냅샷 빌더. 나머지는 ADX 낮은 횡보 캔들 사용."""
    _15m = candles_15m or _make_flat_candles(_BASE, 55, 15)
    _1h = candles_1h or _make_flat_candles(_BASE, 55, 60)
    return MarketSnapshot(
        symbol=symbol,
        mark_price=_BASE,
        funding_rate=0.0001,
        candles_15m=_15m,
        candles_1h=_1h,
        long_short_ratio=lsr,
    )


# ── analyze_snapshot + adx mock 헬퍼 ─────────────────────────────────────────

def _mock_analysis(block_long=False, block_short=False, score=50, verdict="ALLOW_LONG"):
    m = MagicMock()
    m.block_long = block_long
    m.block_short = block_short
    m.score = score
    m.verdict = verdict
    m.reasons = ()
    return m


def _mock_adx_low():
    """ADX < 28 (약한 추세)."""
    m = MagicMock()
    m.adx = 18.0
    return m


def _mock_adx_high():
    """ADX >= 28 (강한 추세)."""
    m = MagicMock()
    m.adx = 35.0
    return m


# ── 테스트 ────────────────────────────────────────────────────────────────────

class TestLongShortRatioExtremeEngine:
    """LongShortRatioExtremeEngine 5개 핵심 케이스."""

    def test_short_signal_on_extreme_lsr_high(self):
        """LSR=3.0 (롱 과열 > 2.5) → short 시그널 반환."""
        engine = LongShortRatioExtremeEngine()
        snap = _make_snapshot(lsr=3.0)

        with (
            patch(
                "trade.strategy.engines.long_short_ratio_signal.analyze_snapshot",
                return_value=_mock_analysis(block_short=False),
            ),
            patch(
                "trade.strategy.engines.long_short_ratio_signal.adx",
                return_value=_mock_adx_low(),
            ),
        ):
            result = engine.evaluate(snap)

        assert result is not None, "LSR=3.0이면 short 시그널이 반환되어야 함"
        assert result.side == "short"
        assert result.engine_name == "LongShortRatioExtreme"
        assert result.stop_loss > result.entry_price, "short SL > entry 확인"
        assert result.take_profit_1 < result.entry_price, "short TP1 < entry 확인"
        assert result.take_profit_2 < result.take_profit_1, "short TP2 < TP1 확인"

    def test_long_signal_on_extreme_lsr_low(self):
        """LSR=0.3 (숏 과열 < 0.4) → long 시그널 반환."""
        engine = LongShortRatioExtremeEngine()
        snap = _make_snapshot(lsr=0.3)

        with (
            patch(
                "trade.strategy.engines.long_short_ratio_signal.analyze_snapshot",
                return_value=_mock_analysis(block_long=False, verdict="ALLOW_LONG"),
            ),
            patch(
                "trade.strategy.engines.long_short_ratio_signal.adx",
                return_value=_mock_adx_low(),
            ),
        ):
            result = engine.evaluate(snap)

        assert result is not None, "LSR=0.3이면 long 시그널이 반환되어야 함"
        assert result.side == "long"
        assert result.engine_name == "LongShortRatioExtreme"
        assert result.stop_loss < result.entry_price, "long SL < entry 확인"
        assert result.take_profit_1 > result.entry_price, "long TP1 > entry 확인"
        assert result.take_profit_2 > result.take_profit_1, "long TP2 > TP1 확인"

    def test_none_when_lsr_normal(self):
        """LSR=1.2 (정상 범위) → None 반환."""
        engine = LongShortRatioExtremeEngine()
        snap = _make_snapshot(lsr=1.2)

        with (
            patch(
                "trade.strategy.engines.long_short_ratio_signal.analyze_snapshot",
                return_value=_mock_analysis(),
            ),
            patch(
                "trade.strategy.engines.long_short_ratio_signal.adx",
                return_value=_mock_adx_low(),
            ),
        ):
            result = engine.evaluate(snap)

        assert result is None, "LSR=1.2 (정상)이면 None이어야 함"

    def test_none_when_lsr_is_none(self):
        """LSR=None (API 실패 등) → None 반환."""
        engine = LongShortRatioExtremeEngine()
        snap = _make_snapshot(lsr=None)

        # analyze_snapshot/adx는 호출되지 않아야 함 (early return)
        result = engine.evaluate(snap)
        assert result is None, "LSR=None이면 None이어야 함"

    def test_none_when_strong_trend(self):
        """ADX=35 (강한 추세장) → None 반환 (contrarian 차단)."""
        engine = LongShortRatioExtremeEngine()
        snap = _make_snapshot(lsr=3.0)  # 극단 LSR이지만

        with (
            patch(
                "trade.strategy.engines.long_short_ratio_signal.analyze_snapshot",
                return_value=_mock_analysis(block_short=False),
            ),
            patch(
                "trade.strategy.engines.long_short_ratio_signal.adx",
                return_value=_mock_adx_high(),  # ADX=35 → 강한 추세장
            ),
        ):
            result = engine.evaluate(snap)

        assert result is None, "ADX=35 강한 추세장이면 None이어야 함"
