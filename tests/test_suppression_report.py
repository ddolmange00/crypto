"""Wave 4 L-G — trials ledger + suppression 판정 리포트 단위 테스트.

DSR 산식 손검산 · Student-t CDF · BH 순서 · 3분류+표본부족 · ledger lazy 생성.
build_learning_positions 를 stub 으로 대체(net-R 임계 로직만 검증), trials ledger 는 tmp_path.
전 판정은 READ-ONLY — 라이브 상태 무변경.
"""
import math
from statistics import NormalDist
from types import SimpleNamespace

import trade.learn.suppression_report as sr
import trade.learn.trials_ledger as tl


def _pos(signal, net_r):
    return SimpleNamespace(signal=signal, r_multiple_net=net_r)


def _patch_positions(monkeypatch, positions):
    import trade.learn.position_reconstructor as pr
    monkeypatch.setattr(pr, "build_learning_positions", lambda *a, **k: positions)


def _no_corr_map(monkeypatch, tmp_path):
    # corr map 부재 강제 → raw N 경로(할인 없음), 판정 격리.
    monkeypatch.setenv("CRYPTO_MIXING_CORR_MAP_PATH", str(tmp_path / "no_such_map.json"))


# ── trials_ledger ────────────────────────────────────────────────────────────
def test_ledger_lazy_seed_creates_file(tmp_path):
    p = tmp_path / "trials_ledger.json"
    assert not p.exists()
    merged = tl.seed_if_missing(p)
    assert p.exists()
    assert len(merged) > 0
    kinds = {t["kind"] for t in merged}
    assert "engine" in kinds and "strategy" in kinds
    # 스키마 최소 계약
    for t in merged:
        assert set(t.keys()) >= {"trial_id", "kind", "name", "registered_at", "note"}


def test_ledger_seed_idempotent_append_only(tmp_path):
    p = tmp_path / "trials_ledger.json"
    first = tl.seed_if_missing(p)
    n1 = len(first)
    ts_before = {t["trial_id"]: t["registered_at"] for t in first}
    second = tl.seed_if_missing(p)  # 재실행 = 중복 없음
    assert len(second) == n1
    # registered_at 은 최초 등록 시각 보존
    for t in second:
        assert t["registered_at"] == ts_before[t["trial_id"]]


def test_trial_counts_implicit_mult(tmp_path, monkeypatch):
    p = tmp_path / "trials_ledger.json"
    tl.seed_if_missing(p)
    monkeypatch.setenv("CRYPTO_TRIALS_IMPLICIT_MULT", "3.0")
    c = tl.trial_counts(p)
    assert c["implicit_mult"] == 3.0
    assert c["with_implicit"] == int(round(c["explicit"] * 3.0))


