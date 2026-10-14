"""Dispatch backend tests: manual works, auto refuses honestly."""
import sys
from pathlib import Path

import pytest

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.backends import (  # noqa: E402
    AutoBackend,
    BackendInfo,
    BackendUnavailable,
    probe_environment,
    register_auto_backend,
    run_backend_dispatch,
)

from tests.coord_fixture import make_plane  # noqa: E402


def test_probe_reports_manual_only():
    env = probe_environment()
    assert env["manual"].available is True
    assert env["auto"].available is False
    assert "session-control" in env["auto"].reason


def test_manual_dispatch_emits_packet(tmp_path):
    plane = make_plane(tmp_path)
    out = plane.dispatch("T-GOOD", backend="manual", brief="round 1")
    assert out["backend"] == "manual"
    packet = plane.store.root / out["packet"]
    assert packet.exists()
    assert "read-only" in (plane.store.root / "dispatch_packets"
                           / "D-T-GOOD-R1.md").read_text(encoding="utf-8")


def test_auto_dispatch_hard_fails_without_backend(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(BackendUnavailable):
        plane.dispatch("T-GOOD", backend="auto")
    assert plane.tasks()["tasks"]["T-GOOD"]["status"] == "QUEUED"


def test_auto_backend_interface_is_future_pluggable():
    class Dummy(AutoBackend):
        def probe(self):
            return BackendInfo("auto", True, "dummy substrate")

        def dispatch(self, task, worker_id):
            return {"handle": f"dummy-{task['id']}"}

        def monitor(self, handle):
            return {"handle": handle, "state": "RUNNING"}

    register_auto_backend(Dummy())
    try:
        out = run_backend_dispatch(
            "auto", {"id": "T-X"}, "R1", store=None, registry={})
        assert out == {"handle": "dummy-T-X"}
    finally:
        from r0.backends import _AUTO_REGISTRY
        _AUTO_REGISTRY.clear()
    with pytest.raises(BackendUnavailable):
        run_backend_dispatch("auto", {"id": "T-X"}, "R1",
                             store=None, registry={})


def test_unknown_backend_rejected(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(BackendUnavailable):
        plane.dispatch("T-GOOD", backend="teleport")
