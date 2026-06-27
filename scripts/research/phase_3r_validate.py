#!/usr/bin/env python3
"""Validate Phase 3-R post-patch runtime readiness.

Read-only validator for the accepted v3 3-R gate. It does not restart the bot,
edit `.env`, write ledgers, or create synthetic evidence.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
KST = timezone(timedelta(hours=9))
DEFAULT_MIN_START_AFTER = "2026-05-26T16:14:00+09:00"
DEFAULT_LOG_PATHS = [
    Path("/tmp/cryptobot.out"),
    Path("/tmp/cryptobot.log"),
]
DEFAULT_LINKS_JOURNAL = Settings.ai_native_entry_params_links_path


try:
    from scripts.llm.ai_native_shadow_readiness import (
        DEFAULT_BROKER_POSITIONS,
        DEFAULT_ENV,
        DEFAULT_LOCAL_STATE,
        build_report as build_readiness_report,
    )
    from scripts.llm.llm_action_ledger import DEFAULT_JOURNAL
    from scripts.diagnostics.crypto_ledger_audit import (
        _DEFAULT_BROKER_POSITIONS_PATH,
        _DEFAULT_LOG_PATH,
        _DEFAULT_POSITION_STATE_PATH,
        _load_broker_positions,
        run_audit,
    )
except ModuleNotFoundError:  # pragma: no cover - supports direct script execution.
    from ai_native_shadow_readiness import (  # type: ignore
        DEFAULT_BROKER_POSITIONS,
        DEFAULT_ENV,
        DEFAULT_LOCAL_STATE,
        build_report as build_readiness_report,
    )
    from llm_action_ledger import DEFAULT_JOURNAL  # type: ignore
    from crypto_ledger_audit import (  # type: ignore
        _DEFAULT_BROKER_POSITIONS_PATH,
        _DEFAULT_LOG_PATH,
        _DEFAULT_POSITION_STATE_PATH,
        _load_broker_positions,
        run_audit,
    )


def parse_dt(value: str, *, default_tz: timezone = KST) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=default_tz)
        return dt.astimezone(KST)
    except ValueError:
        pass
    for fmt in ("%a %b %d %H:%M:%S %Y", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=default_tz).astimezone(KST)
        except ValueError:
            continue
    return None


def _run_ps() -> str:
    try:
        return subprocess.run(
            ["ps", "-o", "pid,lstart,etime,command", "-ax"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout
    except Exception:
        return ""


def find_bot_processes(ps_output: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return actual Python `-u bot.py` processes, not screen wrapper rows."""
    output = _run_ps() if ps_output is None else ps_output
    rows: List[Dict[str, Any]] = []
    for line in output.splitlines():
        if "bot.py" not in line or "python" not in line.lower():
            continue
        if "phase_3r_validate.py" in line or "rg " in line or "grep" in line:
            continue
        parts = line.split(maxsplit=7)
        if len(parts) < 8:
            continue
        pid, weekday, month, day, clock, year, etime, command = parts
        command_l = command.lower()
        if command_l.startswith("screen ") or command_l.startswith("login "):
            continue
        if " -u bot.py" not in command and not command.endswith(" -u bot.py"):
            continue
        started_at = parse_dt(f"{weekday} {month} {day} {clock} {year}")
        rows.append({
            "pid": int(pid),
            "started_at": started_at.isoformat() if started_at else None,
            "etime": etime,
            "command": command,
        })
    return sorted(rows, key=lambda item: int(item["pid"]))


def _extract_log_ts(line: str) -> Optional[datetime]:
    # Typical: 2026-05-27 22:18:15 [INFO] ...
    if len(line) < 19:
        return None
    return parse_dt(line[:19])


def _matches_any(line: str, patterns: Iterable[str]) -> bool:
    lower = line.lower()
    return any(pattern.lower() in lower for pattern in patterns)


