"""Dependency DAG tests: D1/D2/D3 semantics + dispatch hard-fail."""
import sys
from pathlib import Path

import pytest

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.deps import DependencyBlocked, evaluate_r4_gate  # noqa: E402

from tests.coord_fixture import make_plane  # noqa: E402


def test_free_task_dispatches(tmp_path):
    plane = make_plane(tmp_path)
    out = plane.dispatch("T-GOOD", backend="manual", brief="go")
    assert out["task"] == "T-GOOD" and out["worker"] == "R1"
    assert plane.tasks()["tasks"]["T-GOOD"]["status"] == "ACTIVE"


def test_gated_task_hard_fails(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(DependencyBlocked):
        plane.dispatch("T-GATED", backend="manual")
    # Hard-fail writes nothing to the queue and logs the refusal.
    assert plane.tasks()["tasks"]["T-GATED"]["status"] == "QUEUED"
    types = [e["type"] for e in plane.history(10)]
    assert "DISPATCH_REFUSED" not in types  # dep fail: no backend attempt
    assert "DISPATCHED" not in types


def test_approval_gate_blocks_until_approved(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(DependencyBlocked):
        plane.dispatch("T-APPR", backend="manual")
    plane.approve("A-001", "representative", "prereg effective")
    out = plane.dispatch("T-APPR", backend="manual")
    assert out["task"] == "T-APPR"


def test_unknown_task_and_rule_fail_closed(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(DependencyBlocked):
        plane.dispatch("T-NOPE", backend="manual")


def test_r4_gate_closed_on_current_freeze():
    """Bootstrap truth: Z1/Z2/Z3/Z4/Z5 (WEAK/DEAD) qualify nobody."""
    verdicts = {
        "Z1": {"verdict": "WEAK", "test_ev": -706.24, "max_abs_rho": 0.081,
               "cost2x_ev": -1.0, "total_trades": 35, "regime_max_share": 0.5},
        "Z2": {"verdict": "DEAD", "test_ev": 0.0, "max_abs_rho": 0.0,
               "cost2x_ev": -1.0, "total_trades": 0, "regime_max_share": 1.0},
        "Z3": {"verdict": "DEAD", "test_ev": -1491.85, "max_abs_rho": 0.1,
               "cost2x_ev": -1.0, "total_trades": 25, "regime_max_share": 1.0},
        "Z4": {"verdict": "WEAK", "test_ev": -127.27, "max_abs_rho": 0.176,
               "cost2x_ev": -1.0, "total_trades": 22, "regime_max_share": 0.5},
        "Z5": {"verdict": "WEAK", "test_ev": 103.71, "max_abs_rho": 0.05,
               "cost2x_ev": -1.0, "total_trades": 3, "regime_max_share": 1.0},
    }
    out = evaluate_r4_gate(verdicts, {})
    assert out["result"] == "CLOSED" and out["qualifying"] == []


def test_r4_gate_opens_only_on_full_pass():
    verdicts = {
        "Z9": {"verdict": "ALIVE", "test_ev": 12.5, "max_abs_rho": 0.2,
               "cost2x_ev": 3.1, "total_trades": 42, "regime_max_share": 0.6},
        "Z8": {"verdict": "ALIVE", "test_ev": 5.0, "max_abs_rho": 0.5,
               "cost2x_ev": 1.0, "total_trades": 30, "regime_max_share": 0.4},
    }
    out = evaluate_r4_gate(verdicts, {})
    assert out["result"] == "OPEN" and out["qualifying"] == ["Z9"]
