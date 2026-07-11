"""trade/strategy/mixing.py — 다엔진 신호 결합기 (수익 레버 #2, W2-S5).

설계 SSOT = flow_V2/03_strategy_scenario/research.md Track B-1 + plan.md §2 W2-S5.

## 왜 (research B-1 판정)
다엔진 동시발화의 결합은 '개수'가 아니라 '**effective breadth**'(상관 할인 후 독립 베팅 수)다.
K개 엔진이 같은 side 로 발화해도 그들이 강상관(같은 정보원·같은 시장 베타)이면 유효 독립 베팅은
`N_eff = N/(1+(N−1)ρ̄) ≪ K`. 개수 기반 합의는 √N_eff(breadth)를 깎아 IR 을 몰래 캡한다(Grinold).
→ **합의는 하드 발화게이트가 아니라 연속 사이즈 배수**로 써야 breadth 를 보존하며 공격적 사이즈업이
가능하다(진짜 N_eff 를 알아야 한다).

## 구성 (research B-1 방법론 그대로)
1. `OnlineCorrEstimator` — 엔진 side-시그널(±1 long/short, 0 부재)의 **EWMA 공분산**(λ=0.97,
   RiskMetrics 형). recency-가중 상관을 온라인으로 유지(연구 λ=0.94~0.97).
2. `ledoit_wolf_constant_corr(X)` — **constant-correlation 타깃**(f_ij=r̄·√(s_ii·s_jj)) 로의
   Ledoit-Wolf(2004) shrinkage. δ̂ **닫힌형**(max{0,min{κ̂/T,1}}) — 소표본 자가적응(하드코딩 δ 불요).
   4차 모멘트항(π̂·ρ̂·γ̂)이 필요하므로 관측행렬 X(T×p)를 입력받는다(S 만으론 δ̂ 산출 불가 — 정직 표기).
3. `effective_breadth(corr, engines)` — 동시발화 후보군의 페어상관 평균 ρ̄ → `br_eff` 재사용
   (engine.observe.analysis.effective_breadth SSOT, N_eff=N/(1+(N−1)ρ̄)).
4. `consensus_size_mult(candidates, chosen, corr_lookup)` — 같은 심볼·side 동의 엔진 수 K 와 그들의
   ρ̄ 로 **연속 배수**(하드게이트 금지). 동의 많고 상관 낮을수록 ↑(MAX), 비동의 시 <1.0(MIN, 0 금지).

## 데이터 소스 (기존 재사용 — 신규 수집 신설 0)
side-시그널/상관의 SSOT = `data/learning/entry_decisions.jsonl` `bases`(결정별 동시발화 엔진×side).
build_engine_corr_map.py 가 이미 소비하는 소스와 **동일**. 런타임 ρ̂ 제공자 = 그 빌더 산출물
`data/engine_corr_map.json` `pairs[*].side_corr`(= 조건부 방향상관, 빌더 문서상 `n_eff_input` = N_eff
올바른 입력, Codex 검수). LW(EWMA→shrinkage)는 research 가 지정한 정식 추정기로 **오프라인 검증
스크립트**(scripts/analysis/mixing_consensus_distribution.py)에서 실증 — 런타임 승격은 오프라인 검증
후 별도 슬라이스(정직 표기: 런타임=side_corr 벡티드값, LW=연구 정식추정 오프라인 실증).

## 정직 표기 (0-A/0-D)
- *방법*(EWMA cov·LW constant-corr δ̂·N_eff=N/(1+(N−1)ρ̄))은 established(LW 2004 peer-reviewed·Buckle 2004).
- *배수 범위·SCALE·prior*(MIN 0.7·MAX 1.5·SCALE 2.0·RHO_PRIOR 0.8)는 **미검증 prior — 페이퍼 성적
  확정 대상**(env 노출, 데이터 재보정 마지막). 하드코딩 최종값 아님.
- ρ̂ 미측정 페어 → 보수적 prior(높은 상관 가정 → N_eff↓ → 배수 **≈중립**: RHO_PRIOR 0.8 에서
  asymptote N_eff→1/0.8=1.25 → 상한 배수 ≤1.06, 정확히 1.0 은 아님). 상관 불명 시 과대 부스트 금지.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from engine.observe.analysis.effective_breadth import br_eff  # N_eff SSOT(Buckle 2004) — 재사용

logger = logging.getLogger("crypto.trade.strategy.mixing")
_warned_mult_max_below_one = False   # env-drift MAX<1 무음 승격 경고 1회 게이트(hot-path 스팸 방지)

# ── 미검증 prior 상수 (env override — 페이퍼 성적 확정 대상, 하드코딩 최종값 아님) ────────────────
_DEFAULT_LAMBDA = 0.97          # EWMA λ(research 0.94~0.97 중 상단 — 느린 적응/안정). CRYPTO_MIXING_EWMA_LAMBDA
_DEFAULT_MULT_MIN = 0.7         # 비동의 하한(0 금지). CRYPTO_MIXING_CONSENSUS_MULT_MIN
_DEFAULT_MULT_MAX = 1.5         # 강한 독립합의 상한. CRYPTO_MIXING_CONSENSUS_MULT_MAX
_DEFAULT_SCALE = 2.0            # tanh 포화 스케일(net_eff 초과분 → 배수 곡률). CRYPTO_MIXING_CONSENSUS_SCALE
_DEFAULT_RHO_PRIOR = 0.8        # 미측정 페어 상관 prior(보수 = 상관 가정 → 부스트 억제). CRYPTO_MIXING_RHO_PRIOR
_DEFAULT_CORR_MAP = "data/engine_corr_map.json"   # 런타임 ρ̂ 제공자(side_corr). CRYPTO_MIXING_CORR_MAP_PATH
_DEFAULT_MAP_TTL_SEC = 300.0    # corr map 캐시 TTL. CRYPTO_MIXING_CORR_MAP_TTL_SEC


def _finite(v: Any, default: float = 0.0) -> float:
    """float 변환 + NaN/inf → default (div0/NaN 위생)."""
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    v = _finite(raw, default)
    return v


def _side_sign(side: Any) -> int:
    """side → ±1 (long=+1, short=−1, 그 외/부재=0)."""
    s = str(side or "").strip().lower()
    if s in ("long", "buy"):
        return 1
    if s in ("short", "sell"):
        return -1
    return 0


# ══════════════════════════════════════════════════════════════════════════════════════════
# 1) OnlineCorrEstimator — EWMA 공분산 (RiskMetrics 형, online)
# ══════════════════════════════════════════════════════════════════════════════════════════
class OnlineCorrEstimator:
    """엔진 side-시그널 벡터의 EWMA 공분산 온라인 추정기(λ 재귀).

    관측 x_t ∈ {−1,0,+1}^p (엔진 present=side sign, 부재=0). RiskMetrics EWMA:
        μ_t = λ·μ_{t−1} + (1−λ)·x_t
        S_t = λ·S_{t−1} + (1−λ)·(x_t − μ_{t−1})(x_t − μ_{t−1})ᵀ
    상관은 S 에서 표준화. recency-가중 = 최근 엔진 co-behavior 를 더 반영(window flat 대비 우수).
    순수 상태(부작용 0). 유효표본 T_eff ≈ 1/(1−λ)(LW T 입력용).
    """

    def __init__(self, engines: Sequence[str], lambda_: Optional[float] = None) -> None:
        self.engines: List[str] = list(dict.fromkeys(str(e) for e in engines))  # dedup, 순서보존
        self._idx: Dict[str, int] = {e: i for i, e in enumerate(self.engines)}
        p = len(self.engines)
        lam = _DEFAULT_LAMBDA if lambda_ is None else _finite(lambda_, _DEFAULT_LAMBDA)
        self.lambda_: float = min(0.9999, max(0.0, lam))
        self._mu: List[float] = [0.0] * p
        self._S: List[List[float]] = [[0.0] * p for _ in range(p)]
        self.n_obs: int = 0

    def update(self, sides_by_engine: Dict[str, Any]) -> None:
        """관측 1건(결정) 반영. sides_by_engine = {engine: side}. 미등록 엔진은 무시(부재=0)."""
        p = len(self.engines)
        if p == 0:
            return
        x = [0.0] * p
        for eng, side in (sides_by_engine or {}).items():
            i = self._idx.get(str(eng))
            if i is not None:
                x[i] = float(_side_sign(side))
        lam = self.lambda_
        mu_prev = self._mu
        dev = [x[i] - mu_prev[i] for i in range(p)]
        # μ 갱신(x 사용) — S 는 μ_{t−1} 기준 편차 사용(RiskMetrics).
        self._mu = [lam * mu_prev[i] + (1.0 - lam) * x[i] for i in range(p)]
        S = self._S
        w = 1.0 - lam
        for i in range(p):
            di = dev[i]
            Si = S[i]
            for j in range(i, p):
                val = lam * Si[j] + w * di * dev[j]
                Si[j] = val
                S[j][i] = val
        self.n_obs += 1

    def covariance(self) -> List[List[float]]:
        """현재 EWMA 공분산 S 사본."""
        return [row[:] for row in self._S]

    def correlation(self) -> List[List[float]]:
        """EWMA 상관행렬(S 표준화). 0-분산 → 대각 1·비대각 0."""
        return cov_to_corr(self._S)

    def n_eff_sample(self) -> float:
        """유효표본크기 T_eff ≈ 1/(1−λ)(LW δ̂ 의 T 근사). n_obs 로 캡."""
        if self.lambda_ >= 1.0:
            return float(self.n_obs)
        t_lam = 1.0 / (1.0 - self.lambda_)
        return float(min(self.n_obs, t_lam)) if self.n_obs > 0 else 0.0


def cov_to_corr(S: Sequence[Sequence[float]]) -> List[List[float]]:
    """공분산 → 상관행렬. 0/음수 분산 → 대각 1·비대각 0(fail-soft)."""
    p = len(S)
    d = [math.sqrt(_finite(S[i][i], 0.0)) if _finite(S[i][i], 0.0) > 0 else 0.0 for i in range(p)]
    corr = [[0.0] * p for _ in range(p)]
    for i in range(p):
        corr[i][i] = 1.0
        for j in range(i + 1, p):
            denom = d[i] * d[j]
            r = (_finite(S[i][j], 0.0) / denom) if denom > 0 else 0.0
            r = max(-1.0, min(1.0, r))
            corr[i][j] = r
            corr[j][i] = r
    return corr


# ══════════════════════════════════════════════════════════════════════════════════════════
# 2) Ledoit-Wolf constant-correlation shrinkage (2004) — δ̂ 닫힌형
# ══════════════════════════════════════════════════════════════════════════════════════════
def constant_correlation_target(S: Sequence[Sequence[float]]) -> Tuple[List[List[float]], float]:
    """constant-correlation 타깃 F: f_ii=s_ii, f_ij=r̄·√(s_ii·s_jj). r̄=평균 표본상관. (F, r̄) 반환."""
    p = len(S)
    d = [math.sqrt(_finite(S[i][i], 0.0)) if _finite(S[i][i], 0.0) > 0 else 0.0 for i in range(p)]
    # r̄ = 평균 off-diagonal 표본상관
    rs: List[float] = []
    for i in range(p):
        for j in range(i + 1, p):
            denom = d[i] * d[j]
            if denom > 0:
                rs.append(max(-1.0, min(1.0, _finite(S[i][j], 0.0) / denom)))
    r_bar = (sum(rs) / len(rs)) if rs else 0.0
    F = [[0.0] * p for _ in range(p)]
    for i in range(p):
        F[i][i] = _finite(S[i][i], 0.0)
        for j in range(i + 1, p):
            f = r_bar * d[i] * d[j]
            F[i][j] = f
            F[j][i] = f
    return F, r_bar


def ledoit_wolf_constant_corr(
    X: Sequence[Sequence[float]],
) -> Tuple[List[List[float]], float, float]:
    """Ledoit-Wolf(2004) constant-correlation shrinkage. (Σ̂, δ̂, r̄) 반환.

    Σ̂ = δ̂·F + (1−δ̂)·S. δ̂ = max{0, min{κ̂/T, 1}}, κ̂ = (π̂ − ρ̂)/γ̂.
    X = 관측행렬(T×p, 열=엔진 side-시그널). 4차 모멘트항(π̂·ρ̂·γ̂)이 필요하므로 S 가 아닌 X 를 입력받는다
    (S 만으론 δ̂ 산출 불가 — 정직 표기). T<2 또는 γ̂≈0 → δ̂=0(shrink 불가) 또는 1(타깃 수렴) fail-safe.
    """
    T = len(X)
    if T == 0:
        return [], 1.0, 0.0
    p = len(X[0])
    if p == 0:
        return [], 1.0, 0.0
    # 표본평균 x̄, 편차, 표본공분산 S(=1/T Σ dev dev, LW population form).
    mean = [0.0] * p
    for t in range(T):
        row = X[t]
        for j in range(p):
            mean[j] += _finite(row[j], 0.0)
    mean = [m / T for m in mean]
    dev = [[_finite(X[t][j], 0.0) - mean[j] for j in range(p)] for t in range(T)]
    S = [[0.0] * p for _ in range(p)]
    for t in range(T):
        dt = dev[t]
        for i in range(p):
            di = dt[i]
            Si = S[i]
            for j in range(i, p):
                Si[j] += di * dt[j]
    for i in range(p):
        for j in range(i, p):
            v = S[i][j] / T
            S[i][j] = v
            S[j][i] = v
    if T < 2 or p < 2:
        # shrink 정보 부족 → 타깃(constant-corr)으로 수렴(δ̂=1) = 소표본 자가적응.
        F, r_bar = constant_correlation_target(S)
        return F, 1.0, r_bar
    F, r_bar = constant_correlation_target(S)
    d = [math.sqrt(S[i][i]) if S[i][i] > 0 else 0.0 for i in range(p)]

    # π̂ = ΣΣ π̂_ij, π̂_ij = 1/T Σ_t (dev_ti·dev_tj − S_ij)^2  (표본공분산 점근분산)
    pi_hat = 0.0
    for i in range(p):
        for j in range(p):
            sij = S[i][j]
            acc = 0.0
            for t in range(T):
                acc += (dev[t][i] * dev[t][j] - sij) ** 2
            pi_hat += acc / T
    # γ̂ = ΣΣ (F_ij − S_ij)^2 (타깃-표본 Frobenius 거리)
    gamma_hat = 0.0
    for i in range(p):
        for j in range(p):
            gamma_hat += (F[i][j] - S[i][j]) ** 2
    # ρ̂ = Σ_i π̂_ii + Σ_{i≠j} (r̄/2)(√(s_jj/s_ii)·ϑ_ii,ij + √(s_ii/s_jj)·ϑ_jj,ij)
    rho_hat = 0.0
    for i in range(p):
        acc = 0.0
        for t in range(T):
            acc += (dev[t][i] * dev[t][i] - S[i][i]) ** 2
        rho_hat += acc / T  # π̂_ii(대각 기여)
    for i in range(p):
        for j in range(p):
            if i == j or d[i] <= 0 or d[j] <= 0:
                continue
            sij = S[i][j]
            th_ii = 0.0
            th_jj = 0.0
            for t in range(T):
                dij = dev[t][i] * dev[t][j] - sij
                th_ii += (dev[t][i] * dev[t][i] - S[i][i]) * dij
                th_jj += (dev[t][j] * dev[t][j] - S[j][j]) * dij
            th_ii /= T
            th_jj /= T
            rho_hat += (r_bar / 2.0) * (math.sqrt(S[j][j] / S[i][i]) * th_ii
                                       + math.sqrt(S[i][i] / S[j][j]) * th_jj)

    if gamma_hat <= 0.0:
        # 타깃=표본(이미 constant-corr) → shrink 불필요.
        return [row[:] for row in S], 0.0, r_bar
    kappa = (pi_hat - rho_hat) / gamma_hat
    delta = max(0.0, min(kappa / T, 1.0))
    Sigma = [[delta * F[i][j] + (1.0 - delta) * S[i][j] for j in range(p)] for i in range(p)]
    return Sigma, delta, r_bar


# ══════════════════════════════════════════════════════════════════════════════════════════
# 3) effective_breadth — 동시발화 후보군의 상관 할인 N_eff
# ══════════════════════════════════════════════════════════════════════════════════════════
def _rho_lookup(corr: Any, a: str, b: str) -> Optional[float]:
    """corr 제공자(callable | dict{(a,b):r} | dict{"a+b":r})에서 페어 상관 조회. 미측정 → None."""
    if corr is None:
        return None
    if callable(corr):
        try:
            v = corr(a, b)
        except Exception:  # noqa: BLE001 — 조회 실패는 미측정 취급
            return None
        return None if v is None else _finite(v, 0.0)
    if isinstance(corr, dict):
        for key in ((a, b), (b, a), f"{a}+{b}", f"{b}+{a}"):
            if key in corr:
                v = corr[key]
                return None if v is None else _finite(v, 0.0)
    return None


def average_pairwise_corr(
    corr: Any, engines: Sequence[str], *, rho_prior: Optional[float] = None
) -> float:
    """엔진 집합의 평균 페어상관 ρ̄. 미측정 페어는 rho_prior(보수 = 상관 가정) 대입.

    페어가 0개(엔진 ≤1) → 0.0(자명). 전 페어 미측정 → rho_prior(불명 시 부스트 억제).
    """
    prior = _DEFAULT_RHO_PRIOR if rho_prior is None else _finite(rho_prior, _DEFAULT_RHO_PRIOR)
    engs = list(dict.fromkeys(str(e) for e in engines if e))
    n = len(engs)
    if n <= 1:
        return 0.0
    vals: List[float] = []
    for i in range(n):
        for j in range(i + 1, n):
            r = _rho_lookup(corr, engs[i], engs[j])
            vals.append(prior if r is None else r)
    return sum(vals) / len(vals) if vals else prior


def effective_breadth(corr: Any, engines: Sequence[str], *, rho_prior: Optional[float] = None) -> float:
    """동시발화 후보군의 상관 할인 유효 breadth `N_eff = N/(1+(N−1)ρ̄)`.

    corr = 페어상관 제공자(callable/dict). engines = 동의 엔진 목록. ρ̄=average_pairwise_corr →
    br_eff(재사용, PSD 하한 클램프·[1,N] 보장). N≤1 → N(자명).
    """
    engs = list(dict.fromkeys(str(e) for e in engines if e))
    n = len(engs)
    if n <= 1:
        return float(max(0, n))
    rho_bar = average_pairwise_corr(corr, engs, rho_prior=rho_prior)
    return br_eff(n, rho_bar)


# ══════════════════════════════════════════════════════════════════════════════════════════
# 4) consensus_size_mult — 합의 = 연속 사이즈 배수 (하드게이트 금지)
# ══════════════════════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class ConsensusSizeResult:
    """합의 사이즈 배수 산출 결과(관측·저널용)."""
    size_mult: float
    k_agree: int
    k_disagree: int
    rho_bar_agree: float
    rho_bar_disagree: float
    n_eff_agree: float
    n_eff_disagree: float
    net_eff: float
    engines_agree: Tuple[str, ...] = field(default_factory=tuple)
    engines_disagree: Tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {
            "consensus_size_mult": round(self.size_mult, 4),
            "consensus_k_agree": self.k_agree,
            "consensus_k_disagree": self.k_disagree,
            "consensus_rho_bar_agree": round(self.rho_bar_agree, 4),
            "consensus_n_eff_agree": round(self.n_eff_agree, 4),
            "consensus_n_eff_disagree": round(self.n_eff_disagree, 4),
            "consensus_net_eff": round(self.net_eff, 4),
        }


def _mult_bounds() -> Tuple[float, float, float, float]:
    """(MIN, MAX, SCALE, RHO_PRIOR) env 해석. MAX<1<MIN 방지(clamp)."""
    lo = _env_float("CRYPTO_MIXING_CONSENSUS_MULT_MIN", _DEFAULT_MULT_MIN)
    hi = _env_float("CRYPTO_MIXING_CONSENSUS_MULT_MAX", _DEFAULT_MULT_MAX)
    scale = _env_float("CRYPTO_MIXING_CONSENSUS_SCALE", _DEFAULT_SCALE)
    rho_prior = _env_float("CRYPTO_MIXING_RHO_PRIOR", _DEFAULT_RHO_PRIOR)
    lo = max(0.01, min(1.0, lo))          # 0 금지·1 이하
    if hi < 1.0:                          # MAX<1 오설정 → 1.0 무음 승격이던 것을 1회 경고(W2-S9 S3 관측성)
        global _warned_mult_max_below_one
        if not _warned_mult_max_below_one:
            logger.warning(
                "CRYPTO_MIXING_CONSENSUS_MULT_MAX=%.4f < 1.0 → 1.0 으로 승격(무효). MAX 는 강한 독립합의 "
                "상한이라 <1 은 무의미 — 부스트 억제는 MIN(현재 %.4f) 노브로. env 재보정 오설정 점검.",
                hi, lo)
            _warned_mult_max_below_one = True
    hi = max(1.0, hi)                     # 1 이상
    scale = scale if scale > 1e-9 else _DEFAULT_SCALE
    rho_prior = max(0.0, min(1.0, rho_prior))
    return lo, hi, scale, rho_prior


def consensus_rho_prior() -> float:
    """미측정 페어 상관 prior (env CRYPTO_MIXING_RHO_PRIOR 해석 — `consensus_size_mult` 와 동일 SSOT).

    `effective_breadth`/`average_pairwise_corr` 의 rho_prior 인자로 넘겨 **사이징(consensus)·발화
    (RangeBundle α 할인) 두 소비자가 같은 prior** 를 쓰게 한다(이원화 방지 — 운영자가 env 로 prior 를
    재보정하면 양쪽 채널에 동시 반영). W2-S9 S2: RangeBundle 이 이 값 없이 모듈 상수 0.8 로 폴백하던
    config-fork 봉합.
    """
    return _mult_bounds()[3]


def clamp_consensus_mult(v: Any, default: float = 1.0) -> float:
    """소비 seam 방어(W2-S5 S2): carry 된 consensus 배수를 [MIN, MAX] 로 재클램프.

    누락/0/음수/비숫자/NaN/inf → default(중립 1.0). 유효값은 `_mult_bounds()`(env SSOT)의 [MIN, MAX]
    로 클램프 — 디스크 rec 손상·env drift 로 mixing 산출 밖 값이 들어와도 유계 보장(소비부 이원화 방지).
    """
    lo, hi, _, _ = _mult_bounds()
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f) or f <= 0.0:
        return default
    return max(lo, min(hi, f))


def consensus_size_mult(
    candidates: Sequence[Any],
    chosen: Any,
    *,
    corr_lookup: Any = None,
) -> ConsensusSizeResult:
    """같은 심볼·side 동의 엔진 수 K + 그들의 ρ̄ → **연속** 사이즈 배수(하드게이트 금지).

    - 동의(agree) = chosen 과 같은 심볼·같은 side 로 발화한 엔진(chosen 자신 포함).
    - 비동의(disagree) = 같은 심볼·반대 side.
    - N_eff_agree = effective_breadth(동의) (상관 낮을수록 ↑), N_eff_disagree = effective_breadth(비동의).
    - net = N_eff_agree − N_eff_disagree. baseline(단독 발화·비동의 0) → net=1 → 배수 1.0(중립).
    - 배수 = 1 + (MAX−1)·tanh((net−1)/SCALE)  (net≥1) / 1 − (1−MIN)·tanh((1−net)/SCALE)  (net<1).
      연속·단조·유계·baseline 1.0·0 금지(MIN>0). 상관 불명 → 보수 prior(부스트 억제).

    corr_lookup = 페어상관 제공자(callable/dict, side_corr). None → 전부 prior(≈중립).
    """
    lo, hi, scale, rho_prior = _mult_bounds()
    cs = _side_sign(getattr(chosen, "side", None))
    sym = str(getattr(chosen, "symbol", "") or "")
    chosen_eng = str(getattr(chosen, "engine_name", "") or getattr(chosen, "source_engine", "") or "")

    agree: List[str] = []
    disagree: List[str] = []
    for c in candidates or []:
        c_sym = str(getattr(c, "symbol", "") or "")
        if sym and c_sym and c_sym != sym:
            continue
        eng = str(getattr(c, "engine_name", "") or getattr(c, "source_engine", "") or "")
        if not eng:
            continue
        sgn = _side_sign(getattr(c, "side", None))
        if sgn == 0 or cs == 0:
            continue
        if sgn == cs:
            agree.append(eng)
        else:
            disagree.append(eng)
    # chosen 엔진은 항상 동의 집합에 포함(candidates 누락 방어).
    if chosen_eng:
        agree.append(chosen_eng)
    agree_u = list(dict.fromkeys(agree))
    disagree_u = list(dict.fromkeys(e for e in disagree if e not in agree_u))

    if not agree_u:
        # S3(W2-S5): chosen·후보 모두 engine_name 부재(미태깅) → 동의 집합 공집합. 합의 판정 불가라
        # 부당한 <1.0 페널티(net=−n_eff_d)를 주지 않고 중립 1.0 반환(baseline 과 동일).
        return ConsensusSizeResult(
            size_mult=1.0, k_agree=0, k_disagree=len(disagree_u),
            rho_bar_agree=0.0, rho_bar_disagree=0.0,
            n_eff_agree=0.0, n_eff_disagree=0.0, net_eff=1.0,
            engines_agree=(), engines_disagree=tuple(disagree_u),
        )

    n_eff_a = effective_breadth(corr_lookup, agree_u, rho_prior=rho_prior)
    n_eff_d = effective_breadth(corr_lookup, disagree_u, rho_prior=rho_prior)
    rho_a = average_pairwise_corr(corr_lookup, agree_u, rho_prior=rho_prior) if len(agree_u) > 1 else 0.0
    rho_d = average_pairwise_corr(corr_lookup, disagree_u, rho_prior=rho_prior) if len(disagree_u) > 1 else 0.0

    net = n_eff_a - n_eff_d
    x = net - 1.0
    if x >= 0.0:
        mult = 1.0 + (hi - 1.0) * math.tanh(x / scale)
    else:
        mult = 1.0 - (1.0 - lo) * math.tanh(-x / scale)
    mult = max(lo, min(hi, mult))

    return ConsensusSizeResult(
        size_mult=mult,
        k_agree=len(agree_u),
        k_disagree=len(disagree_u),
        rho_bar_agree=rho_a,
        rho_bar_disagree=rho_d,
        n_eff_agree=n_eff_a,
        n_eff_disagree=n_eff_d,
        net_eff=net,
        engines_agree=tuple(agree_u),
        engines_disagree=tuple(disagree_u),
    )


# ══════════════════════════════════════════════════════════════════════════════════════════
# 런타임 corr 제공자 — 기존 engine_corr_map.json side_corr 로더(캐시)
# ══════════════════════════════════════════════════════════════════════════════════════════
_MAP_LOCK = threading.Lock()
_MAP_CACHE: Dict[str, Any] = {"path": None, "loaded_at": 0.0, "pairs": {}}


def _corr_map_path() -> Path:
    raw = (os.getenv("CRYPTO_MIXING_CORR_MAP_PATH", "") or "").strip() or _DEFAULT_CORR_MAP
    p = Path(raw)
    if not p.is_absolute():
        p = Path(__file__).resolve().parents[2] / raw
    return p


def load_corr_lookup(path: Optional[str] = None) -> Callable[[str, str], Optional[float]]:
    """engine_corr_map.json → 페어 side_corr 조회 callable(캐시, TTL). 파일 없음 → 항상 None(prior fallback).

    빌더 산출 SSOT(scripts/analysis/build_engine_corr_map.py)의 `pairs[*].side_corr`(조건부 방향상관 =
    N_eff 올바른 입력). 캐시는 TTL(초) 로만 갱신(mtime 미검사 — 재빌드 반영은 최대 TTL 지연). low_confidence
    페어(cofire<min)는 조회 제외(불안정).
    """
    p = Path(path) if path else _corr_map_path()
    ttl = _env_float("CRYPTO_MIXING_CORR_MAP_TTL_SEC", _DEFAULT_MAP_TTL_SEC)
    now = time.time()
    with _MAP_LOCK:
        cached_ok = (
            _MAP_CACHE.get("path") == str(p)
            and (now - float(_MAP_CACHE.get("loaded_at") or 0.0)) < ttl
        )
        if not cached_ok:
            pairs: Dict[str, float] = {}
            try:
                if p.exists():
                    data = json.loads(p.read_text(encoding="utf-8"))
                    for key, meta in (data.get("pairs") or {}).items():
                        if not isinstance(meta, dict) or meta.get("low_confidence"):
                            continue
                        sc = meta.get("side_corr")
                        if sc is None:
                            continue
                        a = str(meta.get("a") or "")
                        b = str(meta.get("b") or "")
                        val = _finite(sc, 0.0)
                        if a and b:
                            pairs[f"{a}+{b}"] = val
                            pairs[f"{b}+{a}"] = val
            except Exception:  # noqa: BLE001 — 손상/부재 맵은 빈 lookup(fail-safe prior)
                pairs = {}
            _MAP_CACHE.update({"path": str(p), "loaded_at": now, "pairs": pairs})
        pairs_snapshot: Dict[str, float] = dict(_MAP_CACHE.get("pairs") or {})

    def _lookup(a: str, b: str) -> Optional[float]:
        return pairs_snapshot.get(f"{a}+{b}")

    return _lookup


__all__ = [
    "OnlineCorrEstimator",
    "cov_to_corr",
    "constant_correlation_target",
    "ledoit_wolf_constant_corr",
    "effective_breadth",
    "average_pairwise_corr",
    "consensus_size_mult",
    "ConsensusSizeResult",
    "clamp_consensus_mult",
    "load_corr_lookup",
]
