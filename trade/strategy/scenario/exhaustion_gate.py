"""OWNER Phase A2 — 소진/클라이맥스 순방향 추종 차단 (돌파 빌더 유지).

계약(OWNER_TRADING_LIFECYCLE §3-5):
  · 돌파 + 여력·확증·소진 아님 → 허용
  · 레짐/페이즈 = climax·exhaustion + **같은 방향 추종** → intake skip / fire block
  · 스윕·소진 반전(끝에서 반대) → 허용

순수 판정. 주문 X. 빌더 내부 소진 필터(impulse/trend_continuation)를 **enqueue/fire 공통 하드 게이트**로 승격.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple


# 관측 패밀리/시나리오 타입: 끝물 순방향 추종 성격(차단 대상)
_CHASE_FAMILIES = frozenset({
    "trend_continuation",
    "impulse",
    "level_retest",  # breakout retest 도 소진 중 순방향이면 위험 — room 없을 때 차단
})
# 반전/스윕 — 소진 국면에서 **허용**(끝에서 반대)
_REVERSAL_FAMILIES = frozenset({
    "sweep",
    "mr",
    "vpvr_bounce",
})


def _side_l(side: Any) -> str:
    s = str(side or "").strip().lower()
    if s in ("long", "buy"):
        return "long"
    if s in ("short", "sell"):
        return "short"
    return s


def _is_exhaustion_state(tp: Any) -> bool:
    if tp is None:
        return False
    if bool(getattr(tp, "is_exhaustion", False)):
        return True
    phase = str(getattr(tp, "phase", "") or "").strip().lower()
    # distribution=상승 소진 · capitulation=하락 소진(진행) — 순방향 chase 위험
    if phase in ("distribution", "capitulation"):
        return True
    return False


def _direction_of_tp(tp: Any) -> str:
    """up|down|flat from TrendPhaseState."""
    d = str(getattr(tp, "direction", "") or "").strip().lower()
    if d in ("up", "down", "flat"):
        return d
    return "flat"


def _same_direction_chase(side: str, tp: Any) -> bool:
    """entry side 가 추세 방향과 같은 순방향 chase 인지."""
    d = _direction_of_tp(tp)
    if d == "up" and side == "long":
        return True
    if d == "down" and side == "short":
        return True
    # phase_bias 보조: direction flat 이어도 강한 bias 는 chase 로 본다
    try:
        bias = float(getattr(tp, "phase_bias", 0.0) or 0.0)
    except (TypeError, ValueError):
        bias = 0.0
    if side == "long" and bias >= 0.3:
        return True
    if side == "short" and bias <= -0.3:
        return True
    return False


def _family_of(scenario_type: Any = None, observe_family: Any = None,
               scenario_rec: Any = None) -> str:
    fam = str(observe_family or "").strip().lower()
    if fam:
        return fam
    if scenario_rec is not None and isinstance(scenario_rec, dict):
        fam = str(scenario_rec.get("observe_family") or "").strip().lower()
        if fam:
            return fam
        st = scenario_rec.get("scenario_type")
    else:
        st = scenario_type
    try:
        from trade.strategy.scenario.types import observe_family_for_scenario_type
        return str(observe_family_for_scenario_type(st) or "").strip().lower()
    except Exception:  # noqa: BLE001
        return ""


def should_block_exhaustion_chase(
    *,
    side: Any,
    snapshot: Any = None,
    trend_phase: Any = None,
    scenario_type: Any = None,
    observe_family: Any = None,
    scenario_rec: Any = None,
    engine: Any = None,
) -> Tuple[bool, str]:
    """소진 순방향 추종이면 (True, reason), 아니면 (False, "").

    trend_phase 미제공 시 snapshot.trend_phase 소비. 둘 다 없으면 **통과**(fail-open observe 결손 —
    빌더 내부 필터·room/EV 가 2차 방어). 반전 family 는 소진이어도 통과.
    """
    side_l = _side_l(side)
    if side_l not in ("long", "short"):
        return False, ""

    tp = trend_phase
    if tp is None and snapshot is not None:
        tp = getattr(snapshot, "trend_phase", None)
    if tp is None:
        return False, ""

    if not _is_exhaustion_state(tp):
        return False, ""

    fam = _family_of(scenario_type, observe_family, scenario_rec)
    # 스윕/MR/VPVR 반전 = 소진 끝에서 반대 포지션 허용
    if fam in _REVERSAL_FAMILIES:
        return False, ""
    # own_level 은 엔진 좌표 — 소진 chase 성격이 약함; engine 힌트 없으면 통과
    if fam == "own_level":
        return False, ""

    # 명시 반전 시나리오 타입(스윕 long/short 등)은 family 재유도 실패 시에도 허용
    st = str(scenario_type or (scenario_rec or {}).get("scenario_type") if isinstance(scenario_rec, dict) else "" or "").lower()
    if "sweep" in st or "vpvr" in st or "mean_reversion" in st:
        return False, ""

    # chase family 만 차단. 미분류(fam="") = 통과(빌더/room 이 2차 방어 — 과차단 방지)
    if fam not in _CHASE_FAMILIES:
        return False, ""

    if not _same_direction_chase(side_l, tp):
        # 소진이지만 반대 방향(반전 시도) → 허용
        return False, ""

    phase = str(getattr(tp, "phase", "") or "exhaustion")
    eng = str(engine or (scenario_rec or {}).get("engine") if isinstance(scenario_rec, dict) else "" or "")
    reason = f"exhaustion_chase:{phase}:{side_l}:{fam or 'unknown'}"
    if eng:
        reason = f"{reason}:{eng}"
    return True, reason


def exhaustion_entry_gate(rec: dict, mark: float, snapshot: Any = None) -> Optional[str]:
    """queue entry_gate_fn 호환: block reason str 또는 None.

    mark 미사용(가격 무관 국면 게이트). snapshot 주입 시 trend_phase 소비.
    """
    del mark
    blocked, reason = should_block_exhaustion_chase(
        side=rec.get("side"),
        snapshot=snapshot,
        scenario_rec=rec,
        engine=rec.get("engine"),
        scenario_type=rec.get("scenario_type"),
        observe_family=rec.get("observe_family"),
    )
    return reason if blocked else None


__all__ = [
    "should_block_exhaustion_chase",
    "exhaustion_entry_gate",
]
