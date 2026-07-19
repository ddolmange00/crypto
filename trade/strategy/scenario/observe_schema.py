"""A-F1 — 관찰 집중 스키마 + focus 심볼 SSOT (Phase F).

대시보드 observe_panel / plan_brief / entry_decision 관측 필드 계약.
발주·리스크 경로 무변경 (표시·진단 전용).

## Decision 스키마 (최소 키)
| key | 의미 | 소스 |
|---|---|---|
| archetype | 출구/학습 귀속 버킷 | scenario_type → archetype_for_scenario_type |
| trade_style | scalp/day/swing | ZoneScenario / signal |
| sl_basis | 진입 SL 근거 라벨 | TradeSignal.sl_basis (scenario_structural / own_level 등) |
| planned_rr | 도면 계획 RR | enter1/sl/tp 기하 |
| confirm_mode | zone_touch / retest_reclaim | confirm.py |
| confirm_result | pending / confirmed / n/a | queue state + confirm_mode |
| queue_state | WATCH…ENTER_1… | scenario_queue |
| leg_policy | single / scale_in / pyramid | ZoneScenario |
| entry_mode | limit / stop / market | ZoneScenario |
| strategy_id | 소유 전략 | StrategySpec |

## Focus
Settings.symbols (default 6: BTC ETH SOL XRP BNB DOGE).
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from trade.strategy.scenario.types import SL_BASIS_SCENARIO_STRUCTURAL

# 스키마 버전 — 대시보드/export 소비자가 깨지지 않게 문서·테스트 pin
OBSERVE_DECISION_SCHEMA_VERSION = "observe_decision.v1"

# 필수 키 (빈 값이어도 키 존재)
DECISION_SCHEMA_KEYS: Tuple[str, ...] = (
    "archetype",
    "trade_style",
    "sl_basis",
    "planned_rr",
    "confirm_mode",
    "confirm_result",
    "queue_state",
    "leg_policy",
    "entry_mode",
    "strategy_id",
    "scenario_type",
    "observe_family",
    "manage_tp_profile",
    "manage_trail_profile",
    # OWNER Phase B/C/E
    "entry_band1",
    "entry_band2",
    "force_at_edge",
    "invalidation",
    "scenario_id",
)

DEFAULT_FOCUS_SYMBOLS: Tuple[str, ...] = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT",
)


def resolve_focus_symbols(focus_symbols: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    """집중 관찰 심볼 슬롯. Settings.symbols → default 6."""
    if focus_symbols:
        out = tuple(str(s).strip().upper() for s in focus_symbols if str(s).strip())
        if out:
            return out
    try:
        from config.settings import Settings
        syms = tuple(str(s).strip().upper() for s in (Settings.symbols or ()) if str(s).strip())
        if syms:
            return syms
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_FOCUS_SYMBOLS


def planned_rr_from_coords(
    enter1: Any,
    sl: Any,
    tp: Any,
    side: Any = "long",
) -> Optional[float]:
    """도면 계획 RR. 좌표 무효 → None."""
    try:
        e, s, t = float(enter1), float(sl), float(tp)
    except (TypeError, ValueError):
        return None
    if not all(x == x and x > 0 for x in (e, s, t)):
        return None
    side_l = str(side or "long").lower()
    if side_l == "short":
        risk, rew = (s - e), (e - t)
    else:
        risk, rew = (e - s), (t - e)
    if risk <= 0 or rew != rew:
        return None
    return round(rew / risk, 4)


def confirm_result_from_state(
    queue_state: Any,
    confirm_mode: Any = "",
) -> str:
    """큐 상태 → 확증 결과 라벨.

    confirmed: ENTER_1/ENTER_2/MANAGE (무장·이후)
    pending: WATCH/APPROACH/RETESTING/BROKEN (확증 전)
    aborted: ABORT
    n/a: 상태 없음
    """
    st = str(queue_state or "").strip().upper()
    if not st:
        return "n/a"
    if st in ("ENTER_1", "ENTER_2", "MANAGE", "RECLAIMED"):
        return "confirmed"
    if st == "ABORT":
        return "aborted"
    if st in ("WATCH", "APPROACH_CONFIRM", "RETESTING", "BROKEN"):
        return "pending"
    return "n/a"


def build_decision_schema_fields(row: Mapping[str, Any]) -> Dict[str, Any]:
    """observe row / queue rec → decision 스키마 dict (키 항상 존재)."""
    side = row.get("side")
    e1 = row.get("enter1")
    sl = row.get("sl") if row.get("sl") is not None else row.get("structural_sl")
    tp = row.get("tp1") if row.get("tp1") is not None else row.get("tp")
    scn_type = str(row.get("scenario_type") or row.get("route_type") or "")
    arch = str(row.get("exit_archetype") or row.get("archetype") or "")
    if not arch and scn_type is not None:
        try:
            from trade.strategy.scenario.types import archetype_for_scenario_type
            arch = archetype_for_scenario_type(scn_type)
        except Exception:  # noqa: BLE001
            arch = ""
    qstate = row.get("queue_state") or row.get("state")
    cmode = str(row.get("confirm_mode") or "")
    planned = row.get("planned_rr")
    if planned is None:
        planned = planned_rr_from_coords(e1, sl, tp, side)
    return {
        "schema_version": OBSERVE_DECISION_SCHEMA_VERSION,
        "archetype": arch or None,
        "trade_style": row.get("trade_style") or None,
        "sl_basis": row.get("sl_basis") or (
            SL_BASIS_SCENARIO_STRUCTURAL if (e1 is not None and sl is not None) else None
        ),
        "planned_rr": planned,
        "confirm_mode": cmode or None,
        "confirm_result": confirm_result_from_state(qstate, cmode),
        "queue_state": str(qstate) if qstate else None,
        "leg_policy": row.get("leg_policy") or None,
        "entry_mode": row.get("entry_mode") or None,
        "strategy_id": row.get("strategy_id") or None,
        "scenario_type": scn_type or None,
        "observe_family": row.get("observe_family") or None,
        "manage_tp_profile": row.get("manage_tp_profile") or None,
        "manage_trail_profile": row.get("manage_trail_profile") or None,
        "entry_band1": row.get("entry_band1"),
        "entry_band2": row.get("entry_band2"),
        "force_at_edge": row.get("force_at_edge", True) if row.get("entry_band1") is not None else row.get("force_at_edge"),
        "invalidation": row.get("invalidation"),
        "scenario_id": row.get("scenario_id") or None,
    }


def empty_decision_schema() -> Dict[str, Any]:
    """빈 슬롯용 — 키 존재·값 None."""
    d = {k: None for k in DECISION_SCHEMA_KEYS}
    d["schema_version"] = OBSERVE_DECISION_SCHEMA_VERSION
    d["confirm_result"] = "n/a"
    return d


__all__ = [
    "OBSERVE_DECISION_SCHEMA_VERSION",
    "DECISION_SCHEMA_KEYS",
    "DEFAULT_FOCUS_SYMBOLS",
    "resolve_focus_symbols",
    "planned_rr_from_coords",
    "confirm_result_from_state",
    "build_decision_schema_fields",
    "empty_decision_schema",
]
