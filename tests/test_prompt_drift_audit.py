from pathlib import Path

from scripts.diagnostics.prompt_drift_audit import (
    audit_paths,
    check_required_markers,
    default_target_paths,
    run_self_test,
    scan_text,
)


def test_scan_text_detects_stale_prompt_patterns():
    text = """운영전확인사항: 주인님 확인 필요
결과 저장: pipeline/results/coder.json
수정 전 강제 확인 절차 (CLAUDE.md §0-A 준수)
## 7. 라운드 2 브리핑 초안
main.py --mode paper
Long-only paper broker
C-03 old task
pipeline/board/phase/PROGRESS.md is the active plan
pipeline/board/pipeline/board/phase/PROGRESS.md
"""

    issues = scan_text(Path("sample.md"), text)
    rule_ids = {issue["rule_id"] for issue in issues}

    assert "stale_honorific" in rule_ids
    assert "legacy_role_json_output" in rule_ids
    assert "stale_claude_section_reference" in rule_ids
    assert "embedded_old_round_brief" in rule_ids
    assert "obsolete_cli_example" in rule_ids
    assert "long_only_broker_wording" in rule_ids
    assert "old_round_task_id" in rule_ids
    assert "stale_phase_authority" in rule_ids
    assert "duplicated_board_path" in rule_ids


def test_scan_text_allows_current_authority_context():
    text = """Do not infer active Phase from CLAUDE.md or old reports.
PHASE.md owns the product roadmap and 01_flow_V3/PLAN.md owns the V3 execution queue.
Save role details in pipeline/results/session_YYYYMMDD_HHMM_topic.md.
"""

    assert scan_text(Path("good.md"), text) == []


def test_current_active_instruction_files_are_clean():
    issues = audit_paths(default_target_paths())

    assert issues == []


def test_required_marker_check_detects_missing_absence_gate():
    issues = check_required_markers({"AGENTS.md": "No absence gate here."})

    assert any(issue["rule_id"] == "missing_absence_claim_gate" for issue in issues)


def test_self_test_passes():
    assert run_self_test() == 0
