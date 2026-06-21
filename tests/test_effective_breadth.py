"""effective_breadth 결합 수학 primitive 회귀 — MARKET_ANALYSIS_OBSERVE_REDESIGN.md §3·§4.

worked example(설계 §1 표): 3개 ρ̄0.8→BR_eff≈1.25, 5개 ρ̄0.9→≈1.06, 6개 직교→6.0.
순수 함수라 cohort/데이터 불요 — 수학 항등식 + 경계 위생만 핀.
"""
from __future__ import annotations

import math

import pytest

from engine.observe.analysis.effective_breadth import (
    br_eff,
    br_eff_from_groups,
    conviction,
    ic_weight,
    n_eff_from_corr,
    rho_bar_from_groups,
    shrunk_ic,
)


# ── br_eff (Buckle 2004 항등식 + 설계 worked example) ────────────────────────────────────────
def test_br_eff_independent_equals_n():
    assert br_eff(6, 0.0) == pytest.approx(6.0)


def test_br_eff_fully_correlated_collapses_to_one():
    assert br_eff(5, 1.0) == pytest.approx(1.0)


def test_br_eff_design_worked_examples():
    # 3개 ρ̄0.8 → 3/(1+2·0.8)=3/2.6≈1.15  (설계표 "1.25"는 반올림 라벨; 공식값 핀)
    assert br_eff(3, 0.8) == pytest.approx(3 / 2.6, rel=1e-6)
    # 5개 ρ̄0.9 → 5/(1+4·0.9)=5/4.6≈1.087
    assert br_eff(5, 0.9) == pytest.approx(5 / 4.6, rel=1e-6)


def test_br_eff_bounded_between_one_and_n():
    for n in range(2, 12):
        for rho in (-1.0, -0.3, 0.0, 0.25, 0.7, 1.0, 2.0):
            v = br_eff(n, rho)
            assert 1.0 <= v <= n + 1e-9, (n, rho, v)


def test_br_eff_psd_floor_guards_explosion():
    # ρ < −1/(N−1) 는 분모≤0 폭발 영역 → 클램프되어 N 으로 안전 상한.
    assert br_eff(3, -0.9) == pytest.approx(3.0)  # floor=−0.5, −0.9<floor → 클램프→ρ=−0.5 → 3/(1−1)=∞ 가드


def test_br_eff_degenerate_n():
    assert br_eff(1, 0.5) == pytest.approx(1.0)
    assert br_eff(0, 0.5) == pytest.approx(0.0)


def test_br_eff_nan_safe():
    assert br_eff(float("nan"), 0.5) == pytest.approx(0.0)
    v = br_eff(4, float("nan"))
    assert math.isfinite(v)


# ── n_eff_from_corr ──────────────────────────────────────────────────────────────────────────
def test_n_eff_orthogonal_identity_equals_n():
    eye = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
    assert n_eff_from_corr(eye) == pytest.approx(4.0)


def test_n_eff_fully_correlated_equals_one():
    ones = [[1.0, 1.0], [1.0, 1.0]]
    assert n_eff_from_corr(ones) == pytest.approx(1.0)


def test_n_eff_partial_correlation_between():
    m = [[1.0, 0.5], [0.5, 1.0]]   # N²/ΣΣ = 4/3 ≈ 1.333
    assert n_eff_from_corr(m) == pytest.approx(4.0 / 3.0, rel=1e-6)


def test_n_eff_malformed_failsoft():
    assert n_eff_from_corr([]) == 0.0
    assert n_eff_from_corr([[1.0, 0.0]]) == 0.0          # 비정방
    assert n_eff_from_corr([[-1.0]]) == 0.0              # 분모≤0


# ── br_eff_from_groups (그룹 구조 prior 경로) ──────────────────────────────────────────────────
def test_br_eff_from_groups_single_group_conservative():
    # 단일그룹 = 전부 상관(ρ_intra=0.8) → br_eff(4,0.8)
    assert br_eff_from_groups(4, 1) == pytest.approx(br_eff(4, 0.8))


def test_br_eff_from_groups_signal_per_group_optimistic():
    # 신호당 1그룹 = 전부 직교(ρ_cross=0.1) → br_eff(4,0.1)
    assert br_eff_from_groups(4, 4) == pytest.approx(br_eff(4, 0.1))
    assert br_eff_from_groups(4, 9) == pytest.approx(br_eff(4, 0.1))  # g>n 도 직교 상한


