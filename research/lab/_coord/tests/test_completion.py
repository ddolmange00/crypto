"""Completion-artifact tests: R0 verifies machine-readable evidence
before any dependent unlocks; malformed artifacts are refused."""
import json
import sys
from pathlib import Path

import pytest

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.safety import FenceViolation  # noqa: E402

from tests.coord_fixture import TS, make_plane  # noqa: E402


def _artifact(path, **kw):
    doc = {"task_id": "T-GOOD", "worker": "R1", "result": "PASS",
           "schema_version": 1, "produced_at": TS,
           "evidence": {"test_suite": "lab/tests/test_x.py",
                        "suite_passed": 7}}
    doc.update(kw)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path.name


def test_valid_completion_flips_task_done(tmp_path):
    plane = make_plane(tmp_path)
    name = _artifact(plane.store.root / "completions" / "C-T-GOOD.json")
    out = plane.verify_completion(f"completions/{name}")
    assert out == {"task": "T-GOOD", "status": "DONE"}
    assert plane.tasks()["tasks"]["T-GOOD"]["status"] == "DONE"
    assert plane.store.load_status("R1")["state"] == "DONE"


def test_fail_result_marks_failed(tmp_path):
    plane = make_plane(tmp_path)
    name = _artifact(plane.store.root / "completions" / "C-T-GOOD.json",
                     result="FAIL")
    out = plane.verify_completion(f"completions/{name}")
    assert out["status"] == "FAILED"


def test_missing_evidence_refused(tmp_path):
    plane = make_plane(tmp_path)
    name = _artifact(plane.store.root / "completions" / "C-T-GOOD.json",
                     evidence={"note": "trust me"})
    with pytest.raises(FenceViolation):
        plane.verify_completion(f"completions/{name}")
    assert plane.tasks()["tasks"]["T-GOOD"]["status"] == "QUEUED"


def test_zero_pass_claim_refused(tmp_path):
    plane = make_plane(tmp_path)
    name = _artifact(plane.store.root / "completions" / "C-T-GOOD.json",
                     evidence={"test_suite": "lab/tests/test_x.py",
                               "suite_passed": 0})
    with pytest.raises(FenceViolation):
        plane.verify_completion(f"completions/{name}")


def test_wrong_owner_refused(tmp_path):
    plane = make_plane(tmp_path)
    name = _artifact(plane.store.root / "completions" / "C-T-GOOD.json",
                     worker="R2")
    with pytest.raises(FenceViolation):
        plane.verify_completion(f"completions/{name}")


def test_gated_task_completion_needs_approval(tmp_path):
    """T-APPR completion without APPROVED A-001 is refused (no self-push)."""
    plane = make_plane(tmp_path)
    doc = {"task_id": "T-APPR", "worker": "R1", "result": "PASS",
           "schema_version": 1, "produced_at": TS,
           "evidence": {"test_suite": "lab/tests/test_x.py",
                        "suite_passed": 3}}
    p = plane.store.root / "completions" / "C-T-APPR.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(FenceViolation):
        plane.verify_completion("completions/C-T-APPR.json")
    plane.approve("A-001", "representative", "ok")
    out = plane.verify_completion("completions/C-T-APPR.json")
    assert out["status"] == "DONE"
