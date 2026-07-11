"""tests/test_mixing.py — 다엔진 결합기(레버 #2, W2-S5) 단위 테스트.

검증: LW δ̂ 산식(닫힌형·조립)·N_eff 경계(ρ=0→N, ρ=1→1)·배수 클램프/0금지·baseline byte-identical
(×1.0)·동의/비동의 시나리오·corr 로더 fail-safe. 순수 수학 — 네트워크/대용량 파일 미의존.
"""
from __future__ import annotations

import math

import pytest

from trade.strategy import mixing as m


# ── 테스트용 경량 신호 ────────────────────────────────────────────────────────────────────
class _Sig:
    def __init__(self, symbol, side, engine):
        self.symbol = symbol
        self.side = side
        self.engine_name = engine


# ══════════════════════════════════════════════════════════════════════════════════════════
# effective_breadth — N_eff 경계
# ══════════════════════════════════════════════════════════════════════════════════════════
def test_effective_breadth_rho_zero_equals_n():
    """ρ=0(완전 독립) → N_eff = N."""
    engs = ["A", "B", "C", "D"]
    lk = {(a, b): 0.0 for i, a in enumerate(engs) for b in engs[i + 1:]}
    assert m.effective_breadth(lk, engs) == pytest.approx(4.0)


def test_effective_breadth_rho_one_equals_one():
    """ρ=1(완전 중복) → N_eff = 1."""
    engs = ["A", "B", "C", "D"]
    lk = {(a, b): 1.0 for i, a in enumerate(engs) for b in engs[i + 1:]}
    assert m.effective_breadth(lk, engs) == pytest.approx(1.0)


def test_effective_breadth_single_and_empty():
    """N≤1 자명: 단일=1, 공집합=0."""
    assert m.effective_breadth(None, ["A"]) == pytest.approx(1.0)
    assert m.effective_breadth(None, []) == pytest.approx(0.0)


def test_effective_breadth_unmeasured_uses_prior():
    """미측정 페어 → rho_prior 대입(보수). prior=0 → 독립 취급(N), prior=1 → 중복(1)."""
    engs = ["A", "B", "C"]
    assert m.effective_breadth({}, engs, rho_prior=0.0) == pytest.approx(3.0)
    assert m.effective_breadth({}, engs, rho_prior=1.0) == pytest.approx(1.0)


def test_effective_breadth_monotonic_in_rho():
    """ρ̄ 증가 → N_eff 감소(단조)."""
    engs = ["A", "B", "C", "D", "E"]
    prev = 99.0
    for rho in (0.0, 0.2, 0.5, 0.8, 1.0):
        lk = {(a, b): rho for i, a in enumerate(engs) for b in engs[i + 1:]}
        cur = m.effective_breadth(lk, engs)
        assert cur <= prev + 1e-9
        prev = cur


# ══════════════════════════════════════════════════════════════════════════════════════════
# consensus_size_mult — baseline·동의·비동의·클램프
# ══════════════════════════════════════════════════════════════════════════════════════════
def test_consensus_baseline_is_neutral():
    """단독 발화(K=1, 비동의 0) → net=1 → 배수 1.0(byte-identical to OFF)."""
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    r = m.consensus_size_mult([chosen], chosen)
    assert r.size_mult == pytest.approx(1.0)
    assert r.k_agree == 1 and r.k_disagree == 0
    assert r.net_eff == pytest.approx(1.0)


def test_consensus_independent_agreement_boosts():
    """3 독립(ρ=0) 동의 → N_eff≈3 → 배수 > 1.0(독립 breadth 보상)."""
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    cands = [chosen, _Sig("BTCUSDT", "long", "Eng2"), _Sig("BTCUSDT", "long", "Eng3")]
    lk = {("Eng1", "Eng2"): 0.0, ("Eng1", "Eng3"): 0.0, ("Eng2", "Eng3"): 0.0}
    r = m.consensus_size_mult(cands, chosen, corr_lookup=lk)
    assert r.size_mult > 1.0
    assert r.n_eff_agree == pytest.approx(3.0)


