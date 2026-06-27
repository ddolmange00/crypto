from scripts.research.phase_gate_checklist import find_checklist, parse_checklists
from scripts.research.session_bootstrap import latest_session_results, parse_phase_fields


def test_phase_gate_parser_finds_phase_2d():
    text = """# Checklists

## Universal Done Gate

- Session result exists

## Phase 2-D - Small-Alt Event-Momentum Hard Gate

- RVOL evidence
- Quote volume evidence
"""

    checklists = parse_checklists(text)
    matches = find_checklist("2-D", checklists)

    assert "Phase 2-D - Small-Alt Event-Momentum Hard Gate" in matches
    assert matches["Phase 2-D - Small-Alt Event-Momentum Hard Gate"] == [
        "RVOL evidence",
        "Quote volume evidence",
    ]


def test_session_bootstrap_phase_parser_reads_current_phase_fields():
    text = """| Field | Value |
|---|---|
| Active Phase | Phase 2 - Policy evidence and tier quality |
| Immediate next task | Phase 2-D - small-alt event-momentum hard gate |
| Runtime baseline | `binance_virtual` |
| Mainnet/live trading | Permanently blocked |
| Phase update source | `pipeline/results/session_*` saved reports |
"""

    parsed = parse_phase_fields(text)

    assert parsed["active_phase"] == "Phase 2 - Policy evidence and tier quality"
    assert parsed["immediate_next_task"] == "Phase 2-D - small-alt event-momentum hard gate"
    assert parsed["runtime_baseline"] == "binance_virtual"
    assert parsed["mainnet_live"] == "Permanently blocked"
    assert "pipeline/results/session_*" in parsed["phase_update_source"]


def test_latest_session_results_uses_filename_timestamp_not_mtime(tmp_path):
    older = tmp_path / "session_20260525_1055_old_but_touched.md"
    newer = tmp_path / "session_20260525_1104_newer_by_name.md"
    oldest = tmp_path / "session_20260525_0954_oldest.md"
    for path in (older, newer, oldest):
        path.write_text("x", encoding="utf-8")
    older.touch()

    latest = latest_session_results(limit=3, results_dir=tmp_path)

    assert latest[0].endswith("session_20260525_1104_newer_by_name.md")
    assert latest[1].endswith("session_20260525_1055_old_but_touched.md")
