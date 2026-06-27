"""⑤ manage observe cohort 분석기(measurement dead-link②) 집계 로직 검증.

read-only offline 도구(라이브 무관). decision_id→net-R join 후 reason/archetype/cvd_flow cohort 정확성.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "analyze_would_exit_routes",
    Path(__file__).resolve().parents[1] / "scripts" / "analysis" / "analyze_would_exit_routes.py",
)
awe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(awe)


def test_thesis_exit_cohort_per_reason_net_r():
    netr = {"d1": -1.0, "d2": -0.5, "d3": 0.8}
    events = [
        {"decision_id": "d1", "reasons": ["retest_failed"]},
        {"decision_id": "d1", "reasons": ["retest_failed"]},   # 중복 tick → per-decision 1회
        {"decision_id": "d2", "reasons": ["retest_failed", "4h_mss_bearish_flip"]},
        {"decision_id": "d3", "reasons": ["support_lost"]},
        {"decision_id": "dX", "reasons": ["retest_failed"]},   # netr 없음 → 제외
    ]
    out = awe.cohort_would_thesis_exit(events, netr)
    per = out["per_category"]
    # retest_failed: d1(-1.0), d2(-0.5) → mean -0.75, n=2 (d1 중복 1회만)
    assert per["retest_failed"]["n"] == 2
    assert per["retest_failed"]["mean_net_r"] == -0.75
    assert per["support_lost"]["n"] == 1 and per["support_lost"]["mean_net_r"] == 0.8


def test_manage_route_cohort_archetype_and_cvd():
    netr = {"d1": -1.0, "d2": 0.5, "d3": 0.3}
    events = [
        {"decision_id": "d1", "archetype": "mr_bounce", "cvd_opposes_position": False},
        {"decision_id": "d1", "archetype": "mr_bounce", "cvd_opposes_position": True},  # any True → opposes
        {"decision_id": "d2", "archetype": "breakout_retest", "cvd_opposes_position": False},
        {"decision_id": "d3", "archetype": "breakout_retest", "cvd_opposes_position": None},  # cvd None → cvd 제외
    ]
    out = awe.cohort_would_manage_route(events, netr)
    arch = out["archetype"]["per_category"]
    assert arch["mr_bounce"]["n"] == 1 and arch["mr_bounce"]["mean_net_r"] == -1.0
    assert arch["breakout_retest"]["n"] == 2  # d2, d3
    cvd = out["cvd_flow"]["per_category"]
    assert cvd["opposes"]["n"] == 1 and cvd["opposes"]["mean_net_r"] == -1.0   # d1 (any True)
    assert cvd["aligns"]["n"] == 1 and cvd["aligns"]["mean_net_r"] == 0.5      # d2


def test_empty_inputs_safe():
    assert awe.cohort_would_thesis_exit([], {}) == awe.categorical_net_r({})
    out = awe.cohort_would_manage_route([], {})
    assert out["archetype"]["n_qualified"] == 0 and out["cvd_flow"]["n_qualified"] == 0


def test_read_jsonl_missing_returns_empty(tmp_path):
    assert awe.read_jsonl(tmp_path / "nope.jsonl") == []
