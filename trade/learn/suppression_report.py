"""trade/learn/suppression_report.py — 엔진 억제 판정 리포트 (Wave 4 L-G, 2026-07-12).

**READ-ONLY 판정 리포트 — 어떤 라이브 경로도 이 판정을 소비하지 않는다.** suppression 자동 OFF
배선은 페이퍼 성적 축적 후 별도 판정(flow_V2/07_learn/plan.md L-G). 이 모듈은 다중검정 보정을
적용한 *증거*만 산출하며, engine_lifecycle 상태를 바꾸지 않는다(engine_health_report.py --apply
와 달리 --apply 경로 자체가 없다).

다중검정 렌즈(research §C-3, 상보 — 대체 아님):
  ① **DSR 근사(1차)**: 엔진별 per-trade Sharpe(net-R 기반) 를 "시도 수 N 하에서 순수 노이즈가
     만들어내는 기대 최대 Sharpe" SR0 와 비교. SR0 = √V·[(1−γE)·Z⁻¹(1−1/N)+γE·Z⁻¹(1−1/(N·e))]
     (Bailey & López de Prado). γE=0.5772(Euler-Mascheroni), V=시도간 Sharpe 분산, N=유효 시도 수
     (trials_ledger 명시+암묵, ρ̂ 상관맵 있으면 유효 N 할인). dsr_stat = SR_engine − SR0 < 0 이면
     "노이즈 문턱조차 못 넘음".
  ② **FDR(BH) 상보(2차)**: 엔진별 단측 t 검정(H1: 평균 net-R < 0)의 p-value 에 Benjamini-Hochberg
     적용 → "유의하게 손실 중" 집합. DSR 이 시도수 흡수 연속감액이라면 BH 는 다양화 검정력.

판정 3분류 + 표본부족:
  - **insufficient**(표본 부족): n < min_n — 판정 보류(별도 라벨).
  - **suppress 후보**: n≥min_n ∧ dsr_stat<0 ∧ BH 유의 음성 — DSR·FDR 둘 다 손실 확증.
  - **watch**: n≥min_n ∧ (평균<0 ∨ dsr_stat<0) — 한 렌즈만 음성.
  - **keep**: 그 외.

⚠️ 정직 lock(리포트 출력에 포함):
  - **소표본 경고**: n 30~300 구간 최적 다중검정법 실증은 문헌 부재(research §C-3) — 임계는 margin
    넉넉히, 판정은 참고 증거.
  - **DSR 근사 한계**: annualization 안 함(per-trade R 단위 Sharpe) · skew/kurtosis 보정 미적용
    (정규 근사) · V 는 소수 엔진 dispersion 추정이라 노이즈.
  - **N 하한 성격**: explicit N = 로스터 하한(과소평가) · implicit 배수 = HLZ prior · ρ̂ 할인은
    corr map 존재 시에만(없으면 raw N, 명시).

net-R SSOT = build_learning_positions(r_multiple_net) — engine_health.py 와 동일 keying
(source_engine or signal). 라이브 상태 무변경(read-only).
"""
from __future__ import annotations

import math
import os
from collections import defaultdict
from typing import Callable, Dict, List, Optional

from config.settings import Settings  # 경로 SSOT
from trade.learn.ci_stats import norm_ppf  # 표준정규 역CDF 재사용(중복 방지)

_EULER_GAMMA = 0.5772156649015329  # γE (Euler-Mascheroni) — DSR 기대최대 Sharpe 상수


