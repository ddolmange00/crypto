"""신뢰구간 통계 공용 헬퍼 (Phase 4/5 공유) — t/scipy 없이 표준정규 기반.

epoch_metrics(epoch 비교)·gate_opportunity_cost(게이트 A/B) 등이 공유한다(중복 방지).
- norm_ppf: Acklam 표준정규 역CDF.
- ci_z_bonferroni: K개 동시비교 양측 95% Bonferroni z (cap 없음).
- mean_ci: 표본 평균의 Wald 신뢰구간 (n<2 면 None).

⚠️ Wald 정규 CI — heavy-tail/skew(R-multiple·% 수익) 분포에서 과신 가능(t/bootstrap 미적용).
표본 게이트(N>=min)와 함께 써서 보수성 확보. 호출부가 ci_method 를 명시 노출할 것.
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple


def norm_ppf(p: float) -> float:
    """P(Z<=z)=p 인 z. Acklam 근사(|err|<1.15e-9). 0<p<1."""
    if not (0.0 < p < 1.0):
        raise ValueError("p must be in (0,1)")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
               ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / \
               (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)
    q = math.sqrt(-2 * math.log(1 - p))
    return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
            ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)


def ci_z_bonferroni(comparisons: int) -> float:
    """양측 95% Bonferroni z: per-comparison alpha = 0.05/K, z = ppf(1 - alpha/2).

    K=1→1.96, K 커질수록 z 증가(상한 없음). 다중비교 가짜승자 방지.
    """
    k = max(1, int(comparisons))
    return norm_ppf(1.0 - (0.05 / k) / 2.0)


def mean_ci(values: Sequence[float], z: float) -> Tuple[int, float, float, Optional[float], Optional[float]]:
    """표본 평균 + Wald 신뢰구간. 반환 (n, mean, std, lcb, ucb). n<2 면 lcb/ucb=None."""
    vals: List[float] = [float(v) for v in values]
    n = len(vals)
    if n == 0:
        return 0, 0.0, 0.0, None, None
    mean = sum(vals) / n
    if n < 2:
        return n, mean, 0.0, None, None
    std = math.sqrt(sum((x - mean) ** 2 for x in vals) / (n - 1))
    se = std / math.sqrt(n)
    return n, mean, std, mean - z * se, mean + z * se