def test_br_eff_from_groups_monotone_in_groups():
    # 그룹 많을수록(직교성↑) breadth↑
    vals = [br_eff_from_groups(6, g) for g in (1, 2, 3, 6)]
    assert vals == sorted(vals), vals


# ── rho_bar_from_groups (블록구조 ρ̄ 공용 SSOT, A1 — N/ρ̄ 척도 정합) ──────────────────────────────
def test_rho_bar_single_group_is_intra():
    # 단일그룹 = 전부 상관 prior
    assert rho_bar_from_groups(4, 1) == pytest.approx(0.8)


def test_rho_bar_signal_per_group_is_cross():
    # 신호당 1그룹(g≥n) = 전부 직교 prior
    assert rho_bar_from_groups(4, 4) == pytest.approx(0.1)
    assert rho_bar_from_groups(4, 9) == pytest.approx(0.1)


def test_rho_bar_no_pairs_is_zero():
    # N≤1 → 페어 없음 = 자명 0
    assert rho_bar_from_groups(1, 1) == 0.0
    assert rho_bar_from_groups(0, 3) == 0.0


def test_rho_bar_block_structure_blends():
    # 4신호·2그룹 → 그룹내쌍 2·ρ0.8 + 그룹간쌍 4·ρ0.1, 총6쌍 → (1.6+0.4)/6 = 0.3333
    assert rho_bar_from_groups(4, 2) == pytest.approx((2 * 0.8 + 4 * 0.1) / 6)


def test_rho_bar_consistent_with_br_eff_from_groups():
    # br_eff_from_groups == br_eff(n, rho_bar_from_groups(n,g)) (공용 SSOT 항등)
    for n, g in [(4, 2), (6, 3), (5, 2), (10, 4)]:
        assert br_eff_from_groups(n, g) == pytest.approx(br_eff(n, rho_bar_from_groups(n, g)))


def test_rho_bar_block_discounts_redundant_signals():
    # A1 핵심: 4신호 2그룹(그룹내 중복)은 naive cross-only(0.1)보다 breadth 낮음(과대평가 제거).
    block_aware = br_eff(4, rho_bar_from_groups(4, 2))
    naive_cross = br_eff(4, 0.1)
    assert block_aware < naive_cross


# ── shrunk_ic / ic_weight ─────────────────────────────────────────────────────────────────────
def test_shrunk_ic_unmeasured_returns_prior():
    assert shrunk_ic(None, 0) == pytest.approx(0.03)
    assert shrunk_ic(0.5, 0) == pytest.approx(0.03)   # n=0 = 미측정


def test_shrunk_ic_low_sample_heavy_shrink():
    # n=20,k=50 → 0.10·20/70 ≈ 0.0286 (설계 "29% 유지")
    assert shrunk_ic(0.10, 20) == pytest.approx(0.10 * 20 / 70, rel=1e-6)


def test_shrunk_ic_high_sample_approaches_raw():
    assert shrunk_ic(0.10, 100000) == pytest.approx(0.10, rel=1e-3)


def test_ic_weight_noise_floor():
    assert ic_weight(0.01) == 0.0          # |IC|<0.02 → 0
    assert ic_weight(0.05) == pytest.approx(0.05)
    assert ic_weight(-0.05) == pytest.approx(0.05)   # 가중은 크기(부호는 방향이 따로)


# ── conviction (D4 결합) ──────────────────────────────────────────────────────────────────────
def test_conviction_cross_source_beats_redundant():
    """핵심 수리: 동일소스 5개 합의 < 교차소스 3개 합의 (breadth 보상)."""
    redundant = conviction(score_abs=1.0, n_active=5, rho_bar=0.85, mean_ic=0.03)
    cross = conviction(score_abs=1.0, n_active=3, rho_bar=0.10, mean_ic=0.03)
    assert cross > redundant, (cross, redundant)


def test_conviction_zero_score_zero():
    assert conviction(0.0, 5, 0.1, 0.03) == pytest.approx(0.0)


def test_conviction_scales_with_ic():
    lo = conviction(1.0, 3, 0.1, 0.01)
    hi = conviction(1.0, 3, 0.1, 0.06)
    assert hi > lo


def test_conviction_nan_safe():
    v = conviction(float("nan"), 3, float("nan"), float("nan"))
    assert math.isfinite(v)
