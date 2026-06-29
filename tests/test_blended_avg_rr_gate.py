"""graded-entry §b/B3 — 평단(blended-avg) RR 게이트 순수 helper 테스트.

설계 SSOT = flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md §b/B3.
게이트 핵심 도리: 나쁜 *추가*(평단을 SL 쪽으로 밀어 RR<RR_abs_min)만 막고, 초기 진입은 안 막는다.
"""
from __future__ import annotations

import pytest

from engine.execute.execution.blended_avg_rr_gate import (
    blended_avg_entry,
    blended_rr,
    blended_rr_abs_min,
    passes_blended_rr_gate,
)


# ── 평단(가중평균) ──────────────────────────────────────────────
def test_blended_avg_weighted_mean():
    # leg1 0.6@100 + leg2 0.4@98 → avg=99.2
    assert blended_avg_entry([(0.6, 100.0), (0.4, 98.0)]) == pytest.approx(99.2)


def test_blended_avg_single_leg():
    assert blended_avg_entry([(1.0, 100.0)]) == pytest.approx(100.0)


def test_blended_avg_rejects_empty():
    assert blended_avg_entry([]) is None


@pytest.mark.parametrize("legs", [
    [(0.0, 100.0)],            # qty=0
    [(0.5, 0.0)],             # price=0
    [(-1.0, 100.0)],          # qty<0
    [(float("nan"), 100.0)],  # NaN qty
    [(0.5, float("inf"))],    # inf price
])
def test_blended_avg_rejects_degenerate(legs):
    assert blended_avg_entry(legs) is None


# ── 평단 RR (compute_rr SSOT 재사용) ────────────────────────────
def test_blended_rr_long():
    # avg=99.2, SL=95, TP=110 → (110-99.2)/(99.2-95)=10.8/4.2≈2.571
    rr = blended_rr([(0.6, 100.0), (0.4, 98.0)], stop_loss=95.0, take_profit=110.0, side="long")
    assert rr == pytest.approx(2.571, abs=1e-3)


def test_blended_rr_short():
    # avg=100, SL=105, TP=92 → (100-92)/(105-100)=1.6
    rr = blended_rr([(1.0, 100.0)], stop_loss=105.0, take_profit=92.0, side="short")
    assert rr == pytest.approx(1.6, abs=1e-3)


def test_blended_rr_none_on_bad_legs():
    assert blended_rr([], 95.0, 110.0, "long") is None


# ── 게이트 판정 ─────────────────────────────────────────────────
def test_gate_passes_good_addition():
    # leg2 추가가 평단(99.2)을 내려 RR 개선(2.0→2.57) → 통과
    ok, rr = passes_blended_rr_gate(
        [(0.6, 100.0), (0.4, 98.0)], stop_loss=95.0, take_profit=110.0, side="long")
    assert ok is True
    assert rr == pytest.approx(2.571, abs=1e-3)


def test_gate_blocks_bad_addition():
    # 평단=99.5, SL=95, TP=103 → RR=(103-99.5)/(99.5-95)=3.5/4.5≈0.778 < 1.0 → 추가 차단
    ok, rr = passes_blended_rr_gate(
        [(0.5, 100.0), (0.5, 99.0)], stop_loss=95.0, take_profit=103.0, side="long")
    assert ok is False
    assert rr == pytest.approx(0.778, abs=1e-3)


def test_gate_boundary_rr_equals_min_passes():
    # 평단=99, SL=95, TP=103 → RR=4/4=1.0 == RR_abs_min → 통과(≥)
    ok, rr = passes_blended_rr_gate(
        [(1.0, 99.0)], stop_loss=95.0, take_profit=103.0, side="long")
    assert ok is True
    assert rr == pytest.approx(1.0)


def test_gate_conservative_on_unsizable():
    # 평단 산출 불가 → (False, None) 보수(추가 보류)
    ok, rr = passes_blended_rr_gate([], 95.0, 110.0, "long")
    assert ok is False
    assert rr is None


def test_gate_custom_rr_min():
    # 평단 RR≈2.0 인데 rr_min=2.5 요구 → 미달
    ok, rr = passes_blended_rr_gate(
        [(1.0, 100.0)], stop_loss=95.0, take_profit=110.0, side="long", rr_min=2.5)
    assert ok is False
    assert rr == pytest.approx(2.0)


# ── env 임계 ────────────────────────────────────────────────────
def test_rr_abs_min_default():
    assert blended_rr_abs_min() == pytest.approx(1.0)


def test_rr_abs_min_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_LADDER_BLENDED_RR_MIN", "1.5")
    assert blended_rr_abs_min() == pytest.approx(1.5)


@pytest.mark.parametrize("bad", ["abc", "0", "-1", "nan", "inf"])
def test_rr_abs_min_bad_env_falls_back(monkeypatch, bad):
    monkeypatch.setenv("CRYPTO_LADDER_BLENDED_RR_MIN", bad)
    assert blended_rr_abs_min() == pytest.approx(1.0)
