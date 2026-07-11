"""Tests for FearGreedExtremeEngine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Optional
from unittest.mock import patch, MagicMock

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.fear_greed_signal import FearGreedExtremeEngine

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_BASE = 65_000.0


# ── 캔들 헬퍼 ─────────────────────────────────────────────────────────────────

def _make_flat_candles(base: float, count: int, minutes: int) -> List[Candle]:
    """ADX 낮은(횡보) 캔들 — contrarian 조건 통과용."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=minutes * (count - i))
        close = base * (1.0 + 0.0002 * (i % 5 - 2))
        candles.append(
            Candle(ts, close * 0.9995, close * 1.001, close * 0.999, close, 500.0)
        )
    return candles


def _make_trend_candles_1h(base: float, count: int = 60) -> List[Candle]:
    """ADX 높은(강한 추세) 1h 캔들 — ADX 필터 차단용."""
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(hours=(count - i))
        close = base * (0.80 + 0.30 * i / max(count - 1, 1))
        candles.append(
            Candle(ts, close * 0.995, close * 1.005, close * 0.994, close, 2000.0)
        )
    return candles


def _make_snapshot(
    fear_greed: Optional[int],
    *,
    candles_15m=None,
    candles_1h=None,
    symbol: str = "BTCUSDT",
) -> MarketSnapshot:
    """fear_greed_index를 지정한 스냅샷 빌더. 나머지는 ADX 낮은 횡보 캔들."""
    _15m = candles_15m or _make_flat_candles(_BASE, 55, 15)
    _1h = candles_1h or _make_flat_candles(_BASE, 55, 60)
    return MarketSnapshot(
        symbol=symbol,
        mark_price=_BASE,
        funding_rate=0.0001,
        candles_15m=_15m,
        candles_1h=_1h,
        fear_greed_index=fear_greed,
    )


# ── analyze_snapshot mock 헬퍼 ─────────────────────────────────────────────────

def _make_analysis_mock(block_long: bool = False, block_short: bool = False, score: int = 50):
    """analyze_snapshot 반환값 mock."""
    m = MagicMock()
    m.block_long = block_long
    m.block_short = block_short
    m.score = score
    m.verdict = "ALLOW_LONG"
    m.reasons = ()
    return m


class TestFearGreedExtremeEngine:
    def test_long_signal_extreme_fear(self):
        """fear_greed=15 (극단 공포) → long 신호 반환."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=15)
        mock_analysis = _make_analysis_mock(block_long=False, block_short=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is not None
        assert result.side == "long"
        assert result.engine_name == "FearGreedExtreme"
        assert result.trade_style == "swing"

    def test_short_signal_extreme_greed(self):
        """fear_greed=85 (극단 탐욕) → short 신호 반환."""
        engine = FearGreedExtremeEngine()
        # 극단 탐욕 숏: EMA 조건(ema20 < ema50*1.02) 충족을 위해 하락 캔들 사용
        # 평탄 캔들에서 ema20 ≈ ema50이므로 ema20 < ema50*1.02 통과
        snap = _make_snapshot(fear_greed=85)
        mock_analysis = _make_analysis_mock(block_long=False, block_short=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is not None
        assert result.side == "short"
        assert result.engine_name == "FearGreedExtreme"
        assert result.trade_style == "swing"

    def test_none_when_neutral(self):
        """fear_greed=50 (중립) → None 반환."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=50)
        mock_analysis = _make_analysis_mock()
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is None

    def test_none_when_fear_greed_none(self):
        """fear_greed=None (데이터 없음) → None 반환."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=None)
        result = engine.evaluate(snap)
        assert result is None

    def test_none_when_strong_trend(self):
        """ADX >= 30 (강한 추세장) → None 반환 (contrarian 차단)."""
        engine = FearGreedExtremeEngine()
        strong_1h = _make_trend_candles_1h(_BASE, count=60)
        snap = _make_snapshot(fear_greed=15, candles_1h=strong_1h)
        mock_analysis = _make_analysis_mock(block_long=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        # ADX가 높으면 차단되어 None 반환
        assert result is None

    def test_none_when_adx_unavailable(self):
        """IMP-256: ADX 미산출(None) → 보수 차단 (LSR 엔진과 정합). 이전엔 None 통과였음."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=15)
        mock_analysis = _make_analysis_mock(block_long=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis), \
             patch("trade.strategy.engines.fear_greed_signal.adx", return_value=None):
            result = engine.evaluate(snap)
        assert result is None

    def test_none_when_block_long(self):
        """block_long=True → 극단 공포여도 None."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=10)
        mock_analysis = _make_analysis_mock(block_long=True, block_short=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is None

    def test_none_when_block_short(self):
        """block_short=True → 극단 탐욕여도 None."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=90)
        mock_analysis = _make_analysis_mock(block_long=False, block_short=True)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is None

    def test_none_when_insufficient_candles(self):
        """캔들 수 부족 → None 반환."""
        engine = FearGreedExtremeEngine()
        short_15m = _make_flat_candles(_BASE, 30, 15)  # 30개 < _MIN_BARS_15M(50)
        snap = _make_snapshot(fear_greed=15, candles_15m=short_15m)
        result = engine.evaluate(snap)
        assert result is None

    def test_dogeusdt_accepted(self):
        """심볼 제한 제거 후 DOGEUSDT도 평가 대상 — None or TradeSignal 허용."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=15, symbol="DOGEUSDT")
        result = engine.evaluate(snap)
        assert result is None or result.symbol == "DOGEUSDT"

    def test_long_signal_sl_tp_valid(self):
        """롱 신호의 SL/TP 논리 검증: entry > sl, tp1 > entry, tp2 > tp1."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=15)
        mock_analysis = _make_analysis_mock(block_long=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        if result is not None:
            assert result.entry_price > result.stop_loss
            assert result.take_profit_1 > result.entry_price
            assert result.take_profit_2 > result.take_profit_1

    def test_short_signal_sl_tp_valid(self):
        """숏 신호의 SL/TP 논리 검증: sl > entry, tp1 < entry, tp2 < tp1."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=85)
        mock_analysis = _make_analysis_mock(block_short=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        if result is not None:
            assert result.stop_loss > result.entry_price
            assert result.take_profit_1 < result.entry_price
            assert result.take_profit_2 < result.take_profit_1

    def test_boundary_fear_exactly_20(self):
        """fear_greed=20 (경계값) → long 신호 반환 (≤20 조건)."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=20)
        mock_analysis = _make_analysis_mock(block_long=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is not None
        assert result.side == "long"

    def test_boundary_greed_exactly_80(self):
        """fear_greed=80 (경계값) → short 신호 반환 (≥80 조건)."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=80)
        mock_analysis = _make_analysis_mock(block_short=False)
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is not None
        assert result.side == "short"

    def test_fear_greed_21_not_extreme(self):
        """fear_greed=21 (극단 공포 아님) → None."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=21)
        mock_analysis = _make_analysis_mock()
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is None

    def test_fear_greed_79_not_extreme(self):
        """fear_greed=79 (극단 탐욕 아님) → None."""
        engine = FearGreedExtremeEngine()
        snap = _make_snapshot(fear_greed=79)
        mock_analysis = _make_analysis_mock()
        with patch("trade.strategy.engines.fear_greed_signal.analyze_snapshot", return_value=mock_analysis):
            result = engine.evaluate(snap)
        assert result is None
