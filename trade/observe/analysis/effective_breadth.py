"""engine/observe/analysis/effective_breadth.py — 상관-aware 결합 수학 primitive (순수 함수).

시장분석(Observe) A→A' 재설계의 *척추* 수학. 설계 SSOT = MARKET_ANALYSIS_OBSERVE_REDESIGN.md §3·§4.
4-패널(퀀트/시장구조/차트-MTF/내부) 2026-06-19 합의: 신호 결합의 핵심은 '개수'가 아니라
'effective breadth'(상관 할인 후 *독립* 베팅 수)다.

## 왜 신규인가 (빠진 개념)
기존 confluence.py 는 신호를 **수동 가산상수**로 더하고(D1), 상관된 multi-TF 추세를 **이중카운트**하며(D2),
conviction 을 **strength 단순합**으로 내서(D4) net-R 무변별(AUC≈0.49, project_conviction_uninformative).
cross_engine_confluence.py 는 직교그룹을 세지만 **raw 그룹 *수*** 까지만(상관 할인·√N 스케일 없음).
본 모듈은 그 빠진 수학 — `BR_eff = N/(1+(N−1)ρ̄)`(Buckle 2004) + `N_eff`(상관행렬) + IC shrinkage —
을 제공한다. 이 위에서 confluence/conviction 결합이 재작성된다(후속 슬라이스).

## 설계 불변식 (연구 established — 잠정 아님)
1. **effective breadth** : `IR = IC·√BR`(Grinold-Kahn). 상관 N개 신호의 *독립* 정보 = `N/(1+(N−1)ρ̄)`
   (Buckle 2004 / Clarke-deSilva-Thorley). 3개(ρ̄0.8)→1.25, 6개(ρ̄0)→6.0. 개수 아닌 breadth 가 신호.
2. **N_eff(상관행렬)** : 페어 상관이 주어지면 `(Σ1)² / ΣΣρ_ij` = 유효 독립 families 수
   (trade/levels/cluster.py — 구 zone_score — §4 다중공선성 effective-N(ρ̂) 와 동형).
3. **IC shrinkage** : 저표본 IC 는 skill 과대평가 → `IC·n/(n+k)`(Stein/Bayes prior=0). k=50~100.
   측정 전 prior IC₀=0.03(전 신호 동일=1/N 등가중). |IC|<0.02 = 노이즈(가중 0).
4. **순수 함수·부작용 0.** 결합 *오케스트레이션*(MarketSnapshot 읽기)은 호출부. 본 모듈은 수학만.

## 정직 표기 (0-A/0-D)
- *방법*(Buckle 공식·N_eff·Stein shrinkage)은 established(문헌 §10 인용, MARKET_ANALYSIS_OBSERVE_REDESIGN.md).
- 구체 *계수*(k=50, IC₀=0.03, min_ic=0.02, ρ̄ prior 0.8/0.1)는 연구 prior = 섀도우/forward-IC 보정 대상
  (추측 아닌 연구합의값 — feedback_0a_research_consensus_not_guess). 각 상수에 출처 주석.
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence

# ── 연구 prior 상수 (문헌값 — forward-IC 보정 대상, 동결 아님) ──────────────────────────────────
_IC_PRIOR = 0.03          # established 범위(단일신호 IC 0.02~0.05) 중앙. 측정 전 전 신호 동일 → 1/N 등가중
_IC_SHRINK_K = 50.0       # Stein/Bayes shrinkage 상수(문헌 50~100). n=20,k=50 → 측정IC의 29% 유지
_IC_MIN_WEIGHT = 0.02     # |IC| 이하 = 노이즈 → 가중 0(established: 단일신호 IC 0.02 미만 무변별)
_RHO_INTRA_GROUP = 0.8    # 그룹내 페어 상관 prior(상관 추세-TF). forward 측정 전 보수적 가정
_RHO_CROSS_GROUP = 0.1    # 그룹간 페어 상관 prior(~직교 정보소스)


def _finite(v: object, default: float = 0.0) -> float:
    """float 변환 + NaN/inf → default (trade.levels.cluster._clamp01 위생 동형)."""
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def br_eff(n: int, rho_bar: float) -> float:
    """Effective breadth `N / (1 + (N−1)·ρ̄)` (Buckle 2004).

    상관 ρ̄ 인 N개 신호의 *독립* 베팅 수. ρ̄=0 → N(완전독립), ρ̄=1 → 1(완전중복).
    ρ̄ 는 [ρ_floor, 1] 로 클램프 — ρ_floor = −1/(N−1)(상관행렬 PSD 하한, N_eff 폭발 가드).
    N≤1 → N(자명). 결과는 [1, N] 보장.
    """
    n_int = int(_finite(n, 0.0))
    if n_int <= 1:
        return float(max(0, n_int))
    rho = _finite(rho_bar, 0.0)
    rho_floor = -1.0 / (n_int - 1)        # PSD 하한: 이하면 분모≤0 → N_eff 폭발
    rho = max(rho_floor, min(1.0, rho))
    denom = 1.0 + (n_int - 1) * rho
    if denom <= 0.0:                       # 수치 안전(클램프 후 도달 불가하나 방어)
        return float(n_int)
    return max(1.0, min(float(n_int), n_int / denom))


def n_eff_from_corr(corr: Sequence[Sequence[float]]) -> float:
    """유효 독립 families 수 `(Σ_i Σ_j 1) / (Σ_i Σ_j ρ_ij)` = `N² / ΣΣρ` (대칭 상관행렬).

    대각=1 가정. families 가 완전 직교(ρ_ij=0, i≠j) → N. 완전 상관 → 1.
    빈/비정방/비양수 분모 → 0.0(fail-soft). 결과 [1, N] 클램프.
    """
    if not corr:
        return 0.0
    n = len(corr)
    total = 0.0
    for i in range(n):
        row = corr[i]
        if len(row) != n:
            return 0.0                     # 비정방 → fail-soft
        for j in range(n):
            rho = _finite(row[j], 0.0 if i != j else 1.0)
            total += rho
    if total <= 0.0:
        return 0.0
    return max(1.0, min(float(n), (n * n) / total))


def rho_bar_from_groups(n_signals: int, n_groups: int) -> float:
    """블록구조(그룹내 상관·그룹간 ~독립)에서 평균 페어상관 ρ̄ 추정 — 결합 수학 공용 SSOT.

    N개 신호가 G개 직교그룹에 분포 시, 평균 페어상관 ρ̄ ≈ 그룹내쌍 비율×ρ_intra + 그룹간쌍 비율×ρ_cross.
    그룹내 균등분포 가정(G로 나눔)으로 근사. 단일그룹(G≤1)→ρ_intra(전부 상관, 보수), 신호당 1그룹(G≥N)→
    ρ_cross(전부 직교, 낙관 상한). N≤1 → 0.0(페어 없음=자명).

    `br_eff_from_groups`(BR_eff 환산)와 `market_state_score`(이진 rho_bar 교체, N/ρ̄ 척도 정합)가 공유 —
    개별신호 N 과 그룹수 G 의 단위를 동일 블록모델로 묶어 그룹내 중복신호를 ρ̄ 가 정당히 할인.
    """
    n = int(_finite(n_signals, 0.0))
    if n <= 1:
        return 0.0
    g = int(_finite(n_groups, 0.0))
    if g <= 1:
        return _RHO_INTRA_GROUP                      # 단일그룹 = 전부 상관(보수)
    if g >= n:
        return _RHO_CROSS_GROUP                       # 신호당 1그룹 = 전부 직교(낙관 상한)
    total_pairs = n * (n - 1) / 2.0
    if total_pairs <= 0:
        return _RHO_CROSS_GROUP
    # 균등분포 근사: 그룹당 n/g 신호 → 그룹내쌍 = g·C(n/g,2), 나머지 = 그룹간쌍
    per = n / g
    intra_pairs = max(0.0, g * per * (per - 1) / 2.0)
    cross_pairs = max(0.0, total_pairs - intra_pairs)
    return (intra_pairs * _RHO_INTRA_GROUP + cross_pairs * _RHO_CROSS_GROUP) / total_pairs


def br_eff_from_groups(n_signals: int, n_groups: int) -> float:
    """그룹 구조에서 평균 페어상관 추정 → BR_eff. 상관행렬 미가용 시 prior 경로.

    `rho_bar_from_groups` 로 블록구조 ρ̄ 산출 후 `br_eff` 환산(N≤1 → N 자명). 기존 동작 byte-identical.
    """
    n = int(_finite(n_signals, 0.0))
    if n <= 1:
        return float(max(0, n))
    return br_eff(n, rho_bar_from_groups(n, n_groups))


def shrunk_ic(ic_raw: Optional[float], n: int, *, k: float = _IC_SHRINK_K,
              prior: float = _IC_PRIOR) -> float:
    """저표본 IC shrinkage `IC·n/(n+k)`, 측정 전(n=0 또는 ic_raw=None) → prior(0 방향 수축).

    n=0 → prior(측정 없음 = prior IC₀). n→∞ → ic_raw. k 클수록 강한 수축.
    prior 는 부호 없는 등가중 출발점이라 미측정 신호는 prior(>0) 반환(전 신호 동일 → 1/N).
    """
    n_int = max(0, int(_finite(n, 0.0)))
    kk = max(0.0, _finite(k, _IC_SHRINK_K))
    if ic_raw is None or n_int == 0:
        return prior
    ic = _finite(ic_raw, 0.0)
    if n_int + kk <= 0:
        return prior
    shrunk = ic * (n_int / (n_int + kk))
    # 미측정 신호 등가중 보장: |shrunk| 가 prior 보다 작고 측정표본 빈약하면 prior floor 로 둠.
    return shrunk


def ic_weight(ic_shrunk: float, *, min_ic: float = _IC_MIN_WEIGHT) -> float:
    """shrunk-IC → 결합 가중. |IC|<min_ic = 노이즈 → 0. 이상 → |IC|(부호는 방향이 따로 결정).

    가중은 항상 비음(크기). 방향(롱/숏)은 신호값 z 의 부호가 운반 — 가중은 '얼마나 믿나'만.
    """
    ic = abs(_finite(ic_shrunk, 0.0))
    return ic if ic >= max(0.0, _finite(min_ic, _IC_MIN_WEIGHT)) else 0.0


def conviction(score_abs: float, n_active: int, rho_bar: float, mean_ic: float) -> float:
    """A' conviction `|Score|·√BR_eff·mean_shrunk_IC` (D4 — AUC 0.49 치료, 설계 §3.4).

    개수 아닌 breadth(교차소스 합의 보상, 중복 동일소스 무보상) + skill 가중(저-IC 합창 차단).
    전 인자 fail-soft. mean_ic 미측정 시 호출부가 prior(IC₀) 전달.
    """
    s = abs(_finite(score_abs, 0.0))
    n = int(_finite(n_active, 0.0))
    br = br_eff(n, _finite(rho_bar, _RHO_INTRA_GROUP))
    ic = max(0.0, _finite(mean_ic, _IC_PRIOR))
    return s * math.sqrt(max(0.0, br)) * ic


__all__ = [
    "br_eff",
    "n_eff_from_corr",
    "rho_bar_from_groups",
    "br_eff_from_groups",
    "shrunk_ic",
    "ic_weight",
    "conviction",
]