def test_consensus_correlated_agreement_near_neutral():
    """3 강상관(ρ=0.9) 동의 → N_eff≈1 → 배수 ≈ 1.0(중복 무보상 — 이중카운트 차단)."""
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    cands = [chosen, _Sig("BTCUSDT", "long", "Eng2"), _Sig("BTCUSDT", "long", "Eng3")]
    lk = {("Eng1", "Eng2"): 0.9, ("Eng1", "Eng3"): 0.9, ("Eng2", "Eng3"): 0.9}
    r_corr = m.consensus_size_mult(cands, chosen, corr_lookup=lk)
    lk0 = {("Eng1", "Eng2"): 0.0, ("Eng1", "Eng3"): 0.0, ("Eng2", "Eng3"): 0.0}
    r_indep = m.consensus_size_mult(cands, chosen, corr_lookup=lk0)
    # 상관 높을수록 배수 낮음(중복 할인) — 핵심 불변식.
    assert r_corr.size_mult < r_indep.size_mult
    assert r_corr.size_mult == pytest.approx(1.0, abs=0.1)


def test_consensus_disagreement_below_one():
    """반대 side 발화 → net<1 → 배수 < 1.0(비동의 페널티), 단 0 초과(MIN)."""
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    cands = [chosen, _Sig("BTCUSDT", "short", "Eng2"), _Sig("BTCUSDT", "short", "Eng3")]
    r = m.consensus_size_mult(cands, chosen, corr_lookup={("Eng2", "Eng3"): 0.0})
    assert r.size_mult < 1.0
    assert r.size_mult > 0.0
    assert r.k_disagree == 2


def test_consensus_clamp_and_never_zero(monkeypatch):
    """배수는 [MIN,MAX] 클램프·0 금지 — 극단 입력에도."""
    monkeypatch.setenv("CRYPTO_MIXING_CONSENSUS_MULT_MIN", "0.5")
    monkeypatch.setenv("CRYPTO_MIXING_CONSENSUS_MULT_MAX", "2.0")
    chosen = _Sig("BTCUSDT", "long", "E1")
    # 대량 독립 동의 → 상한 근처
    cands = [chosen] + [_Sig("BTCUSDT", "long", f"E{i}") for i in range(2, 12)]
    lk = {(a.engine_name, b.engine_name): 0.0
          for i, a in enumerate(cands) for b in cands[i + 1:]}
    r_hi = m.consensus_size_mult(cands, chosen, corr_lookup=lk)
    assert 1.0 < r_hi.size_mult <= 2.0
    # 대량 독립 비동의 → 하한 근처(0 초과)
    cands_d = [chosen] + [_Sig("BTCUSDT", "short", f"D{i}") for i in range(2, 12)]
    lk_d = {(a.engine_name, b.engine_name): 0.0
            for i, a in enumerate(cands_d) for b in cands_d[i + 1:]}
    r_lo = m.consensus_size_mult(cands_d, chosen, corr_lookup=lk_d)
    assert 0.5 <= r_lo.size_mult < 1.0


def test_consensus_cross_symbol_excluded():
    """다른 심볼 후보는 합의에서 제외(심볼별 격리)."""
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    cands = [chosen, _Sig("ETHUSDT", "long", "Eng2"), _Sig("ETHUSDT", "long", "Eng3")]
    r = m.consensus_size_mult(cands, chosen, corr_lookup={})
    assert r.k_agree == 1   # chosen 만(ETH 후보 제외)
    assert r.size_mult == pytest.approx(1.0)


def test_consensus_result_as_dict_keys():
    """관측 carry 키 존재(cohort 분석용)."""
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    d = m.consensus_size_mult([chosen], chosen).as_dict()
    for k in ("consensus_size_mult", "consensus_k_agree", "consensus_rho_bar_agree",
              "consensus_n_eff_agree", "consensus_net_eff"):
        assert k in d


