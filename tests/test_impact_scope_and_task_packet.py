import os
import subprocess
import sys
from pathlib import Path

from scripts.diagnostics.impact_scope import classify_path, classify_paths
from scripts.research.task_packet import PHASE_PATH, build_task_packet, parse_phase_status


def test_classify_paths_routes_execution_and_prompt_work():
    result = classify_paths(
        [
            "trade/execute/binance_virtual.py",
            "pipeline/orchestrator.md",
        ]
    )

    assert result["file_scopes"]["trade/execute/binance_virtual.py"] == ["execution"]
    assert result["file_scopes"]["pipeline/orchestrator.md"] == ["prompt"]
    assert result["backtest_required"] is True
    assert result["safety_review_required"] is True
    assert result["prompt_audit_required"] is True
    assert "Execution/Safety Auditor" in result["required_roles"]
    assert "Documentation Curator" in result["required_roles"]


def test_classify_path_unknown_is_explicit():
    assert classify_path("misc/random.txt") == {"unknown"}


def test_parse_phase_status_reads_current_phase_table():
    text = """| Field | Value |
|---|---|
| Active Phase | Phase 1 - V3 theoretical completion |
| Immediate next task | Slice 42i-c |
| V3 target runtime | `paper-shadow @ mainnet public data` |
| Mainnet/live trading | Permanently blocked |
"""

    fields = parse_phase_status(text)

    assert fields["active_phase"] == "Phase 1 - V3 theoretical completion"
    assert fields["immediate_next_task"] == "Slice 42i-c"
    assert fields["runtime_baseline"] == "paper-shadow @ mainnet public data"
    assert fields["mainnet_live"] == "Permanently blocked"


def test_task_packet_includes_roles_checks_and_safety_boundaries():
    packet = build_task_packet(
        "Review execution safety",
        ["00_auto_trade/src/auto_trade/execution/shadow.py"],
        "Keep effects inside the durable shadow ledger.",
    )

    assert "Review execution safety" in packet
    assert "Execution/Safety Auditor" in packet
    assert "python3 scripts/diagnostics/safety_invariant_check.py" in packet
    assert "V3 permits only internal paper-shadow effects" in packet
    assert "Do not add account/order/signing or testnet/demo execution adapters" in packet
    assert "Keep effects inside the durable shadow ledger." in packet


def test_task_packet_uses_root_phase_ssot():
    assert PHASE_PATH.name == "PHASE.md"
    assert PHASE_PATH.parent == Path(__file__).resolve().parents[1]
    assert PHASE_PATH.is_file()


def test_task_packet_emits_utf8_when_windows_inherited_cp949():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "cp949"

    result = subprocess.run(
        [
            sys.executable,
            "scripts/research/task_packet.py",
            "--goal",
            "증거 결속 — 검증",
            "--paths",
            "PHASE.md",
        ],
        cwd=PHASE_PATH.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    rendered = result.stdout.decode("utf-8")
    assert "증거 결속 — 검증" in rendered
    assert "Task Packet" in rendered
