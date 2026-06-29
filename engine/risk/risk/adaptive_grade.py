"""IMP-081 — Adaptive Grade Threshold (Bayesian-light cutoff).

⚠️ DEAD: live 미배선 (compute_grade_cutoff/is_grade_allowed 의 runtime 소비자 0 —
``engine/decide/signal/adaptive_grade.py`` re-export shim + tests(test_adaptive_grade·
test_p3_thesis_risk_contract) 만 참조). executor/risk_engine/grade 게이트는 호출 안 함.
Stage-2 재평가 or 제거 대상.

현재 정책: grade C 무조건 차단 (settings.min_grade_to_enter=B).
적응 정책: 최근 N건 grade별 expectancy(평균 R-multiple) 계산 →
양수 expectancy 유지되는 가장 낮은 grade까지 허용 (C 도 양수면 통과).

§0-A 준수: 임계 임의로 박지 X. expectancy 부호만으로 결정 + min_sample 통계 신뢰성.
"""
from __future__ import annotations

import logging
from typing import Optional, Sequence

logger = logging.getLogger("crypto.engine.risk.risk.adaptive_grade")


GRADE_ORDER = ("A+", "A", "B", "C")   # 가장 보수적 → 가장 적극적


def compute_grade_cutoff(
    trades_with_grade: Sequence[dict],
    *,
    min_sample_per_grade: int = 10,
    default_cutoff: str = "B",
) -> str:
    """grade별 R-multiple 집계 → 양수 expectancy 유지되는 가장 낮은 grade.

    Args:
        trades_with_grade: list of {grade: 'A+'/'A'/'B'/'C', r_multiple: float, ...}
        min_sample_per_grade: 통계 신뢰성 위한 최소 표본 (default 10)
        default_cutoff: 모든 grade 표본 부족 시 fallback

    Returns:
        cutoff grade — 이 grade 이상만 진입 허용.
    """
    by_grade: dict[str, list[float]] = {g: [] for g in GRADE_ORDER}
    for t in trades_with_grade:
        if not isinstance(t, dict):
            continue
        g = t.get("grade")
        r = t.get("r_multiple")
        if g not in by_grade or r is None:
            continue
        try:
            by_grade[g].append(float(r))
        except (TypeError, ValueError):
            continue

    # GRADE_ORDER 역순 (가장 적극적 C 부터) — 양수 expectancy 발견되면 그 grade
    for g in reversed(GRADE_ORDER):
        samples = by_grade[g]
        if len(samples) < min_sample_per_grade:
            continue
        avg_r = sum(samples) / len(samples)
        if avg_r > 0:
            logger.info(
                "[adaptive_grade] cutoff=%s (avg_R=%.3f, n=%d)",
                g, avg_r, len(samples),
            )
            return g
        # 음수면 더 보수적으로 (다음 grade 탐색)

    logger.info("[adaptive_grade] all grades 음수/표본 부족 → default cutoff=%s", default_cutoff)
    return default_cutoff


def is_grade_allowed(signal_grade: str, cutoff_grade: str) -> bool:
    """signal_grade 가 cutoff_grade 이상 보수적인가 (= 허용)?"""
    if signal_grade not in GRADE_ORDER or cutoff_grade not in GRADE_ORDER:
        return False
    return GRADE_ORDER.index(signal_grade) <= GRADE_ORDER.index(cutoff_grade)
