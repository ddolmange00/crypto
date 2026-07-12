"""engine/observe/analysis/scenario_probabilities.py — A/B/C 확률 시나리오 (Phase C, 2026-06-13).

blueprint §0(진입 = 확률형 시나리오) / 외부AI 보강 #4: 단일 시나리오 금지 → zone-anchored 진입을
**3 시나리오 확률**로 본다(대표님이 원한 "LLM 의 생각 과정" = A/B/C 확률이 실시간 갱신되는 것).
  A (hold/bounce)  — zone 이 버텨 유리하게 반전(지지반등/저항거부).
  B (sweep)        — zone 을 잠깐 뚫고(유동성 자석 sweep) 되돌림.
  C (break)        — zone 이 붕괴해 불리하게 지속.

⚠️ 정직(0-A) — 확률은 *직관이 아니라* 검증 study 실현율 + 기존 observe 신호 합성(새 magic number 0):
 - P(hold) = approach_character(검증 study) 실현율. support_bounce_study(5y)·resistance_reject_study:
   orderly 접근 → hold 74% / panic 접근 → break 69%(=hold 31%) / neutral → 검증 실현율 없음(None).
   (이 두 수치는 approach_character.py 가 인용하는 study 실측치 — 본 모듈이 새로 만든 값 아님.)
 - P(break) = 1 − P(hold). B(sweep) 분리는 *fraction 을 발명하지 않고* A2 Liquidity Trap(zone 너머
   청산 자석이 익절경로상 = sweep-reclaim 가능)을 *qualifier* 로 사용 — break 가 깨끗한 붕괴(C)냐
   유동성 sweep(B)이냐를 자석 유무로 라벨(질량 분할 발명 회피).
 - 행동 무변경 observe → cohort(analyze_scenario_prob_cohort.py)가 P(hold) 캘리브레이션(예측 0.74 가
   실제 실현되나)·dominant 별 net-R 측정. enforce(시나리오로 진입 가중)는 캘리브레이션 + /codex-quant 후.
"""
from __future__ import annotations

from typing import Optional

# support_bounce_study / resistance_reject_study 실증치(approach_character.py 인용). 직관 아님.
_P_HOLD_ORDERLY = 0.74   # orderly 접근 → hold(bounce/reject) 74%
_P_HOLD_PANIC = 0.31     # panic 접근 → break 69% → hold 31%


def compute_zone_scenario_probabilities(
    character: Optional[str], sweep_in_path: Optional[bool],
) -> dict:
    """approach character(orderly/panic/neutral) + sweep 자석 유무 → A/B/C 시나리오 라벨(observe).

    character: approach_character 의 'orderly'/'panic'/'neutral'/None(=appr_character).
    sweep_in_path: A2 liq_trap_in_path(zone 너머 청산 자석이 익절경로상 = sweep 가능).
    반환: scenario_p_hold(A) / scenario_p_break(C) / scenario_sweep(B 가능 여부) / scenario_dominant.
    """
    sweep = bool(sweep_in_path)
    if character == "orderly":
        p_hold = _P_HOLD_ORDERLY
    elif character == "panic":
        p_hold = _P_HOLD_PANIC
    else:
        # neutral/None → 검증 실현율 없음(발명 금지). 확률 미정, dominant=neutral.
        return {
            "scenario_p_hold": None,
            "scenario_p_break": None,
            "scenario_sweep": sweep,
            "scenario_dominant": "neutral",
        }
    p_break = round(1.0 - p_hold, 3)
    if p_hold > 0.5:
        dominant = "A_hold"
    elif sweep:
        dominant = "B_sweep"      # break 우세 + 자석 = sweep-reclaim 가능
    else:
        dominant = "C_break"      # break 우세 + 자석 없음 = 깨끗한 붕괴
    return {
        "scenario_p_hold": round(p_hold, 3),
        "scenario_p_break": p_break,
        "scenario_sweep": sweep,
        "scenario_dominant": dominant,
    }


__all__ = ["compute_zone_scenario_probabilities"]
