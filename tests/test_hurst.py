"""IMP-024 — Hurst Exponent 단위테스트."""
from __future__ import annotations

import math
import random

import pytest

from engine.observe.analysis.hurst import classify_hurst, hurst_exponent


def test_hurst_returns_none_when_data_short():
    assert hurst_exponent([1, 2, 3]) is None
    assert hurst_exponent(list(range(10))) is None  # max_lag*2=40 needed


def test_hurst_random_walk_returns_value():
    """random walk → H 계산 가능 (정확도 검증은 후속 IMP)."""
    random.seed(42)
    walk = [0.0]
    for _ in range(2000):
        walk.append(walk[-1] + random.gauss(0, 1))
    h = hurst_exponent(walk)
    assert h is not None
    assert 0.0 <= h <= 1.0


def test_hurst_trending_series_above_half():
    """순수 선형 추세 → H > 0.5 (강한 persistence)."""
    series = [float(i) for i in range(1500)]
    h = hurst_exponent(series)
    assert h is not None
    assert h >= 0.5


def test_hurst_returns_none_when_max_lag_too_small():
    """series 길이 < max_lag*2 → None."""
    series = [float(i) for i in range(100)]
    assert hurst_exponent(series, max_lag=100) is None


def test_classify_hurst_thresholds():
    assert classify_hurst(0.7) == "trend"
    assert classify_hurst(0.3) == "revert"
    assert classify_hurst(0.5) == "random"
    assert classify_hurst(None) == "unknown"


def test_classify_hurst_custom_thresholds():
    assert classify_hurst(0.6, trend_threshold=0.7, revert_threshold=0.3) == "random"
    assert classify_hurst(0.2, trend_threshold=0.7, revert_threshold=0.3) == "revert"
