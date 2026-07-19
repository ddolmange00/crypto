"""OWNER Phase C3 — 무효화 시 pending leg 전량 reap.

스톡봇 plan_reap 정합: plan_stop 돌파 시 아직 미체결 leg2/resting 을 취소·폐기.
순수 판정 + 큐 레코드 변이 헬퍼. 주문 취소는 호출부(loops/registry) 책임.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def price_breaks_invalidation(
    *,
    side: Any,
    mark: float,
    structural_sl: Any = None,
    invalidation: Any = None,
) -> bool:
    """가격이 무효선을 깨뜨렸는가."""
    stop = None
    if isinstance(invalidation, dict) and invalidation.get("price_stop") is not None:
        stop = invalidation.get("price_stop")
    if stop is None:
        stop = structural_sl
    try:
        m = float(mark)
        s = float(stop)
    except (TypeError, ValueError):
        return False
    if not (m > 0 and s > 0):
        return False
    side_l = str(side or "").strip().lower()
    if side_l in ("long", "buy"):
        return m <= s
    if side_l in ("short", "sell"):
        return m >= s
    return False


def should_reap_pending_legs(
    rec: Dict[str, Any],
    mark: Optional[float],
) -> Tuple[bool, str]:
    """큐 레코드 기준 pending leg2 폐기 여부.

    · state ∈ {WATCH, APPROACH_CONFIRM, ENTER_1} 이고 가격 무효 → reap
    · ENTER_1 에서 leg2 미발화(fired_legs 에 leg2 없음) + SL 돌파 → reap (leg2 금지)
    · ENTER_2/MANAGE 이후 = 포지션 관리 층 소유 → False
    """
    if mark is None:
        return False, ""
    state = str(rec.get("state") or "")
    if state in ("ENTER_2", "MANAGE", "ABORT"):
        return False, ""
    if not price_breaks_invalidation(
        side=rec.get("side"),
        mark=float(mark),
        structural_sl=rec.get("structural_sl"),
        invalidation=rec.get("invalidation"),
    ):
        return False, ""
    fired = list(rec.get("fired_legs") or [])
    if state == "ENTER_1" and "leg2" not in fired:
        return True, "leg2_pending_sl_break"
    if state in ("WATCH", "APPROACH_CONFIRM", "RETESTING", "BROKEN"):
        return True, "pre_entry_invalidated"
    return True, "invalidation_reap"


def reap_targets_from_rec(rec: Dict[str, Any]) -> List[str]:
    """취소 대상 의도 라벨 목록 (호출부가 registry/cancel 에 매핑)."""
    targets = []
    fired = set(rec.get("fired_legs") or [])
    if "leg2" not in fired:
        targets.append("ladder_leg2")
    if "leg1" not in fired:
        targets.append("scenario_leg1_pending")
    return targets


def apply_reap_to_record(rec: Dict[str, Any], *, reason: str) -> Dict[str, Any]:
    """레코드에 reap 메타 스탬프 (in-place + return)."""
    rec["leg_reap"] = True
    rec["leg_reap_reason"] = str(reason or "invalidation")
    rec["pending_legs_cancelled"] = reap_targets_from_rec(rec)
    return rec


__all__ = [
    "price_breaks_invalidation",
    "should_reap_pending_legs",
    "reap_targets_from_rec",
    "apply_reap_to_record",
]
