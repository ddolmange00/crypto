from pathlib import Path
from datetime import datetime, timezone

from scripts.llm.llm_action_ledger import (
    load_jsonl,
    paper_shadow_issues,
    summarize,
    validate_records,
)


def test_llm_action_ledger_summarizes_valid_records(tmp_path: Path):
    journal = tmp_path / "actions.jsonl"
    journal.write_text(
        '{"ts":"2026-05-25T00:00:00+09:00","symbol":"BTCUSDT","action":"HOLD","executed":false,"dry_run":true,"success":false,"reason":"dry_run","confidence":0.7,"llm_model":"local","fallback":false,"params":{},"risk_flags":[],"broker_meta":{}}\n'
        '{"ts":"2026-05-25T00:01:00+09:00","symbol":"BTCUSDT","action":"TIGHTEN_SL","executed":true,"dry_run":false,"success":true,"reason":"ok","confidence":0.8,"llm_model":"local","fallback":false,"params":{"new_sl":100.0},"risk_flags":[],"broker_meta":{"old_sl":90.0}}\n',
        encoding="utf-8",
    )

    records = load_jsonl(journal)
    summary = summarize(records)

    assert summary["total"] == 2
    assert summary["executed"] == 1
    assert summary["skipped"] == 1
    assert summary["dry_run"] == 1
    assert summary["non_dry_run"] == 1
    assert summary["dry_run_actions"]["HOLD"] == 1
    assert summary["actions"]["HOLD"] == 1
    assert summary["actions"]["TIGHTEN_SL"] == 1
    assert summary["issues"] == []


def test_llm_action_ledger_reports_missing_fields_and_bad_confidence():
    records = [{"action": "HOLD", "confidence": 1.5}]

    issues = validate_records(records)
    issue_names = {issue["issue"] for issue in issues}

    assert "missing_fields" in issue_names
    assert "confidence_out_of_range" in issue_names


def test_llm_action_ledger_rejects_unknown_actions():
    records = [{
        "ts": "2026-05-25T00:00:00+09:00",
        "symbol": "BTCUSDT",
        "action": "MOVE_FAST",
        "executed": False,
        "dry_run": True,
        "success": False,
        "reason": "dry_run",
        "confidence": 0.7,
        "llm_model": "local",
        "fallback": False,
        "params": {},
        "risk_flags": [],
        "broker_meta": {},
    }]

    issues = validate_records(records)

    assert any(issue["issue"] == "unknown_action" for issue in issues)


def test_paper_shadow_issues_require_dry_run_and_no_execution():
    records = [
        {
            "ts": "2026-05-25T00:00:00+09:00",
            "symbol": "BTCUSDT",
            "action": "HOLD",
            "executed": True,
            "dry_run": True,
            "success": False,
            "reason": "ok",
            "confidence": 0.7,
            "llm_model": "local",
            "fallback": False,
            "params": {},
            "risk_flags": [],
            "broker_meta": {"order_id": "should_not_exist"},
        },
        {
            "ts": "2026-05-25T00:01:00+09:00",
            "symbol": "BTCUSDT",
            "action": "HOLD",
            "executed": True,
            "dry_run": False,
            "success": True,
            "reason": "ok",
            "confidence": 0.7,
            "llm_model": "local",
            "fallback": False,
            "params": {},
            "risk_flags": [],
            "broker_meta": {},
        },
    ]

    issues = paper_shadow_issues(records, min_dry_run_records=2, require_all_dry_run=True)
    names = {issue["issue"] for issue in issues}

    assert "paper_shadow_min_records_not_met" in names
    assert "non_dry_run_records_present" in names
    assert "dry_run_executed_true" in names
    assert "dry_run_reason_not_dry_run" in names
    assert "dry_run_broker_meta_nonempty" in names


def test_paper_shadow_issues_detect_stale_dry_run_record():
    records = [{
        "ts": "2026-05-24T00:00:00+00:00",
        "symbol": "BTCUSDT",
        "action": "HOLD",
        "executed": False,
        "dry_run": True,
        "success": False,
        "reason": "dry_run",
        "confidence": 0.7,
        "llm_model": "local",
        "fallback": False,
        "params": {},
        "risk_flags": [],
        "broker_meta": {},
    }]

    issues = paper_shadow_issues(
        records,
        max_dry_run_age_hours=1,
        now=datetime(2026, 5, 24, 2, 0, tzinfo=timezone.utc),
    )

    assert any(issue["issue"] == "paper_shadow_latest_dry_run_stale" for issue in issues)
