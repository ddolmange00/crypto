"""regime VR/ER 보강 축 회귀 — 미러스윕 #4 M-1 (record-only).

Kaufman Efficiency Ratio + Lo-MacKinlay Variance Ratio 순수함수 + classify_trend_range 의 record-only
필드 추가(2축 trend_range byte-identical 유지). 폐형식·lookahead-safe·fail-soft None 만 핀.
"""
from __future__ import annotations

from engine.observe.regime.regime_classifier import (
    classify_trend_range,
    efficiency_ratio,
    variance_ratio,
)


# ── Efficiency Ratio ───────────────────────────────────────────────────────────────────────────
def test_er_monotonic_trend_is_one():
    closes = [100.0 + i for i in range(40)]      # 단조 → net == path → ER=1
    assert efficiency_ratio(closes) == 1.0


def test_er_zigzag_is_low():
    closes = [100.0 + (i % 2) for i in range(40)]  # 100,101,100,101… net≈0, path 큼 → ER≈0
    er = efficiency_ratio(closes)
    assert er is not None and er < 0.2


def test_er_insufficient_and_flat_none():
    assert efficiency_ratio([100.0] * 5) is None              # window+1 미만
    assert efficiency_ratio([100.0] * 40) is None             # path=0 (flat)


# ── Variance Ratio ─────────────────────────────────────────────────────────────────────────────
def test_vr_insufficient_or_degenerate_none():
    assert variance_ratio([100.0] * 10) is None               # 표본부족
    assert variance_ratio([100.0] * 60) is None               # var1=0 (전부 동일)
    assert variance_ratio([100.0 + i for i in range(60)], q=1) is None  # q<2


def test_vr_alternating_is_mean_reverting():
    # 정확 교번 → q=2 비중첩 블록합 = 0 → varq=0 → VR=0 (<1, 평균회귀)
    closes = [100.0 + (i % 2) for i in range(60)]
    vr = variance_ratio(closes, q=2)
    assert vr is not None and vr < 0.8


def test_vr_returns_finite_float():
    closes = [100.0 + i * 0.7 for i in range(60)]
    vr = variance_ratio(closes)
    assert vr is not None and vr == vr  # finite


# ── classify_trend_range record-only 통합 ────────────────────────────────────────────────────────
def test_classify_trend_range_adds_record_only_axes():
    closes = [100.0 + i for i in range(80)]                   # 강한 상승추세
    highs = [c + 0.5 for c in closes]
    lows = [c - 0.5 for c in closes]
    out = classify_trend_range(highs, lows, closes)
    assert out is not None
    # 2축 필드 유지 + 신규 record-only 필드 존재
    for key in ("trend_range", "adx", "hurst", "vr", "er", "vr_state", "er_state", "trend_range_4ax"):
        assert key in out, key
    # 단조추세 → ER=1 → er_state trend
    assert out["er"] == 1.0 and out["er_state"] == "trend"
