"""Hold / create / gate / UNVERIFIED-evidence operations."""
import json
import sys
from pathlib import Path

import pytest

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.deps import DependencyBlocked  # noqa: E402
from r0.safety import FenceViolation  # noqa: E402

from tests.coord_fixture import TS, make_plane  # noqa: E402


def test_hold_freezes_approval(tmp_path):
    plane = make_plane(tmp_path)
    item = plane.hold("A-001", "representative", "wait for re-audit")
    assert item["state"] == "ON_HOLD"
    assert "re-audit" in item["note"]
    # Gated task stays blocked: ON_HOLD is not APPROVED.
    with pytest.raises(DependencyBlocked):
        plane.dispatch("T-APPR", backend="manual")
    assert "A-001" in plane.next_actions()["on_hold_approvals"]
    assert "A-001" not in plane.next_actions()["pending_approvals"]


def test_hold_needs_representative_and_reason(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(FenceViolation):
        plane.hold("A-001", "R1", "self-hold")
    with pytest.raises(FenceViolation):
        plane.hold("A-001", "representative", "")
    plane.hold("A-001", "representative", "first")
    with pytest.raises(FenceViolation):
        plane.hold("A-001", "representative", "twice")


def test_approve_from_on_hold_allowed(tmp_path):
    plane = make_plane(tmp_path)
    plane.hold("A-001", "representative", "pause")
    out = plane.approve("A-001", "representative", "resume: go")
    assert out["state"] == "APPROVED"
    with pytest.raises(FenceViolation):
        plane.approve("A-001", "representative", "already decided")


def test_on_hold_shown_in_status(tmp_path):
    plane = make_plane(tmp_path)
    plane.hold("A-001", "representative", "wait")
    text = plane.render_status_text()
    assert "ON HOLD A-001" in text


def test_unverified_completion_never_promotes(tmp_path):
    plane = make_plane(tmp_path)
    doc = {"task_id": "T-GOOD", "worker": "R1", "result": "UNVERIFIED",
           "schema_version": 1, "produced_at": TS,
           "evidence": {"test_suite": "lab/tests/test_x.py",
                        "suite_passed": 7}}
    p = plane.store.root / "completions" / "C-T-GOOD.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-GOOD.json")
    assert plane.tasks()["tasks"]["T-GOOD"]["status"] == "QUEUED"


def test_create_task_validation(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(FenceViolation):
        plane.create_task("T-GOOD", "dup", "R1")  # duplicate id
    with pytest.raises(FenceViolation):
        plane.create_task("T-NEW", "x", "R9")  # unknown owner
    with pytest.raises(DependencyBlocked):
        plane.create_task("T-NEW", "x", "R1", depends_on=("D9",))
    with pytest.raises(FenceViolation):
        plane.create_task("T-NEW", "x", "R1", approval_required=True,
                          approval_item="A-999")
    t = plane.create_task("T-NEW", "real task", "R1", depends_on=("D1",),
                          note="n")
    assert t["status"] == "QUEUED"
    assert plane.next_actions()["ready"].count("T-NEW") == 1


def test_ext_lane_manual_only_unverified_only(tmp_path):
    """EXT = external/manual fix lane: manual dispatch packets allowed,
    auto refused; completions UNVERIFIED-only (never PASS)."""
    from r0.backends import BackendUnavailable
    plane = make_plane(tmp_path)
    plane.create_task("T-EXT", "fix lane work", "EXT")
    out = plane.dispatch("T-EXT", backend="manual", brief="fix packet")
    assert out["backend"] == "manual" and out["worker"] == "EXT"
    plane.create_task("T-EXT2", "fix lane work 2", "EXT")
    with pytest.raises(BackendUnavailable):
        plane.dispatch("T-EXT2", backend="auto")
    # EXT PASS completion refused; UNVERIFIED files but never promotes.
    doc = {"task_id": "T-EXT", "worker": "EXT", "result": "PASS",
           "schema_version": 1, "produced_at": TS,
           "evidence": {"test_suite": "lab/tests/test_x.py",
                        "suite_passed": 2}}
    p = plane.store.root / "completions" / "C-T-EXT.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-EXT.json")
    doc["result"] = "UNVERIFIED"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-EXT.json")
    assert plane.tasks()["tasks"]["T-EXT"]["status"] == "ACTIVE"


