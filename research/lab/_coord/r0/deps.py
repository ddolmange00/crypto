"""Dependency DAG evaluation + dispatch hard-fail gate.

Rules (dependencies.json):
  D1  R2 integrity PASS      -> R1 Phase-2 prereg enabled        (SATISFIED)
  D2  R3 execution DONE      -> R6 execution audit enabled       (SATISFIED)
  D3  R1 validated alpha meeting r4_alpha_criteria
                             -> R4 portfolio task creatable      (BLOCKED)

A task dispatches ONLY when every rule in its depends_on is SATISFIED
(and, if approval_required, its approval item is APPROVED). Anything
else raises DependencyBlocked — a hard fail, logged as an event.
"""
from __future__ import annotations

from .schema import EXT_OWNER


class DependencyBlocked(RuntimeError):
    pass


def rule_status(rule_id: str, dependencies: dict) -> str:
    try:
        return dependencies["rules"][rule_id]["status"]
    except KeyError:
        raise DependencyBlocked(f"unknown dependency rule {rule_id!r}")


def check_task_dispatchable(task_id: str, tasks: dict,
                            dependencies: dict, approvals: dict,
                            registry: dict | None = None) -> None:
    """Raise DependencyBlocked if the task must not run now."""
    try:
        task = tasks["tasks"][task_id]
    except KeyError:
        raise DependencyBlocked(f"unknown task {task_id!r}")
    if task.get("status") in ("DONE", "CANCELLED"):
        raise DependencyBlocked(
            f"task {task_id} is {task['status']} — refusing re-dispatch")
    if registry is not None and task.get("owner") not in registry.get(
            "workers", {}) and task.get("owner") != EXT_OWNER:
        raise DependencyBlocked(
            f"task {task_id} owner {task.get('owner')!r} is neither a "
            f"registered worker nor {EXT_OWNER} — refusing")
    unmet = [r for r in task.get("depends_on", [])
             if rule_status(r, dependencies) != "SATISFIED"]
    if unmet:
        raise DependencyBlocked(
            f"task {task_id} blocked: dependencies not SATISFIED: {unmet}")
    if task.get("approval_required"):
        item_id = task.get("approval_item")
        items = (approvals.get("items", {}) or {})
        state = items.get(item_id or "", {}).get("state")
        if state != "APPROVED":
            raise DependencyBlocked(
                f"task {task_id} blocked: approval {item_id} is "
                f"{state or 'missing'} (need APPROVED)")


def evaluate_r4_gate(candidate_verdicts: dict[str, dict],
                     criteria: dict) -> dict:
    """Evaluate the D3 machine rule against candidate verdict dicts.

    candidate_verdicts: {candidate_id: {verdict, test_ev, max_abs_rho,
        cost2x_ev, total_trades, regime_max_share}}
    Returns {result: OPEN|CLOSED, qualifying: [...], detail: {...}}.
    The bar mirrors the frozen Phase-1 verdict rule: ALIVE only, and
    every numeric gate must hold (1000% is never a criterion).
    """
    _ = criteria  # thresholds are fixed by the frozen verdict rule below
    qualifying: list[str] = []
    detail: dict[str, dict] = {}
    for cid, v in candidate_verdicts.items():
        checks = {
            "verdict_alive": v.get("verdict") == "ALIVE",
            "test_ev_positive": (v.get("test_ev") or 0) > 0,
            "independence": (v.get("max_abs_rho") if v.get("max_abs_rho") is not None else 1.0) < 0.4,
            "cost2x_positive": (v.get("cost2x_ev") or 0) > 0,
            "min_sample": (v.get("total_trades") or 0) >= 20,
            "regime_robust": (v.get("regime_max_share") if v.get("regime_max_share") is not None else 1.0) <= 0.8,
        }
        detail[cid] = checks
        if all(checks.values()):
            qualifying.append(cid)
    return {
        "result": "OPEN" if qualifying else "CLOSED",
        "qualifying": sorted(qualifying),
        "detail": detail,
    }
