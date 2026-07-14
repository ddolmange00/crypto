"""trade/entry/entry_quality_score.py — EQS 단일 자리품질 계측 (Phase A1, 2026-06-13).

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

⚠️ E3 문서 lock (2026-07-12 — cost_R 편입 / p̂ 종속):
 - **EV 차단력은 p̂ 종속**. 현행 추세형 EV 임시 un-gate(prior 0.505·k 5000, win_prior.py) 하에서는
   is_negative_ev 가 RR≥1 하드컷과 사실상 동치라, **p̂ un-gate(S1/E4) 해제 전 "EV=유일 차단축"으로 단정 금지**.
 - **cost_R 은 구 fee_edge_gate 등가 승계**: `breakeven_wr=(risk+cost)/(reward+risk)`(fee_edge) ==
   `(1+cost_R)/(RR+1)`(EV) — 동일량(research §C). **slippage_buffer 0.0005 포함이 parity 조건**
   (미포함 시 revert 계열 무음 완화). funding 은 현재 미주입(parity: 구 fee_edge 도 무funding).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional

# 검증된 SEQ 결정경계 재사용(SSOT — SEQ 임계가 바뀌면 EQS grade 도 따라감). 직관 임계 금지(0-A).
from trade.entry.seq_thresholds import (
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


# ── E3 cost_R (2026-07-12): fee/slippage/funding 을 R(위험거리) 단위 비용으로 편입 ──────────────
# 구 fee_edge_gate(별도 게이트)를 EV 축 단일 항으로 흡수. `breakeven_wr=(risk+cost)/(reward+risk)`
# == `(1+cost_R)/(RR+1)` 동일량(research §C). cost_R 은 is_negative_ev(3점 SSOT: enqueue/thesis-D2/seq)
# 와 fee_edge 재배선(gate_policy.fee_edge_breakeven_wr)의 **단일 비용 소스**(이원화 방지, §7-8③).
_FUNDING_SETTLE_MIN = 480   # Binance 8h funding settle 주기(분) — research §A-3


def _slippage_buffer() -> float:
    """구 fee_edge_gate 의 operator knob CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER 승계(default 0.0005).
    env 거버넌스: 기존 knob 무단 제거 금지 — slippage 포함이 fee_edge parity 조건(research §C)."""
    try:
        v = float(os.getenv("CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER", "0.0005"))
        if math.isfinite(v) and v >= 0.0:
            return v
    except (TypeError, ValueError):
        pass
    return 0.0005


def _fee_rate() -> float:
    """편도 수수료율 — settings.fee_rate 와 동일 소스(env FEE_RATE, 기본 0.0004) 승계.
    settings.validate 와 동일 범위(0≤x<0.01) 밖이면 default."""
    raw = os.getenv("FEE_RATE")
    if raw not in (None, ""):
        try:
            v = float(raw)
            if 0.0 <= v < 0.01 and math.isfinite(v):
                return v
        except (TypeError, ValueError):
            pass
    return 0.0004


def _side_sign(side) -> float:
    """funding 방향 부호 — long +1(펀딩=비용), short −1(펀딩=수취). 미상 → +1(보수: 비용 취급)."""
    return -1.0 if str(side or "").lower() in ("short", "sell") else 1.0


def _style_settle_crossings(style) -> int:
    """스타일 expected_hold(StyleSpec.max_hold_native_min) 기준 funding settle 경계 교차 횟수.
    scalp/day=0, swing 만 >0 (research §A-3: swing 1일 보유=3주기). 미상 style → 0(funding 무시)."""
    try:
        from trade.entry.trade_style_policy import get_style_spec, normalize_style
        s = normalize_style(style)
        if s is None:
            return 0
        return int(get_style_spec(s).max_hold_native_min // _FUNDING_SETTLE_MIN)
    except Exception:  # noqa: BLE001 — style 해석 실패 = funding 무시(0, 보수)
        return 0


def cost_r(style, risk_pct, *, side=None, funding_rate: Optional[float] = None,
           expected_settle_crossings: Optional[int] = None) -> float:
    """진입 비용을 R(위험거리) 단위로 환산 = (2·fee + slippage_buffer + funding_term) / risk_pct.

      · fee = _fee_rate()(settings.fee_rate 승계) 왕복 → 2·fee
      · slippage_buffer = env CRYPTO_FEE_EDGE_SLIPPAGE_BUFFER(구 knob 승계, 기본 0.0005 — parity 조건)
      · funding_term = _side_sign(side)·funding_rate·settle_교차횟수
        (funding_rate None → 0 = parity: 구 fee_edge 도 funding 미반영. scalp/day 교차 0 → funding 0)

    risk_pct = |entry − sl|/entry (구 fee_edge risk_pct 와 동일 단위). risk_pct≤0/비유한 → 0.0
    (호출부가 compute_rr None 으로 이미 fail-CLOSED — cost_r 는 유효 geometry 와만 페어된다)."""
    try:
        rp = float(risk_pct)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(rp) or rp <= 0.0:
        return 0.0
    base = 2.0 * _fee_rate() + _slippage_buffer()
    fund = 0.0
    if funding_rate is not None:
        try:
            fr = float(funding_rate)
        except (TypeError, ValueError):
            fr = 0.0
        if math.isfinite(fr) and fr != 0.0:
            cx = (expected_settle_crossings if expected_settle_crossings is not None
                  else _style_settle_crossings(style))
            try:
                fund = _side_sign(side) * fr * float(cx)
            except (TypeError, ValueError):
                fund = 0.0
    return (base + fund) / rp


def cost_r_from_geometry(entry, sl, style, side, *, funding_rate: Optional[float] = None,
                         expected_settle_crossings: Optional[int] = None) -> float:
    """진입 계획 geometry(entry, sl)에서 risk_pct 산출 → cost_r. degenerate → 0.0
    (호출부가 compute_rr None 으로 fail-CLOSED). 3점 EV 게이트 + fee_edge 재배선 공용 seam."""
    try:
        e = float(entry)
        s = float(sl)
    except (TypeError, ValueError):
        return 0.0
    if not (math.isfinite(e) and math.isfinite(s)) or e <= 0.0:
        return 0.0
    return cost_r(style, abs(e - s) / e, side=side, funding_rate=funding_rate,
                  expected_settle_crossings=expected_settle_crossings)


def breakeven_win_rate(rr: Optional[float], cost_r: float = 0.0) -> Optional[float]:
    """진입 손익분기 승률 p* = (1 + cost_r)/(rr + 1) — EV(p*, rr, cost_r)=0 인 승률.
    구 fee_edge_gate `breakeven_wr=(risk+cost)/(reward+risk)` 와 **동일량**(research §C E3 등가).
    rr None → None(산출불가). (파라미터 cost_r=위 cost_r() 산출값; 함수명과 동일 라벨은 EV 축 SSOT 명명.)"""
    if rr is None:
        return None
    try:
        r = float(rr)
    except (TypeError, ValueError):
        return None
    denom = r + 1.0
    if denom <= 0.0:
        return None
    return (1.0 + float(cost_r)) / denom


def entry_ev(rr: Optional[float], p_win: Optional[float] = None,
             cost_r: float = 0.0, loss_r: float = _EV_LOSS_R) -> Optional[float]:
    """진입 기대값 EV(R 단위) = p_win×RR − (1−p_win)×loss_r − cost_r. rr None → None.
    p_win None → default_win_prior(). p 는 (0,1) 로 클램프 — **default 경로 포함**(미래 Stage-2 에서
    default_win_prior 가 cohort 값 p=1.0 반환 시 EV=RR 폭주 방어, quant-reviewer S3 2026-07-05).
    cost_r(E3, 2026-07-12): fee/slippage/funding R-환산 비용. **기본 0.0 → 기존 호출부 byte-identical**."""
    if rr is None:
        return None
    p = default_win_prior() if p_win is None else float(p_win)
    p = min(max(p, 1e-6), 1.0 - 1e-6)
    return p * float(rr) - (1.0 - p) * float(loss_r) - float(cost_r)


def is_negative_ev(rr: Optional[float], p_win: Optional[float] = None,
                   cost_r: float = 0.0) -> bool:
    """진입 −EV 하드플로어 판정. rr None(산출불가) → True(거부, 현행 `rr is None` 거부 보존).
    p_win 기본(default_win_prior)·cost_r=0 → EV<0 ⟺ RR<SEQ_RR_ABS_MIN ⟺ 현행 grade_from_rr=='poor' 컷.
    ⚠️ **거동 동치 범위(2-lens REFUTE 실측 2026-07-05)**: default SEQ_RR_ABS_MIN=1.0(라이브)·cost_r=0 에선
    p=0.5(정확 이진)라 round-3 격자 전 rr 에서 **byte-identical**(발산 0, 실측). env override(≠1.0)로 p 가
    비이진이면 rr==SEQ_RR_ABS_MIN 경계 1틱에서 발산 가능(신 컷이 미세 보수적=더 거부, 진입 1건·자금영향 0).
    cost_r>0(E3 3점 주입) → breakeven_wr 상승 = 일방 stricter(fee 반영, research §C filled BP=0)."""
    ev = entry_ev(rr, p_win, cost_r=cost_r)
    return ev is None or ev < 0.0


# ── graded −EV floor (2026-07-15, "신호는 열고 사이즈로 차별") ────────────────────────
# is_negative_ev(EV<0) 이진 차단 대신 **deep(구조적 garbage)만 hard**, 얕은 −EV 는 열되 작게.
# fee_edge 단일 soft 경로(garbage=hard/marginal=size↓, gate_policy)와 완전 대칭.

def ev_deep_floor_r() -> float:
    """deep −EV 하드플로어 (R 단위, 양수 크기 — deep ⟺ EV < −floor).

    env CRYPTO_EV_DEEP_FLOOR_R default **0.20**. 근거(0-A, 정책값이지만 직관 아님):
    baseline p_win 0.505·cost0 에서 기존 garbage 마커 — seq drop_rr 0.5(rr<0.5→EV≈−0.24R)·
    fee drop_floor be_wr 0.62(rr<0.61→EV≈−0.19R) — 대역(−0.19~−0.24R)에 정렬. 실측 전 잠정
    (gate_policy '정책 선택이지 코드 사실 아니다' 동일 도리, shadow 후 재fit). 음수/비유한 → default.
    """
    raw = os.getenv("CRYPTO_EV_DEEP_FLOOR_R")
    if raw not in (None, ""):
        try:
            v = float(raw)
            if math.isfinite(v) and v >= 0.0:
                return v
        except (TypeError, ValueError):
            pass
    return 0.20


def is_deep_negative_ev(rr: Optional[float], p_win: Optional[float] = None,
                        cost_r: float = 0.0) -> bool:
    """deep −EV(구조적 garbage) 판정 — enqueue/fire/seq **3점 hard floor SSOT**.
    EV < −ev_deep_floor_r() → True. rr None(산출불가) → True(현행 `is_negative_ev` reject 보존).
    얕은 −EV(−floor ≤ EV < 0)는 False → 호출부가 열되 작게(ev_soft_size_mult)."""
    ev = entry_ev(rr, p_win, cost_r=cost_r)
    return ev is None or ev < -ev_deep_floor_r()


def ev_soft_size_mult() -> float:
    """얕은 −EV 개방 사이즈 배수 (0<mult≤1). env CRYPTO_EV_SOFT_SIZE_MULT default **0.5**
    (fee_edge_soft_size_mult·gate_policy _seq_exec_size_mult 형제 정렬). 범위 밖 → default."""
    raw = os.getenv("CRYPTO_EV_SOFT_SIZE_MULT")
    if raw not in (None, ""):
        try:
            v = float(raw)
            if math.isfinite(v) and 0.0 < v <= 1.0:
                return v
        except (TypeError, ValueError):
            pass
    return 0.5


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
    "cost_r",
    "cost_r_from_geometry",
    "breakeven_win_rate",
]
