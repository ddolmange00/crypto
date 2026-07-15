"""engine/manage/manage/exit_route_prior.py — ⑤-P4 archetype 출구 라우팅 관측 (record-only).

⑤ 포지션관리 A→A' 슬라이스 ⑤-P4. 설계 SSOT = flow/09_manage/structure.md §6.

## 왜 (진짜 갭)
출구머신(chandelier trail · adaptive time-stop · breakeven-R)이 전부 scenario-agnostic — Position.scenario_type
(S0a carry)이 도착해 있는데도 trail/time-stop/BE 가 진입 archetype 과 무관하게 generic(signal_engine) 으로만
라우팅된다(대표님 '시나리오 베이스 동적관리' 비전의 핵심 공백). ⑤-P4 = scenario_type→archetype 분류 후,
archetype 별 출구 파라미터가 '무엇일지'를 현재 generic 실값과 **나란히** would_manage_route 로 산출 — S4/S5
enforce 의 archetype별 출구 cohort 토대. **실 출구액션(SL/TP/time-stop/trail/BE)은 1줄도 안 건드림(byte-identical).**

## 신규 수학 0 (이중구현 회피)
archetype prior 값은 새 매직넘버가 아니라 *기존 엔진 prior 재사용* — _ARCH_PROXY_ENGINE 으로 archetype 을 대표
엔진(이미 exit_profile._ENGINE_PROFILE / adaptive_time_stop._ENGINE_EXTEND_CAP 에 값 보유)에 매핑하고, 기존
resolve_chandelier_mult / resolve_be_trigger_r / evaluate_time_stop_extension / compute_chandelier_sl /
ratchet_breakeven_stop 체인을 그 좌표로 재호출한다. generic 값은 동일 체인을 position.signal_engine 으로 재호출
→ 같은 clamp/profile/vol 경로 통과(divergence 진실성 — margin/divergence 함정 회피).

## observe-safe 불변식
- mutate 0: update_recent_extreme / set_stop_loss / apply_chandelier_trailing / apply_breakeven_r 절대 미호출.
  compute_chandelier_sl(순수)·ratchet_breakeven_stop(순수 read, max/min 반환)·evaluate_time_stop_extension
  (frozen TimeStopDecision) 만.
- 신규 토글 0(도리#6): 항상 산출(호출부에서 fail-soft try/except). 수치=문헌/설계 prior(0-A, IC-reweightable,
  데이터 재보정=Stage2). archetype prior 근거: BREAKOUT_RETEST/MOMENTUM_BREAKDOWN=추세지속(넓은 trail 2.75·
  긴 cap 240·늦은 BE 1.0R), SWEEP_RECLAIM=reversal(2.5/240/0.9), MR_BOUNCE=평균회귀(타이트 1.5·연장금지 cap 0·
  BE 0.8R[W3]). 값은 exit_profile/_ENGINE_EXTEND_CAP 의 proxy 엔진 프로필에서 그대로 온다.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

from trade.strategy.scenario.types import (
    ARCH_BREAKOUT_RETEST, ARCH_MOMENTUM_BREAKDOWN, ARCH_MR_BOUNCE, ARCH_SWEEP_RECLAIM,
    ARCH_TREND_CONTINUATION, ARCH_IMPULSE, ARCH_VPVR_BOUNCE,
    archetype_for_scenario_type,
)

# archetype → 대표 엔진(기존 prior 좌표). archetype prior 를 *신규 수치 없이* 기존 엔진 프로필로 산출:
#   breakout_retest    → TrendPullback    (2.75 trail / 1.0 BE / 240 cap)
#   momentum_breakdown → Breakdown        (2.75 / 1.0 / 240)
#   sweep_reclaim      → WyckoffSpring    (2.5  / 0.9 / 240)
#   mr_bounce          → FundingContrarian(1.5  / 0.8 / 0=연장금지)  # W3(2026-07-08): BE 0.4→0.8R
# 신규 아키타입(2026-07-15, §7-10 exit-observe 정합): trend_continuation·impulse=추세계열 → TrendPullback
# proxy(let-winners-run 2.75/240; 미등록 시 MR-tight 폴백=winner 조기컷 관측 오염). vpvr_bounce=MR 반등 →
# FundingContrarian(POC 회귀 tight, 기존 default 와 동일하나 명시).
_ARCH_PROXY_ENGINE = {
    ARCH_BREAKOUT_RETEST: "TrendPullback",
    ARCH_MOMENTUM_BREAKDOWN: "Breakdown",
    ARCH_SWEEP_RECLAIM: "WyckoffSpring",
    ARCH_MR_BOUNCE: "FundingContrarian",
    ARCH_TREND_CONTINUATION: "TrendPullback",
    ARCH_IMPULSE: "TrendPullback",
    ARCH_VPVR_BOUNCE: "FundingContrarian",
}


def classify_archetype(scenario_type: Optional[str]) -> str:
    """scenario_type → 출구 archetype(types.py SSOT 위임). None/빈값/미인식 → MR_BOUNCE 보수 폴백."""
    return archetype_for_scenario_type(scenario_type)


def would_manage_route(
    *,
    position: Any,
    atr: Optional[float],
    trend_aligned: Optional[bool],
    fav_r: Optional[float],
    max_fav_r: Optional[float],
    hold_minutes: int,
    native_max_hold: Optional[int],
    freeze: bool = False,
    cvd_div: Optional[float] = None,
    cvd_z: Optional[float] = None,
) -> Dict[str, Any]:
    """archetype 출구 라우팅이 '무엇일지' 산출(record-only). 실액션·mutate 0 — 순수 read 산출만.

    각 축(trail mult/SL · BE proof_R/SL · time-stop cap)을 archetype proxy 엔진과 현 generic(signal_engine)
    으로 *동일 helper* 재호출해 나란히 반환 → cohort 가 'archetype 라우팅 vs 현 generic' divergence 직접 측정.
    native_max_hold None(_tb disabled)이면 time-stop mirror 생략(would/gen_time_* = None).
    """
    from trade.execute.base import PositionSide
    from trade.execute.exit_profile import (
        resolve_be_trigger_r, resolve_chandelier_mult,
    )
    from .breakeven_r import ratchet_breakeven_stop, trigger_multiple
    from .chandelier_stop import compute_chandelier_sl, get_atr_mult

    is_long = position.side == PositionSide.LONG
    side_lc = "long" if is_long else "short"
    scn = str(getattr(position, "scenario_type", "") or "")
    # A-E1: 스탬프된 exit_archetype 우선(재유도 금지) — 없으면 scenario_type 분류
    from trade.manage.scenario_inherit import resolve_exit_archetype
    arch = resolve_exit_archetype(position)
    proxy_eng = _ARCH_PROXY_ENGINE.get(arch, "FundingContrarian")
    style = getattr(position, "trade_style", None)
    gen_eng = str(getattr(position, "signal_engine", "") or "")
    # A-E1 manage 힌트 (이름만 — 수치 prior 는 여전히 archetype proxy; 힌트는 cohort/대시보드 소비)
    _mtp = str(getattr(position, "manage_tp_profile", "") or "")
    _mtr = str(getattr(position, "manage_trail_profile", "") or "")
    _leg = str(getattr(position, "leg_policy", "") or "")
    _emode = str(getattr(position, "entry_mode", "") or "")

    # --- trail mult (archetype proxy vs generic signal_engine) — 동일 resolve_chandelier_mult 체인 ---
    _atr_mult_default = get_atr_mult()
    would_trail_mult = resolve_chandelier_mult(proxy_eng, style, _atr_mult_default)
    gen_trail_mult = resolve_chandelier_mult(gen_eng, style, _atr_mult_default)
    extreme = position.recent_high if is_long else position.recent_low
    _can_sl = bool(atr) and extreme is not None and not freeze
    would_trail_sl = compute_chandelier_sl(side_lc, extreme, atr, would_trail_mult) if _can_sl else None
    gen_trail_sl = compute_chandelier_sl(side_lc, extreme, atr, gen_trail_mult) if _can_sl else None

    # --- BE proof_R (archetype vs generic) + 순수 ratchet BE SL(엔진무관, read-only max/min) ---
    _be_default = trigger_multiple()
    would_be_r = resolve_be_trigger_r(proxy_eng, style, _be_default)
    gen_be_r = resolve_be_trigger_r(gen_eng, style, _be_default)
    would_be_sl = ratchet_breakeven_stop(position) if not freeze else None

    # --- time-stop cap (archetype vs generic) — native 미상이면 mirror 생략 ---
    would_time_cap: Optional[int] = None
    gen_time_cap: Optional[int] = None
    would_time_ext: Optional[bool] = None
    gen_time_ext: Optional[bool] = None
    if native_max_hold is not None:
        from .adaptive_time_stop import evaluate_time_stop_extension
        # S4-b: 여기선 style bound 미적용 — 이 함수는 record-only 로 *archetype vs generic 엔진 라우팅*
        # prior 를 비교하는 게 목적(style 직교). live 경로(position_monitor)만 style cap bound 적용.
        _would = evaluate_time_stop_extension(
            engine_name=proxy_eng, native_max_hold=native_max_hold, favorable_r=fav_r,
            max_favorable_r=max_fav_r, trend_aligned=trend_aligned, hold_minutes=hold_minutes)
        _gen = evaluate_time_stop_extension(
            engine_name=gen_eng, native_max_hold=native_max_hold, favorable_r=fav_r,
            max_favorable_r=max_fav_r, trend_aligned=trend_aligned, hold_minutes=hold_minutes)
        would_time_cap, would_time_ext = _would.effective_max_hold, _would.extended
        gen_time_cap, gen_time_ext = _gen.effective_max_hold, _gen.extended

    # --- ⑤-P3: spot-perp CVD flow 컨텍스트 (annotation, CVD 단독 무효화 금지) ---
    # 보유 포지션 *반대* flow(long+div<0 / short+div>0) = 보유논리 역행(exit 확증 후보) → cohort flow 축.
    # div=spot흡수(+)/분산(−) 부호(cvd_imbalance SSOT). cvd_div None/비유한 → None(미관측 폴백).
    cvd_opposes: Optional[bool] = None
    if cvd_div is not None and math.isfinite(float(cvd_div)):
        cvd_opposes = (float(cvd_div) < 0.0) if is_long else (float(cvd_div) > 0.0)

    return {
        "archetype": arch, "scenario_type": scn, "signal_engine": gen_eng, "proxy_engine": proxy_eng,
        "would_trail_mult": would_trail_mult, "gen_trail_mult": gen_trail_mult,
        "would_trail_sl": would_trail_sl, "gen_trail_sl": gen_trail_sl,
        "would_be_proof_r": would_be_r, "gen_be_proof_r": gen_be_r, "would_be_sl": would_be_sl,
        "would_time_cap_min": would_time_cap, "gen_time_cap_min": gen_time_cap,
        "would_time_extended": would_time_ext, "gen_time_extended": gen_time_ext,
        "native_max_hold": native_max_hold, "freeze": bool(freeze),
        "cvd_div": cvd_div, "cvd_z": cvd_z, "cvd_opposes_position": cvd_opposes,
        # A-E1: 시나리오/전략 manage 상속 힌트 (record-only surface)
        "exit_archetype": arch,
        "leg_policy": _leg or None,
        "entry_mode": _emode or None,
        "manage_tp_profile": _mtp or None,
        "manage_trail_profile": _mtr or None,
        "structural_invalidation": getattr(position, "structural_invalidation", None),
        "confirm_mode": str(getattr(position, "confirm_mode", "") or "") or None,
    }


__all__ = ["classify_archetype", "would_manage_route"]
