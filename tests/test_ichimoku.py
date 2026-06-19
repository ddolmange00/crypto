"""ichimoku.py 단위 테스트."""

from __future__ import annotations

from dataclasses import dataclass

from engine.observe.analysis.ichimoku import (
    KIJUN_PERIOD,
    SENKOU_B_PERIOD,
    SHIFT,
    TENKAN_PERIOD,
    compute_ichimoku,
    ichimoku_score_bonus,
)


@dataclass
class _MockCandle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 100.0


def _candles(closes: list) -> list:
    out = []
    for i, c in enumerate(closes):
        prev = closes[i - 1] if i > 0 else c
        out.append(_MockCandle(open=prev, high=c, low=c, close=c))
    return out


def test_insufficient_data_returns_none():
    """52+26=78 봉 미만 → None."""
    assert compute_ichimoku(_candles([100.0] * 50)) is None


def test_uptrend_produces_bullish_cloud_above_price():
    """단조 상승 → 양운 + 가격 위 + 호전(전환선 > 기준선)."""
    closes = [100.0 + i * 0.5 for i in range(100)]
    ichi = compute_ichimoku(_candles(closes))
    assert ichi is not None
    assert ichi.is_bullish_cloud is True
    assert ichi.close > ichi.cloud_top
    assert ichi.tenkan > ichi.kijun


def test_downtrend_produces_bearish_cloud():
    closes = [200.0 - i * 0.5 for i in range(100)]
    ichi = compute_ichimoku(_candles(closes))
    assert ichi is not None
    assert ichi.is_bullish_cloud is False
    assert ichi.close < ichi.cloud_bottom
    assert ichi.tenkan < ichi.kijun


def test_constant_price_zero_cross():
    """평탄 → tenkan == kijun (호전/역전 X), cloud_top == cloud_bottom."""
    closes = [100.0] * 100
    ichi = compute_ichimoku(_candles(closes))
    assert ichi is not None
    assert ichi.tenkan == ichi.kijun == 100.0
    assert ichi.cloud_top == ichi.cloud_bottom == 100.0


# ── score bonus ──────────────────────────────────────────────────────────

def test_score_bonus_strong_uptrend():
    """양운 + 가격 위 + 호전 → long +5 (1d 가산은 다른 가산점 절반)."""
    closes = [100.0 + i * 0.5 for i in range(100)]
    ichi = compute_ichimoku(_candles(closes))
    assert ichi is not None
    lb, sb = ichimoku_score_bonus(ichi)
    assert lb == 5
    assert sb == 0


def test_score_bonus_strong_downtrend():
    closes = [200.0 - i * 0.5 for i in range(100)]
    ichi = compute_ichimoku(_candles(closes))
    assert ichi is not None
    lb, sb = ichimoku_score_bonus(ichi)
    assert sb == 5
    assert lb == 0


def test_score_bonus_in_cloud_zero():
    """평탄 → 가격 == cloud → in_cloud → 양쪽 가산 0."""
    closes = [100.0] * 100
    ichi = compute_ichimoku(_candles(closes))
    assert ichi is not None
    lb, sb = ichimoku_score_bonus(ichi)
    assert lb == 0 and sb == 0


def test_periods_constants():
    """파라미터 PDF 표준 9/26/52/26."""
    assert TENKAN_PERIOD == 9
    assert KIJUN_PERIOD == 26
    assert SENKOU_B_PERIOD == 52
    assert SHIFT == 26