# ─────────────────────────────────────────────────────────────────────────────
# Student-t CDF (단측 t 검정용) — math-only 정규화 불완전베타(scipy 미의존, 코드베이스 관례)
# ─────────────────────────────────────────────────────────────────────────────
def _betacf(a: float, b: float, x: float) -> float:
    """정규화 불완전베타 연분수(Numerical Recipes betacf). Lentz 알고리즘."""
    MAXIT = 300
    EPS = 3.0e-14
    FPMIN = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """정규화 불완전베타 I_x(a,b) ∈ [0,1]."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    bt = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_cdf(t: float, df: float) -> float:
    """Student-t 누적분포 P(T≤t), 자유도 df>0. df→∞ 이면 정규로 수렴."""
    if df <= 0:
        return float("nan")
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)  # = P(T ≤ -|t|)
    return 1.0 - tail if t > 0 else tail


# ─────────────────────────────────────────────────────────────────────────────
# 파라미터 (env — 소비 없음, 리포트 임계)
# ─────────────────────────────────────────────────────────────────────────────
def _min_n() -> int:
    """판정 신뢰 최소 표본. env ``CRYPTO_SUPPRESSION_MIN_N`` 기본 30(research §C-3 소표본 하단).

    n<min_n = insufficient(판정 보류). engine_health(min_n=20)보다 보수적(다중검정 감액 반영)."""
    raw = os.getenv("CRYPTO_SUPPRESSION_MIN_N")
    if raw is None or raw == "":
        return 30
    try:
        v = int(float(raw))
        return v if v >= 2 else 30
    except (TypeError, ValueError):
        return 30


def _alpha() -> float:
    """FDR(BH) 유의수준. env ``CRYPTO_SUPPRESSION_FDR_ALPHA`` 기본 0.05."""
    raw = os.getenv("CRYPTO_SUPPRESSION_FDR_ALPHA")
    if raw is None or raw == "":
        return 0.05
    try:
        v = float(raw)
        return v if 0.0 < v < 1.0 else 0.05
    except (TypeError, ValueError):
        return 0.05


# ─────────────────────────────────────────────────────────────────────────────
# 통계 헬퍼
# ─────────────────────────────────────────────────────────────────────────────
def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _sample_std(xs: List[float]) -> Optional[float]:
    """표본표준편차(n-1). n<2 → None."""
    n = len(xs)
    if n < 2:
        return None
    m = _mean(xs)
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return math.sqrt(var)


def _per_trade_sharpe(xs: List[float]) -> Optional[float]:
    """per-trade Sharpe = mean/std (annualize 안 함). std=0/None → None."""
    sd = _sample_std(xs)
    if sd is None or sd <= 0:
        return None
    return _mean(xs) / sd


def _one_sided_t_pvalue_neg(xs: List[float]) -> Optional[float]:
    """단측 t 검정 p-value, H1: 평균<0. 손실 엔진일수록 작다. n<2/std=0 → None."""
    n = len(xs)
    sd = _sample_std(xs)
    if sd is None or sd <= 0:
        return None
    se = sd / math.sqrt(n)
    t = _mean(xs) / se
    return student_t_cdf(t, n - 1)  # 좌측꼬리 = P(평균<0 방향)


def _expected_max_sharpe_h0(sr_variance: float, n_trials: float) -> Optional[float]:
    """H0(무스킬) 하 기대 최대 Sharpe SR0(Bailey & LdP 해석적 근사).

    SR0 = √V·[(1−γE)·Z⁻¹(1−1/N) + γE·Z⁻¹(1−1/(N·e))]. N<2 또는 V<=0 → None."""
    if n_trials < 2 or sr_variance <= 0:
        return None
    inv1 = norm_ppf(1.0 - 1.0 / n_trials)
    inv2 = norm_ppf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(sr_variance) * ((1.0 - _EULER_GAMMA) * inv1 + _EULER_GAMMA * inv2)


def bh_significant(pvals: Dict[str, float], alpha: float) -> Dict[str, bool]:
    """Benjamini-Hochberg: p 오름차순, 최대 k s.t. p_(k) ≤ (k/m)·alpha → k 이하 전부 유의."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    sig = {k: False for k in pvals}
    if m == 0:
        return sig
    kmax = 0
    for i, (_k, p) in enumerate(items, start=1):
        if p <= (i / m) * alpha:
            kmax = i
    for i, (k, _p) in enumerate(items, start=1):
        if i <= kmax:
            sig[k] = True
    return sig


