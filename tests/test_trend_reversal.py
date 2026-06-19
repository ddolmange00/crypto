"""AB-0020 / IMP-375 — 추세전환 단/장기 분류기 단위 테스트.

순수 결정론 모듈 검증: 증거 헬퍼(ema cross / swing break / rsi flip) + 통합 분류.
lookahead 없음·부작용 없음 확인.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from engine.observe.scanner.market_data import Candle
from engine.observe.analysis.trend_reversal import (
    BEARISH,
    BULLISH,
    HORIZON_BOTH,
    HORIZON_LONG,
    HORIZON_NONE,
    HORIZON_SHORT,
    KIND_NONE,
    NONE,
    _aligned_ohlc,
    _ema_cross_flip,
    _reversal_candle_flip,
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
    # high/low 는 close 기반(±0.15%) — swing 구조가 close zigzag 를 충실히 반영하게.
    out: list[Candle] = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        out.append(
            Candle(
                timestamp=_T0 + timedelta(minutes=i),
                open=o, high=c * 1.0015, low=c * 0.9985, close=c, volume=1000.0,
            )
        )
    return out


def _drop_then_rise(n_drop: int = 50, n_rise: int = 6) -> list[float]:
    """완만 하락 후 급등 — EMA(9/21) bullish cross 유발(단기 TF)."""
    return _ramp(140.0, 100.0, n_drop) + _ramp(102.0, 124.0, n_rise)


def _rise_then_drop(n_rise: int = 50, n_drop: int = 6) -> list[float]:
    """완만 상승 후 급락 — EMA(9/21) bearish cross 유발(단기 TF)."""
    return _ramp(100.0, 140.0, n_rise) + _ramp(138.0, 116.0, n_drop)


def _zigzag(drift: float, n: int = 60, amp: float = 4.0) -> list[float]:
    """drift+사인 진동으로 rising(HL)/falling(LH) swing 구조 생성(장기 TF용)."""
    return [100.0 + drift * i + amp * math.sin(i / 2.0) for i in range(n)]


def _zigzag_break_up() -> list[float]:
    """하락 구조(LH) + 마지막 2봉 돌파 상승 → 장기 bullish swing break."""
    c = _zigzag(-0.4)
    return c + [c[-1] + 8.0, c[-1] + 18.0]


def _zigzag_break_down() -> list[float]:
    """상승 구조(HL) + 마지막 2봉 급락 → 장기 bearish swing break."""
    c = _zigzag(0.4)
    return c + [c[-1] - 8.0, c[-1] - 18.0]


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
    def test_bullish_50_cross(self):
        # 하락(RSI<50) 후 급등 → 50선 상향 cross (rsi_back 42.5 → now 75.1)
        series = _ramp(120.0, 100.0, 30) + [101.0, 103.0, 106.0, 110.0, 115.0, 121.0]
        assert _rsi_momentum_flip(series) == BULLISH

    def test_bearish_50_cross(self):
        # 상승(RSI>50) 후 급락 → 50선 하향 cross (rsi_back 62.8 → now 32.3)
        series = _ramp(100.0, 150.0, 30) + [148.0, 144.0, 138.0, 130.0, 122.0, 113.0]
        assert _rsi_momentum_flip(series) == BEARISH

    def test_insufficient(self):
        assert _rsi_momentum_flip([100.0] * 10) is None


class TestSwingStructureFlip:
    def test_rising_structure_break_is_bearish(self):
        # HH+HL 상승구조(zigzag +drift) 후 종가가 직전 swing low 아래로 마감
        closes = _zigzag_break_down()
        highs = [c * 1.0015 for c in closes]
        lows = [c * 0.9985 for c in closes]
        assert _swing_structure_flip(highs, lows, closes) == BEARISH

    def test_falling_structure_break_is_bullish(self):
        # LH+LL 하락구조(zigzag -drift) 후 종가가 직전 swing high 위로 마감
        closes = _zigzag_break_up()
        highs = [c * 1.0015 for c in closes]
        lows = [c * 0.9985 for c in closes]
        assert _swing_structure_flip(highs, lows, closes) == BULLISH

    def test_no_break_returns_none(self):
        # 단조 상승 — 내부 pivot 부재 → 구조파괴 없음
        closes = list(_ramp(100.0, 130.0, 40))
        highs = [c * 1.002 for c in closes]
        lows = [c * 0.998 for c in closes]
        assert _swing_structure_flip(highs, lows, closes) is None

    def test_plateau_returns_none(self):
        # 완전 평탄 — pivot 동가 plateau, 구조파괴 없음
        closes = [100.0] * 40
        assert _swing_structure_flip(closes, closes, closes) is None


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
        bull = _candles(_zigzag_break_up())
        rep = classify_trend_reversal(
            candles_1h=bull, candles_4h=bull, candles_1d=bull,
        )
        assert rep.is_active
        assert rep.direction == BULLISH
        assert rep.is_long_term
        assert rep.horizon == HORIZON_LONG
        assert rep.long_direction == BULLISH

    def test_long_confirmed_needs_two_tfs(self):
        bull = _candles(_zigzag_break_up())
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

    def test_both_horizon_conflict_no_confidence_boost(self):
        # 단기 bullish(EMA cross) + 장기 bearish(swing break) 충돌 → 우세(장기) 방향,
        # 반대 합의를 confidence 로 가산하지 않음(Codex S2-1).
        short_bull = _candles(_drop_then_rise())
        long_bear = _candles(_zigzag_break_down())
        rep = classify_trend_reversal(
            candles_5m=short_bull, candles_15m=short_bull,
            candles_1h=long_bear, candles_4h=long_bear,
        )
        assert rep.horizon == HORIZON_BOTH
        assert rep.short_direction == BULLISH
        assert rep.long_direction == BEARISH
        # 충돌 → confidence 는 우세 horizon 강도 그대로(가산 없음)
        dominant = rep.long_strength if rep.direction == BEARISH else rep.short_strength
        assert rep.confidence == dominant


class TestReversalCandleFlip:
    def test_doji_is_ambiguous_returns_none(self):
        # 도지(작은 몸통)는 long/short 양쪽 반환 → 방향성 없음 → None
        base = _candles([100.0, 100.0])
        doji = Candle(
            timestamp=_T0 + timedelta(minutes=2),
            open=100.0, high=102.0, low=98.0, close=100.05, volume=1000.0,
        )
        assert _reversal_candle_flip(base + [doji]) is None

    def test_too_few_candles_none(self):
        assert _reversal_candle_flip(_candles([100.0, 101.0])) is None


class TestAlignedOhlc:
    def test_nan_candle_excluded_atomically(self):
        # close 만 NaN 인 캔들 → 그 캔들 통째 제외, close/high/low 길이·정렬 유지
        cs = _candles([100.0, 101.0, 102.0, 103.0, 104.0])
        bad = Candle(
            timestamp=_T0, open=102.0, high=102.5, low=101.5,
            close=float("nan"), volume=1.0,
        )
        cs.insert(2, bad)
        closes, highs, lows = _aligned_ohlc(cs)
        assert len(closes) == len(highs) == len(lows) == 5
        assert float("nan") not in closes

    def test_nan_series_classifies_without_error(self):
        bear = _candles(_rise_then_drop())
        # 중간에 결측 캔들 삽입해도 예외 없이 분류
        bad = Candle(timestamp=_T0, open=0.0, high=float("nan"),
                     low=0.0, close=0.0, volume=0.0)
        bear.insert(10, bad)
        rep = classify_trend_reversal(candles_5m=bear, candles_15m=bear)
        assert rep.direction in (BEARISH, BULLISH, NONE)
