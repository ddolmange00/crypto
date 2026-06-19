"""tests/test_positioning_lib.py — A5 공유 포지셔닝 계산 라이브러리 검증.

순수 함수 — 괴리(ln비)·taker 4분면·robust z-score. 마법수 0(부호·통계만).
"""
from __future__ import annotations

import math

from engine.observe.analysis.positioning import (
    FlowQuadrant,
    classify_taker_flow,
    compute_divergence,
    divergence_zscore,
)


# ── compute_divergence ──────────────────────────────────────────────

def test_divergence_crowd_overlong_positive():
    # 군중 1.93 > 스마트 1.14 → div>0(fade SHORT).
    d = compute_divergence(1.93, 1.14)
    assert d is not None and d > 0
    assert math.isclose(d, math.log(1.93 / 1.14), rel_tol=1e-9)


def test_divergence_symmetric_in_log():
    # crowd=2·top → +ln2 ; crowd=0.5·top → −ln2 (대칭).
    assert math.isclose(compute_divergence(2.0, 1.0), math.log(2), rel_tol=1e-9)
    assert math.isclose(compute_divergence(1.0, 2.0), -math.log(2), rel_tol=1e-9)


def test_divergence_zero_when_equal():
    assert compute_divergence(1.5, 1.5) == 0.0


def test_divergence_extreme_inputs_finite_no_crash():
    # Codex S2: ln(a)−ln(b) 형태라 극단 양수 입력도 inf/ValueError 없이 유한값.
    d1 = compute_divergence(1.0, 5e-324)
    assert d1 is not None and math.isfinite(d1) and d1 > 0
    d2 = compute_divergence(5e-324, 1e308)
    assert d2 is not None and math.isfinite(d2) and d2 < 0


def test_divergence_none_guards():
    assert compute_divergence(None, 1.0) is None
    assert compute_divergence(1.0, None) is None
    assert compute_divergence(0.0, 1.0) is None      # ≤0 무효(LSR 양수)
    assert compute_divergence(-1.0, 1.0) is None
    assert compute_divergence(1.0, 0.0) is None
    assert compute_divergence(float("nan"), 1.0) is None
    assert compute_divergence(float("inf"), 1.0) is None


# ── classify_taker_flow (4분면 진리표) ──────────────────────────────

def test_flow_quadrants_by_price_oi_sign():
    assert classify_taker_flow(1.0, +5, +1).quadrant == FlowQuadrant.NEW_LONG     # price↑ OI↑
    assert classify_taker_flow(1.0, -5, +1).quadrant == FlowQuadrant.SHORT_COVER  # price↑ OI↓
    assert classify_taker_flow(1.0, +5, -1).quadrant == FlowQuadrant.NEW_SHORT    # price↓ OI↑
    assert classify_taker_flow(1.0, -5, -1).quadrant == FlowQuadrant.LONG_LIQ     # price↓ OI↓


def test_flow_unknown_on_insignificant_or_zero():
    assert classify_taker_flow(1.2, +5, +1, oi_significant=False).quadrant == FlowQuadrant.UNKNOWN
    assert classify_taker_flow(1.2, +5, +1, price_significant=False).quadrant == FlowQuadrant.UNKNOWN
    assert classify_taker_flow(1.2, 0, +1).quadrant == FlowQuadrant.UNKNOWN  # ΔOI=0
    assert classify_taker_flow(1.2, +5, 0).quadrant == FlowQuadrant.UNKNOWN  # price=0
    assert classify_taker_flow(1.2, None, +1).quadrant == FlowQuadrant.UNKNOWN
    assert classify_taker_flow(1.2, float("nan"), +1).quadrant == FlowQuadrant.UNKNOWN


def test_taker_confirms_buy_side():
    # NEW_LONG(매수측) + taker>1(매수우세) → confirms.
    assert classify_taker_flow(1.5, +5, +1).taker_confirms is True
    # NEW_LONG + taker<1(매도우세) → 불일치.
    assert classify_taker_flow(0.7, +5, +1).taker_confirms is False


def test_taker_confirms_sell_side():
    # NEW_SHORT(매도측) + taker<1(매도우세) → confirms.
    assert classify_taker_flow(0.7, +5, -1).taker_confirms is True
    # NEW_SHORT + taker>1 → 불일치.
    assert classify_taker_flow(1.5, +5, -1).taker_confirms is False


def test_taker_neutral_or_none_not_confirmed():
    assert classify_taker_flow(1.0, +5, +1).taker_confirms is False   # 정확히 1.0=중립
    assert classify_taker_flow(None, +5, +1).taker_confirms is False
    assert classify_taker_flow(-1.0, +5, +1).taker_confirms is False  # 비양수


# ── divergence_zscore (robust) ──────────────────────────────────────

def test_zscore_basic():
    hist = [0.0] * 25  # median 0, but MAD 0 → None
    assert divergence_zscore(1.0, hist) is None  # MAD=0 가드


def test_zscore_robust_to_outlier():
    # 대칭 분포 + 극단 outlier 1개 → median/MAD 는 거의 불변(robust).
    hist = [-2, -1, 0, 1, 2] * 5 + [1000.0]  # 26 samples, outlier 1000
    z = divergence_zscore(0.0, hist)
    assert z is not None
    # median≈0, robust z 가 outlier 에 안 휩쓸림 → |z| 작아야.
    assert abs(z) < 1.0


def test_zscore_min_samples_guard():
    assert divergence_zscore(1.0, [0.1, 0.2, 0.3]) is None  # <20
    assert divergence_zscore(1.0, list(range(25)), min_samples=20) is not None


def test_zscore_nan_div_none():
    assert divergence_zscore(float("nan"), list(range(25))) is None
    assert divergence_zscore(None, list(range(25))) is None


def test_zscore_filters_nonfinite_history():
    hist = list(range(25)) + [float("nan"), float("inf")]
    # 비유한은 걸러지고 나머지 25개로 계산 → None 아님.
    assert divergence_zscore(5.0, hist) is not None


def test_zscore_sign_direction():
    # div 가 median 보다 크면 z>0. spread 분포(MAD>0): median 0, |dev| median=1.
    hist = [-2.0, -1.0, 0.0, 1.0, 2.0] * 5  # 25 samples, median 0, MAD=1
    z_hi = divergence_zscore(2.0, hist)
    z_lo = divergence_zscore(-2.0, hist)
    assert z_hi is not None and z_hi > 0
    assert z_lo is not None and z_lo < 0
