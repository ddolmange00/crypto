"""Isolated _coord fixture for R0 tests. Never touches the real tree."""
from __future__ import annotations

import json
import sys
from pathlib import Path

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.core import R0ControlPlane  # noqa: E402
from r0.store import CoordStore  # noqa: E402

TS = "2026-09-16T05:53:00Z"


def _status(wid, state="IDLE", task=None):
    return {
        "worker_id": wid, "state": state, "branch": None, "worktree": None,
        "current_task": task, "commit_hash": None,
        "tests": {"suite": None, "passed": 0, "failed": 0,
                  "basetemp": None, "ran_at": None},
        "artifacts": [], "blocked_by": [],
        "needs_approval": {"required": False, "items": []},
        "next_action": "test", "created_at": TS, "updated_at": TS, "seq": 1,
    }


def make_plane(tmp_path: Path) -> R0ControlPlane:
    root = tmp_path / "_coord"
    (root / "status").mkdir(parents=True)
    (root / "handoffs").mkdir(parents=True)
    (root / "completions").mkdir(parents=True)
    registry = {
        "version": 1, "updated_at": TS,
        "workers": {
            "R0": {"id": "R0", "role": "orchestrator", "branch": None,
                   "worktree": None,
                   "ownership_paths": ["research/lab/_coord"],
                   "gate_paths": ["research/lab/_coord/dependencies.json"],
                   "status_path": "research/lab/_coord/status/R0.json",
                   "scope_notes": "", "description": ""},
            "R1": {"id": "R1", "role": "alpha", "branch": None,
                   "worktree": None,
                   "ownership_paths": ["research/lab/alpha"],
                   "gate_paths": ["research/lab/alpha/gate.py"],
                   "status_path": "research/lab/_coord/status/R1.json",
                   "scope_notes": "", "description": ""},
            "R2": {"id": "R2", "role": "data", "branch": None,
                   "worktree": None,
                   "ownership_paths": ["research/lab/data"],
                   "gate_paths": [],
                   "status_path": "research/lab/_coord/status/R2.json",
                   "scope_notes": "", "description": ""},
        },
    }
    tasks = {
        "version": 1,
        "tasks": {
            "T-GOOD": {"id": "T-GOOD", "title": "free task", "owner": "R1",
                       "status": "QUEUED", "depends_on": [],
                       "approval_required": False, "approval_item": None,
                       "completion_artifact": None,
                       "created_at": TS, "updated_at": TS},
            "T-GATED": {"id": "T-GATED", "title": "dep-gated", "owner": "R1",
                        "status": "QUEUED", "depends_on": ["D3"],
                        "approval_required": False, "approval_item": None,
                        "completion_artifact": None,
                        "created_at": TS, "updated_at": TS},
            "T-APPR": {"id": "T-APPR", "title": "approval-gated",
                       "owner": "R1", "status": "QUEUED", "depends_on": ["D1"],
                       "approval_required": True, "approval_item": "A-001",
                       "completion_artifact": None,
                       "created_at": TS, "updated_at": TS},
        },
    }
    dependencies = {
        "version": 1, "updated_at": TS,
        "rules": {
            "D1": {"id": "D1", "source": "t", "description": "d",
                   "enables": "e", "status": "SATISFIED", "evidence": {},
                   "evaluated_at": TS, "depends_on": []},
            "D3": {"id": "D3", "source": "t", "description": "d",
                   "enables": "e", "status": "BLOCKED", "evidence": {},
                   "evaluated_at": TS, "depends_on": []},
        },
        "r4_alpha_criteria": {"criteria": {}, "current_evaluation": {}},
    }
    approvals = {
        "version": 1,
        "items": {
            "A-001": {"id": "A-001", "kind": "prereg", "subject": "s",
                      "requested_by": "R1", "state": "PENDING",
                      "requested_at": TS, "decided_by": None,
                      "decided_at": None, "note": ""},
        },
    }
    for name, obj in (("registry.json", registry), ("tasks.json", tasks),
                      ("dependencies.json", dependencies),
                      ("approvals.json", approvals)):
        (root / name).write_text(json.dumps(obj), encoding="utf-8")
    for wid in ("R0", "R1", "R2"):
        (root / "status" / f"{wid}.json").write_text(
            json.dumps(_status(wid)), encoding="utf-8")
    (root / "events.jsonl").write_text(
        json.dumps({"seq": 1, "ts": TS, "actor": "R0",
                    "type": "BOOTSTRAP", "payload": {}}) + "\n",
        encoding="utf-8")
    return R0ControlPlane(CoordStore(root))
