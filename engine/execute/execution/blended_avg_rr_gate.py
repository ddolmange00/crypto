"""engine/execute/execution/blended_avg_rr_gate.py — graded-entry §b/B3 평단(blended-avg) RR 게이트 (순수).

설계 SSOT = `flow/GRADED_ENTRY_LIFECYCLE_DEEP_SPEC.md` §b/B3 (도입설계 `9c22af3`).

2-leg(이상) 분할진입에서 *leg2 추가(=평단 이동)가 RR 을 수학적 -EV 선(RR_abs_min) 아래로
떨어뜨리는지* 판정하는 **순수 게이트**(주문/상태변경 X). 메모리 fill≈0 교훈 반영:
초기 enter1 진입은 §a 등급이 판정하므로 이 게이트는 *나쁜 추가만 막고 초기 진입은 막지 않는다*
— leg2 reject 시 호출부는 single-leg 로 진입을 유지한다(진입 자체 봉쇄 금지).

평단(가중평균 진입가):  avg = Σ(qty_i × price_i) / Σ qty_i.   [QuantStrategy "Math Behind Pyramiding"]
평단 RR:  RR_blended = compute_rr(avg, SL, TP, side)  — `entry_quality_score.compute_rr` SSOT 재사용
  (round 3·None 계약·finite/양수 가드 일치, setup_quality_gate.compute_rr 는 계약발산이라 비채택:
   entry_quality_score.py:62~71 Codex S2 주석).
게이트:  RR_blended ≥ RR_abs_min(=1.0, reward=risk 경계 = 수학적 -EV 선) 이면 추가 허용.

⚠️ 본 모듈은 평단 RR *판정만* 한다. leg2 reject 후 leg1 을 full-budget 으로 재배분하는 책임은
호출부(build_ladder_plan, S2 배선)에 있다 — 게이트 단독으로 leg2 만 빼면 leg1 이 under-sized
(설계 F2+F3 원자성: leg_risk_budget 재호출 필수). 본 helper 는 그 결정 신호만 제공.
"""
from __future__ import annotations

import math
import os
from typing import Optional, Sequence, Tuple

# 갭감사(2026-06-30) SSOT: enqueue(zone_scenario RC2)·fire-D2(thesis_builder RC2-(D))의 *coarse* blended-RR
# 사전필터가 쓰는 정적 leg 가중. 실 execution 동적가중(ladder_weights.compute_dynamic_leg_weights, leg2∈
# [0.25,0.50])은 add-time 컨텍스트 의존이라 enqueue/fire 시점엔 미가용 → 보수적 정적 prior(leg1-heavy,
# ladder_weights 정적 default 0.6/0.4 정합). 2곳 하드코딩 drift 방지로 단일 상수화(값 동일=behavior 무변경).
STATIC_BLENDED_LEG_WEIGHTS: Tuple[float, float] = (0.6, 0.4)   # (leg1_w, leg2_w)


def blended_rr_abs_min() -> float:
    """평단 RR 하한. default 1.0 = reward=risk 경계(수학적 -EV 선, 직관 아님 — 0-A).

    Stage-2 cohort 튜닝 대상(설계 §b Stage 구분: RR_min 실데이터 정합). 비정상값 → 1.0 폴백.
    """
    raw = os.getenv("CRYPTO_LADDER_BLENDED_RR_MIN", "1.0")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return 1.0
    return v if (math.isfinite(v) and v > 0) else 1.0


def blended_avg_entry(legs: Sequence[Tuple[float, float]]) -> Optional[float]:
    """legs = [(qty, price), ...] → 가중평균 진입가 Σ(qty·price)/Σqty.

    qty·price 중 비유한(NaN/inf)·≤0 이 하나라도 있으면 None(보수 — 오염 차단). 빈 legs → None.
    """
    if not legs:
        return None
    num = 0.0
    den = 0.0
    for leg in legs:
        try:
            q = float(leg[0])
            p = float(leg[1])
        except (TypeError, ValueError, IndexError):
            return None
        if not (math.isfinite(q) and math.isfinite(p)):
            return None
        if q <= 0 or p <= 0:
            return None
        num += q * p
        den += q
    if den <= 0:
        return None
    return num / den


def blended_rr(
    legs: Sequence[Tuple[float, float]],
    stop_loss: float,
    take_profit: float,
    side: str,
) -> Optional[float]:
    """평단 기준 RR. 평단 산출 불가 시 None. compute_rr(SSOT)에 평단을 entry 자리로 위임."""
    avg = blended_avg_entry(legs)
    if avg is None:
        return None
    # 지연 import — entry_quality_score 의 무거운 의존(observe) 을 모듈 import 시점에 끌어오지 않음.
    from engine.observe.analysis.entry_quality_score import compute_rr
    return compute_rr(avg, stop_loss, take_profit, side)


def passes_blended_rr_gate(
    legs: Sequence[Tuple[float, float]],
    stop_loss: float,
    take_profit: float,
    side: str,
    rr_min: Optional[float] = None,
) -> Tuple[bool, Optional[float]]:
    """평단 RR ≥ rr_min(default blended_rr_abs_min) 이면 (True, rr).

    산출 불가(평단/RR None) → (False, None) — *보수*(추가 보류). 호출부는 False 시 leg2 를 빼고
    leg1 single-leg 로 진입을 유지한다(진입 봉쇄 아님). rr_min 미지정 시 env 기본값 사용.
    """
    rr = blended_rr(legs, stop_loss, take_profit, side)
    if rr_min is None:
        thresh = blended_rr_abs_min()
    else:
        # explicit rr_min 도 env 경로와 동일 sanitize(비정상/≤0 → 기본값) — 비대칭 제거(검수 보완).
        try:
            thresh = float(rr_min)
        except (TypeError, ValueError):
            thresh = blended_rr_abs_min()
        if not (math.isfinite(thresh) and thresh > 0):
            thresh = blended_rr_abs_min()
    if rr is None:
        return False, None
    return (rr >= thresh), rr