def test_consensus_tanh_exact_three_independent(monkeypatch):
    """K=3 완전독립(ρ=0) 동의 → net=3 → 배수 정확값 = 1 + 0.5·tanh(1.0) = 1.38079708
    (기본 MIN0.7/MAX1.5/SCALE2.0). tanh 조립 검증(독립 재계산 대조)."""
    for k in ("CRYPTO_MIXING_CONSENSUS_MULT_MIN", "CRYPTO_MIXING_CONSENSUS_MULT_MAX",
              "CRYPTO_MIXING_CONSENSUS_SCALE"):
        monkeypatch.delenv(k, raising=False)
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    cands = [chosen, _Sig("BTCUSDT", "long", "Eng2"), _Sig("BTCUSDT", "long", "Eng3")]
    lk = {("Eng1", "Eng2"): 0.0, ("Eng1", "Eng3"): 0.0, ("Eng2", "Eng3"): 0.0}
    r = m.consensus_size_mult(cands, chosen, corr_lookup=lk)
    assert r.n_eff_agree == pytest.approx(3.0)
    assert r.net_eff == pytest.approx(3.0)
    assert r.size_mult == pytest.approx(1.0 + 0.5 * math.tanh(1.0), abs=1e-9)   # 1.38079708…


def test_consensus_negative_corr_clamped_no_explosion(monkeypatch):
    """음수 side_corr → N_eff 폭발 방지(PSD 하한 클램프): K=3·ρ=−0.5 → N_eff=3(N 상한), 배수=독립과 동일.

    ρ̄<0 이면 `N/(1+(N−1)ρ̄)` 분모가 1 미만→N_eff>N 로 폭발할 수 있으나 br_eff 가 [1,N] 로 클램프."""
    for k in ("CRYPTO_MIXING_CONSENSUS_MULT_MIN", "CRYPTO_MIXING_CONSENSUS_MULT_MAX",
              "CRYPTO_MIXING_CONSENSUS_SCALE"):
        monkeypatch.delenv(k, raising=False)
    chosen = _Sig("BTCUSDT", "long", "Eng1")
    cands = [chosen, _Sig("BTCUSDT", "long", "Eng2"), _Sig("BTCUSDT", "long", "Eng3")]
    lk = {("Eng1", "Eng2"): -0.5, ("Eng1", "Eng3"): -0.5, ("Eng2", "Eng3"): -0.5}
    r = m.consensus_size_mult(cands, chosen, corr_lookup=lk)
    assert r.n_eff_agree == pytest.approx(3.0)          # N 상한 클램프(폭발 없음)
    assert r.size_mult == pytest.approx(1.0 + 0.5 * math.tanh(1.0), abs=1e-9)


def test_consensus_unnamed_engine_neutral():
    """S3 가드: chosen·후보 engine_name 모두 부재 → 동의 공집합 → 중립 1.0(부당 <1.0 페널티 금지)."""
    chosen = _Sig("BTCUSDT", "long", "")
    r = m.consensus_size_mult([chosen], chosen)
    assert r.size_mult == pytest.approx(1.0)
    assert r.k_agree == 0


# ══════════════════════════════════════════════════════════════════════════════════════════
# clamp_consensus_mult — 소비 seam 재클램프(손상 rec/env drift 방어)
# ══════════════════════════════════════════════════════════════════════════════════════════
def test_clamp_consensus_mult_bounds_and_neutralizes(monkeypatch):
    """범위 밖 → [MIN,MAX] 클램프(기본 0.7/1.5), 손상(0/음수/NaN/inf/None/비숫자) → 중립 default."""
    for k in ("CRYPTO_MIXING_CONSENSUS_MULT_MIN", "CRYPTO_MIXING_CONSENSUS_MULT_MAX"):
        monkeypatch.delenv(k, raising=False)
    assert m.clamp_consensus_mult(99.0) == pytest.approx(1.5)   # > MAX → MAX
    assert m.clamp_consensus_mult(0.3) == pytest.approx(0.7)    # < MIN → MIN
    assert m.clamp_consensus_mult(1.1) == pytest.approx(1.1)    # 범위 내 → 불변
    for bad in (0.0, -1.0, float("nan"), float("inf"), None, "x"):
        assert m.clamp_consensus_mult(bad) == pytest.approx(1.0)   # 손상 → 중립


