"""IMP-377 §3 — 교차엔진 confluence 등급 측정 검증 (순수 함수)."""
from __future__ import annotations

from types import SimpleNamespace

from engine.observe.analysis.cross_engine_confluence import (
    _group_of,
    evaluate_cross_engine_confluence,
)


def _sig(engine, side):
    return SimpleNamespace(engine_name=engine, side=side)


def test_empty_is_none():
    r = evaluate_cross_engine_confluence([])
    assert r.side == "none" and r.grade == "none" and r.n_groups == 0


def test_single_engine_single_grade():
    r = evaluate_cross_engine_confluence([_sig("CrowdFade", "short")])
    assert r.side == "short" and r.n_groups == 1 and r.grade == "single"


def test_orthogonal_groups_graded_S():
    # 4 직교 그룹 동의(positioning+flow+options+basis) → S.
    cands = [
        _sig("CrowdFade", "short"),       # positioning
        _sig("SpotPerpCVD", "short"),     # flow
        _sig("MaxPainPin", "short"),      # options
        _sig("BasisExtremeFade", "short"),# basis
    ]
    r = evaluate_cross_engine_confluence(cands)
    assert r.side == "short" and r.n_groups == 4 and r.grade == "S"
    assert set(r.groups) == {"positioning", "flow", "options", "basis"}


def test_correlated_price_engines_count_one_group():
    # 가격파생 엔진 3개 = 같은 "price" 그룹 → n_groups 1(상관 높음, 합의 약함).
    cands = [_sig("Scalp1m", "long"), _sig("Day5m", "long"), _sig("TrendPullback", "long")]
    r = evaluate_cross_engine_confluence(cands)
    assert r.side == "long" and r.n_groups == 1 and r.n_engines == 3 and r.grade == "single"


def test_dominant_side_by_group_count():
    # short 2그룹(positioning+flow) vs long 1그룹(price) → short 지배.
    cands = [
        _sig("CrowdFade", "short"), _sig("SpotPerpCVD", "short"),
        _sig("Scalp1m", "long"),
    ]
    r = evaluate_cross_engine_confluence(cands)
    assert r.side == "short" and r.n_groups == 2 and r.grade == "B"


def test_three_groups_grade_A():
    cands = [_sig("CrowdFade", "long"), _sig("SpotPerpCVD", "long"), _sig("MaxPainPin", "long")]
    r = evaluate_cross_engine_confluence(cands)
    assert r.n_groups == 3 and r.grade == "A"


def test_unknown_engine_defaults_price_group():
    assert _group_of("SomeNewEngine") == "price"
    assert _group_of("CrowdFade") == "positioning"


def test_ignores_invalid_side_and_engine():
    cands = [_sig("CrowdFade", "short"), _sig("", "short"), _sig("X", "neutral")]
    r = evaluate_cross_engine_confluence(cands)
    assert r.n_engines == 1 and r.side == "short"


# ── A' 승격(설계 §4.3): effective_groups(√N_eff) ──────────────────────────────────────────────
import math  # noqa: E402

from engine.observe.analysis.cross_engine_confluence import _effective_groups  # noqa: E402


def test_effective_groups_single_equals_one():
    r = evaluate_cross_engine_confluence([_sig("CrowdFade", "short")])
    assert r.effective_groups == 1.0 and r.strength == 1.0


def test_effective_groups_correlation_discounts_count():
    # 3 직교그룹: raw count=3 이지만 ρ_cross=0.1 할인 → eff<3 (9/3.6=2.5)
    cands = [_sig("CrowdFade", "long"), _sig("SpotPerpCVD", "long"), _sig("MaxPainPin", "long")]
    r = evaluate_cross_engine_confluence(cands)
    assert r.n_groups == 3
    assert r.effective_groups < 3.0
    assert r.effective_groups == math.sqrt(r.effective_groups) ** 2  # 일관성
    assert r.effective_groups == _effective_groups(3)
    assert r.strength == math.sqrt(r.effective_groups)


def test_effective_groups_monotone_in_groups():
    # 그룹 많을수록 effective_groups·strength↑ (단조)
    vals = [_effective_groups(g) for g in (1, 2, 3, 4)]
    assert vals == sorted(vals) and len(set(vals)) == 4


def test_strength_sublinear_vs_count():
    # √N_eff 라 그룹수 선형보다 완만 — 4그룹 strength < 4그룹 raw count
    cands = [_sig("CrowdFade", "long"), _sig("SpotPerpCVD", "long"),
             _sig("MaxPainPin", "long"), _sig("BasisExtremeFade", "long")]
    r = evaluate_cross_engine_confluence(cands)
    assert r.n_groups == 4 and r.grade == "S"
    assert r.strength < r.n_groups
    assert r.strength > 1.0


def test_same_group_multiple_engines_no_extra_breadth():
    # 같은 그룹 2엔진(positioning) = 1 직교그룹 → effective_groups=1 (중복 무보상)
    cands = [_sig("CrowdFade", "long"), _sig("LongShortRatioExtreme", "long")]
    r = evaluate_cross_engine_confluence(cands)
    assert r.n_groups == 1 and r.n_engines == 2
    assert r.effective_groups == 1.0
