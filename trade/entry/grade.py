"""시그널 등급 분류기 (memory/feedback_high_return.md 정책 구현).

등급 기준 (P1a 2026-06-29 — graded-entry: 차단 대신 차등 사이징):
- A+ (최고):  analysis_score ≥ 80  → full 사이즈, swing 추세 추격
- A (좋음):   70 ≤ score < 80     → 정상 사이즈
- B (보통):   cutoff ≤ score < 70 → 축소 사이즈
- C (scout):  score < cutoff      → **scout 소액 진입**(차단 아님; -EV 는 RR<1/coord/risk/kill 하드플로어가 처리)

⭐ P1a 변경(G1 0-fill 해소): 구 "C=진입 X(allow_entry=False)" 폐기. analysis_score 가 방향-편향
(confluence: 강세정렬↑/역추세↓)이라 절대 cutoff 차단 = de-facto directional veto(도리#1 위반) +
스케일 미스매치로 전건 0-fill 이었음. → 모든 등급 allow_entry=True. E6(2026-07-12) 이후 **등급=감사 라벨**(사이즈 tier 폐기 — E5 실측 비단조, 사이징=단일 Kelly·scout 캡은 executor 소유).
진짜 -EV 차단은 score 가 아니라 enqueue RR<1·coord·risk_engine·kill_switch 가 담당(별도 하드캐스케이드).
(P1b 후속: 게이트 입력을 side-neutral 셋업품질로 전환 → 방향-편향 제거. 현 P1a 는 scout 해금만.)

Ref: 자체 정책 (CLAUDE.md §0 + memory feedback_high_return.md + flow/07_entry/structure.md §a)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


# 등급 상수
GRADE_A_PLUS = "A+"
GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"   # P1a: scout 소액 진입(구 '진입 차단' 폐기 — -EV/risk 가 별도 차단)

# 점수 임계값
_THRESHOLD_A_PLUS = 80
_THRESHOLD_A = 70
_THRESHOLD_B = 60


@dataclass(frozen=True)
class GradeDecision:
    grade: str                # GRADE_* 상수
    allow_entry: bool         # P1a: 전 등급 True(grade=사이즈 tier). -EV/risk 가 별도 하드차단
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
    >>> classify_grade(50).allow_entry   # P1a: scout 진입(차단 폐기 — -EV 는 RR/risk 가 처리)
    True
    >>> classify_grade(50).grade
    'C'
    """
    cutoff = _THRESHOLD_B
    if entry_score_min is not None:
        try:
            cutoff = int(entry_score_min)
        except (TypeError, ValueError):
            cutoff = _THRESHOLD_B
    elif symbol is not None:
        try:
            from .threshold_resolver import resolve as _resolve_th
            _th = _resolve_th(symbol, style, regime)
            _gm = _th.get("grade_min")
            if isinstance(_gm, (int, float)) and _gm > 0:
                cutoff = int(_gm)
        except Exception:  # noqa: BLE001
            pass  # fallback to default cutoff

    if analysis_score < cutoff:
        # P1a(2026-06-29): 차단 폐기 → scout 진입(allow_entry=True). 방향-편향 score 에 절대 cutoff 차단은
        # directional veto(도리#1 위반)+0-fill 원인이었음. -EV(RR<1)·coord·risk·kill 하드플로어가 별도 보호.
        return GradeDecision(GRADE_C, True, f"score {analysis_score} < {cutoff} → C (scout)")
    if analysis_score >= _THRESHOLD_A_PLUS:
        return GradeDecision(GRADE_A_PLUS, True, f"score {analysis_score} ≥ {_THRESHOLD_A_PLUS} → A+")
    if analysis_score >= _THRESHOLD_A:
        return GradeDecision(GRADE_A, True, f"score {analysis_score} ≥ {_THRESHOLD_A} → A")
    return GradeDecision(GRADE_B, True, f"score {analysis_score} ≥ {cutoff} → B")

# NOTE(2026-06-14, TF_STYLE_SR_REDESIGN): grade_resolves_to_style(구식 collapse — A+/A→swing,
# B→scalp 강등)는 폐기·삭제했다. style 은 신호엔진이 소유(engine/execute/execution/trade_style_policy.
# resolve_trade_style), grade 는 leverage/risk_pct 만 결정(직교). 구버전은 외부 백업 보관
# (/Users/ljm/CRYPTO_PROJECT_legacy_backup/2026-06-14_style_owner_hardwire/).