# ─────────────────────────────────────────────────────────────────────────────
# 유효 시도 수 N (trials_ledger + ρ̂ 상관 할인)
# ─────────────────────────────────────────────────────────────────────────────
def _effective_trial_count(
    engines: List[str],
    trials_path=None,
    corr_lookup: Optional[Callable[[str, str], Optional[float]]] = None,
) -> Dict[str, object]:
    """유효 시도 수 = trials_ledger(명시+암묵) 에 ρ̂ 상관 할인(corr map 존재 시).

    할인율 f = effective_breadth(engines)/N_engines ∈ (0,1] — 상관 엔진군은 독립 시도 수가 줄어든다
    (research §C-3). corr map 부재 → raw with_implicit(f=None, 명시). 반환 = 표기용 dict."""
    from trade.learn import trials_ledger
    trials_ledger.seed_if_missing(trials_path)
    counts = dict(trials_ledger.trial_counts(trials_path))
    with_implicit = float(counts["with_implicit"])

    corr_present = False
    discount = None
    if corr_lookup is None:
        try:
            from trade.strategy.mixing import _corr_map_path, load_corr_lookup
            if _corr_map_path().exists():
                corr_lookup = load_corr_lookup()
                corr_present = True
        except ImportError:
            corr_lookup = None
    else:
        corr_present = True

    n_eff = with_implicit
    if corr_present and corr_lookup is not None and len(engines) >= 2:
        try:
            from trade.strategy.mixing import effective_breadth
            br = effective_breadth(corr_lookup, engines)
            f = br / len(engines) if engines else 1.0
            f = min(1.0, max(0.0, f))
            discount = round(f, 4)
            n_eff = with_implicit * f
        except ImportError:
            pass

    counts["corr_map_present"] = corr_present
    counts["rho_discount_factor"] = discount
    counts["effective"] = max(2, int(round(n_eff)))  # DSR N≥2
    return counts


# ─────────────────────────────────────────────────────────────────────────────
# net-R 코호트 로드 (engine_health 와 동일 SSOT·keying)
# ─────────────────────────────────────────────────────────────────────────────
def _load_by_engine(venue: str, trades: Optional[List[dict]]) -> Dict[str, List[float]]:
    """엔진 논리명 → net-R 리스트. keying = source_engine or signal(engine_health.py 동형)."""
    from trade.learn.position_reconstructor import build_learning_positions
    if trades is None:
        from trade.learn.trade_log_reader import load_raw_trades
        trades = load_raw_trades(Settings.trade_log_path)
    if not trades:
        return {}
    positions = build_learning_positions(trades, venue=venue, apply_fill_guard=True)
    by_engine: Dict[str, List[float]] = defaultdict(list)
    for pos in positions:
        nr = getattr(pos, "r_multiple_net", None)
        eng = str(getattr(pos, "source_engine", "") or getattr(pos, "signal", "") or "")
        if eng and nr is not None and math.isfinite(nr):
            by_engine[eng].append(float(nr))
    return by_engine


_CAVEATS = [
    "소표본 경고: n 30~300 구간 최적 다중검정법 실증은 문헌 부재(research §C-3). 임계 margin 넉넉히 — 참고 증거.",
    "DSR 근사 한계: annualization 안 함(per-trade R 단위 Sharpe), skew/kurtosis 보정 미적용(정규 근사), V=소수 엔진 dispersion 추정(노이즈).",
    "N 하한 성격: explicit N=로스터 하한(과소평가), implicit 배수=HLZ prior(튜닝값 아님), ρ̂ 할인은 corr map 존재 시에만.",
    "READ-ONLY: 라이브 소비 0 — 어떤 경로도 이 판정으로 엔진을 자동 OFF 하지 않는다(페이퍼 성적 축적 후 별도 판정).",
    "BH family: n>=min_n(판정 대상) 엔진의 p-value 만 FDR family 에 포함 — insufficient 소표본은 m/kmax 왜곡 방지 위해 제외.",
]