def test_mult_max_below_one_promoted_to_one(monkeypatch):
    """W2-S9 S3: CRYPTO_MIXING_CONSENSUS_MULT_MAX<1 오설정 → hi=max(1.0,hi)로 1.0 승격(무음이던 거동 pin).

    부스트 상한 <1 은 무의미(억제는 MIN 노브) → 승격이 정상(위험 확대 아님). 경고 로그는 부수 관측."""
    monkeypatch.delenv("CRYPTO_MIXING_CONSENSUS_MULT_MIN", raising=False)
    monkeypatch.setenv("CRYPTO_MIXING_CONSENSUS_MULT_MAX", "0.9")
    _lo, _hi, _sc, _rho = m._mult_bounds()
    assert _hi == pytest.approx(1.0)                            # 0.9 → 1.0 승격
    assert m.clamp_consensus_mult(1.4) == pytest.approx(1.0)    # MAX 승격 → 배수 1.0 캡


def test_consensus_rho_prior_reads_env(monkeypatch):
    """W2-S9 S2: consensus_rho_prior() = env CRYPTO_MIXING_RHO_PRIOR 해석(RangeBundle 과 공유 SSOT)."""
    monkeypatch.delenv("CRYPTO_MIXING_RHO_PRIOR", raising=False)
    assert m.consensus_rho_prior() == pytest.approx(m._DEFAULT_RHO_PRIOR)   # 미설정 → 0.8
    monkeypatch.setenv("CRYPTO_MIXING_RHO_PRIOR", "0.3")
    assert m.consensus_rho_prior() == pytest.approx(0.3)                    # env 반영
    monkeypatch.setenv("CRYPTO_MIXING_RHO_PRIOR", "9")                      # 범위밖 → [0,1] 클램프
    assert m.consensus_rho_prior() == pytest.approx(1.0)


# ══════════════════════════════════════════════════════════════════════════════════════════
# Ledoit-Wolf constant-correlation shrinkage — δ̂ 닫힌형·조립·경계
# ══════════════════════════════════════════════════════════════════════════════════════════
def _sample_cov(X):
    """참조용 표본공분산(population form, 1/T) — LW 조립 대조."""
    T = len(X)
    p = len(X[0])
    mean = [sum(X[t][j] for t in range(T)) / T for j in range(p)]
    S = [[sum((X[t][i] - mean[i]) * (X[t][j] - mean[j]) for t in range(T)) / T
          for j in range(p)] for i in range(p)]
    return S


def test_lw_delta_in_unit_interval():
    """δ̂ ∈ [0,1] (닫힌형 클램프)."""
    import random
    random.seed(7)
    X = [[random.choice([-1, 0, 1]) for _ in range(5)] for _ in range(300)]
    _, delta, _ = m.ledoit_wolf_constant_corr(X)
    assert 0.0 <= delta <= 1.0


def test_lw_assembly_matches_delta_target_sample():
    """Σ̂ == δ̂·F + (1−δ̂)·S (조립 정확성 — 독립 재계산 대조)."""
    import random
    random.seed(11)
    # 상관 구조 주입: 공통인자 + 노이즈 → 중간 δ̂ 유도.
    X = []
    for _ in range(400):
        f = random.gauss(0, 1)
        X.append([f + random.gauss(0, 0.5) for _ in range(4)])
    Sigma, delta, r_bar = m.ledoit_wolf_constant_corr(X)
    S = _sample_cov(X)
    F, r_bar_ref = m.constant_correlation_target(S)
    assert r_bar == pytest.approx(r_bar_ref, abs=1e-9)
    p = len(S)
    for i in range(p):
        for j in range(p):
            expected = delta * F[i][j] + (1.0 - delta) * S[i][j]
            assert Sigma[i][j] == pytest.approx(expected, abs=1e-9)


