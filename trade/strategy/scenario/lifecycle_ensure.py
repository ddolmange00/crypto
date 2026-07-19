"""OWNER lifecycle 필드 보장 — 큐 레코드/ZoneScenario 에 band·invalidation·enter2 백필.

재시작 전 영속 큐(entry_band1=None) · ownlevel 빌더 누락 · 합성 실패 잔존을 런타임에서 봉합.
순수 변이 헬퍼. 주문 X.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Union


def ensure_lifecycle_on_scenario(scenario: Any) -> Any:
    """ZoneScenario 객체에 band/invalidation/enter2/scale_in 보장."""
    if scenario is None:
        return None
    try:
        side = str(getattr(scenario, "side", "") or "").lower()
        enter1 = float(getattr(scenario, "enter1", 0) or 0)
        sl = float(getattr(scenario, "structural_sl", 0) or 0)
        atr = float(getattr(scenario, "atr", 0) or 0)
        enter2 = getattr(scenario, "enter2", None)
        fam = getattr(scenario, "observe_family", None) or ""
        st = getattr(scenario, "scenario_type", None) or ""
        sid = getattr(scenario, "strategy_id", None) or ""
        tp = float(getattr(scenario, "tp", 0) or 0)
    except (TypeError, ValueError):
        return scenario

    # enter2 필수
    if enter2 is None and enter1 > 0 and sl > 0:
        try:
            from trade.strategy.scenario.policy import scenario_synthesize_enter2
            scenario.enter2 = scenario_synthesize_enter2(enter1, sl, side)
            enter2 = scenario.enter2
        except Exception:  # noqa: BLE001
            pass
    try:
        from trade.strategy.scenario.policy import scenario_resolve_leg_policy
        scenario.leg_policy = scenario_resolve_leg_policy(
            enter2=getattr(scenario, "enter2", None), explicit="scale_in",
        )
        if scenario.leg_policy == "single":
            scenario.leg_policy = "scale_in"
    except Exception:  # noqa: BLE001
        scenario.leg_policy = "scale_in"

    # EntryBand
    if not getattr(scenario, "entry_band1", None) and enter1 > 0 and sl > 0:
        try:
            from trade.strategy.scenario.entry_band import bands_from_enters, plan_rr_at_full_fill
            from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw
            w1, w2 = _bw
            b1, b2 = bands_from_enters(
                enter1, float(enter2) if enter2 is not None else None, sl, side,
                atr=atr, w1=float(w1), w2=float(w2),
                observe_family=fam, scenario_type=st,
            )
            scenario.entry_band1 = b1.as_dict() if b1 else None
            scenario.entry_band2 = b2.as_dict() if b2 else None
            scenario.force_at_edge = True
            if not getattr(scenario, "wait_better_policy", None):
                scenario.wait_better_policy = "soft"
            if tp > 0:
                rr_w = plan_rr_at_full_fill(
                    b1, b2, sl, tp, side, conservative=True,
                    w1=float(w1), w2=float(w2), enter1=enter1, enter2=enter2,
                )
                if rr_w is not None:
                    scenario.plan_rr_at_full_fill_worst = float(rr_w)
        except Exception:  # noqa: BLE001
            pass

    # InvalidationSpec
    if not getattr(scenario, "invalidation", None) and sl > 0:
        try:
            from trade.strategy.scenario.invalidation import (
                build_invalidation_spec, KIND_STRUCTURAL_SWING, KIND_LEVEL_BREAK,
            )
            kind = KIND_LEVEL_BREAK if str(fam) in ("level_retest", "sweep") else KIND_STRUCTURAL_SWING
            spec = build_invalidation_spec(
                side=side, structural_sl=sl, kind=kind, anchor=sl,
                strategy_id=str(sid or ""),
                reason=f"{st or 'scenario'}:structural_sl",
            )
            scenario.invalidation = spec.as_dict() if spec else None
        except Exception:  # noqa: BLE001
            pass
    return scenario


def ensure_lifecycle_on_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    """큐 dict 레코드 인플레이스 백필."""
    if not isinstance(rec, dict):
        return rec
    try:
        side = str(rec.get("side") or "").lower()
        enter1 = float(rec.get("enter1") or 0)
        sl = float(rec.get("structural_sl") or 0)
        atr = float(rec.get("atr") or 0)
        enter2 = rec.get("enter2")
        fam = rec.get("observe_family") or ""
        st = rec.get("scenario_type") or ""
        sid = rec.get("strategy_id") or ""
        tp = float(rec.get("tp") or 0)
    except (TypeError, ValueError):
        return rec

    if enter2 is None and enter1 > 0 and sl > 0:
        try:
            from trade.strategy.scenario.policy import scenario_synthesize_enter2
            rec["enter2"] = scenario_synthesize_enter2(enter1, sl, side)
            enter2 = rec["enter2"]
        except Exception:  # noqa: BLE001
            pass
    try:
        from trade.strategy.scenario.policy import scenario_resolve_leg_policy
        rec["leg_policy"] = scenario_resolve_leg_policy(
            enter2=rec.get("enter2"), explicit="scale_in",
        )
        if rec.get("leg_policy") == "single":
            rec["leg_policy"] = "scale_in"
    except Exception:  # noqa: BLE001
        rec["leg_policy"] = "scale_in"

    if not rec.get("entry_band1") and enter1 > 0 and sl > 0:
        try:
            from trade.strategy.scenario.entry_band import bands_from_enters, plan_rr_at_full_fill
            from trade.execute.blended_avg_rr_gate import STATIC_BLENDED_LEG_WEIGHTS as _bw
            w1, w2 = _bw
            b1, b2 = bands_from_enters(
                enter1, float(enter2) if enter2 is not None else None, sl, side,
                atr=atr, w1=float(w1), w2=float(w2),
                observe_family=fam, scenario_type=st,
            )
            rec["entry_band1"] = b1.as_dict() if b1 else None
            rec["entry_band2"] = b2.as_dict() if b2 else None
            rec["force_at_edge"] = True
            rec.setdefault("wait_better_policy", "soft")
            if tp > 0:
                rr_w = plan_rr_at_full_fill(
                    b1, b2, sl, tp, side, conservative=True,
                    w1=float(w1), w2=float(w2), enter1=enter1, enter2=enter2,
                )
                if rr_w is not None:
                    rec["plan_rr_at_full_fill_worst"] = float(rr_w)
        except Exception:  # noqa: BLE001
            pass

    if not rec.get("invalidation") and sl > 0:
        try:
            from trade.strategy.scenario.invalidation import (
                build_invalidation_spec, KIND_STRUCTURAL_SWING, KIND_LEVEL_BREAK,
            )
            kind = KIND_LEVEL_BREAK if str(fam) in ("level_retest", "sweep") else KIND_STRUCTURAL_SWING
            spec = build_invalidation_spec(
                side=side, structural_sl=sl, kind=kind, anchor=sl,
                strategy_id=str(sid or ""),
                reason=f"{st or 'scenario'}:structural_sl",
            )
            rec["invalidation"] = spec.as_dict() if spec else None
        except Exception:  # noqa: BLE001
            pass
    return rec


def cancel_reaped_resting_legs(rec: Dict[str, Any], *, log: Any = None) -> int:
    """C3: leg_reap 스탬프된 레코드의 resting ladder_leg2 레지스트리 종결 마킹.

    실제 거래소 cancel 은 maker lifecycle loop 가 CANCELLED/CANCELED 상태를 소비.
    여기선 registry status + cancel_reason 스탬프(다음 pass 가 정리).
    """
    if not rec.get("leg_reap"):
        return 0
    n = 0
    reason = str(rec.get("leg_reap_reason") or "lifecycle_reap")
    try:
        from trade.execute.maker_order_registry import (
            INTENT_LADDER_LEG2,
            STATUS_CANCEL_REQUESTED,
            get_maker_working_order_registry,
        )
        reg = get_maker_working_order_registry()
        sym = str(rec.get("symbol") or "").upper()
        if not sym:
            return 0
        working = list(reg.working_orders_for(sym) or [])
        for w in working:
            try:
                if getattr(w, "intent", None) != INTENT_LADDER_LEG2:
                    continue
                coid = getattr(w, "client_order_id", None)
                if not coid:
                    continue
                # CANCEL_REQUESTED → maker lifecycle 이 거래소 cancel 후 CANCELED finalize
                reg.update(
                    coid,
                    status=STATUS_CANCEL_REQUESTED,
                    cancel_reason=reason,
                )
                n += 1
            except Exception as exc:  # noqa: BLE001
                if log is not None:
                    log.debug("reap cancel fail %s: %s", sym, exc)
    except Exception as exc:  # noqa: BLE001
        if log is not None:
            log.debug("reap registry unavailable: %s", exc)
    return n


__all__ = [
    "ensure_lifecycle_on_scenario",
    "ensure_lifecycle_on_record",
    "cancel_reaped_resting_legs",
]
