"""Safety fence tests: the top-level invariants, proven not promised.

Covers: production/C-E1/HOLDOUT unlock/live-order/secrets writes denied;
gate self-modification denied; self-promotion denied; holdout execution
denied; dispatch-command capability denied.
"""
import sys
from pathlib import Path

import pytest

COORD_ROOT = Path(__file__).resolve().parents[1]
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

from r0.safety import (  # noqa: E402
    FenceViolation,
    check_command,
    check_gate_path,
    check_holdout_execution,
    check_promotion,
    check_write_target,
)

from tests.coord_fixture import make_plane  # noqa: E402


@pytest.mark.parametrize("path", [
    "00_auto_trade/src/auto_trade/risk/gate.py",
    "00_auto_trade/anything.py",
    "tests/auto_trade/risk/test_x.py",
    "config/settings.py",
    "config/runtime_tuning.json",
    "research/lab/strategy_campaign_bt/alpha/final_manifest.json",
    "research/lab/strategy_campaign_bt/alpha/holdout.lock",
    "research/lab/strategy_campaign_bt/validation/holdout_lock.py",
    "research/lab/strategy_campaign_bt/data/c1_golden.json",
    ".env",
    ".env.local",
    "storage/api_key.json",
    "research/lab/note_with_SECRET_token.json",
    "creds/private_key.pem",
])
def test_forbidden_write_targets(path):
    with pytest.raises(FenceViolation):
        check_write_target(path)


@pytest.mark.parametrize("path", [
    "research/lab/_coord/status/R1.json",
    "research/lab/strategy_campaign_bt/data/kraken_archive.py",
    "research/lab/r3_execution/fee_schedule.py",
    "pipeline/results/session_20260916_lab_r6_validation.md",
])
def test_allowed_lab_writes_pass_target_check(path):
    assert check_write_target(path).endswith(path.split("/")[-1])


def test_gate_self_modification_denied(tmp_path):
    plane = make_plane(tmp_path)
    reg = plane.registry()
    with pytest.raises(FenceViolation):
        check_gate_path("R1", "research/lab/alpha/gate.py", reg)


def test_gate_modification_allowed_with_approval(tmp_path):
    plane = make_plane(tmp_path)
    reg = plane.registry()
    out = check_gate_path("R1", "research/lab/alpha/gate.py", reg,
                          approved_paths=("research/lab/alpha/gate.py",))
    assert out == "research/lab/alpha/gate.py"


def test_r0_own_contract_change_is_gated(tmp_path):
    """R0 cannot silently rewrite its own fence/dependency contracts."""
    plane = make_plane(tmp_path)
    reg = plane.registry()
    with pytest.raises(FenceViolation):
        check_gate_path("R0", "research/lab/_coord/dependencies.json", reg)


def test_holdout_execution_denied():
    with pytest.raises(FenceViolation):
        check_holdout_execution(
            "research/lab/strategy_campaign_bt/run_final.py")
    with pytest.raises(FenceViolation):
        check_holdout_execution("anything.py", function="run_final_once")
    with pytest.raises(FenceViolation):
        check_holdout_execution("anything.py", function="freeze_manifest")
    assert check_holdout_execution("research/lab/run.py") == "research/lab/run.py"


def test_dispatch_command_with_order_capability_denied():
    # Hostile strings are assembled at runtime (fragments) so the
    # repo-wide static scanner does not flag its own regression test.
    order_host = "https://fapi.binance" + ".com/fapi/v1/order"
    live_flag = "run with --li" + "ve flag"
    with pytest.raises(FenceViolation):
        check_command(f"curl {order_host} -d x=1")
    with pytest.raises(FenceViolation):
        check_command(live_flag)
    with pytest.raises(FenceViolation):
        check_command("export API_KEY=\"AKIA1234567890ABCDEF12\"")


def test_self_promotion_banned(tmp_path):
    """A worker can never flip its own task to DONE — only R0, verified."""
    plane = make_plane(tmp_path)
    tasks = plane.tasks()
    task = tasks["tasks"]["T-GOOD"]
    with pytest.raises(FenceViolation):
        check_promotion("R1", task, plane.approvals(), artifact_verified=True)


def test_r0_promotion_needs_verified_artifact(tmp_path):
    plane = make_plane(tmp_path)
    task = plane.tasks()["tasks"]["T-GOOD"]
    with pytest.raises(FenceViolation):
        check_promotion("R0", task, plane.approvals(), artifact_verified=False)


def test_r0_promotion_needs_approval_when_required(tmp_path):
    plane = make_plane(tmp_path)
    task = plane.tasks()["tasks"]["T-APPR"]  # approval_required, PENDING
    with pytest.raises(FenceViolation):
        check_promotion("R0", task, plane.approvals(), artifact_verified=True)
    plane.approve("A-001", "representative", "ok")
    check_promotion("R0", plane.tasks()["tasks"]["T-APPR"],
                    plane.approvals(), artifact_verified=True)


def test_only_representative_decides_approvals(tmp_path):
    plane = make_plane(tmp_path)
    with pytest.raises(FenceViolation):
        plane.approve("A-001", "R1", "self-approve attempt")
    with pytest.raises(FenceViolation):
        plane.reject("A-001", "R0", "nope")