def test_lw_rbar_matches_mean_offdiagonal_correlation():
    """r̄ = 평균 off-diagonal 표본상관(수계산 대조, 2×2 = 단일 페어)."""
    # 두 열이 완전 양의 선형관계 → 표본상관 +1 → r̄=1.
    X = [[1.0, 2.0], [2.0, 4.0], [3.0, 6.0], [4.0, 8.0]]
    _, _, r_bar = m.ledoit_wolf_constant_corr(X)
    assert r_bar == pytest.approx(1.0, abs=1e-9)
    # 완전 음의 관계 → r̄ = −1.
    Xneg = [[1.0, -1.0], [2.0, -2.0], [3.0, -3.0], [4.0, -4.0]]
    _, _, r_bar_neg = m.ledoit_wolf_constant_corr(Xneg)
    assert r_bar_neg == pytest.approx(-1.0, abs=1e-9)


def test_lw_small_sample_converges_to_target():
    """T<2 또는 p<2 → δ̂=1(타깃 수렴 = 소표본 자가적응)."""
    X_oneobs = [[1.0, -1.0, 0.0]]
    _, delta, _ = m.ledoit_wolf_constant_corr(X_oneobs)
    assert delta == pytest.approx(1.0)


def test_lw_two_obs_discrete_delta_can_be_zero():
    """T=2 이산 ±1 시그널: 완전 동조 2×2(이미 constant-corr) → γ̂=0 경로로 δ̂=0(현행 거동 고정).

    LW δ̂ 닫힌형의 소표본 코너 — T=2(≥2 라 소표본 δ̂=1 조기수렴 우회)이고 타깃 F=표본 S 라 γ̂(타깃-표본
    Frobenius 거리)=0 → shrink 불필요 분기(δ̂=0, Σ̂=S). (다른 경로: γ̂>0 이나 π̂−ρ̂≤0 → κ̂≤0 → δ̂=0.)
    이는 **연구용 오프라인 추정기**의 거동으로, 런타임 결합은 side_corr(engine_corr_map) 경로라 이 δ̂ 를
    소비하지 않는다 → 라이브 무영향(mixing docstring 정직 표기: 런타임=side_corr 벡티드값, LW=오프라인 실증).
    소표본이라도 δ̂=0(전량 표본) 은 이론상 유계·유효(Σ̂ 유한) — 현행 거동을 회귀 가드로 pin."""
    Sigma, delta, r_bar = m.ledoit_wolf_constant_corr([[1.0, 1.0], [-1.0, -1.0]])
    assert delta == pytest.approx(0.0)
    assert r_bar == pytest.approx(1.0)              # 완전 양의 동조 → 평균 off-diag 상관 = 1
    assert Sigma == [[1.0, 1.0], [1.0, 1.0]]        # γ̂=0 분기 → Σ̂ = 표본 S 그대로


def test_lw_heterogeneous_corr_low_delta():
    """페어상관이 이질적(블록구조)이면 constant-corr 타깃이 poor-fit → γ̂ 큼 → δ̂ 낮음(표본 유지).

    δ̂ 가 1 에 고정되지 않음을 확인(닫힌형 비퇴화). 대조: 등상관 데이터는 타깃 fit 우수 → δ̂↑(정상 LW).
    """
    import random
    random.seed(3)
    # 블록: (0,1)=공통인자 f1, (2,3)=공통인자 f2, 블록간 독립 → 상관 이질적.
    X = []
    for _ in range(600):
        f1 = random.gauss(0, 1)
        f2 = random.gauss(0, 1)
        X.append([f1 + random.gauss(0, 0.2), f1 + random.gauss(0, 0.2),
                  f2 + random.gauss(0, 0.2), f2 + random.gauss(0, 0.2)])
    _, delta, _ = m.ledoit_wolf_constant_corr(X)
    assert 0.0 <= delta < 0.5


