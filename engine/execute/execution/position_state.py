"""engine/execute/execution/position_state.py — 청산 상태(RUNNER/EXHAUSTION/NEUTRAL) SSOT (precedence, 2026-06-12).

adaptive_exit Slice 5 / §16-3 "관리=단일정책". 현재 **세 청산 로직이 같은 입력(trend_aligned·
favorable_r·giveback)으로 RUNNER/EXHAUSTION 을 *각자* 판정**한다:
  - adaptive_time_stop: RUNNER = trend∧fav≥proof(0.5)∧giveback≤cap(0.5) → 시간 *연장*.
  - tp_downward:        EXHAUSTION = fav≥1.0 ∧ (¬trend ∨ giveback>cap) → TP *하향*.
  - pre_tp_giveback:    giveback≥임계 → SL *ratchet*.
임계가 각 모듈 env 로 분리(CRYPTO_ATS_GIVEBACK_R vs CRYPTO_TP_DOWN_GIVEBACK_R …) → 독립 튜닝 시
**drift → 한 cycle 에 RUNNER(연장) ∧ EXHAUSTION(TP하향) 동시 발화 = 모순**(승자 연장하면서 익절컷).

본 모듈은 그 판정을 **하나의 함수로 통합**한다(SSOT). observe 단계: position_monitor 가 매 틱
runner_state 를 *기록*(mfe_path)해 기존 ats_runner 와 나란히 두고 **불일치(drift) 빈도를 측정**한다
(행동 무변경). enforce 단계(cohort + codex 후): ats/tp_downward/giveback 이 *전부* 본 SSOT 를 소비 →
모순 불가. precedence 규칙: **RUNNER 면 익절컷(TP하향·SL ratchet) 보류·시간연장 허용 / EXHAUSTION 이면
시간연장 금지·익절확보 허용 / NEUTRAL 은 기본**(한 cycle TP 상↔하향 동시 금지).

⚠️ 임계(proof_r/giveback_cap)는 ats 의 검증된 default(0.5/0.5) 재사용 — 새 값 하드코딩 아님(0-A).
순수 함수·부작용 0.
"""
from __future__ import annotations

import math
import os
from typing import Optional

RUNNER = "RUNNER"            # 추세 살아있음 — 승자 보호(연장 허용, 익절컷 보류)
EXHAUSTION = "EXHAUSTION"    # 이익확보됐는데 추세 죽음/되돌림 — 익절확보(연장 금지)
NEUTRAL = "NEUTRAL"          # 분류 불가(이익 미확보 = proof 미달)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def classify_runner_state(
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    *,
    proof_r: Optional[float] = None,
    giveback_cap: Optional[float] = None,
) -> str:
    """RUNNER | EXHAUSTION | NEUTRAL 단일 판정.

    - NEUTRAL: favorable_r 미상 또는 < proof_r (의미있는 이익 전 — 분류 보류).
    - RUNNER:  fav≥proof_r AND trend_aligned is True AND giveback(peak−fav) ≤ giveback_cap.
    - EXHAUSTION: fav≥proof_r AND (trend_aligned is not True OR giveback > giveback_cap).

    임계 default = ats 검증값(CRYPTO_ATS_PROOF_R/GIVEBACK_R, 0.5/0.5) 재사용 — 통합 SSOT 의 *상태
    정의*가 ats RUNNER 와 **정확히 동일**(Codex S2 교정). **peak(max_favorable_r) 미상/오염 →
    RUNNER 확정 불가 → EXHAUSTION**(ats:147 'peak None→연장보류=non-runner' 와 동일 보수, 과거
    fav 폴백=RUNNER 편향은 ats 와 drift 오측정 → 제거). ⚠️ runner_state 는 순수 *상태*다 — ats_runner
    bool 은 여기에 더해 *행동 자격*(cap≤native 면 연장불가→runner=False)을 추가로 게이트하므로, 둘의
    차이 = 그 행동-cap 차이(알려진 차이지 노이즈 아님). enforce 시 ats/tp_downward/giveback 의 *상태*
    판정은 본 SSOT 로 통일하고, 각자의 *행동* 자격(lock_min·cap)은 그대로 둔다(상태≠행동).
    """
    pr = proof_r if proof_r is not None else _env_float("CRYPTO_ATS_PROOF_R", 0.5)
    gc = giveback_cap if giveback_cap is not None else _env_float("CRYPTO_ATS_GIVEBACK_R", 0.5)
    if favorable_r is None or not math.isfinite(float(favorable_r)):
        return NEUTRAL
    fav = float(favorable_r)
    if fav < pr:
        return NEUTRAL
    # peak 미상/오염 → giveback 평가 불가 → RUNNER 확정 불가(ats 와 동일 보수 = EXHAUSTION).
    if max_favorable_r is None or not math.isfinite(float(max_favorable_r)):
        return EXHAUSTION
    giveback = max(0.0, float(max_favorable_r) - fav)
    if trend_aligned is True and giveback <= gc:
        return RUNNER
    return EXHAUSTION


__all__ = ["classify_runner_state", "RUNNER", "EXHAUSTION", "NEUTRAL"]