def build_suppression_report(
    venue: str = "paper",
    *,
    trades: Optional[List[dict]] = None,
    trials_path=None,
    corr_lookup: Optional[Callable[[str, str], Optional[float]]] = None,
    min_n: Optional[int] = None,
    alpha: Optional[float] = None,
) -> dict:
    """엔진별 억제 판정 리포트(DSR 1차 + FDR 상보). read-only — 라이브 무변경.

    반환 dict: n_trials·sr0_null_max·sr_cross_trial_var·alpha·min_n·engines{eng:{...}}·caveats.
    engines[eng] = {n, net_r_sum, net_r_mean, sharpe, dsr_stat, p_value_neg, bh_significant_neg,
    classification}. 데이터 없으면 engines={}."""
    mn = _min_n() if min_n is None else int(min_n)
    a = _alpha() if alpha is None else float(alpha)
    by_engine = _load_by_engine(venue, trades)

    # per-engine Sharpe·p-value
    sharpe: Dict[str, Optional[float]] = {}
    pvals: Dict[str, float] = {}
    for eng, nrs in by_engine.items():
        sr = _per_trade_sharpe(nrs)
        sharpe[eng] = sr
        p = _one_sided_t_pvalue_neg(nrs)
        if p is not None:
            pvals[eng] = p

    # V = 시도간 Sharpe 분산(계산 가능 엔진의 dispersion) → SR0
    sr_values = [s for s in sharpe.values() if s is not None]
    sr_var = _sample_std(sr_values)
    sr_var = (sr_var ** 2) if sr_var is not None else None

    counts = _effective_trial_count(list(by_engine.keys()), trials_path, corr_lookup)
    n_eff = float(counts["effective"])
    sr0 = _expected_max_sharpe_h0(sr_var, n_eff) if sr_var is not None else None

    # BH FDR family = 판정 대상(n>=min_n) 엔진의 p-value 만 포함(2026-07-12 deep-review
    # suppression-bh-family-includes-insufficient). insufficient(n<min_n) 엔진은 분류에서 보류되므로
    # (:332) 그 p-value 를 family 에 넣으면 m/kmax 를 왜곡해 정상 표본 엔진의 bh_significant_neg 판정을
    # 양방향으로 뒤집을 수 있다. 정직화: 판정 못 쓰는 소표본은 family 에서 제외. (p_value_neg 표시는 전 엔진 유지.)
    bh_family = {eng: p for eng, p in pvals.items() if len(by_engine.get(eng, [])) >= mn}
    bh_sig = bh_significant(bh_family, a)

    engines_out: Dict[str, dict] = {}
    for eng, nrs in by_engine.items():
        n = len(nrs)
        s = sum(nrs)
        mean = s / n if n else 0.0
        sr = sharpe.get(eng)
        dsr_stat = (round(sr - sr0, 4) if (sr is not None and sr0 is not None) else None)
        p = pvals.get(eng)
        # BH 유의 음성 = BH 통과 ∧ 손실 방향(평균<0)
        bh_neg = bool(bh_sig.get(eng)) and mean < 0

        if n < mn:
            cls = "insufficient"
        elif dsr_stat is not None and dsr_stat < 0 and bh_neg:
            cls = "suppress"
        elif mean < 0 or (dsr_stat is not None and dsr_stat < 0):
            cls = "watch"
        else:
            cls = "keep"

        engines_out[eng] = {
            "n": n,
            "net_r_sum": round(s, 3),
            "net_r_mean": round(mean, 4),
            "sharpe": (round(sr, 4) if sr is not None else None),
            "dsr_stat": dsr_stat,
            "p_value_neg": (round(p, 5) if p is not None else None),
            "bh_significant_neg": bh_neg,
            "classification": cls,
        }

    return {
        "venue": venue,
        "n_trials": counts,
        "sr_cross_trial_var": (round(sr_var, 6) if sr_var is not None else None),
        "sr0_null_max": (round(sr0, 4) if sr0 is not None else None),
        "alpha": a,
        "min_n": mn,
        "engines": engines_out,
        "caveats": list(_CAVEATS),
    }


def suppression_candidates(venue: str = "paper", **kw) -> List[str]:
    """classification=='suppress' 엔진(net-R sum 오름차순 = 출혈 큰 순). **판정 증거 — 자동 OFF 아님.**"""
    rep = build_suppression_report(venue, **kw)
    cands = [
        (e, h) for e, h in rep["engines"].items()
        if h["classification"] == "suppress"
    ]
    cands.sort(key=lambda x: x[1]["net_r_sum"])
    return [e for e, _ in cands]
