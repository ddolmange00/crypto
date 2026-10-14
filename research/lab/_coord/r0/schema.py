"""Shared schema: states, constants, timestamps, validation helpers.

Stdlib only. No domain logic here — just the contracts every R0
module and every test agrees on.
"""
from __future__ import annotations

from datetime import datetime, timezone

COORD_VERSION = 1
COMPLETION_SCHEMA_VERSION = 1

# Worker lifecycle states (spec minimum set).
WORKER_STATES = frozenset({
    "IDLE", "RUNNING", "BLOCKED", "WAITING_APPROVAL", "DONE", "FAILED",
})

# Task lifecycle states.
TASK_STATES = frozenset({
    "QUEUED", "ACTIVE", "BLOCKED", "WAITING_APPROVAL",
    "DONE", "FAILED", "CANCELLED",
})

# Dependency rule states.
RULE_STATES = frozenset({"SATISFIED", "BLOCKED", "PENDING"})

# Approval states. ON_HOLD = representative froze the decision (not
# approved, not rejected): gated tasks stay blocked until APPROVED.
APPROVAL_STATES = frozenset({"PENDING", "ON_HOLD", "APPROVED", "REJECTED"})

# Handoff states.
HANDOFF_STATES = frozenset({"RECORDED", "ACKED", "CONSUMED", "REJECTED"})

# Completion artifact results. UNVERIFIED = evidence recorded but NOT
# independently re-audited: verify_completion() refuses to promote it.
COMPLETION_RESULTS = frozenset({"PASS", "FAIL", "UNVERIFIED"})

# Dispatch backends.
BACKENDS = frozenset({"manual", "auto"})

WORKER_IDS = ("R0", "R1", "R2", "R3", "R4", "R6")

# EXT = external/manual fix lane. NEVER a registry worker: it owns a
# defect ticket's implementation only, holds no research-decision
# authority, dispatches manual-only, and submits UNVERIFIED completions.
EXT_OWNER = "EXT"

STATUS_REQUIRED_FIELDS = (
    "worker_id", "state", "branch", "worktree", "current_task",
    "commit_hash", "tests", "artifacts", "blocked_by",
    "needs_approval", "next_action", "created_at", "updated_at", "seq",
)


def utcnow() -> str:
    """Current UTC time as ISO-8601 with Z suffix."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z")


def check_worker_state(state: str) -> str:
    if state not in WORKER_STATES:
        raise ValueError(
            f"unknown worker state {state!r}; expected one of "
            f"{sorted(WORKER_STATES)}")
    return state


def check_task_state(state: str) -> str:
    if state not in TASK_STATES:
        raise ValueError(
            f"unknown task state {state!r}; expected one of "
            f"{sorted(TASK_STATES)}")
    return state


def check_status_doc(doc: dict) -> dict:
    """Validate a worker STATUS document. Returns the doc unchanged."""
    missing = [f for f in STATUS_REQUIRED_FIELDS if f not in doc]
    if missing:
        raise ValueError(f"STATUS missing fields: {missing}")
    if doc["worker_id"] not in WORKER_IDS:
        raise ValueError(f"unknown worker_id {doc['worker_id']!r}")
    check_worker_state(doc["state"])
    if not isinstance(doc["seq"], int) or doc["seq"] < 1:
        raise ValueError(f"STATUS seq must be a positive int, got {doc['seq']!r}")
    if not isinstance(doc["artifacts"], list):
        raise ValueError("STATUS artifacts must be a list")
    if not isinstance(doc["blocked_by"], list):
        raise ValueError("STATUS blocked_by must be a list")
    needs = doc["needs_approval"]
    if not isinstance(needs, dict) or "required" not in needs or "items" not in needs:
        raise ValueError("STATUS needs_approval must be {required, items}")
    return doc
