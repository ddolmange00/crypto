"""Git isolation tests: ownership, repo-wide staging, cross-worker
deletes/moves, and the approved-proposal path for shared files.
"""
import sys
from pathlib import Path

import pytest

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.safety import GitIsolationError  # noqa: E402

from tests.coord_fixture import make_plane  # noqa: E402


def test_worker_writes_own_paths(tmp_path):
    plane = make_plane(tmp_path)
    assert plane.guarded_write_check(
        "R1", "research/lab/alpha/candidates.py") == \
        "research/lab/alpha/candidates.py"
    assert plane.guarded_write_check(
        "R1", "research/lab/_coord/status/R1.json")


def test_worker_cannot_write_other_worker_files(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(GitIsolationError):
        plane.guarded_write_check("R1", "research/lab/data/kraken_mtf.py")
    with pytest.raises(GitIsolationError):
        plane.guarded_write_check("R2", "research/lab/alpha/candidates.py")
    with pytest.raises(GitIsolationError):
        plane.guarded_write_check("R1", "research/lab/_coord/status/R2.json")


def test_r6_is_read_only_everywhere(tmp_path):
    """R6 owns no LAB paths: only its own status file is writable."""
    plane = make_plane(tmp_path)
    import json
    reg = plane.registry()
    reg["workers"]["R6"] = {
        "id": "R6", "role": "adversarial", "branch": None, "worktree": None,
        "ownership_paths": [], "gate_paths": [],
        "status_path": "research/lab/_coord/status/R6.json",
        "scope_notes": "", "description": ""}
    plane.store.save_json("registry.json", reg)
    plane.store.save_json(
        "status/R6.json",
        json.loads((plane.store.root / "status" / "R1.json").read_text(
            encoding="utf-8")) | {"worker_id": "R6"})
    assert plane.guarded_write_check(
        "R6", "research/lab/_coord/status/R6.json")
    with pytest.raises(GitIsolationError):
        plane.guarded_write_check("R6", "research/lab/alpha/candidates.py")


@pytest.mark.parametrize("spec", [".", "./", ":/", "-A", "--all", "*"])
def test_repo_wide_staging_forbidden(tmp_path, spec):
    plane = make_plane(tmp_path)
    with pytest.raises(GitIsolationError):
        plane.guarded_stage("R1", spec)


def test_owned_path_staging_allowed(tmp_path):
    plane = make_plane(tmp_path)
    assert plane.guarded_stage("R1", "research/lab/alpha/candidates.py")


def test_cross_worker_delete_move_denied(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(GitIsolationError):
        plane.guarded_remove("R1", "research/lab/data/new_untracked.csv")
    with pytest.raises(GitIsolationError):
        plane.guarded_remove("R2", "research/lab/_coord/status/R1.json")


def test_shared_file_needs_approved_proposal(tmp_path):
    """Shared file (owned by nobody / everybody-reads) changes ONLY via
    proposal -> representative approval -> granted path."""
    plane = make_plane(tmp_path)
    shared = "research/lab/shared_contract.md"
    with pytest.raises(GitIsolationError):
        plane.guarded_write_check("R1", shared)
    item = plane.propose("R1", [shared], "fix shared contract typo")
    assert item["state"] == "PENDING"
    plane.approve(item["id"], "representative", "typo fix ok")
    fresh = plane.registry()
    assert plane.guarded_write_check(
        "R1", shared, granted=tuple(
            plane.approvals()["items"][item["id"]].get("paths", []))) == shared
    assert fresh  # registry reloads cleanly after proposal flow
