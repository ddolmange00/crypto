"""tests/test_kelly_sizing.py — 단일 Kelly 사이징(계획 RR 기반) + env 헬퍼.

⭐ E6 재설계(2026-07-12, 백서 04 §2-3③): 11-factor 곱 폐기 → 단일 Kelly.
구 payoff-Kelly(`compute_kelly_size`, b=이력 avg_win/avg_loss)는 제거 →
`kelly_fraction_from_rr(rr, p_win)` = (rr·p − (1−p)) / rr 로 대체.

커버:
- kelly_fraction_from_rr: 공식·부호(EV)·rr 무효/p 클램프 견고성
- env 헬퍼(kelly_fraction 클램프·kelly_max_pct·kelly_min_sample·is_kelly_enabled)
- clamp/floor(0)·전략 fraction override 는 executor `_compute_size_mult` 소유
  (full-path 테스트 test_cap_binding_pin / test_mixing_consumer / test_executor 가 커버).
"""

from __future__ import annotations

import math

import pytest

from trade.entry.kelly_sizing import (
    is_kelly_enabled,
    kelly_fraction,
    kelly_fraction_from_rr,
    kelly_max_pct,
    kelly_min_sample,
)


# ─────────────────────────────────────────────────────────────────────────────
# kelly_fraction_from_rr — 단일 Kelly 공식
# ─────────────────────────────────────────────────────────────────────────────
def test_kelly_formula_basic():
    """f = (rr·p − (1−p)) / rr. rr=2, p=0.6 → (1.2−0.4)/2 = 0.4."""
    assert kelly_fraction_from_rr(2.0, 0.6) == pytest.approx((2.0 * 0.6 - 0.4) / 2.0)
    # rr=1, p=0.55 → (0.55−0.45)/1 = 0.10
    assert kelly_fraction_from_rr(1.0, 0.55) == pytest.approx(0.10)


def test_kelly_positive_edge_positive():
    """양 edge(p·rr > 1−p) → f > 0. rr=2, p=0.6 → EV_geo=0.8>0 → f=0.4>0."""
    assert kelly_fraction_from_rr(2.0, 0.6) > 0.0


def test_kelly_negative_edge_negative():
    """음 edge(p·rr < 1−p) → f < 0 (사이징 clamp floor=0 이 skip). rr=0.5, p=0.505 → f<0."""
    assert kelly_fraction_from_rr(0.5, 0.505) < 0.0


def test_kelly_breakeven_is_zero():
    """정확 breakeven(p = 1/(1+rr)) → f = 0. rr=1 → p=0.5 → f=0."""
    assert kelly_fraction_from_rr(1.0, 0.5) == pytest.approx(0.0, abs=1e-12)


def test_kelly_certain_win_and_loss_bounds():
    """p=1 → f=1 (전승). p=0 → f=−1/rr (전패)."""
    assert kelly_fraction_from_rr(3.0, 1.0) == pytest.approx(1.0)
    assert kelly_fraction_from_rr(3.0, 0.0) == pytest.approx(-1.0 / 3.0)


def test_kelly_invalid_rr_is_zero():
    """rr None / ≤0 / 비유한 → 0.0 (좌표 산정 불가 → executor flat 폴백)."""
    for rr in (None, 0.0, -1.0, float("nan"), float("inf"), float("-inf")):
        assert kelly_fraction_from_rr(rr, 0.6) == 0.0


def test_kelly_p_clamped_and_nonfinite_zero():
    """p out of [0,1] → 클램프. 비유한 p → 0.0. 절대 NaN 없음."""
    # p>1 → clamp 1 → f=1
    assert kelly_fraction_from_rr(2.0, 1.5) == pytest.approx(1.0)
    # p<0 → clamp 0 → f=−1/rr
    assert kelly_fraction_from_rr(2.0, -0.5) == pytest.approx(-0.5)
    for bad in (float("nan"), float("inf"), float("-inf")):
        assert kelly_fraction_from_rr(2.0, bad) == 0.0
    assert not math.isnan(kelly_fraction_from_rr(2.0, float("nan")))


# ─────────────────────────────────────────────────────────────────────────────
# env 헬퍼
# ─────────────────────────────────────────────────────────────────────────────
def test_kelly_fraction_default_half(monkeypatch):
    monkeypatch.delenv("CRYPTO_KELLY_FRACTION", raising=False)
    assert kelly_fraction() == 0.5


def test_kelly_fraction_clamped(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "1.5")  # > 1.0 → clamp 1.0
    assert kelly_fraction() == 1.0
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "-0.5")
    assert kelly_fraction() == 0.0
    monkeypatch.setenv("CRYPTO_KELLY_FRACTION", "0.25")
    assert kelly_fraction() == 0.25


def test_kelly_max_pct_default_and_clamp(monkeypatch):
    monkeypatch.delenv("CRYPTO_KELLY_MAX_PCT", raising=False)
    assert kelly_max_pct() == pytest.approx(0.05)
    monkeypatch.setenv("CRYPTO_KELLY_MAX_PCT", "2.0")  # >1 → clamp 1.0
    assert kelly_max_pct() == 1.0


def test_kelly_min_sample_default_and_floor(monkeypatch):
    monkeypatch.delenv("CRYPTO_KELLY_MIN_SAMPLE", raising=False)
    assert kelly_min_sample() == 20
    monkeypatch.setenv("CRYPTO_KELLY_MIN_SAMPLE", "0")  # floor 1
    assert kelly_min_sample() == 1


def test_is_kelly_enabled_toggle(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "1")
    assert is_kelly_enabled() is True
    monkeypatch.setenv("CRYPTO_KELLY_ENABLED", "0")
    assert is_kelly_enabled() is False
