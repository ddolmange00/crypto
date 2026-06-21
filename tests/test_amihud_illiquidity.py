"""compute_amihud_illiquidity 회귀 — Amihud(2002) ILLIQ = mean(|ret|/dollar_vol).

market_context 미러스윕 #2 M-1. record-only observe(classify_symbol_tier 불변). 순수함수라 데이터 불요 —
수학 항등 + fail-soft 위생 + window 경계만 핀. (정규화·percentile=enforce M-4, 여기선 raw.)
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.observe.market_context.tier import compute_amihud_illiquidity


def _c(close, volume):
    return SimpleNamespace(close=close, volume=volume)


# ── fail-soft 경계 ────────────────────────────────────────────────────────────────────────────
def test_empty_or_short_returns_none():
    assert compute_amihud_illiquidity(None) is None
    assert compute_amihud_illiquidity([]) is None
    assert compute_amihud_illiquidity([_c(100, 1000)]) is None   # n<2


def test_zero_volume_yields_none():
    assert compute_amihud_illiquidity([_c(100, 0), _c(110, 0)]) is None


def test_nonfinite_close_failsoft():
    # NaN close → 체인서 제외, 유효쌍 0 → None (예외 없이)
    assert compute_amihud_illiquidity([_c(float("nan"), 1000), _c(110, 1000)]) is None


# ── 수학 항등 ────────────────────────────────────────────────────────────────────────────────
def test_known_value_single_return():
    # |110/100−1|=0.1, dollar_vol=110*1000=110000 → 0.1/110000
    out = compute_amihud_illiquidity([_c(100, 1000), _c(110, 1000)])
    assert out == pytest.approx(0.1 / 110000.0)


def test_illiquid_exceeds_liquid():
    # 같은 가격변동, 거래량 낮을수록 illiq↑(1$당 충격 큼)
    illiq_low_vol = compute_amihud_illiquidity([_c(100, 10), _c(110, 10)])
    illiq_high_vol = compute_amihud_illiquidity([_c(100, 10000), _c(110, 10000)])
    assert illiq_low_vol > illiq_high_vol


def test_mean_over_multiple_returns():
    # 두 동일 ratio 의 평균 = 그 ratio
    candles = [_c(100, 1000), _c(110, 1000), _c(121, 1000)]
    r1 = abs(110 / 100 - 1) / (110 * 1000)
    r2 = abs(121 / 110 - 1) / (121 * 1000)
    assert compute_amihud_illiquidity(candles) == pytest.approx((r1 + r2) / 2)


# ── window 경계 ──────────────────────────────────────────────────────────────────────────────
def test_window_limits_to_recent():
    # 오래된 극단 illiq 캔들은 window 밖이면 무시(최근 window 만 반영)
    old_extreme = [_c(100, 1)] * 10        # 매우 저유동(거래량 1)
    recent = [_c(100, 1_000_000), _c(101, 1_000_000), _c(102, 1_000_000)]
    full = old_extreme + recent
    windowed = compute_amihud_illiquidity(full, window=2)   # 최근 3캔들=2 ratio
    recent_only = compute_amihud_illiquidity(recent, window=2)
    assert windowed == pytest.approx(recent_only)


def test_window_zero_uses_all():
    candles = [_c(100, 1000), _c(110, 1000), _c(121, 1000)]
    assert compute_amihud_illiquidity(candles, window=0) == pytest.approx(
        compute_amihud_illiquidity(candles, window=999)
    )
