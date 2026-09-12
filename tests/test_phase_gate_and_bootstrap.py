import os
import subprocess
import sys
from pathlib import Path

from scripts.research.session_bootstrap import (
    PHASE_PATH,
    build_bootstrap,
    latest_session_results,
    parse_phase_fields,
)


def test_session_bootstrap_phase_parser_reads_current_phase_fields():
    text = """| Field | Value |
|---|---|
| Active Phase | Phase 1 - V3 theoretical completion |
| Immediate next task | Slice 42i-c |
| V3 target runtime | `paper-shadow @ mainnet public data` |
| Mainnet/live trading | Permanently blocked |
| Phase update source | `pipeline/results/session_*` saved reports |
"""

    parsed = parse_phase_fields(text)

    assert parsed["active_phase"] == "Phase 1 - V3 theoretical completion"
    assert parsed["immediate_next_task"] == "Slice 42i-c"
    assert parsed["runtime_baseline"] == "paper-shadow @ mainnet public data"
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


def test_latest_session_results_recognizes_date_only_session_names(tmp_path):
    dated = tmp_path / "session_20260719_slice42.md"
    timed_older = tmp_path / "session_20260718_2359_older.md"
    dated.write_text("x", encoding="utf-8")
    timed_older.write_text("x", encoding="utf-8")

    latest = latest_session_results(limit=2, results_dir=tmp_path)

    assert latest[0].endswith("session_20260719_slice42.md")


def test_session_bootstrap_uses_root_phase_ssot():
    assert PHASE_PATH.name == "PHASE.md"
    assert PHASE_PATH.parent == Path(__file__).resolve().parents[1]
    assert PHASE_PATH.is_file()

    bootstrap = build_bootstrap(limit=0)

    assert bootstrap["required_first_reads"][1] == "PHASE.md"
    assert "01_flow_V3/CHECKLIST.md" in bootstrap["required_first_reads"]
    assert bootstrap["phase"]["active_phase"]
    assert bootstrap["phase"]["immediate_next_task"]


def test_session_bootstrap_emits_utf8_when_windows_inherited_cp949():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "cp949"

    result = subprocess.run(
        [sys.executable, "scripts/research/session_bootstrap.py"],
        cwd=PHASE_PATH.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    rendered = result.stdout.decode("utf-8")
    assert "Session Bootstrap" in rendered
    # The active-phase label follows PHASE.md (currently "V2 rebuild"), so assert the field
    # itself rather than a phase name that changes as the board advances.
    assert "Active Phase:" in rendered


def test_session_bootstrap_json_emits_utf8_when_windows_inherited_cp949():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "cp949"

    result = subprocess.run(
        [sys.executable, "scripts/research/session_bootstrap.py", "--json"],
        cwd=PHASE_PATH.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    rendered = result.stdout.decode("utf-8")
    assert '"active_phase"' in rendered
    assert "—" in rendered