def test_gate_task_pins_behind_approval(tmp_path):
    plane = make_plane(tmp_path)
    plane.create_approval("A-LOC", "artifact", "resolve location",
                          requested_by="R0")
    out = plane.gate_task("T-GOOD", "A-LOC", note="MISSING_ARTIFACT")
    assert out["status"] == "BLOCKED"
    assert out["approval_item"] == "A-LOC"
    nxt = plane.next_actions()
    assert "T-GOOD" not in nxt["ready"]
    assert any(b["task"] == "T-GOOD" for b in nxt["blocked"])


def test_create_approval_validation(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(FenceViolation):
        plane.create_approval("A-001", "x", "dup", requested_by="R0")
    with pytest.raises(FenceViolation):
        plane.create_approval("A-2", "", "no kind", requested_by="R0")
    with pytest.raises(FenceViolation):
        plane.create_approval("A-2", "k", "s", requested_by="RX")
    a = plane.create_approval("A-2", "k", "s", requested_by="R1")
    assert a["state"] == "PENDING"


def test_registry_rejects_non_worker_ids(tmp_path):
    """EXT (or any non-worker id) must never enter the permanent registry."""
    plane = make_plane(tmp_path)
    reg = plane.registry()  # fixture registry is clean
    assert "EXT" not in reg["workers"]
    reg["workers"]["EXT"] = {"id": "EXT"}
    plane.store.save_json("registry.json", reg)
    with pytest.raises(FenceViolation):
        plane.registry()


def test_real_registry_holds_workers_only():
    """The shipped registry.json contains research workers only, no EXT."""
    import json
    from r0.schema import WORKER_IDS
    real = Path(__file__).resolve().parents[1] / "registry.json"
    workers = json.loads(real.read_text(encoding="utf-8"))["workers"]
    assert set(workers) <= set(WORKER_IDS), set(workers) - set(WORKER_IDS)
    assert "EXT" not in workers


def test_task_acceptance_attestation_enforced(tmp_path):
    plane = make_plane(tmp_path)
    plane.create_task("T-ACC", "scoped fix", "EXT", acceptance={
        "scope": "F3-only", "f1_f2_untouched": True})

    def _file(evidence, result="PASS"):
        doc = {"task_id": "T-ACC", "worker": "EXT", "result": result,
               "schema_version": 1, "produced_at": TS, "evidence": evidence}
        p = plane.store.root / "completions" / "C-T-ACC.json"
        p.write_text(json.dumps(doc), encoding="utf-8")

    base = {"test_suite": "lab/tests/test_x.py", "suite_passed": 3}
    _file({**base, "scope": "F3-only"})  # missing attestation
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-ACC.json")
    _file({**base, "scope": "everything", "f1_f2_untouched": True})
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-ACC.json")
    # Fully attested EXT artifact still cannot promote (UNVERIFIED-only
    # lane); the matching-PASS case is refused as EXT overreach, and the
    # matching-UNVERIFIED case as not-yet-audited.
    _file({**base, "scope": "F3-only", "f1_f2_untouched": True})
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-ACC.json")
    _file({**base, "scope": "F3-only", "f1_f2_untouched": True},
          result="UNVERIFIED")
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-ACC.json")
    assert plane.tasks()["tasks"]["T-ACC"]["status"] == "QUEUED"


def test_acceptance_passes_for_registered_worker(tmp_path):
    """Acceptance is satisfiable: a registered worker's attested PASS
    promotes normally."""
    plane = make_plane(tmp_path)
    plane.create_task("T-ACC2", "scoped work", "R1", acceptance={
        "scope": "F3-only"})
    doc = {"task_id": "T-ACC2", "worker": "R1", "result": "PASS",
           "schema_version": 1, "produced_at": TS,
           "evidence": {"test_suite": "lab/tests/test_x.py",
                        "suite_passed": 4, "scope": "F3-only"}}
    p = plane.store.root / "completions" / "C-T-ACC2.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    out = plane.verify_completion("completions/C-T-ACC2.json")
    assert out == {"task": "T-ACC2", "status": "DONE"}


def test_unknown_owner_dispatch_refused(tmp_path):
    plane = make_plane(tmp_path)
    tasks = plane.tasks()
    tasks["tasks"]["T-BAD"] = {
        "id": "T-BAD", "title": "bad owner", "owner": "RX",
        "status": "QUEUED", "depends_on": [], "approval_required": False,
        "approval_item": None, "completion_artifact": None, "note": "",
        "acceptance": {}, "created_at": TS, "updated_at": TS}
    plane.store.save_json("tasks.json", tasks)
    with pytest.raises(DependencyBlocked):
        plane.dispatch("T-BAD", backend="manual")