def scan_logs(
    paths: Sequence[Path],
    *,
    since: Optional[datetime],
    max_lines_per_file: int = 50000,
) -> Dict[str, Any]:
    checks = {
        "entry_floor": ["[ENTRY-FLOOR]"],
        "secured_be": [
            "secured BE",
            "secured-BE",
            "secured_be",
            "BREAKEVEN",
            "breakeven",
            "BE-R",
            "[BE]",
        ],
        "trail_ratchet": [
            "TRAIL_LOOSE",
            "TRAIL_TIGHT",
            "trail_atr_mult",
            "chandelier",
            "TRAIL ratchet",
        ],
    }
    result: Dict[str, Any] = {
        key: {"found": False, "count": 0, "latest_line": None}
        for key in checks
    }
    result["checked_paths"] = [str(path) for path in paths]
    for path in paths:
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[-max_lines_per_file:]:
            ts = _extract_log_ts(line)
            if since is not None and ts is not None and ts < since:
                continue
            for key, patterns in checks.items():
                if _matches_any(line, patterns):
                    item = result[key]
                    item["found"] = True
                    item["count"] += 1
                    item["latest_line"] = line[-300:]
    return result


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def scan_entry_links(path: Path, *, since: Optional[datetime]) -> Dict[str, Any]:
    rows = _load_jsonl(path)
    post_rows: List[Dict[str, Any]] = []
    explicit_rows: List[Dict[str, Any]] = []
    stale_cpv_rows: List[Dict[str, Any]] = []
    for row in rows:
        linked_ts = parse_dt(str(row.get("linked_ts") or ""))
        if since is not None and linked_ts is not None and linked_ts < since:
            continue
        post_rows.append(row)
        trade_id = str(row.get("trade_id") or "")
        if row.get("match_type") == "explicit_decision_ts" or not trade_id.startswith("cpv-"):
            explicit_rows.append(row)
        if trade_id.startswith("cpv-"):
            stale_cpv_rows.append(row)
    latest = post_rows[-1] if post_rows else None
    return {
        "path": str(path),
        "post_start_links": len(post_rows),
        "explicit_trade_log_links": len(explicit_rows),
        "stale_cpv_links": len(stale_cpv_rows),
        "found": bool(explicit_rows),
        "latest": latest,
    }


def _issues_total(ledger_report: Dict[str, Any]) -> int:
    issues = ledger_report.get("issues", {})
    if not isinstance(issues, dict):
        return 0
    return sum(int(v or 0) for v in issues.values())


def _build_verdict(checks: Dict[str, bool], issues: List[Dict[str, Any]]) -> str:
    required = [
        "single_bot_process",
        "post_patch_process",
        "ledger_clean",
        "readiness_controls_ready",
        "entry_floor_seen",
        "entry_link_seen",
        "secured_be_seen",
        "trail_ratchet_seen",
    ]
    for key in required:
        if not checks.get(key):
            issues.append({"issue": f"{key}_not_met"})
    if all(checks.get(key) for key in required):
        return "pass"
    if checks.get("single_bot_process") and checks.get("post_patch_process") and checks.get("ledger_clean"):
        return "partial"
    return "fail"


def build_report(
    *,
    min_start_after: datetime,
    log_paths: Sequence[Path],
    links_journal: Path,
    max_lines_per_file: int = 50000,
) -> Dict[str, Any]:
    processes = find_bot_processes()
    primary_process = processes[0] if processes else None
    process_started_at = (
        parse_dt(str(primary_process.get("started_at"))) if primary_process else None
    )

    ledger_report = run_audit(
        log_path=_DEFAULT_LOG_PATH,
        position_state_path=_DEFAULT_POSITION_STATE_PATH,
        broker_positions=_load_broker_positions(_DEFAULT_BROKER_POSITIONS_PATH),
        apply_fix=False,
    )
    readiness_report = build_readiness_report(
        env_path=DEFAULT_ENV,
        journal_path=DEFAULT_JOURNAL,
        broker_positions_path=DEFAULT_BROKER_POSITIONS,
        local_state_path=DEFAULT_LOCAL_STATE,
        min_dry_run_records=30,
        max_dry_run_age_hours=24.0,
        require_paper_shadow=False,
        require_regime_metadata=True,
    )
    log_report = scan_logs(
        log_paths,
        since=process_started_at,
        max_lines_per_file=max_lines_per_file,
    )
    link_report = scan_entry_links(links_journal, since=process_started_at)

    checks = {
        "single_bot_process": len(processes) == 1,
        "post_patch_process": bool(process_started_at and process_started_at >= min_start_after),
        "ledger_clean": _issues_total(ledger_report) == 0 and "error" not in ledger_report,
        "readiness_controls_ready": bool(readiness_report.get("controls_ready")),
        "entry_floor_seen": bool(log_report["entry_floor"]["found"]),
        "entry_link_seen": bool(link_report["found"]),
        "secured_be_seen": bool(log_report["secured_be"]["found"]),
        "trail_ratchet_seen": bool(log_report["trail_ratchet"]["found"]),
    }
    issues: List[Dict[str, Any]] = []
    verdict = _build_verdict(checks, issues)

    return {
        "verdict": verdict,
        "min_start_after": min_start_after.isoformat(),
        "process": {
            "count": len(processes),
            "primary": primary_process,
            "all": processes,
        },
        "checks": checks,
        "ledger": {
            "total_trades": ledger_report.get("total_trades"),
            "open_positions": ledger_report.get("open_positions"),
            "position_state_records": ledger_report.get("position_state_records"),
            "broker_position_records": ledger_report.get("broker_position_records"),
            "issues": ledger_report.get("issues"),
        },
        "readiness": {
            "controls_ready": readiness_report.get("controls_ready"),
            "runtime_prerequisites_met": readiness_report.get("runtime_prerequisites_met"),
            "evidence_floor_met": readiness_report.get("evidence_floor_met"),
            "issues": readiness_report.get("issues"),
            "next_action": readiness_report.get("next_action"),
            "active_mode": readiness_report.get("evidence", {}).get("active_mode"),
            "active_evidence_count": readiness_report.get("evidence", {}).get(
                "active_evidence_count"
            ),
            "active_evidence_remaining": readiness_report.get("evidence", {}).get(
                "active_evidence_remaining"
            ),
            "active_evidence_kind": readiness_report.get("evidence", {}).get(
                "active_evidence_kind"
            ),
        },
        "post_reload_evidence": {
            "logs": log_report,
            "entry_param_links": link_report,
        },
        "issues": issues,
    }