# ══════════════════════════════════════════════════════════════════════════════════════════
# OnlineCorrEstimator — EWMA 상관 수렴·경계
# ══════════════════════════════════════════════════════════════════════════════════════════
def test_online_estimator_recovers_positive_correlation():
    """공통방향으로 함께 발화하는 두 엔진 → EWMA 상관 양수."""
    est = m.OnlineCorrEstimator(["A", "B"], lambda_=0.95)
    import random
    random.seed(5)
    for _ in range(2000):
        s = random.choice([1, -1])
        est.update({"A": "long" if s > 0 else "short", "B": "long" if s > 0 else "short"})
    corr = est.correlation()
    assert corr[0][1] > 0.8


def test_online_estimator_lambda_from_env_string():
    """W2-S9 S3: CRYPTO_MIXING_EWMA_LAMBDA 소비 경로 — 오프라인 스크립트가 `os.getenv() or 0.97` 을
    lambda_ 로 넘긴다(문자열). _finite sanitize 로 문자열 λ 반영·비숫자/None → 0.97 폴백."""
    assert m.OnlineCorrEstimator(["A", "B"], lambda_="0.90").lambda_ == pytest.approx(0.90)
    assert m.OnlineCorrEstimator(["A", "B"], lambda_="bad").lambda_ == pytest.approx(m._DEFAULT_LAMBDA)
    assert m.OnlineCorrEstimator(["A", "B"], lambda_=None).lambda_ == pytest.approx(m._DEFAULT_LAMBDA)


def test_online_estimator_zero_variance_safe():
    """한 엔진이 항상 부재(0-분산) → 상관 0(div0 방지)."""
    est = m.OnlineCorrEstimator(["A", "B"], lambda_=0.97)
    for _ in range(50):
        est.update({"A": "long"})   # B 항상 부재
    corr = est.correlation()
    assert corr[0][1] == pytest.approx(0.0)
    assert corr[0][0] == pytest.approx(1.0)


def test_online_estimator_empty_universe():
    """빈 엔진 유니버스 → no-op(크래시 없음)."""
    est = m.OnlineCorrEstimator([], lambda_=0.97)
    est.update({"A": "long"})
    assert est.covariance() == []


# ══════════════════════════════════════════════════════════════════════════════════════════
# 런타임 corr 로더 — fail-safe
# ══════════════════════════════════════════════════════════════════════════════════════════
def test_load_corr_lookup_missing_file_returns_none(tmp_path):
    """맵 부재 → 항상 None(prior fallback = 중립 배수)."""
    lk = m.load_corr_lookup(path=str(tmp_path / "nonexistent.json"))
    assert lk("A", "B") is None


def test_load_corr_lookup_reads_side_corr(tmp_path):
    """엔진 corr 맵 side_corr 조회(양방향)·low_confidence 제외."""
    import json
    mp = tmp_path / "corr.json"
    mp.write_text(json.dumps({
        "pairs": {
            "A+B": {"a": "A", "b": "B", "side_corr": 0.42, "low_confidence": False},
            "C+D": {"a": "C", "b": "D", "side_corr": 0.9, "low_confidence": True},
        }
    }), encoding="utf-8")
    lk = m.load_corr_lookup(path=str(mp))
    assert lk("A", "B") == pytest.approx(0.42)
    assert lk("B", "A") == pytest.approx(0.42)   # 양방향
    assert lk("C", "D") is None                  # low_confidence 제외
    assert lk("X", "Y") is None                  # 미존재


def test_side_sign_mapping():
    """side → ±1/0 매핑."""
    assert m._side_sign("long") == 1
    assert m._side_sign("SHORT") == -1
    assert m._side_sign("") == 0
    assert m._side_sign(None) == 0
