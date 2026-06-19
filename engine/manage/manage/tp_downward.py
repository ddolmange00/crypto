"""engine/execute/execution/tp_downward.py — EXHAUSTION TP 하향(조기익절) 판정(순수).

주인님 지시: 거래량 급감/장세 악화 시 TP 를 적절히 아래로 내려 확보. GPT-Pro 권고: TP 하향은
**EXHAUSTION(추세 죽음)에서만**, trend_alive 중엔 절대 금지(승자 조기컷 = [[feedback_early_exit_opportunity_cost]]).
또 현재가 안쪽으로는 절대 안 당김(즉시청산성 금지). default observe(데이터 축적 후 enforce).

EXHAUSTION = trend 미정렬 OR peak 대비 giveback 큼(되돌림). 이미 favorable_r≥lock_min 확보한
포지션이 추세 죽으면 TP 를 mark 쪽으로(단, mark 너머 유지) 당겨 익절 확보. RUNNER(adaptive_time_stop)
와 정반대 상태 — 한 cycle 에서 TP 상향과 동시 발생 금지(EXHAUSTION 이면 상향 안 일어남).

⚠️ 안전: 현재가 안쪽 금지 / no-retreat 무관(TP 는 양방향이나 enforce 시 호출자 가드) / 닫힌봉·현재
snapshot 만. 본 모듈 순수 — 호출자가 observe/enforce 분기.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


def tp_downward_mode() -> str:
    """off | observe | enforce. default observe — 승자컷 위험(GPT 권고: 데이터 검증 후 enforce)."""
    raw = os.getenv("CRYPTO_TP_DOWNWARD_MODE", "observe").strip().lower()
    return raw if raw in ("off", "observe", "enforce") else "observe"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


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
) -> TPDownDecision:
    """EXHAUSTION 시 TP1/TP2 하향(조기익절) 제안. RUNNER/미입증/현재가안쪽 → no-op.

    Args:
        side: "long"/"short". trend_aligned: 추세 정렬(None=미상).
        favorable_r/max_favorable_r: 현재/peak R. take_profit_*: 현재 TP.
    """
    is_long = str(side).lower() == "long"
    lock_min_r = _env_float("CRYPTO_TP_DOWN_LOCK_MIN_R", 1.0)
    giveback_cap = _env_float("CRYPTO_TP_DOWN_GIVEBACK_R", 0.5)
    atr_mult = _env_float("CRYPTO_TP_DOWN_ATR_MULT", 0.5)

    if mark is None or mark <= 0 or atr is None or atr <= 0:
        return TPDownDecision(False, reason="no_mark_or_atr")
    fav = favorable_r
    if fav is None or fav < lock_min_r:
        # 아직 확보 이익 부족 → 하향 안 함(어설픈 조기익절 방지).
        return TPDownDecision(False, reason=f"not_enough_profit:fav={fav}<{lock_min_r}")

    # EXHAUSTION 판정: 추세 죽음(미정렬) OR peak 대비 큰 되돌림. trend_aligned=True AND giveback 작음
    # = RUNNER → TP 하향 금지(승자컷 방지).
    peak = max_favorable_r if max_favorable_r is not None else fav
    giveback = max(0.0, float(peak) - float(fav))
    runner = (trend_aligned is True) and (giveback <= giveback_cap)
    if runner:
        return TPDownDecision(False, reason="runner_no_lower")

    offset = atr_mult * float(atr)
    if is_long:
        candidate = mark + offset
        # 현재가 안쪽 금지(candidate>mark 보장) + 실제 하향일 때만(candidate<old_tp).
        new_tp1 = candidate if (take_profit_1 is not None and candidate < take_profit_1 and candidate > mark) else None
        new_tp2 = candidate if (take_profit_2 is not None and candidate < take_profit_2 and candidate > mark) else None
    else:
        candidate = mark - offset
        new_tp1 = candidate if (take_profit_1 is not None and candidate > take_profit_1 and candidate < mark) else None
        new_tp2 = candidate if (take_profit_2 is not None and candidate > take_profit_2 and candidate < mark) else None

    if new_tp1 is None and new_tp2 is None:
        return TPDownDecision(False, reason="no_downward_room")
    return TPDownDecision(
        True, new_tp1=new_tp1, new_tp2=new_tp2,
        reason=f"exhaustion_lower:giveback={giveback:.2f},trend_aligned={trend_aligned}")


__all__ = ["tp_downward_mode", "TPDownDecision", "evaluate_tp_downward"]
