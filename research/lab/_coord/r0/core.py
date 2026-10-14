"""R0 control-plane operations. Every mutation enforces, in order:
safety fence -> git isolation -> dependency gate -> state transition,
then appends exactly one event. Read paths (status/next/history) never
mutate.
"""
from __future__ import annotations

import json
from typing import Any

from .backends import BackendUnavailable, probe_environment, run_backend_dispatch
from .deps import DependencyBlocked, check_task_dispatchable
from .safety import (FenceViolation, GitIsolationError, check_command,
                     check_gate_path, check_holdout_execution,
                     check_ownership, check_promotion, check_remove_path,
                     check_stage_spec, check_write_target)
from .schema import (EXT_OWNER, WORKER_IDS, check_task_state, utcnow)
from .store import ConcurrentUpdateError, CoordStore, NotFoundError

WORKER_ORDER = ("R0", "R1", "R2", "R3", "R4", "R6")


class R0ControlPlane:
    def __init__(self, store: CoordStore) -> None:
        self.store = store

    # -- loads ---------------------------------------------------------
    def registry(self) -> dict:
        reg = self.store.load_json("registry.json")
        unknown = [w for w in reg.get("workers", {}) if w not in WORKER_IDS]
        if unknown:
            # The permanent registry holds research workers only. EXT (or
            # any other non-worker id) must never be registered: it owns
            # ticket implementations, not research decisions.
            raise FenceViolation(
                f"registry must not contain non-worker ids: {unknown}")
        return reg

    def tasks(self) -> dict:
        return self.store.load_json("tasks.json")

    def dependencies(self) -> dict:
        return self.store.load_json("dependencies.json")

    def approvals(self) -> dict:
        return self.store.load_json("approvals.json")

    # -- read: status --------------------------------------------------
    def status_view(self) -> dict:
        """Whole-lab dashboard: per-worker snapshot + decisions needed."""
        reg = self.registry()
        deps = self.dependencies()
        approvals = self.approvals()
        workers = []
        for wid in WORKER_ORDER:
            try:
                st = self.store.load_status(wid)
            except NotFoundError:
                continue
            role = reg.get("workers", {}).get(wid, {}).get("role", "?")
            workers.append({
                "worker": wid, "role": role, "state": st["state"],
                "current_task": st.get("current_task"),
                "blocked_by": st.get("blocked_by", []),
                "needs_approval": st.get("needs_approval", {}),
                "next_action": st.get("next_action"),
                "commit": st.get("commit_hash"),
                "tests": st.get("tests", {}),
                "updated_at": st.get("updated_at"),
            })
        pending = [a for a in approvals.get("items", {}).values()
                   if a.get("state") == "PENDING"]
        on_hold = [a for a in approvals.get("items", {}).values()
                   if a.get("state") == "ON_HOLD"]
        blocked_rules = [r for r in deps.get("rules", {}).values()
                         if r.get("status") != "SATISFIED"]
        return {"workers": workers,
                "dependencies": deps.get("rules", {}),
                "pending_approvals": pending,
                "on_hold_approvals": on_hold,
                "blocked_rules": blocked_rules,
                "r4_gate": deps.get("r4_alpha_criteria", {}).get(
                    "current_evaluation", {})}

    def render_status_text(self, view: dict | None = None) -> str:
        view = view if view is not None else self.status_view()
        lines = ["R0 LAB STATUS", "=" * 60]
        for w in view["workers"]:
            tests = w.get("tests") or {}
            tsum = ("-" if not tests.get("suite") else
                    f"{tests.get('passed', 0)} passed"
                    + (f"/{tests.get('failed', 0)} failed"
                       if tests.get("failed") else ""))
            commit = (w.get("commit") or "-")[:8] if w.get("commit") else "-"
            lines.append(
                f"[{w['state']:^16}] {w['worker']} {w['role']}")
            lines.append(f"  task={w.get('current_task') or '-'} "
                         f"commit={commit} tests={tsum}")
            if w.get("blocked_by"):
                lines.append(f"  blocked_by={', '.join(w['blocked_by'])}")
            if (w.get("needs_approval") or {}).get("required"):
                items = ", ".join(
                    (w.get("needs_approval") or {}).get("items", []))
                lines.append(f"  needs_approval={items}")
            lines.append(f"  next: {w.get('next_action') or '-'}")
        lines.append("-" * 60 + "\nDEPENDENCIES")
        for rid, r in view.get("dependencies", {}).items():
            lines.append(f"  {rid} [{r.get('status')}] {r.get('source')} "
                         f"-> {r.get('enables')}")
        r4 = view.get("r4_gate", {})
        if r4:
            lines.append(f"  R4 gate: {r4.get('result')} "
                         f"(qualifying={r4.get('qualifying_alphas')})")
        lines.append("-" * 60 + "\nDECISIONS NEEDED NOW")
        if (not view.get("pending_approvals")
                and not view.get("on_hold_approvals")
                and not view.get("blocked_rules")):
            lines.append("  (none)")
        for a in view.get("pending_approvals", []):
            lines.append(f"  APPROVE/REJECT {a['id']}: {a.get('subject')} "
                         f"(from {a.get('requested_by')})")
        for a in view.get("on_hold_approvals", []):
            lines.append(f"  ON HOLD {a['id']}: {a.get('subject')} "
                         f"(held: {a.get('note', '')})")
        for r in view.get("blocked_rules", []):
            lines.append(f"  {r.get('id')}: {r.get('description')}")
        return "\n".join(lines) + "\n"

    # -- read: next ----------------------------------------------------
    def next_actions(self) -> dict:
        """Dispatchable tasks + waiting approvals: what can move now."""
        tasks = self.tasks()
        deps = self.dependencies()
        approvals = self.approvals()
        reg = self.registry()
        ready, blocked = [], []
        for tid, t in tasks.get("tasks", {}).items():
            if t.get("status") not in ("QUEUED", "BLOCKED"):
                continue
            try:
                check_task_dispatchable(tid, tasks, deps, approvals, reg)
                ready.append(tid)
            except DependencyBlocked as exc:
                blocked.append({"task": tid, "reason": str(exc)})
        return {"ready": sorted(ready), "blocked": blocked,
                "pending_approvals": [
                    a["id"] for a in approvals.get("items", {}).values()
                    if a.get("state") == "PENDING"],
                "on_hold_approvals": [
                    a["id"] for a in approvals.get("items", {}).values()
                    if a.get("state") == "ON_HOLD"]}

    # -- mutate: dispatch ----------------------------------------------
    def dispatch(self, task_id: str, backend: str = "manual",
                 brief: str = "") -> dict:
        tasks = self.tasks()
        deps = self.dependencies()
        approvals = self.approvals()
        reg = self.registry()
        try:
            task = tasks["tasks"][task_id]
        except KeyError:
            raise DependencyBlocked(f"unknown task {task_id!r}")
        check_task_dispatchable(task_id, tasks, deps, approvals, reg)
        owner = task["owner"]
        if owner == EXT_OWNER and backend != "manual":
            self.store.append_event({
                "actor": "R0", "type": "DISPATCH_REFUSED",
                "payload": {"task": task_id, "backend": backend,
                            "reason": "EXT lane is manual-only"}})
            raise BackendUnavailable(
                f"task {task_id}: EXT lane is manual-only "
                f"(got backend {backend!r})")
        check_command(brief or f"dispatch {task_id}")
        try:
            result = run_backend_dispatch(
                backend, task, owner, self.store, reg, brief)
        except BackendUnavailable:
            self.store.append_event({
                "actor": "R0", "type": "DISPATCH_REFUSED",
                "payload": {"task": task_id, "backend": backend,
                            "reason": "backend unavailable"}})
            raise
        tasks["tasks"][task_id]["status"] = "ACTIVE"
        tasks["tasks"][task_id]["updated_at"] = utcnow()
        self.store.save_json("tasks.json", tasks)
        try:
            st = self.store.load_status(owner)
            self.store.update_status(
                owner, st["seq"],
                lambda d: {**d, "state": "RUNNING",
                           "current_task": task_id,
                           "next_action": f"Execute {task_id}: "
                                          f"{task.get('title', '')}"})
        except (NotFoundError, ConcurrentUpdateError):
            pass  # task queue is authoritative; status sync is best-effort
        self.store.append_event({
            "actor": "R0", "type": "DISPATCHED",
            "payload": {"task": task_id, "worker": owner,
                        "backend": backend, **result}})
        return {"task": task_id, "worker": owner, "backend": backend,
                **result}

    # -- mutate: approvals ---------------------------------------------
    def approve(self, item_id: str, decided_by: str, note: str = "") -> dict:
        return self._decide(item_id, decided_by, "APPROVED", note)

    def reject(self, item_id: str, decided_by: str, note: str = "") -> dict:
        return self._decide(item_id, decided_by, "REJECTED", note)

    def hold(self, item_id: str, decided_by: str, note: str = "") -> dict:
        """Representative-only freeze: PENDING -> ON_HOLD. Gated tasks
        stay blocked (ON_HOLD is not APPROVED). Unfreezes via approve/
        reject, which also accept ON_HOLD items."""
        if decided_by != "representative":
            raise FenceViolation(
                "approvals are decided by the representative only "
                f"(got {decided_by!r})")
        if not note:
            raise FenceViolation("hold requires a reason note")
        check_command(note)
        approvals = self.approvals()
        try:
            item = approvals["items"][item_id]
        except KeyError:
            raise NotFoundError(f"unknown approval {item_id!r}")
        if item["state"] != "PENDING":
            raise FenceViolation(
                f"hold denied: approval {item_id} is {item['state']}")
        item["state"] = "ON_HOLD"
        item["decided_by"] = decided_by
        item["decided_at"] = utcnow()
        item["note"] = (item.get("note", "") + f" | ON_HOLD: {note}")
        self.store.save_json("approvals.json", approvals)
        self.store.append_event({
            "actor": "R0", "type": "APPROVAL_ON_HOLD",
            "payload": {"item": item_id, "note": note}})
        return item

    def _decide(self, item_id: str, decided_by: str, state: str,
                note: str) -> dict:
        if decided_by != "representative":
            raise FenceViolation(
                "approvals are decided by the representative only "
                f"(got {decided_by!r})")
        approvals = self.approvals()
        try:
            item = approvals["items"][item_id]
        except KeyError:
            raise NotFoundError(f"unknown approval {item_id!r}")
        if item["state"] not in ("PENDING", "ON_HOLD"):
            raise FenceViolation(
                f"approval {item_id} already {item['state']}")
        item["state"] = state
        item["decided_by"] = decided_by
        item["decided_at"] = utcnow()
        if note:
            item["note"] = (item.get("note", "") + f" | decision: {note}")
        self.store.save_json("approvals.json", approvals)
        self.store.append_event({
            "actor": "R0", "type": f"APPROVAL_{state}",
            "payload": {"item": item_id, "note": note}})
        return item

    # -- create: approvals / tasks (R0-mediated, validated, logged) -----
    def create_approval(self, item_id: str, kind: str, subject: str,
                        requested_by: str, note: str = "") -> dict:
        if not item_id or not kind or not subject:
            raise FenceViolation("approval needs id + kind + subject")
        if requested_by != "R0" and requested_by not in WORKER_IDS:
            raise FenceViolation(f"unknown requester {requested_by!r}")
        check_command(subject + " " + note)
        approvals = self.approvals()
        if item_id in approvals.get("items", {}):
            raise FenceViolation(f"approval {item_id} already exists")
        approvals["items"][item_id] = {
            "id": item_id, "kind": kind, "subject": subject,
            "requested_by": requested_by, "state": "PENDING",
            "requested_at": utcnow(), "decided_by": None,
            "decided_at": None, "note": note}
        self.store.save_json("approvals.json", approvals)
        self.store.append_event({
            "actor": "R0", "type": "APPROVAL_CREATED",
            "payload": {"item": item_id, "requested_by": requested_by}})
        return approvals["items"][item_id]

    def create_task(self, task_id: str, title: str, owner: str,
                    depends_on: tuple[str, ...] = (),
                    approval_required: bool = False,
                    approval_item: str | None = None,
                    status: str = "QUEUED", note: str = "",
                    acceptance: dict | None = None) -> dict:
        """acceptance: optional {evidence_key: expected_value} contract.
        verify_completion() refuses promotion unless the artifact's
        evidence attests every pair (e.g. scope + untouched files)."""
        if not task_id or not title:
            raise FenceViolation("task needs id + title")
        reg = self.registry()
        if owner != EXT_OWNER and owner not in reg.get("workers", {}):
            raise FenceViolation(
                f"task owner must be a registered worker or {EXT_OWNER!r} "
                f"(got {owner!r})")
        check_command(title + " " + note)
        check_task_state(status)
        if acceptance is not None and not isinstance(acceptance, dict):
            raise FenceViolation("task acceptance must be an object")
        deps = self.dependencies()
        for rule in depends_on:
            if rule not in deps.get("rules", {}):
                raise DependencyBlocked(f"unknown dependency rule {rule!r}")
        if approval_required:
            items = self.approvals().get("items", {})
            if not approval_item or approval_item not in items:
                raise FenceViolation(
                    f"approval-gated task needs an existing approval item "
                    f"(got {approval_item!r})")
        tasks = self.tasks()
        if task_id in tasks.get("tasks", {}):
            raise FenceViolation(f"task {task_id} already exists")
        tasks["tasks"][task_id] = {
            "id": task_id, "title": title, "owner": owner,
            "status": status, "depends_on": list(depends_on),
            "approval_required": approval_required,
            "approval_item": approval_item,
            "completion_artifact": None, "note": note,
            "acceptance": acceptance or {},
            "created_at": utcnow(), "updated_at": utcnow()}
        self.store.save_json("tasks.json", tasks)
        self.store.append_event({
            "actor": "R0", "type": "TASK_CREATED",
            "payload": {"task": task_id, "owner": owner, "status": status}})
        return tasks["tasks"][task_id]

    def gate_task(self, task_id: str, approval_item: str, note: str = "") -> dict:
        """Pin an existing task behind an approval and mark it BLOCKED
        (e.g. MISSING_ARTIFACT until a location is resolved)."""
        tasks = self.tasks()
        if task_id not in tasks.get("tasks", {}):
            raise NotFoundError(f"unknown task {task_id!r}")
        if approval_item not in self.approvals().get("items", {}):
            raise FenceViolation(
                f"unknown approval {approval_item!r}")
        check_command(note)
        tasks["tasks"][task_id]["approval_required"] = True
        tasks["tasks"][task_id]["approval_item"] = approval_item
        tasks["tasks"][task_id]["status"] = "BLOCKED"
        if note:
            tasks["tasks"][task_id]["note"] = note
        tasks["tasks"][task_id]["updated_at"] = utcnow()
        self.store.save_json("tasks.json", tasks)
        self.store.append_event({
            "actor": "R0", "type": "TASK_GATED",
            "payload": {"task": task_id, "approval": approval_item,
                        "note": note}})
        return tasks["tasks"][task_id]

    # -- mutate: block / resume ----------------------------------------
    def block(self, worker_id: str, reason: str) -> dict:
        check_command(reason)
        st = self.store.load_status(worker_id)
        doc = self.store.update_status(
            worker_id, st["seq"],
            lambda d: {**d, "state": "BLOCKED",
                       "blocked_by": sorted(set(d.get("blocked_by", []))
                                            | {reason}),
                       "next_action": f"Unblock: {reason}"})
        self.store.append_event({
            "actor": "R0", "type": "BLOCKED",
            "payload": {"worker": worker_id, "reason": reason}})
        return doc

    def resume(self, worker_id: str) -> dict:
        st = self.store.load_status(worker_id)
        if st["state"] not in ("BLOCKED", "FAILED", "IDLE"):
            raise FenceViolation(
                f"resume denied: {worker_id} is {st['state']}")
        doc = self.store.update_status(
            worker_id, st["seq"],
            lambda d: {**d, "state": "IDLE", "blocked_by": [],
                       "next_action": "Await dispatch."})
        self.store.append_event({
            "actor": "R0", "type": "RESUMED",
            "payload": {"worker": worker_id}})
        return doc

    # -- mutate: handoff / proposal ------------------------------------
    def handoff(self, from_w: str, to_w: str, subject: str,
                payload: dict | None = None) -> dict:
        check_command(subject)
        for ref in (payload or {}).get("paths", []):
            check_write_target(ref)
        reg = self.registry()
        if from_w not in reg.get("workers", {}):
            raise NotFoundError(f"unknown worker {from_w!r}")
        if to_w not in reg.get("workers", {}):
            raise NotFoundError(f"unknown worker {to_w!r}")
        existing = sorted((self.store.root / "handoffs").glob("H-*.json"))
        hid = f"H-{from_w}-{to_w}-{len(existing) + 1:03d}"
        doc = {"id": hid, "from": from_w, "to": to_w, "subject": subject,
               "payload": payload or {}, "status": "RECORDED",
               "created_at": utcnow()}
        self.store.save_json(f"handoffs/{hid}.json", doc)
        self.store.append_event({
            "actor": from_w, "type": "HANDOFF",
            "payload": {"id": hid, "to": to_w, "subject": subject}})
        return doc

    def propose(self, worker_id: str, paths: list[str],
                reason: str) -> dict:
        """Shared-file edit proposal. R0 records; representative approves
        via the approvals queue (kind=proposal)."""
        reg = self.registry()
        normed = [check_write_target(p) for p in paths]
        for p in normed:
            check_gate_path(worker_id, p, reg)
        check_command(reason)
        approvals = self.approvals()
        pid = f"A-PROP-{len(approvals.get('items', {})) + 1:03d}"
        approvals["items"][pid] = {
            "id": pid, "kind": "proposal", "subject": reason,
            "requested_by": worker_id, "paths": normed,
            "state": "PENDING", "requested_at": utcnow(),
            "decided_by": None, "decided_at": None, "note": ""}
        self.store.save_json("approvals.json", approvals)
        self.store.append_event({
            "actor": worker_id, "type": "PROPOSED",
            "payload": {"item": pid, "paths": normed}})
        return approvals["items"][pid]

    # -- mutate: verify completion --------------------------------------
    def verify_completion(self, completion_path: str) -> dict:
        """Validate a worker's machine-readable completion artifact and,
        on PASS, flip the task DONE + auto-activate dependents' rules
        where evidence now exists. Only R0 runs this (self-promotion
        ban is enforced inside)."""
        doc = json.loads(
            (self.store.root / completion_path).read_text(encoding="utf-8"))
        for field in ("task_id", "worker", "result", "evidence"):
            if field not in doc:
                raise FenceViolation(
                    f"completion artifact missing {field!r}")
        if doc["result"] not in ("PASS", "FAIL", "UNVERIFIED"):
            raise FenceViolation(
                "completion result must be PASS/FAIL/UNVERIFIED, "
                f"got {doc['result']!r}")
        if doc["result"] == "UNVERIFIED":
            raise FenceViolation(
                "completion UNVERIFIED: evidence recorded but NOT "
                "independently re-audited — promotion refused")
        if doc["worker"] == EXT_OWNER and doc["result"] != "UNVERIFIED":
            raise FenceViolation(
                "EXT lane submits UNVERIFIED only: promotion to verified "
                "evidence requires a corresponding R6 re-audit PASS")
        ev = doc["evidence"] or {}
        if not isinstance(ev, dict) or not ev.get("test_suite"):
            raise FenceViolation(
                "completion denied: evidence.test_suite is required")
        passed = ev.get("suite_passed", ev.get("integrity_gates_passed"))
        if not isinstance(passed, int):
            raise FenceViolation("completion denied: evidence counts malformed")
        if doc["result"] == "PASS" and passed < 1:
            raise FenceViolation(
                "completion denied: PASS artifact with zero passing tests")
        tasks = self.tasks()
        task = tasks["tasks"].get(doc["task_id"])
        if task is None:
            raise NotFoundError(f"unknown task {doc['task_id']!r}")
        for key, expected in (task.get("acceptance") or {}).items():
            if ev.get(key) != expected:
                raise FenceViolation(
                    f"completion denied: task acceptance {key!r} not "
                    f"attested in evidence (need {expected!r})")
        if task["owner"] != doc["worker"]:
            raise FenceViolation("completion worker != task owner")
        check_promotion("R0", task, self.approvals(), artifact_verified=True)
        check_holdout_execution(completion_path)
        if doc["result"] == "FAIL":
            tasks["tasks"][doc["task_id"]]["status"] = "FAILED"
            tasks["tasks"][doc["task_id"]]["updated_at"] = utcnow()
            self.store.save_json("tasks.json", tasks)
            self.store.append_event({
                "actor": "R0", "type": "COMPLETION_FAIL",
                "payload": {"task": doc["task_id"]}})
            return {"task": doc["task_id"], "status": "FAILED"}
        tasks["tasks"][doc["task_id"]]["status"] = "DONE"
        tasks["tasks"][doc["task_id"]]["completion_artifact"] = (
            f"research/lab/_coord/{completion_path}")
        tasks["tasks"][doc["task_id"]]["updated_at"] = utcnow()
        self.store.save_json("tasks.json", tasks)
        try:
            st = self.store.load_status(doc["worker"])
            self.store.update_status(
                doc["worker"], st["seq"],
                lambda d: {**d, "state": "DONE", "current_task": None,
                           "next_action": "Idle. Await dispatch."})
        except (NotFoundError, ConcurrentUpdateError):
            pass
        self.store.append_event({
            "actor": "R0", "type": "COMPLETION_VERIFIED",
            "payload": {"task": doc["task_id"], "worker": doc["worker"]}})
        return {"task": doc["task_id"], "status": "DONE"}

    # -- read: history ---------------------------------------------------
    def history(self, limit: int = 50) -> list[dict]:
        return self.store.read_events(limit=limit)

    # -- backend probe ---------------------------------------------------
    def backends(self) -> dict:
        return {k: {"available": v.available, "reason": v.reason}
                for k, v in probe_environment().items()}

    # -- helpers exposed for tests/CLI (still fenced) --------------------
    def guarded_write_check(self, worker_id: str, path: str,
                            granted: tuple[str, ...] = ()) -> str:
        reg = self.registry()
        return check_ownership(worker_id, path, reg, granted)

    def guarded_stage(self, worker_id: str, spec: str) -> str:
        return check_stage_spec(worker_id, spec, self.registry())

    def guarded_remove(self, actor: str, path: str) -> str:
        return check_remove_path(actor, path, self.registry())

    def task_state(self, task_id: str, state: str) -> dict[str, Any]:
        """R0-only task state transition (used by dispatch/verify flows
        and recovery). Direct worker promotion stays forbidden."""
        check_task_state(state)
        tasks = self.tasks()
        if task_id not in tasks["tasks"]:
            raise NotFoundError(f"unknown task {task_id!r}")
        tasks["tasks"][task_id]["status"] = state
        tasks["tasks"][task_id]["updated_at"] = utcnow()
        self.store.save_json("tasks.json", tasks)
        return tasks["tasks"][task_id]
