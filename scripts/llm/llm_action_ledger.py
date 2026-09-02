#!/usr/bin/env python3
"""Validate and summarize the AI Native action journal."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts._console import configure_utf8_console
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
DEFAULT_JOURNAL = Settings.ai_native_actions_path
REQUIRED_FIELDS = {
    "ts",
    "symbol",
    "action",
    "executed",
    "dry_run",
    "success",
    "reason",
    "confidence",
    "llm_model",
    "fallback",
    "params",
    "risk_flags",
    "broker_meta",
}
ALLOWED_ACTIONS = {
    "HOLD",
    "TIGHTEN_SL",
    "TRAIL_LOOSE",
    "TRAIL_TIGHT",
    "EXTEND_HORIZON",
    "DOWNGRADE_HORIZON",
    "PARTIAL_EXIT",
    "FULL_EXIT",
    "ADD_PARTIAL",
    "HEDGE_SMALL",
}


def load_jsonl(path: Path) -> List[Dict[str, object]]:
    if not path.exists():
        return []
    records: List[Dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


def validate_records(records: Iterable[Dict[str, object]]) -> List[Dict[str, object]]:
    issues: List[Dict[str, object]] = []
    for idx, record in enumerate(records, start=1):
        missing = sorted(REQUIRED_FIELDS - set(record))
        if missing:
            issues.append({"line": idx, "issue": "missing_fields", "fields": missing})
        action = str(record.get("action", ""))
        if not action:
            issues.append({"line": idx, "issue": "missing_action"})
        elif action not in ALLOWED_ACTIONS:
            issues.append({"line": idx, "issue": "unknown_action", "action": action})
        confidence = record.get("confidence")
        if confidence is not None:
            try:
                value = float(confidence)
            except (TypeError, ValueError):
                issues.append({"line": idx, "issue": "invalid_confidence", "value": confidence})
            else:
                if value < 0.0 or value > 1.0:
                    issues.append({"line": idx, "issue": "confidence_out_of_range", "value": value})
    return issues


def _parse_ts(value: object) -> Optional[datetime]:
    if not value:
        return None
    try:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def paper_shadow_issues(
    records: Sequence[Dict[str, object]],
    *,
    min_dry_run_records: int = 1,
    max_dry_run_age_hours: Optional[float] = None,
    require_all_dry_run: bool = False,
    now: Optional[datetime] = None,
) -> List[Dict[str, object]]:
    """Validate whether a journal is useful for paper-shadow observation.

    This does not promote policy. It only checks that dry-run records exist and
    that dry-run records did not submit broker actions.
    """
    issues: List[Dict[str, object]] = []
    dry_records = [
        (idx, record)
        for idx, record in enumerate(records, start=1)
        if bool(record.get("dry_run"))
    ]
    non_dry_count = len(records) - len(dry_records)
    if len(dry_records) < int(min_dry_run_records):
        issues.append({
            "line": 0,
            "issue": "paper_shadow_min_records_not_met",
            "dry_run_records": len(dry_records),
            "min_required": int(min_dry_run_records),
        })
    if require_all_dry_run and non_dry_count:
        issues.append({
            "line": 0,
            "issue": "non_dry_run_records_present",
            "count": non_dry_count,
        })
    for idx, record in dry_records:
        if bool(record.get("executed")):
            issues.append({"line": idx, "issue": "dry_run_executed_true"})
        if str(record.get("reason") or "") != "dry_run":
            issues.append({
                "line": idx,
                "issue": "dry_run_reason_not_dry_run",
                "reason": record.get("reason"),
            })
        if record.get("broker_meta"):
            issues.append({"line": idx, "issue": "dry_run_broker_meta_nonempty"})
    if max_dry_run_age_hours is not None and dry_records:
        parsed = [
            _parse_ts(record.get("ts"))
            for _, record in dry_records
        ]
        parsed = [dt for dt in parsed if dt is not None]
        if not parsed:
            issues.append({"line": 0, "issue": "paper_shadow_latest_ts_missing"})
        else:
            now_dt = now or datetime.now(timezone.utc)
            if now_dt.tzinfo is None:
                now_dt = now_dt.replace(tzinfo=timezone.utc)
            latest = max(parsed)
            age_hours = (now_dt.astimezone(timezone.utc) - latest).total_seconds() / 3600.0
            if age_hours > float(max_dry_run_age_hours):
                issues.append({
                    "line": 0,
                    "issue": "paper_shadow_latest_dry_run_stale",
                    "latest_dry_run_ts": latest.isoformat(),
                    "age_hours": round(age_hours, 2),
                    "max_age_hours": float(max_dry_run_age_hours),
                })
    return issues


def summarize(records: Sequence[Dict[str, object]]) -> Dict[str, object]:
    actions = Counter(str(record.get("action", "")) for record in records)
    reasons = Counter(str(record.get("reason", "")) for record in records)
    dry_run_records = [record for record in records if bool(record.get("dry_run"))]
    dry_actions = Counter(str(record.get("action", "")) for record in dry_run_records)
    parsed_ts = [_parse_ts(record.get("ts")) for record in records]
    parsed_dry_ts = [_parse_ts(record.get("ts")) for record in dry_run_records]
    parsed_ts = [dt for dt in parsed_ts if dt is not None]
    parsed_dry_ts = [dt for dt in parsed_dry_ts if dt is not None]
    executed = sum(1 for record in records if bool(record.get("executed")))
    fallback = sum(1 for record in records if bool(record.get("fallback")))
    return {
        "total": len(records),
        "executed": executed,
        "skipped": len(records) - executed,
        "fallback": fallback,
        "dry_run": len(dry_run_records),
        "non_dry_run": len(records) - len(dry_run_records),
        "latest_ts": max(parsed_ts).isoformat() if parsed_ts else None,
        "latest_dry_run_ts": max(parsed_dry_ts).isoformat() if parsed_dry_ts else None,
        "actions": dict(sorted(actions.items())),
        "dry_run_actions": dict(sorted(dry_actions.items())),
        "reasons": dict(sorted(reasons.items())),
        "issues": validate_records(records),
    }


def format_markdown(summary: Dict[str, object], path: Path) -> str:
    lines = [
        "# LLM Action Ledger",
        "",
        f"- Journal: `{path}`",
        f"- Total: {summary['total']}",
        f"- Executed: {summary['executed']}",
        f"- Skipped: {summary['skipped']}",
        f"- Fallback: {summary['fallback']}",
        f"- Dry-run: {summary['dry_run']}",
        f"- Non-dry-run: {summary['non_dry_run']}",
        f"- Latest record: `{summary['latest_ts']}`",
        f"- Latest dry-run record: `{summary['latest_dry_run_ts']}`",
        "",
        "## Actions",
        "",
    ]
    for action, count in summary["actions"].items():
        lines.append(f"- `{action}`: {count}")
    lines.extend(["", "## Dry-Run Actions", ""])
    dry_actions = summary.get("dry_run_actions") or {}
    if dry_actions:
        for action, count in dry_actions.items():
            lines.append(f"- `{action}`: {count}")
    else:
        lines.append("- none")
    lines.extend(["", "## Reasons", ""])
    for reason, count in summary["reasons"].items():
        lines.append(f"- `{reason}`: {count}")
    lines.extend(["", "## Validation Issues", ""])
    issues = summary["issues"]
    if issues:
        for issue in issues:
            lines.append(f"- line {issue.get('line')}: {issue.get('issue')} {issue}")
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate/summarize AI Native action journal")
    parser.add_argument("--path", default=str(DEFAULT_JOURNAL), help="Action journal JSONL path")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--strict", action="store_true", help="Exit nonzero when validation issues exist")
    parser.add_argument("--paper-shadow", action="store_true", help="Validate dry-run paper-shadow records")
    parser.add_argument("--min-dry-run-records", type=int, default=1, help="Minimum dry-run records for --paper-shadow")
    parser.add_argument("--max-dry-run-age-hours", type=float, default=None, help="Maximum age of latest dry-run record")
    parser.add_argument("--require-all-dry-run", action="store_true", help="For isolated paper-shadow logs, fail if non-dry-run records exist")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    path = Path(args.path)
    records = load_jsonl(path)
    summary = summarize(records)
    if args.paper_shadow:
        summary["issues"].extend(paper_shadow_issues(
            records,
            min_dry_run_records=args.min_dry_run_records,
            max_dry_run_age_hours=args.max_dry_run_age_hours,
            require_all_dry_run=args.require_all_dry_run,
        ))
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(summary, path), end="")
    return 1 if args.strict and summary["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