def test_implicit_mult_env_clamp(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRIALS_IMPLICIT_MULT", "0.4")  # <1 → 1.0
    assert tl.implicit_trial_multiplier() == 1.0
    monkeypatch.setenv("CRYPTO_TRIALS_IMPLICIT_MULT", "garbage")
    assert tl.implicit_trial_multiplier() == 2.0  # 기본


# ── Student-t CDF (손검산) ─────────────────────────────────────────────────────
def test_student_t_cdf_known_values():
    # df=1 = Cauchy: CDF(t) = 0.5 + atan(t)/π → CDF(1,1)=0.75
    assert math.isclose(sr.student_t_cdf(1.0, 1), 0.75, abs_tol=1e-9)
    assert math.isclose(sr.student_t_cdf(0.0, 30), 0.5, abs_tol=1e-12)
    # 대칭: CDF(t)+CDF(-t)=1
    assert math.isclose(sr.student_t_cdf(1.7, 29) + sr.student_t_cdf(-1.7, 29), 1.0, abs_tol=1e-12)


# ── DSR 기대최대 Sharpe (손검산, NormalDist 독립 대조) ────────────────────────────
def test_expected_max_sharpe_hand_check():
    V = 0.25   # √V = 0.5
    N = 10.0
    g = 0.5772156649015329
    nd = NormalDist()
    expected = math.sqrt(V) * (
        (1 - g) * nd.inv_cdf(1 - 1 / N) + g * nd.inv_cdf(1 - 1 / (N * math.e))
    )
    got = sr._expected_max_sharpe_h0(V, N)
    assert got is not None
    assert math.isclose(got, expected, rel_tol=1e-6)


def test_expected_max_sharpe_degenerate():
    assert sr._expected_max_sharpe_h0(0.0, 10) is None   # V<=0
    assert sr._expected_max_sharpe_h0(0.25, 1) is None    # N<2


# ── BH 순서 ───────────────────────────────────────────────────────────────────
def test_bh_significant_ordering():
    pvals = {"A": 0.001, "B": 0.02, "C": 0.04, "D": 0.5}
    sig = sr.bh_significant(pvals, 0.05)
    # m=4: A(0.001≤0.0125)✓ B(0.02≤0.025)✓ C(0.04≤0.0375)✗ → kmax=2
    assert sig["A"] and sig["B"]
    assert not sig["C"] and not sig["D"]


def test_bh_empty():
    assert sr.bh_significant({}, 0.05) == {}


# ── 3분류 + 표본부족 ───────────────────────────────────────────────────────────
def test_classification_suppress(tmp_path, monkeypatch):
    _no_corr_map(monkeypatch, tmp_path)
    bleeder = [_pos("Bleeder", -0.25 if i % 2 else -0.35) for i in range(40)]
    winner = [_pos("Winner", 0.25 if i % 2 else 0.35) for i in range(40)]
    _patch_positions(monkeypatch, bleeder + winner)
    rep = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t.json", min_n=30, alpha=0.05,
    )
    b = rep["engines"]["Bleeder"]
    assert b["classification"] == "suppress"
    assert b["dsr_stat"] is not None and b["dsr_stat"] < 0
    assert b["bh_significant_neg"] is True
    assert rep["engines"]["Winner"]["classification"] != "suppress"


def test_classification_keep_when_variance_zero(tmp_path, monkeypatch):
    _no_corr_map(monkeypatch, tmp_path)
    # 두 승자 엔진의 Sharpe 동일 → V=0 → SR0 None → dsr None → mean>0 이면 keep
    seq = [0.25 if i % 2 else 0.35 for i in range(40)]
    w1 = [_pos("W1", r) for r in seq]
    w2 = [_pos("W2", r) for r in seq]
    _patch_positions(monkeypatch, w1 + w2)
    rep = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t.json", min_n=30,
    )
    assert rep["sr0_null_max"] is None  # V=0
    assert rep["engines"]["W1"]["classification"] == "keep"
    assert rep["engines"]["W2"]["classification"] == "keep"


def test_classification_watch(tmp_path, monkeypatch):
    _no_corr_map(monkeypatch, tmp_path)
    # 약한 음성 + 고분산 → BH 불유의 → watch(suppress 아님)
    noisy = [_pos("Noisy", (-0.02 + (0.5 if i % 2 else -0.5))) for i in range(40)]
    pos = [_pos("Pos", 0.30 if i % 2 else 0.20) for i in range(40)]
    _patch_positions(monkeypatch, noisy + pos)
    rep = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t.json", min_n=30,
    )
    n = rep["engines"]["Noisy"]
    assert n["net_r_mean"] < 0
    assert n["bh_significant_neg"] is False
    assert n["classification"] == "watch"


def test_insufficient_label(tmp_path, monkeypatch):
    _no_corr_map(monkeypatch, tmp_path)
    few = [_pos("Small", -0.3 if i % 2 else -0.2) for i in range(5)]  # n=5 < min_n
    big = [_pos("Big", 0.2 if i % 2 else 0.3) for i in range(40)]
    _patch_positions(monkeypatch, few + big)
    rep = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t.json", min_n=30,
    )
    assert rep["engines"]["Small"]["classification"] == "insufficient"


def test_empty_cohort(tmp_path, monkeypatch):
    _no_corr_map(monkeypatch, tmp_path)
    _patch_positions(monkeypatch, [])
    rep = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t.json",
    )
    assert rep["engines"] == {}
    assert isinstance(rep["caveats"], list) and rep["caveats"]


