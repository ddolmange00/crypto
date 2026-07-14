"""engine/manage/manage/tp_downward.py — EXHAUSTION TP 하향(조기익절) 판정(순수).

주인님 지시: 거래량 급감/장세 악화 시 TP 를 적절히 아래로 내려 확보. TP 하향은
**EXHAUSTION(추세 죽음)에서만**, trend_alive 중엔 절대 금지(승자 조기컷 = [[feedback_early_exit_opportunity_cost]]).
또 현재가 안쪽으로는 절대 안 당김(즉시청산성 금지).
R9(2026-06-23, 대표님 도리): observe 중간상태 제거 — on/off live 고정(default ON). 위험=기회비용
(승자 조기컷)이지 안전 아님 — RUNNER 보호(trend_alive 금지) + SL-이익측 가드로 검증설계 live. cohort=Stage 2.

EXHAUSTION = trend 미정렬 OR peak 대비 giveback 큼(되돌림). 이미 favorable_r≥lock_min 확보한
포지션이 추세 죽으면 TP 를 mark 쪽으로(단, mark 너머 유지) 당겨 익절 확보. RUNNER(adaptive_time_stop)
와 정반대 상태 — 한 cycle 에서 TP 상향과 동시 발생 금지(EXHAUSTION 이면 상향 안 일어남).

⚠️ 안전: 현재가 안쪽 금지 / no-retreat 무관(TP 는 양방향) / 닫힌봉·현재 snapshot 만. 본 모듈 순수 —
호출자(position_monitor)가 tp_downward_enabled() on/off 분기(R9: observe 중간상태 없음).
⚠️ TP-vs-SL geometry 가드(2026-06-22 미러스윕 #12, Codex thread 019eec15 적발 S2): SL 이 BE/트레일로
ratchet 되어 mark 위(롱)로 올라간 뒤 mark 가 그 아래로 되돌아온 1-cycle window(SL-hit defer)에서, candidate>mark
만으론 TP 가 *현재 SL 너머 손실측*으로 내려갈 수 있다(롱 candidate<stop_loss). `stop_loss` 제공 시 candidate 를
SL 의 이익측으로 강제(롱 candidate>stop_loss·숏 candidate<stop_loss) — pure function 자체에서 correct-by-construction.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional


def tp_downward_enabled() -> bool:
    """on/off (default ON=live TP 하향). R9(2026-06-23, 대표님 도리): observe 중간상태 제거 —
    검증설계 live 고정(RUNNER 보호+SL-가드). off(env CRYPTO_TP_DOWNWARD_ENABLED=0)=rollback(하향 안 함)."""
    raw = os.getenv("CRYPTO_TP_DOWNWARD_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):   # Codex S2: NaN/inf 차단(외부 env 오염 → lock/giveback/atr 왜곡 방지)
        return default
    return v


@dataclass(frozen=True)
class TPDownDecision:
    should_lower: bool
    new_tp1: Optional[float] = None
    new_tp2: Optional[float] = None
    reason: str = ""


def evaluate_tp_downward(
    *,
    side: str,
    mark: float,
    atr: Optional[float],
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    trend_aligned: Optional[bool],
    take_profit_1: Optional[float],
    take_profit_2: Optional[float],
    stop_loss: Optional[float] = None,
    runner: Optional[bool] = None,
    conviction: Optional[float] = None,
) -> TPDownDecision:
    """EXHAUSTION 시 TP1/TP2 하향(조기익절) 제안. RUNNER/미입증/현재가안쪽 → no-op.

    Args:
        side: "long"/"short". trend_aligned: 추세 정렬(None=미상).
        favorable_r/max_favorable_r: 현재/peak R. take_profit_*: 현재 TP.
        runner: **M-B classify_state SSOT 주입**(2026-07-12). 프로덕션(check_and_act)은 이 값(TREND_ALIVE
            여부)을 넘겨 RUNNER 를 독립 재계산하지 않는다(5곳 중복·same-tick 모순 제거). None(직접/레거시
            호출)이면 내부 판정(giveback_cap = 통합 env CRYPTO_MANAGE_GIVEBACK_CAP, 구 CRYPTO_TP_DOWN_GIVEBACK_R
            deprecated → CRYPTO_ATS_GIVEBACK_R fallback).
    """
    is_long = str(side).lower() == "long"
    lock_min_r = _env_float("CRYPTO_TP_DOWN_LOCK_MIN_R", 1.0)
    atr_mult = _env_float("CRYPTO_TP_DOWN_ATR_MULT", 0.5)

    if mark is None or mark <= 0 or atr is None or atr <= 0:
        return TPDownDecision(False, reason="no_mark_or_atr")
    fav = favorable_r
    if fav is None or fav < lock_min_r:
        # 아직 확보 이익 부족 → 하향 안 함(어설픈 조기익절 방지).
        return TPDownDecision(False, reason=f"not_enough_profit:fav={fav}<{lock_min_r}")

    # EXHAUSTION 판정 = classify_state SSOT. trend_aligned=True AND giveback 작음 = RUNNER(TREND_ALIVE)
    # → TP 하향 금지(승자컷 방지). runner 주입이면 재계산 안 함(단일 SSOT); None 이면 내부 판정.
    # ⚠️ 이 지점은 fav≥lock_min_r(≥1.0>proof 0.5)라 classify_state 의 proof 조건은 이미 충족(동치).
    peak = max_favorable_r if max_favorable_r is not None else fav
    giveback = max(0.0, float(peak) - float(fav))
    # §8 결정16(2026-07-14): 다인자 conviction 우선(조야한 trend_aligned/runner 상위 — 모멘텀·구조 연속).
    #   conviction≥θ = 추세 살아있음 → runner → TP 하향 금지(러너 더 먹기). winner-timing(time-stop) 동형.
    #   proof 안전게이트(fav≥lock_min_r, 위 :83)는 이미 통과. SL 안 넓힘(하향은 TP 만 조정). None → runner 폴백.
    _conv = conviction
    if _conv is not None and isinstance(_conv, (int, float)) and math.isfinite(_conv):
        from trade.manage.manage_conviction import manage_tp_downward_conviction_theta
        runner = float(_conv) >= manage_tp_downward_conviction_theta()
    elif runner is None:
        from trade.manage.lifecycle_state import manage_giveback_cap
        runner = (trend_aligned is True) and (giveback <= manage_giveback_cap())
    if runner:
        return TPDownDecision(False, reason="runner_no_lower")

    offset = atr_mult * float(atr)
    if is_long:
        candidate = mark + offset
        # 현재가 안쪽 금지(candidate>mark) + 실제 하향(candidate<old_tp) + SL 이익측 강제(candidate>SL).
        # _sl_ok: SL 미제공(None)이면 skip(하위호환). 제공 시 ratchet-SL 너머 손실측 TP 차단(S2 가드).
        _sl_ok = stop_loss is None or candidate > stop_loss
        new_tp1 = candidate if (take_profit_1 is not None and candidate < take_profit_1 and candidate > mark and _sl_ok) else None
        new_tp2 = candidate if (take_profit_2 is not None and candidate < take_profit_2 and candidate > mark and _sl_ok) else None
    else:
        candidate = mark - offset
        _sl_ok = stop_loss is None or candidate < stop_loss
        new_tp1 = candidate if (take_profit_1 is not None and candidate > take_profit_1 and candidate < mark and _sl_ok) else None
        new_tp2 = candidate if (take_profit_2 is not None and candidate > take_profit_2 and candidate < mark and _sl_ok) else None

    if new_tp1 is None and new_tp2 is None:
        return TPDownDecision(False, reason="no_downward_room")
    return TPDownDecision(
        True, new_tp1=new_tp1, new_tp2=new_tp2,
        reason=f"exhaustion_lower:giveback={giveback:.2f},trend_aligned={trend_aligned}")


__all__ = ["tp_downward_enabled", "TPDownDecision", "evaluate_tp_downward"]
