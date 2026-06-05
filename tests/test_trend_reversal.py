"""AB-0020 / IMP-375 — 추세전환 단/장기 분류기 단위 테스트.

순수 결정론 모듈 검증: 증거 헬퍼(ema cross / swing break / rsi flip) + 통합 분류.
lookahead 없음·부작용 없음 확인.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.scanner.market_data import Candle
from engine.analysis.trend_reversal import (
    BEARISH,
    BULLISH,
    HORIZON_LONG,
    HORIZON_NONE,
    HORIZON_SHORT,
    KIND_NONE,
    NONE,
    _ema_cross_flip,
    _rsi_momentum_flip,
    _swing_structure_flip,
    classify_trend_reversal,
)

_T0 = datetime(2026, 6, 6, tzinfo=timezone.utc)


def _ramp(start: float, end: float, n: int) -> list[float]:
    if n <= 1:
        return [end]
    step = (end - start) / (n - 1)
    return [start + step * i for i in range(n)]


def _candles(closes: list[float]) -> list[Candle]:
    out: list[Candle] = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        hi = max(o, c) * 1.0015
        lo = min(o, c) * 0.9985
        out.append(
            Candle(
                timestamp=_T0 + timedelta(minutes=i),
                open=o, high=hi, low=lo, close=c, volume=1000.0,
            )
        )
    return out


def _rise_then_drop(n_rise: int = 50, n_drop: int = 6) -> list[float]:
    """완만 상승 후 급락 — EMA(fast<slow) bearish cross + RSI50 하향 cross 유발."""
    return _ramp(100.0, 140.0, n_rise) + _ramp(138.0, 116.0, n_drop)


def _drop_then_rise(n_drop: int = 50, n_rise: int = 6) -> list[float]:
    """완만 하락 후 급등 — bullish cross."""
    return _ramp(140.0, 100.0, n_drop) + _ramp(102.0, 124.0, n_rise)


# ── 증거 헬퍼 ─────────────────────────────────────────────────────────────────


class TestEmaCrossFlip:
    def test_bullish_cross(self):
        assert _ema_cross_flip(_drop_then_rise(), 9, 21) == BULLISH

    def test_bearish_cross(self):
        assert _ema_cross_flip(_rise_then_drop(), 9, 21) == BEARISH

    def test_monotonic_no_cross(self):
        assert _ema_cross_flip(_ramp(100.0, 160.0, 60), 9, 21) is None

    def test_insufficient_data(self):
        assert _ema_cross_flip([100.0] * 10, 9, 21) is None


class TestRsiMomentumFlip:
    def test_bearish_50_cross(self):
        # 상승(RSI>50) 후 급락 마지막봉 → 50 하향 cross
        assert _rsi_momentum_flip(_rise_then_drop()) == BEARISH

    def test_bullish_50_cross(self):
        assert _rsi_momentum_flip(_drop_then_rise()) == BULLISH

    def test_insufficient(self):
        assert _rsi_momentum_flip([100.0] * 10) is None


class TestSwingStructureFlip:
    def test_rising_structure_break_is_bearish(self):
        # HL 상승구조(저점 101→106) 후 종가가 직전 swing low(106) 아래로 마감
        closes = [100, 103, 101, 104, 107, 106, 109, 112, 110, 113, 116, 104]
        highs = [c * 1.002 for c in closes]
        lows = [c * 0.998 for c in closes]
        assert _swing_structure_flip(highs, lows, closes) == BEARISH

    def test_no_break_returns_none(self):
        closes = list(_ramp(100.0, 130.0, 40))
        highs = [c * 1.002 for c in closes]
        lows = [c * 0.998 for c in closes]
        assert _swing_structure_flip(highs, lows, closes) is None


# ── 통합 분류 ─────────────────────────────────────────────────────────────────


class TestClassifyTrendReversal:
    def test_no_candles_is_none(self):
        rep = classify_trend_reversal()
        assert rep.kind == KIND_NONE
        assert rep.horizon == HORIZON_NONE
        assert rep.direction == NONE
        assert not rep.is_active

    def test_insufficient_data_is_none(self):
        rep = classify_trend_reversal(candles_5m=_candles([100.0] * 10))
        assert rep.kind == KIND_NONE
        assert not rep.is_active

    def test_flat_market_is_none(self):
        flat = _candles([100.0] * 60)
        rep = classify_trend_reversal(
            candles_5m=flat, candles_15m=flat, candles_1h=flat,
        )
        assert rep.kind == KIND_NONE
        assert rep.direction == NONE

    def test_short_term_bearish_flip(self):
        bear = _candles(_rise_then_drop())
        rep = classify_trend_reversal(candles_5m=bear, candles_15m=bear)
        assert rep.is_active
        assert rep.direction == BEARISH
        assert rep.is_short_term
        assert rep.horizon == HORIZON_SHORT
        assert rep.short_direction == BEARISH

    def test_long_term_bullish_flip(self):
        bull = _candles(_drop_then_rise())
        rep = classify_trend_reversal(
            candles_1h=bull, candles_4h=bull, candles_1d=bull,
        )
        assert rep.is_active
        assert rep.direction == BULLISH
        assert rep.is_long_term
        assert rep.horizon == HORIZON_LONG
        assert rep.long_direction == BULLISH

    def test_long_confirmed_needs_two_tfs(self):
        bull = _candles(_drop_then_rise())
        # 단일 장기 TF → early_warning (confirmed 아님)
        rep = classify_trend_reversal(candles_1h=bull)
        assert rep.is_active
        assert rep.kind == "early_warning"

    def test_determinism(self):
        bear = _candles(_rise_then_drop())
        r1 = classify_trend_reversal(candles_5m=bear, candles_15m=bear)
        r2 = classify_trend_reversal(candles_5m=bear, candles_15m=bear)
        assert r1 == r2

    def test_report_is_frozen(self):
        rep = classify_trend_reversal()
        with pytest.raises(Exception):
            rep.kind = "x"  # type: ignore[misc]