def format_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Phase 3-R Runtime Validation",
        "",
        f"- Verdict: `{report['verdict']}`",
        f"- Min start after: `{report['min_start_after']}`",
        f"- Bot process count: `{report['process']['count']}`",
        f"- Primary process: `{report['process']['primary']}`",
        "",
        "## Checks",
        "",
    ]
    for key, value in report["checks"].items():
        lines.append(f"- {key}: `{value}`")
    lines.extend([
        "",
        "## Ledger",
        "",
        f"- Total trades: `{report['ledger']['total_trades']}`",
        f"- Open positions: `{report['ledger']['open_positions']}`",
        f"- Issues: `{report['ledger']['issues']}`",
        "",
        "## Readiness",
        "",
        f"- Active mode: `{report['readiness']['active_mode']}`",
        (
            "- Active evidence: "
            f"`{report['readiness']['active_evidence_count']}` "
            f"(remaining `{report['readiness']['active_evidence_remaining']}`)"
        ),
        f"- Next action: `{report['readiness']['next_action']}`",
        f"- Issues: `{report['readiness']['issues']}`",
        "",
        "## Post-Reload Evidence",
        "",
    ])
    logs = report["post_reload_evidence"]["logs"]
    for key in ("entry_floor", "secured_be", "trail_ratchet"):
        item = logs[key]
        lines.append(
            f"- {key}: found=`{item['found']}` count=`{item['count']}` latest=`{item['latest_line']}`"
        )
    links = report["post_reload_evidence"]["entry_param_links"]
    lines.append(
        "- entry_param_links: "
        f"found=`{links['found']}` explicit=`{links['explicit_trade_log_links']}` "
        f"post_start=`{links['post_start_links']}` stale_cpv=`{links['stale_cpv_links']}`"
    )
    lines.extend(["", "## Issues", ""])
    if report["issues"]:
        for issue in report["issues"]:
            lines.append(f"- `{issue['issue']}`")
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only Phase 3-R runtime validation."
    )
    parser.add_argument(
        "--min-start-after",
        default=DEFAULT_MIN_START_AFTER,
        help="Minimum acceptable bot process start timestamp.",
    )
    parser.add_argument(
        "--log",
        action="append",
        default=None,
        help="Log path to scan. May be repeated. Defaults to /tmp/cryptobot.out and /tmp/cryptobot.log.",
    )
    parser.add_argument(
        "--links-journal",
        default=str(DEFAULT_LINKS_JOURNAL),
        help="Entry-parameter decision-to-trade links journal.",
    )
    parser.add_argument("--max-lines-per-file", type=int, default=50000)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Exit nonzero unless verdict is pass.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    min_start_after = parse_dt(args.min_start_after)
    if min_start_after is None:
        print(f"Invalid --min-start-after: {args.min_start_after}", file=sys.stderr)
        return 2
    log_paths = [Path(p) for p in args.log] if args.log else DEFAULT_LOG_PATHS
    report = build_report(
        min_start_after=min_start_after,
        log_paths=log_paths,
        links_journal=Path(args.links_journal),
        max_lines_per_file=int(args.max_lines_per_file),
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(report), end="")
    if args.strict and report["verdict"] != "pass":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
