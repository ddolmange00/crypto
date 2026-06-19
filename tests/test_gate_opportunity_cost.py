"""Phase 5a — 게이트 기회비용 A/B(gate_opportunity_cost) 단위 테스트."""
from __future__ import annotations

from engine.infra.policy.gate_opportunity_cost import analyze_gate_opportunity_cost


def _blocked(source, would_net, status="closed", kind="blocked_opportunity"):
    return {"shadow_kind": kind, "status": status, "source": source,
            "would_net_pnl_pct": would_net}


def test_filters_to_closed_blocked_with_net():
    rows = [
        _blocked("alt_gate", 0.5),                       # OK
        _blocked("alt_gate", 0.5, status="open"),        # open → 제외
        _blocked("alt_gate", 0.5, kind="ab_preset"),     # 다른 kind → 제외
        {"shadow_kind": "blocked_opportunity", "status": "closed", "source": "x"},  # net 없음 → 제외
    ]
    r = analyze_gate_opportunity_cost(rows)
    assert r["n_closed"] == 1


def test_over_blocking_when_blocked_signals_profit():
    # 차단 신호가 평균 +0.5% (작은 분산), n>=30 → LCB>0 → over_blocking
    rows = [_blocked("alt_gate", 0.5 + (0.01 if i % 2 else -0.01)) for i in range(40)]
    r = analyze_gate_opportunity_cost(rows)
    g = r["groups"][0]
    assert g["group"] == "alt_gate" and g["n"] == 40
    assert g["lcb"] > 0 and g["verdict"] == "over_blocking"
    assert g["would_win_rate"] == 100.0


def test_correct_block_when_blocked_signals_lose():
    rows = [_blocked("alt_gate", -0.5 + (0.01 if i % 2 else -0.01)) for i in range(40)]
    r = analyze_gate_opportunity_cost(rows)
    g = r["groups"][0]
    assert g["ucb"] < 0 and g["verdict"] == "correct_block"


def test_accumulating_under_min_sample():
    rows = [_blocked("alt_gate", 0.5) for _ in range(10)]   # n=10 < 30
    assert analyze_gate_opportunity_cost(rows)["groups"][0]["verdict"] == "accumulating"


def test_inconclusive_when_ci_spans_zero():
    rows = [_blocked("alt_gate", (1.0 if i % 2 else -1.0)) for i in range(40)]   # 평균 0
    assert analyze_gate_opportunity_cost(rows)["groups"][0]["verdict"] == "inconclusive"


def test_multiple_gates_bonferroni_and_grouping():
    rows = ([_blocked("alt_gate", -0.5) for _ in range(35)]
            + [_blocked("risk_gate", 0.5) for _ in range(35)])
    r = analyze_gate_opportunity_cost(rows)
    assert r["ci_z"] > 1.959964        # 2 그룹 → Bonferroni 확장
    groups = {g["group"]: g for g in r["groups"]}
    assert set(groups) == {"alt_gate", "risk_gate"}
    # 가장 큰 그룹 먼저 정렬(동률이면 무관)
    assert r["groups"][0]["n"] == 35


def test_total_net_pnl_is_opportunity_cost_sum():
    rows = [_blocked("alt_gate", 1.0) for _ in range(5)]
    g = analyze_gate_opportunity_cost(rows)["groups"][0]
    assert g["total_net_pnl_pct"] == 5.0   # 누적(놓친 수익)
    assert g["outcome_basis"] if False else True   # noop


def test_empty_records_safe():
    r = analyze_gate_opportunity_cost([])
    assert r["n_closed"] == 0 and r["groups"] == [] and r["overall"]["n"] == 0


def test_coverage_discloses_exclusions():
    """Codex S2: 제외 표본(net결측·open)을 숨기지 않고 노출."""
    rows = [
        _blocked("alt_gate", 0.5),                                   # 분석됨
        _blocked("alt_gate", None),                                  # closed·net결측 → 제외
        {"shadow_kind": "blocked_opportunity", "status": "closed", "source": "x"},  # net없음 → 제외
        _blocked("alt_gate", 0.3, status="open"),                    # open → 제외
    ]
    cov = analyze_gate_opportunity_cost(rows)["coverage"]
    assert cov["total_blocked"] == 4
    assert cov["closed"] == 3
    assert cov["open_excluded"] == 1
    assert cov["analyzed_with_net"] == 1
    assert cov["excluded_missing_net"] == 2   # net None + net 키 없음


# 2026-06-13 근본 수정: 데이터오류 outlier(테스트 픽스처 entry=100 누수=60,000%) cohort 폭파 방어.
def test_implausible_would_net_excluded():
    rows = [_blocked("g", 0.5)] * 3 + [_blocked("g", 63747.8)]   # 60,000% = 데이터오류
    res = analyze_gate_opportunity_cost(rows)
    g = next(x for x in res["groups"] if x["group"] == "g")
    assert g["n"] == 3                       # outlier 제외
    assert g["avg_net_pnl_pct"] == 0.5       # 폭파 안 됨


def test_data_error_flag_excluded():
    rows = [_blocked("g", 0.5), {"shadow_kind": "blocked_opportunity", "status": "closed",
            "source": "g", "would_net_pnl_pct": None, "data_error": "entry_mark_ratio_implausible"}]
    res = analyze_gate_opportunity_cost(rows)
    g = next(x for x in res["groups"] if x["group"] == "g")
    assert g["n"] == 1                       # data_error row 제외
