"""engine/learn/review/feature_ic.py — Feature IC(Information Coefficient) 측정 (#4, 2026-06-14).

TARGET_ARCHITECTURE 원칙 2: **Feature → IC → Calibration → 그다음 Score.** Score(가중합성)는 마지막.
데이터 없는 가중합성은 conviction(AUC 0.49)처럼 예측력이 사라진다([[project_conviction_uninformative]]).
→ 각 feature 의 **단독 net-R 변별력(IC)**을 먼저 측정해, IC 가 유의미한(=정보있는) feature 만 Score 에
넣는다. 본 모듈 = 그 측정의 *순수 수학*(Spearman rank IC + categorical net-R spread). scipy 불요.

IC = Spearman rank correlation(feature value rank ↔ forward net-R rank). 부호=방향(+면 feature↑→net-R↑).
⚠️ 임계(ic_floor·min_n)는 *표시용 registry 랭킹* 기준이지 라이브 게이트 아님 — 작은 n 에서 IC 는 노이즈.
enforce(IC 로 Score 가중)는 충분한 표본 + forward OOS + /codex-quant 후(원칙 2). 0-A: magic number 아님,
표본의존 잠정 floor 임을 명시.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple


def _rank(xs: Sequence[float]) -> List[float]:
    """평균 순위(tie 는 평균 rank) — Spearman 용."""
    n = len(xs)
    order = sorted(range(n), key=lambda i: xs[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _pearson(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    n = len(a)
    if n < 3:
        return None
    ma = sum(a) / n
    mb = sum(b) / n
    cov = sum((a[i] - ma) * (b[i] - mb) for i in range(n))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return cov / ((va * vb) ** 0.5)


def spearman_ic(pairs: Sequence[Tuple[Optional[float], Optional[float]]]) -> Optional[float]:
    """(feature_value, net_r) 쌍 → Spearman rank IC. None 쌍 제외, n<3 이면 None."""
    clean: List[Tuple[float, float]] = []
    for f, r in pairs:
        if f is None or r is None:
            continue
        try:
            clean.append((float(f), float(r)))
        except (TypeError, ValueError):
            continue
    if len(clean) < 3:
        return None
    xs = [p[0] for p in clean]
    ys = [p[1] for p in clean]
    ic = _pearson(_rank(xs), _rank(ys))
    return round(ic, 4) if ic is not None else None


def ic_verdict(ic: Optional[float], n: int, *, min_n: int = 20, ic_floor: float = 0.1) -> str:
    """registry 표시 판정: INSUFFICIENT(n<min_n 또는 IC 미산출) / KEEP(|IC|>=floor=정보있음, 부호=방향) /
    DROP(|IC|<floor=무변별). ⚠️ 표시용 — 라이브 Score 게이트는 forward OOS+codex 후(원칙 2)."""
    if n < min_n or ic is None:
        return "INSUFFICIENT"
    return "KEEP" if abs(ic) >= ic_floor else "DROP"


def categorical_net_r(groups: Dict[str, Sequence[Optional[float]]], *, min_n: int = 8) -> dict:
    """범주형 feature: {category: [net_r...]} → per-category mean net-R + spread(best−worst, n>=min_n 만).

    spread 큼 = 그 범주축이 net-R 을 가른다(변별력). 연속형 IC 의 범주형 대응.
    """
    per: Dict[str, dict] = {}
    for cat, rs in groups.items():
        clean = []
        for x in rs:
            if x is None:
                continue
            try:
                clean.append(float(x))
            except (TypeError, ValueError):
                continue
        if clean:
            per[str(cat)] = {"n": len(clean), "mean_net_r": round(sum(clean) / len(clean), 4)}
    qualified = {c: v for c, v in per.items() if v["n"] >= min_n}
    spread = None
    best = worst = None
    if len(qualified) >= 2:
        means = {c: v["mean_net_r"] for c, v in qualified.items()}
        best = max(means, key=means.get)
        worst = min(means, key=means.get)
        spread = round(means[best] - means[worst], 4)
    return {"per_category": per, "spread": spread, "n_qualified": len(qualified),
            "best": best, "worst": worst}


__all__ = ["spearman_ic", "ic_verdict", "categorical_net_r"]