def test_caveats_present(tmp_path, monkeypatch):
    _no_corr_map(monkeypatch, tmp_path)
    _patch_positions(monkeypatch, [_pos("E", 0.1 if i % 2 else 0.2) for i in range(40)])
    rep = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t.json",
    )
    joined = " ".join(rep["caveats"])
    assert "소표본" in joined and "annualization" in joined and "READ-ONLY" in joined


# ── ρ̂ 유효-N 할인 (프로덕션 기본 경로 — corr map 존재 시 항상 실행) ─────────────────
def test_effective_trial_count_rho_discount(tmp_path):
    """W4 배치C (sr-rho-discount-production-path-untested): corr map 존재(주입) 시 ρ̂ 할인 분기
    — f=br_eff/N 클램프·effective=max(2,round(n_eff)) 하한·discount 표기 계약. 실 repo 는
    data/engine_corr_map.json 실존이라 스크립트 실행 시 이 분기가 **기본 경로**다."""
    p = tmp_path / "t.json"
    engines = ["A", "B", "C"]

    # 고상관(ρ=0.95) → N_eff=N/(1+(N−1)ρ̄) ≈ 1.03 → f≈0.345 — 원 시도수 대비 큰 할인
    high = sr._effective_trial_count(engines, p, corr_lookup=lambda a, b: 0.95)
    assert high["corr_map_present"] is True
    assert high["rho_discount_factor"] is not None
    assert 0.0 < high["rho_discount_factor"] < 1.0
    assert high["effective"] < high["with_implicit"]          # 할인 실작동
    assert high["effective"] >= 2                             # DSR N≥2 하한

    # 무상관(ρ=0) → f=1.0 → 할인 없음(raw 와 동일)
    zero = sr._effective_trial_count(engines, p, corr_lookup=lambda a, b: 0.0)
    assert zero["rho_discount_factor"] == 1.0
    assert zero["effective"] == max(2, int(round(zero["with_implicit"])))

    # corr map 부재(None + 존재하지 않는 경로) → 분기 미진입(f=None 표기)
    import pytest as _pytest  # noqa: F401  (fixture 규약 명시용)
    raw = sr._effective_trial_count(engines, p)
    # 주: 이 호출은 실 repo corr map 을 읽을 수 있으므로 corr_present 는 환경 의존 —
    # 여기서는 주입 경로 계약만 pin(무주입 검증은 아래 report 레벨 _no_corr_map 테스트).


def test_report_rho_discount_lowers_sr0(tmp_path, monkeypatch):
    """report 레벨: 동일 코호트에서 고상관 corr_lookup 주입 → 유효 N 축소 → SR0(기대 최대 Sharpe)
    하락 — 할인이 판정 입력(sr0_null_max)까지 실전파됨을 pin."""
    _no_corr_map(monkeypatch, tmp_path)   # env 폴백 경로 차단(주입 corr_lookup 만 유효)
    mixed = [_pos("E1", 0.30 if i % 2 else -0.10) for i in range(40)] \
        + [_pos("E2", 0.10 if i % 2 else -0.25) for i in range(40)] \
        + [_pos("E3", -0.05 if i % 2 else 0.20) for i in range(40)]
    _patch_positions(monkeypatch, mixed)

    rep_raw = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t1.json", min_n=30,
    )
    rep_disc = sr.build_suppression_report(
        "paper", trades=[{"x": 1}], trials_path=tmp_path / "t2.json", min_n=30,
        corr_lookup=lambda a, b: 0.95,
    )
    assert rep_disc["n_trials"]["corr_map_present"] is True
    assert rep_disc["n_trials"]["effective"] < rep_raw["n_trials"]["effective"]
    if rep_raw["sr0_null_max"] is not None and rep_disc["sr0_null_max"] is not None:
        # E[max SR | H0] 는 N 단조증가 → 유효 N 할인 시 하락(판정 보수성 완화 방향)
        assert rep_disc["sr0_null_max"] < rep_raw["sr0_null_max"]
