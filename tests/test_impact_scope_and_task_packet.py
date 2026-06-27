from scripts.diagnostics.impact_scope import classify_path, classify_paths
from scripts.research.task_packet import build_task_packet, parse_phase_status


def test_classify_paths_routes_execution_and_prompt_work():
    result = classify_paths(
        [
            "engine/execute/execution/binance_virtual.py",
            "pipeline/orchestrator.md",
        ]
    )

    assert result["file_scopes"]["engine/execute/execution/binance_virtual.py"] == ["execution"]
    assert result["file_scopes"]["pipeline/orchestrator.md"] == ["prompt"]
    assert result["backtest_required"] is True
    assert result["safety_review_required"] is True
    assert result["prompt_audit_required"] is True
    assert "Execution/Safety Reviewer" in result["required_roles"]
    assert "Documentation Curator" in result["required_roles"]


def test_classify_path_unknown_is_explicit():
    assert classify_path("misc/random.txt") == {"unknown"}


def test_parse_phase_status_reads_current_phase_table():
    text = """| Field | Value |
|---|---|
| Active Phase | Phase 2 - Policy evidence and tier quality |
| Immediate next task | Phase 2-D - small-alt event-momentum hard gate |
| Runtime baseline | `binance_virtual` |
| Mainnet/live trading | Permanently blocked |
"""

    fields = parse_phase_status(text)

    assert fields["active_phase"] == "Phase 2 - Policy evidence and tier quality"
    assert fields["immediate_next_task"] == "Phase 2-D - small-alt event-momentum hard gate"
    assert fields["runtime_baseline"] == "binance_virtual"
    assert fields["mainnet_live"] == "Permanently blocked"


def test_task_packet_includes_roles_checks_and_safety_boundaries():
    packet = build_task_packet(
        "Review execution safety",
        ["engine/execute/execution/binance_virtual.py"],
        "Keep changes testnet-only.",
    )

    assert "Review execution safety" in packet
    assert "Execution/Safety Reviewer" in packet
    assert "python3 scripts/diagnostics/safety_invariant_check.py" in packet
    assert "Do not add live/mainnet execution code or flags." in packet
    assert "Keep changes testnet-only." in packet
