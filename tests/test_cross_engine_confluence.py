"""IMP-377 §3 — 교차엔진 confluence 등급 측정 검증 (순수 함수)."""
from __future__ import annotations

from types import SimpleNamespace

from engine.analysis.cross_engine_confluence import (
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
