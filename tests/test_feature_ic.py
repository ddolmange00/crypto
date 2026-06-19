"""#4 Feature IC 수학 검증 (engine/learn/review/feature_ic.py).

핀: Spearman 정확성(완전+1/-1/무상관~0/tie)·verdict 경계·categorical spread. 순수 수학.
"""
from engine.learn.review.feature_ic import categorical_net_r, ic_verdict, spearman_ic


# ── Spearman: 완전 단조 증가 → +1 ──
def test_spearman_perfect_positive():
    pairs = [(1, 10), (2, 20), (3, 30), (4, 40), (5, 50)]
    assert spearman_ic(pairs) == 1.0


# ── 완전 단조 감소 → -1 ──
def test_spearman_perfect_negative():
    pairs = [(1, 50), (2, 40), (3, 30), (4, 20), (5, 10)]
    assert spearman_ic(pairs) == -1.0


# ── 비선형이지만 단조 → Spearman 1 (rank 기반) ──
def test_spearman_monotonic_nonlinear():
    pairs = [(1, 1), (2, 4), (3, 9), (4, 16), (5, 25)]
    assert spearman_ic(pairs) == 1.0


# ── tie 처리 (평균 rank) — crash 없이 산출 ──
def test_spearman_ties():
    pairs = [(1, 5), (1, 6), (2, 5), (2, 6), (3, 7)]
    ic = spearman_ic(pairs)
    assert ic is not None and -1.0 <= ic <= 1.0


# ── None/부족 표본 → None ──
def test_spearman_insufficient_and_none():
    assert spearman_ic([(1, 1), (2, 2)]) is None           # n<3
    assert spearman_ic([(None, 1), (2, None), (3, 3)]) is None  # 유효쌍 1 < 3


# ── verdict 경계 ──
def test_ic_verdict():
    assert ic_verdict(0.5, 30) == "KEEP"          # 정보있음
    assert ic_verdict(-0.5, 30) == "KEEP"         # 강한 음IC 도 정보(부호=방향)
    assert ic_verdict(0.02, 30) == "DROP"         # |IC| 낮음=무변별
    assert ic_verdict(0.5, 5) == "INSUFFICIENT"   # 표본 부족
    assert ic_verdict(None, 30) == "INSUFFICIENT"


# ── categorical net-R spread ──
def test_categorical_spread():
    groups = {
        "good": [1.0] * 10,    # mean +1.0
        "bad": [-1.0] * 10,    # mean -1.0
        "thin": [0.5] * 3,     # n<min_n → spread 계산서 제외
    }
    out = categorical_net_r(groups, min_n=8)
    assert out["spread"] == 2.0 and out["best"] == "good" and out["worst"] == "bad"
    assert out["n_qualified"] == 2
    assert out["per_category"]["thin"]["n"] == 3   # per_category 엔 기록(spread 만 제외)


def test_categorical_insufficient():
    out = categorical_net_r({"a": [1.0] * 3, "b": [-1.0] * 2}, min_n=8)
    assert out["spread"] is None and out["n_qualified"] == 0
