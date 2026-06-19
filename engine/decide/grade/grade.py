"""시그널 등급 분류기 (memory/feedback_high_return.md 정책 구현).

등급 기준:
- A+ (최고):  analysis_score ≥ 80  → swing 추세 추격, R:R 1:3~5 trailing
- A (좋음):   70 ≤ score < 80     → swing 약간 보수, R:R 1:2.5
- B (보통):   60 ≤ score < 70     → scalp 짧고 정확, R:R 1:1.5
- C (애매):   score < 60          → 진입 X

Ref: 자체 정책 (CLAUDE.md §0 + memory feedback_high_return.md)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


# 등급 상수
GRADE_A_PLUS = "A+"
GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"   # 진입 차단

# 점수 임계값
_THRESHOLD_A_PLUS = 80
_THRESHOLD_A = 70
_THRESHOLD_B = 60


@dataclass(frozen=True)
class GradeDecision:
    grade: str                # GRADE_* 상수
    allow_entry: bool         # C는 False
    reason: str               # "score 85 → A+"


def classify_grade(
    analysis_score: int,
    symbol: Optional[str] = None,
    style: str = "scalp",
    regime: str = "neutral",
    entry_score_min: Optional[int] = None,
) -> GradeDecision:
    """analysis_score → 등급.

    IMP-075 (8차 검수 — 결함 1): symbol/style/regime 주어지면 YAML
    ``grade_min`` 셀을 cutoff 로 사용 (BTC 55, small_alt off 75 등).
    symbol=None 이면 기존 60 cutoff (하위호환).

    >>> classify_grade(85).grade
    'A+'
    >>> classify_grade(75).grade
    'A'
    >>> classify_grade(65).grade
    'B'
    >>> classify_grade(50).allow_entry
    False
    """
    cutoff = _THRESHOLD_B
    if entry_score_min is not None:
        try:
            cutoff = int(entry_score_min)
        except (TypeError, ValueError):
            cutoff = _THRESHOLD_B
    elif symbol is not None:
        try:
            from engine.decide.grade.threshold_resolver import resolve as _resolve_th
            _th = _resolve_th(symbol, style, regime)
            _gm = _th.get("grade_min")
            if isinstance(_gm, (int, float)) and _gm > 0:
                cutoff = int(_gm)
        except Exception:  # noqa: BLE001
            pass  # fallback to default cutoff

    if analysis_score < cutoff:
        return GradeDecision(GRADE_C, False, f"score {analysis_score} < {cutoff} → C (block)")
    if analysis_score >= _THRESHOLD_A_PLUS:
        return GradeDecision(GRADE_A_PLUS, True, f"score {analysis_score} ≥ {_THRESHOLD_A_PLUS} → A+")
    if analysis_score >= _THRESHOLD_A:
        return GradeDecision(GRADE_A, True, f"score {analysis_score} ≥ {_THRESHOLD_A} → A")
    return GradeDecision(GRADE_B, True, f"score {analysis_score} ≥ {cutoff} → B")

# NOTE(2026-06-14, TF_STYLE_SR_REDESIGN): grade_resolves_to_style(구식 collapse — A+/A→swing,
# B→scalp 강등)는 폐기·삭제했다. style 은 신호엔진이 소유(engine/execute/execution/trade_style_policy.
# resolve_trade_style), grade 는 leverage/risk_pct 만 결정(직교). 구버전은 외부 백업 보관
# (/Users/ljm/CRYPTO_PROJECT_legacy_backup/2026-06-14_style_owner_hardwire/).
