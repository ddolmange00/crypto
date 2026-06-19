"""regime.py + ADX 단위 테스트."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from engine.observe.analysis.indicators import adx
from engine.observe.regime.regime import (
    REGIME_BEAR,
    REGIME_BULL,
    REGIME_RANGE,
    classify_regime,
)


# ── ADX ─────────────────────────────────────────────────────────────────

def test_adx_strong_uptrend():
    """단조 상승 → 강한 ADX + +DI > -DI."""
    n = 50
    highs = [100.0 + i for i in range(n)]
    lows = [99.0 + i for i in range(n)]
    closes = [99.5 + i for i in range(n)]
    result = adx(highs, lows, closes, period=14)
    assert result is not None
    assert result.adx > 25
    assert result.plus_di > result.minus_di


def test_adx_strong_downtrend():
    n = 50
    highs = [100.0 - i for i in range(n)]
    lows = [99.0 - i for i in range(n)]
    closes = [99.5 - i for i in range(n)]
    result = adx(highs, lows, closes, period=14)
    assert result is not None
    assert result.adx > 25
    assert result.minus_di > result.plus_di


def test_adx_chop_low():
    """진동 → 낮은 ADX."""
    n = 60
    highs = [100.0 + (1 if i % 2 == 0 else 0.5) for i in range(n)]
    lows = [99.0 - (1 if i % 2 == 0 else 0.5) for i in range(n)]
    closes = [99.5 + (0.3 if i % 2 == 0 else -0.3) for i in range(n)]
    result = adx(highs, lows, closes, period=14)
    assert result is not None
    assert result.adx < 30  # chop은 보통 20 이하지만 노이즈 따라 30 이내


def test_adx_insufficient_data():
    assert adx([1, 2], [0.5, 1], [0.7, 1.5], 14) is None


# ── Regime classifier ─────────────────────────────────────────────────────


@dataclass
class _MockCandle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class _MockSnapshot:
    candles_1d: tuple = ()
    candles_4h: tuple = ()


def _make_candles(closes: Sequence[float]) -> tuple:
    out = []
    for i, c in enumerate(closes):
        prev = closes[i - 1] if i > 0 else c
        high = max(c, prev) * 1.01
        low = min(c, prev) * 0.99
        out.append(_MockCandle(open=prev, high=high, low=low, close=c))
    return tuple(out)


def test_regime_bull_strong_uptrend():
    """단조 상승 → bull."""
    closes = [100.0 + i * 2 for i in range(80)]
    snapshot = _MockSnapshot(candles_1d=_make_candles(closes))
    report = classify_regime(snapshot)
    assert report.regime == REGIME_BULL
    assert report.score > 50
    assert report.allow_long is True
    assert report.allow_short is False


def test_regime_bear_strong_downtrend():
    closes = [200.0 - i * 2 for i in range(80)]
    snapshot = _MockSnapshot(candles_1d=_make_candles(closes))
    report = classify_regime(snapshot)
    assert report.regime == REGIME_BEAR
    assert report.score < -50
    assert report.allow_long is False
    assert report.allow_short is True


def test_regime_range_chop():
    """진동 → range."""
    # 평균 100 근처 진동 — 마지막 봉이 EMA50과 거의 일치하도록 조정
    closes = [100.0 + math.sin(i * 0.4) * 3 for i in range(80)]
    snapshot = _MockSnapshot(candles_1d=_make_candles(closes))
    report = classify_regime(snapshot)
    assert report.regime == REGIME_RANGE
    assert report.allow_long is True
    assert report.allow_short is True


def test_regime_falls_back_to_4h_when_1d_insufficient():
    closes = [100.0 + i * 2 for i in range(80)]
    snapshot = _MockSnapshot(candles_1d=(), candles_4h=_make_candles(closes))
    report = classify_regime(snapshot)
    assert report.regime == REGIME_BULL


def test_regime_insufficient_data_defaults_to_range():
    snapshot = _MockSnapshot(candles_1d=_make_candles([100.0] * 5))
    report = classify_regime(snapshot)
    assert report.regime == REGIME_RANGE
    assert report.confidence == "low"


def test_regime_short_tp_mode_range_is_scalp():
    # 평균 100 근처 진동 — 마지막 봉이 EMA50과 거의 일치하도록 조정
    closes = [100.0 + math.sin(i * 0.4) * 3 for i in range(80)]
    snapshot = _MockSnapshot(candles_1d=_make_candles(closes))
    report = classify_regime(snapshot)
    assert report.short_tp_mode == "scalp"


def test_regime_short_tp_mode_trending_is_trending():
    closes = [100.0 + i * 2 for i in range(80)]
    snapshot = _MockSnapshot(candles_1d=_make_candles(closes))
    report = classify_regime(snapshot)
    assert report.short_tp_mode == "trending"
