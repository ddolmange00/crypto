"""engine/observe/analysis/entry_quality_score.py — EQS 단일 자리품질 계측 (Phase A1, 2026-06-13).

blueprint §0(자리품질) / 외부AI 보강 #1: **"신호가 좋아도 자리(RR)가 나쁘면 진입 차단"**
= born_pct 97%(끝물 진입) 직접 치료제. 분산돼 있던 자리품질 조각을 *단일 EQS*로 통합 계측:
  - SEQ live_rr(seq_quality, 현재가 기준 타이밍)
  - entry_quality.room_fav_r(다음 반대 zone 까지 room)
  - zone position(지지↔저항 사이 위치)
EQS 는 이 중 **계획 진입가(entry_price) 기준 RR + grade** 를 *단일 헤드라인*으로 산출한다
(나머지 조각은 engine_profile 이 이미 ctx 에 기록 — 본 모듈은 통합 헤드라인만 추가, 중복계산 0).

⚠️ 정직(§16 / 0-A):
 1. **grade 는 게이트가 아니라 observe 라벨.** 기하(room) 단독은 zero-edge null
    (entry_quality.py 평결). RR 은 *수학적 제약*(RR<1 = 보상<리스크 = 구조적 −EV)이라 grade
    의 근거가 되지만, "나쁜자리 진입 차단/size↓" enforce 는 **forward net-R cohort(grade별
    net-R 분리, analyze_eqs_cohort.py) + /codex-quant 후** 별도 작업이다.
 2. **임계는 직관이 아니다(0-A).** grade 경계 = 기존 검증된 SEQ 결정경계(SEQ_RR_ABS_MIN/
    LIVE_RR_MIN/RR_ENTER_NOW)를 **import 재사용** → EQS grade 가 SEQ 진입모드와 1:1 매핑.
 3. **RR 은 계획 진입가 기준**(자리 자체 품질) — SEQ live_rr 은 현재가 기준(드리프트 반영).
    둘은 보완재(EQS=자리, SEQ=타이밍)이지 중복 아님.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional

# 검증된 SEQ 결정경계 재사용(SSOT — SEQ 임계가 바뀌면 EQS grade 도 따라감). 직관 임계 금지(0-A).
from engine.decide.grade.seq_thresholds import (
    SEQ_RR_ABS_MIN,    # <1.0  = SEQ 절대 SKIP
    SEQ_LIVE_RR_MIN,   # <1.3  = SEQ QUEUE_PULLBACK
    SEQ_RR_ENTER_NOW,  # ≥2.0  = SEQ ENTER_NOW
)


@dataclass(frozen=True)
class EntryQualityScore:
    """계획 진입가 기준 자리품질 헤드라인(observe)."""
    rr: Optional[float]                  # reward/risk (계획 진입가 기준)
    grade: Optional[str]                 # good/fair/weak/poor — SEQ 경계 재사용, observe 라벨
    room_fav_r: Optional[float]          # 다음 반대 zone 까지 room(R) — 호출부 주입(entry_quality)
    room_sufficient: Optional[bool]      # room > 2×fee — 호출부 주입
    position_in_range: Optional[float]   # 0=지지 위, 1=저항 코앞(=끝물 chase) — 호출부 주입
    components_complete: bool            # rr + room 둘 다 있나


def grade_from_rr(rr: Optional[float]) -> Optional[str]:
    """RR → grade. 경계 = SEQ 진입모드 결정경계(검증된 설정 재사용, 직관 아님)."""
    if rr is None:
        return None
    if rr < SEQ_RR_ABS_MIN:       # 보상<리스크 근접 = SEQ 절대 SKIP 구간
        return "poor"
    if rr < SEQ_LIVE_RR_MIN:      # SEQ 풀백대기 구간
        return "weak"
    if rr < SEQ_RR_ENTER_NOW:     # SEQ 보수진입 구간
        return "fair"
    return "good"                 # SEQ ENTER_NOW 구간


def compute_rr(entry_price, stop_loss, take_profit_1, side) -> Optional[float]:
    """계획 진입가 기준 RR(reward/risk). 산출 불가 시 None. (SEQ rr 공식과 동형, 기준가만 entry).

    ⚠️ 알려진 중복(PIPELINE_RESTRUCTURE R3 "R:R 4중+1"): engine/execute/execution/setup_quality_gate.py
    compute_rr(signal) 가 *동일 코어 비율식*을 계산. **단 코어 식만 동일 — 반환계약은 발산**:
    본 함수=round 3·실패 None·side "long"/"short"만·finite/양수 가드 / setup_quality=round 4·
    실패 0.0·"buy" alias·unknown→short·가드 없음. 따라서 "본 함수를 entry_rr SSOT 로 두고
    setup_quality 가 위임(None↔0.0)" 식 *직접 통합은 byte-identical 이 아니라 라이브 rr_too_low
    게이트 행동변경*이다 — round 4→3 경계 flip·side="buy"·unknown side·inf/nan 에서 게이트 결정이
    뒤집힘(Codex xhigh 독립판정 2026-06-13, S2). 통합하려면 필드분리 EntryGeometryMetrics
    (entry_rr/live_rr/breakeven_wr — live_rr=현재가·breakeven_wr=승률, 다른 메트릭이라 별도 필드)
    + per-consumer wrapper(각자 기존 계약 주입)로만, forward 검증·승인 후. 그 전까지는 둘을
    *동일 코어 식*으로 유지(분기 금지).
    """
    try:
        e = float(entry_price)
        sl = float(stop_loss)
        tp = float(take_profit_1)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(x) for x in (e, sl, tp)):
        return None   # inf/nan 거부(Codex S2) — rr=inf/grade 오염 차단
    if not (e > 0 and sl > 0 and tp > 0):
        return None
    side_l = str(side or "").lower()
    if side_l == "long":
        risk = e - sl
        reward = tp - e
    elif side_l == "short":
        risk = sl - e
        reward = e - tp
    else:
        return None
    if risk <= 0 or reward <= 0:
        return None
    return round(reward / risk, 3)


# ── EV Stage-1 (2026-07-05, 07_entry EV 개편): RR 하드컷의 암묵 가정을 명시적 승률(p_win) 축으로 ────
# 현행 rr_poor 컷(grade_from_rr=='poor' ⟺ RR<SEQ_RR_ABS_MIN)은 "보상<리스크=구조적 −EV"(위 §11-13)
# = **암묵적으로 breakeven 승률을 가정한 EV<0 컷**이다. 이를 명시적 EV 로 표현:
#   EV(R) = p_win×RR − (1−p_win)×loss_r.  균일 p_win 에선 EV 는 RR 의 단조증가 함수.
# Stage-1 = 구조 도입(p_win = 현행 rr_poor 컷의 암묵 breakeven → 거동 완전 보존).
# Stage-2 = 등급/setup 별 p_win 차등(cohort) → 고승률 셋업이 낮은 RR 도 통과(진입 확대).
# 직관 하드코딩 금지(0-A): p_win 미설정 시 SEQ_RR_ABS_MIN 에서 유도(신규 임계 0), env override 우선.
_EV_LOSS_R = 1.0   # SL 도달 = 1R 손실(표준). reward=RR×risk 이므로 EV 는 R 단위.


def default_win_prior() -> float:
    """Stage-1 균일 승률 prior. 미설정 시 현행 rr_poor 컷(RR<SEQ_RR_ABS_MIN=구조적 −EV)의 암묵
    breakeven 승률 = 1/(1+SEQ_RR_ABS_MIN) 로 유도 → EV<0 ⟺ RR<SEQ_RR_ABS_MIN 거동 완전 보존
    (SEQ_RR_ABS_MIN=1.0 → p=0.5). Stage-2 에서 등급/setup 별 차등으로 대체.
    env=CRYPTO_EV_WIN_PRIOR(0<p<1 직접 지정 시 우선, 0-A 하드코딩 회피)."""
    raw = os.getenv("CRYPTO_EV_WIN_PRIOR")
    if raw not in (None, ""):
        try:
            p = float(raw)
            if 0.0 < p < 1.0:
                return p
        except (TypeError, ValueError):
            pass
    return 1.0 / (1.0 + SEQ_RR_ABS_MIN)


def entry_ev(rr: Optional[float], p_win: Optional[float] = None,
             loss_r: float = _EV_LOSS_R) -> Optional[float]:
    """진입 기대값 EV(R 단위) = p_win×RR − (1−p_win)×loss_r. rr None → None.
    p_win None → default_win_prior(). p 는 (0,1) 로 클램프 — **default 경로 포함**(미래 Stage-2 에서
    default_win_prior 가 cohort 값 p=1.0 반환 시 EV=RR 폭주 방어, quant-reviewer S3 2026-07-05)."""
    if rr is None:
        return None
    p = default_win_prior() if p_win is None else float(p_win)
    p = min(max(p, 1e-6), 1.0 - 1e-6)
    return p * float(rr) - (1.0 - p) * float(loss_r)


def is_negative_ev(rr: Optional[float], p_win: Optional[float] = None) -> bool:
    """진입 −EV 하드플로어 판정. rr None(산출불가) → True(거부, 현행 `rr is None` 거부 보존).
    p_win 기본(default_win_prior) → EV<0 ⟺ RR<SEQ_RR_ABS_MIN ⟺ 현행 grade_from_rr=='poor' rr_poor 컷.
    ⚠️ **거동 동치 범위(2-lens REFUTE 실측 2026-07-05)**: default SEQ_RR_ABS_MIN=1.0(라이브)에선
    p=0.5(정확 이진)라 round-3 격자 전 rr 에서 **byte-identical**(발산 0, 실측). env override(≠1.0)로 p 가
    비이진이면 rr==SEQ_RR_ABS_MIN 경계 1틱에서 발산 가능(신 컷이 미세 보수적=더 거부, 진입 1건·자금영향 0)."""
    ev = entry_ev(rr, p_win)
    return ev is None or ev < 0.0


def compute_entry_quality_score(
    entry_price,
    stop_loss,
    take_profit_1,
    side,
    *,
    room_fav_r: Optional[float] = None,
    room_sufficient: Optional[bool] = None,
    position_in_range: Optional[float] = None,
) -> Optional[EntryQualityScore]:
    """자리품질 EQS(observe). rr·room 둘 다 산출 불가면 None.

    room_fav_r/room_sufficient/position_in_range 은 호출부(engine_profile)가 *이미 계산한* 값을
    주입한다 — entry_quality.compute_expected_net_r·zone_map 재사용(중복 계산 금지).
    """
    rr = compute_rr(entry_price, stop_loss, take_profit_1, side)
    if rr is None and room_fav_r is None:
        return None
    return EntryQualityScore(
        rr=rr,
        grade=grade_from_rr(rr),
        room_fav_r=room_fav_r,
        room_sufficient=room_sufficient,
        position_in_range=position_in_range,
        components_complete=bool(rr is not None and room_fav_r is not None),
    )


__all__ = [
    "EntryQualityScore",
    "compute_entry_quality_score",
    "compute_rr",
    "grade_from_rr",
    "entry_ev",
    "is_negative_ev",
    "default_win_prior",
]
