#!/usr/bin/env python3
"""Check Phase 3 AI Native action-evidence prerequisites.

The report separates no-execution paper-shadow evidence from
``binance_virtual``-applied testnet evidence. A disabled AI Native dry-run flag
is not automatically a runtime error; it only means the active evidence mode is
testnet-applied rather than paper-shadow.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence

try:
    from scripts.llm.llm_action_ledger import (
        DEFAULT_JOURNAL,
        load_jsonl,
        paper_shadow_issues,
        summarize,
    )
except ModuleNotFoundError:  # pragma: no cover - supports direct script execution.
    from llm_action_ledger import (  # type: ignore
        DEFAULT_JOURNAL,
        load_jsonl,
        paper_shadow_issues,
        summarize,
    )


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts._console import configure_utf8_console
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
DEFAULT_ENV = ROOT / ".env"
DEFAULT_BROKER_POSITIONS = Settings.binance_virtual_positions_path
DEFAULT_LOCAL_STATE = ROOT / "data" / "state" / "position_state.json"
SAFE_ENV_KEYS = {
    "CRYPTO_AI_NATIVE_ENABLED",
    "CRYPTO_AINC_POSITION_MGR_HOOK",
    "CRYPTO_AINC_DRY_RUN",
    "CRYPTO_AINC_ACTION_JOURNAL",
}
FALSEY = {"", "0", "false", "no", "off"}
MANAGEMENT_ACTIONS = {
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


def _clean_env_value(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_safe_env(path: Path) -> Dict[str, str]:
    """Read only non-secret AI Native control keys from an env file."""
    if not path.exists():
        return {}
    values: Dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key in SAFE_ENV_KEYS:
            values[key] = _clean_env_value(value)
    return values


def truthy(value: Optional[str]) -> bool:
    if value is None:
        return False
    return value.strip().lower() not in FALSEY


def _read_position_symbols(path: Path) -> List[str]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    positions = payload.get("positions") if isinstance(payload, dict) else None
    if not isinstance(positions, dict):
        return []
    return sorted(str(symbol) for symbol, value in positions.items() if value)


def _is_management_action(record: Dict[str, object]) -> bool:
    return str(record.get("action") or "") in MANAGEMENT_ACTIONS


def _has_regime_metadata(record: Dict[str, object]) -> bool:
    context_meta = record.get("context_meta")
    if not isinstance(context_meta, dict):
        return False
    regime_meta = context_meta.get("regime_metadata")
    if not isinstance(regime_meta, dict):
        return False
    return bool(str(regime_meta.get("current") or "").strip())


def _evidence_counts(records: List[Dict[str, object]]) -> Dict[str, int]:
    dry_records = [record for record in records if bool(record.get("dry_run"))]
    applied_records = [record for record in records if not bool(record.get("dry_run"))]
    dry_management = [record for record in dry_records if _is_management_action(record)]
    applied_management = [
        record for record in applied_records
        if _is_management_action(record) and bool(record.get("executed"))
    ]
    dry_with_regime = [record for record in dry_records if _has_regime_metadata(record)]
    applied_management_with_regime = [
        record for record in applied_management if _has_regime_metadata(record)
    ]
    return {
        "dry_run_records": len(dry_records),
        "dry_run_management_records": len(dry_management),
        "dry_run_records_with_regime_metadata": len(dry_with_regime),
        "testnet_applied_records": len(applied_records),
        "testnet_applied_management_records": len(applied_management),
        "testnet_applied_management_with_regime_metadata": len(applied_management_with_regime),
        "testnet_applied_management_missing_regime_metadata": (
            len(applied_management) - len(applied_management_with_regime)
        ),
    }


def _remaining(required: int, observed: int) -> int:
    return max(0, int(required) - int(observed))


def build_report(
    *,
    env_path: Path,
    journal_path: Path,
    broker_positions_path: Path,
    local_state_path: Path,
    min_dry_run_records: int,
    max_dry_run_age_hours: Optional[float],
    require_paper_shadow: bool = False,
    require_regime_metadata: bool = True,
) -> Dict[str, object]:
    safe_env = parse_safe_env(env_path)
    ai_native_enabled = truthy(safe_env.get("CRYPTO_AI_NATIVE_ENABLED"))
    hook_enabled = truthy(safe_env.get("CRYPTO_AINC_POSITION_MGR_HOOK"))
    dry_run_enabled = truthy(safe_env.get("CRYPTO_AINC_DRY_RUN"))
    configured_journal = safe_env.get("CRYPTO_AINC_ACTION_JOURNAL") or str(journal_path)

    records = load_jsonl(journal_path)
    ledger_summary = summarize(records)
    evidence_counts = _evidence_counts(records)
    min_required = int(min_dry_run_records)
    ledger_issues = paper_shadow_issues(
        records,
        min_dry_run_records=min_required,
        max_dry_run_age_hours=max_dry_run_age_hours,
    )

    broker_symbols = _read_position_symbols(broker_positions_path)
    local_symbols = _read_position_symbols(local_state_path)
    open_symbols = sorted(set(broker_symbols) | set(local_symbols))

    prerequisite_issues: List[Dict[str, object]] = []
    if not ai_native_enabled:
        prerequisite_issues.append({"issue": "ai_native_disabled"})
    if not hook_enabled:
        prerequisite_issues.append({"issue": "position_mgr_hook_disabled"})
    if require_paper_shadow and not dry_run_enabled:
        prerequisite_issues.append({"issue": "ainc_dry_run_disabled"})
    if not open_symbols:
        prerequisite_issues.append({"issue": "no_open_position"})
    if configured_journal != str(journal_path):
        prerequisite_issues.append({
            "issue": "journal_path_mismatch",
            "configured": configured_journal,
            "checked": str(journal_path),
        })

    controls_ready = ai_native_enabled and hook_enabled
    paper_shadow_config_ready = controls_ready and dry_run_enabled
    runtime_prerequisites_met = controls_ready and bool(open_symbols)
    active_evidence_mode = "paper_shadow" if dry_run_enabled else "binance_virtual_applied"
    raw_paper_shadow_floor_met = not any(
        issue.get("issue") == "paper_shadow_min_records_not_met"
        for issue in ledger_issues
    )
    paper_shadow_regime_floor_met = (
        evidence_counts["dry_run_records_with_regime_metadata"] >= min_required
    )
    paper_shadow_floor_met = (
        raw_paper_shadow_floor_met
        and (paper_shadow_regime_floor_met or not require_regime_metadata)
    )
    raw_testnet_applied_floor_met = (
        evidence_counts["testnet_applied_management_records"] >= min_required
    )
    testnet_applied_regime_floor_met = (
        evidence_counts["testnet_applied_management_with_regime_metadata"]
        >= min_required
    )
    testnet_applied_floor_met = (
        raw_testnet_applied_floor_met
        and (testnet_applied_regime_floor_met or not require_regime_metadata)
    )
    evidence_floor_met = (
        paper_shadow_floor_met
        if active_evidence_mode == "paper_shadow"
        else testnet_applied_floor_met
    )
    active_evidence_issues = (
        ledger_issues
        if dry_run_enabled or require_paper_shadow
        else []
    )

    metadata_issues: List[Dict[str, object]] = []
    if require_regime_metadata:
        if dry_run_enabled and raw_paper_shadow_floor_met and not paper_shadow_regime_floor_met:
            metadata_issues.append({
                "issue": "paper_shadow_regime_metadata_floor_not_met",
                "records_with_regime_metadata": evidence_counts[
                    "dry_run_records_with_regime_metadata"
                ],
                "min_required": min_required,
            })
        if (
            not dry_run_enabled
            and raw_testnet_applied_floor_met
            and not testnet_applied_regime_floor_met
        ):
            metadata_issues.append({
                "issue": "testnet_applied_regime_metadata_floor_not_met",
                "management_records_with_regime_metadata": evidence_counts[
                    "testnet_applied_management_with_regime_metadata"
                ],
                "min_required": min_required,
            })

    if active_evidence_mode == "paper_shadow":
        active_evidence_kind = (
            "dry_run_records_with_regime_metadata"
            if require_regime_metadata
            else "dry_run_records"
        )
    else:
        active_evidence_kind = (
            "testnet_applied_management_with_regime_metadata"
            if require_regime_metadata
            else "testnet_applied_management_records"
        )
    active_evidence_count = int(evidence_counts[active_evidence_kind])
    active_evidence_remaining = _remaining(min_required, active_evidence_count)

    return {
        "config": {
            "env_path": str(env_path),
            "ai_native_enabled": ai_native_enabled,
            "position_mgr_hook_enabled": hook_enabled,
            "dry_run_enabled": dry_run_enabled,
            "action_journal_path": configured_journal,
        },
        "positions": {
            "broker_positions_path": str(broker_positions_path),
            "local_state_path": str(local_state_path),
            "broker_symbols": broker_symbols,
            "local_symbols": local_symbols,
            "open_symbols": open_symbols,
        },
        "journal": {
            "checked_path": str(journal_path),
            "min_action_records": min_required,
            "min_dry_run_records": min_required,
            "max_dry_run_age_hours": max_dry_run_age_hours,
            "summary": ledger_summary,
        },
        "evidence": {
            "active_mode": active_evidence_mode,
            "active_evidence_kind": active_evidence_kind,
            "active_evidence_count": active_evidence_count,
            "active_evidence_remaining": active_evidence_remaining,
            "min_required_records": min_required,
            "regime_metadata_required": require_regime_metadata,
            "paper_shadow_config_ready": paper_shadow_config_ready,
            "paper_shadow_raw_floor_met": raw_paper_shadow_floor_met,
            "paper_shadow_regime_metadata_floor_met": paper_shadow_regime_floor_met,
            "paper_shadow_floor_met": paper_shadow_floor_met,
            "paper_shadow_records_remaining": _remaining(
                min_required,
                int(evidence_counts["dry_run_records"]),
            ),
            "paper_shadow_regime_metadata_remaining": _remaining(
                min_required,
                int(evidence_counts["dry_run_records_with_regime_metadata"]),
            ),
            "testnet_applied_raw_floor_met": raw_testnet_applied_floor_met,
            "testnet_applied_regime_metadata_floor_met": testnet_applied_regime_floor_met,
            "testnet_applied_floor_met": testnet_applied_floor_met,
            "testnet_applied_management_remaining": _remaining(
                min_required,
                int(evidence_counts["testnet_applied_management_records"]),
            ),
            "testnet_applied_management_with_regime_metadata_remaining": _remaining(
                min_required,
                int(evidence_counts["testnet_applied_management_with_regime_metadata"]),
            ),
            "paper_shadow_issues": ledger_issues,
            **evidence_counts,
        },
        "config_ready": paper_shadow_config_ready,
        "controls_ready": controls_ready,
        "runtime_prerequisites_met": runtime_prerequisites_met,
        "evidence_floor_met": evidence_floor_met,
        "issues": prerequisite_issues + active_evidence_issues + metadata_issues,
        "next_action": _next_action(
            controls_ready=controls_ready,
            dry_run_enabled=dry_run_enabled,
            runtime_prerequisites_met=runtime_prerequisites_met,
            evidence_floor_met=evidence_floor_met,
            require_paper_shadow=require_paper_shadow,
        ),
    }


def _next_action(
    *,
    controls_ready: bool,
    dry_run_enabled: bool,
    runtime_prerequisites_met: bool,
    evidence_floor_met: bool,
    require_paper_shadow: bool,
) -> str:
    if not controls_ready:
        return "enable_ai_native_controls_before_collection"
    if require_paper_shadow and not dry_run_enabled:
        return "approve_dry_run_config_before_paper_shadow_collection"
    if not runtime_prerequisites_met:
        return "wait_for_or_create_testnet_position_before_collection"
    if not evidence_floor_met:
        if dry_run_enabled:
            return "continue_monitored_paper_shadow_collection"
        return "continue_monitored_binance_virtual_applied_collection"
    if dry_run_enabled:
        return "review_paper_shadow_evidence_for_phase_3_promotion"
    return "review_binance_virtual_applied_evidence_for_phase_3_promotion"


def format_markdown(report: Dict[str, object]) -> str:
    config = report["config"]
    positions = report["positions"]
    journal = report["journal"]
    evidence = report["evidence"]
    summary = journal["summary"]
    issues = report["issues"]

    lines = [
        "# AI Native Action Evidence Readiness",
        "",
        f"- Controls ready: `{report['controls_ready']}`",
        f"- Paper-shadow config ready: `{report['config_ready']}`",
        f"- Runtime prerequisites met: `{report['runtime_prerequisites_met']}`",
        f"- Active evidence mode: `{evidence['active_mode']}`",
        f"- Evidence floor met: `{report['evidence_floor_met']}`",
        (
            "- Active qualified evidence: "
            f"`{evidence['active_evidence_count']}/{evidence['min_required_records']}` "
            f"`{evidence['active_evidence_kind']}` "
            f"(remaining `{evidence['active_evidence_remaining']}`)"
        ),
        f"- Next action: `{report['next_action']}`",
        "",
        "## Config",
        "",
        f"- Env: `{config['env_path']}`",
        f"- AI Native enabled: `{config['ai_native_enabled']}`",
        f"- Position manager hook enabled: `{config['position_mgr_hook_enabled']}`",
        f"- Dry-run enabled: `{config['dry_run_enabled']}`",
        f"- Action journal: `{config['action_journal_path']}`",
        "",
        "## Positions",
        "",
        f"- Broker symbols: `{positions['broker_symbols']}`",
        f"- Local symbols: `{positions['local_symbols']}`",
        f"- Open symbols: `{positions['open_symbols']}`",
        "",
        "## Journal",
        "",
        f"- Checked path: `{journal['checked_path']}`",
        f"- Dry-run records: `{summary['dry_run']}`",
        f"- Dry-run management records: `{evidence['dry_run_management_records']}`",
        f"- Dry-run records with regime metadata: `{evidence['dry_run_records_with_regime_metadata']}`",
        f"- Dry-run records remaining: `{evidence['paper_shadow_records_remaining']}`",
        (
            "- Dry-run regime-metadata records remaining: "
            f"`{evidence['paper_shadow_regime_metadata_remaining']}`"
        ),
        f"- Testnet-applied records: `{evidence['testnet_applied_records']}`",
        f"- Testnet-applied management records: `{evidence['testnet_applied_management_records']}`",
        (
            "- Testnet-applied management records with regime metadata: "
            f"`{evidence['testnet_applied_management_with_regime_metadata']}`"
        ),
        (
            "- Testnet-applied management records missing regime metadata: "
            f"`{evidence['testnet_applied_management_missing_regime_metadata']}`"
        ),
        (
            "- Testnet-applied management records remaining: "
            f"`{evidence['testnet_applied_management_remaining']}`"
        ),
        (
            "- Testnet-applied regime-metadata management records remaining: "
            f"`{evidence['testnet_applied_management_with_regime_metadata_remaining']}`"
        ),
        f"- Min action records: `{journal['min_action_records']}`",
        f"- Regime metadata required for evidence floor: `{evidence['regime_metadata_required']}`",
        f"- Latest dry-run: `{summary['latest_dry_run_ts']}`",
        "",
        "## Issues",
        "",
    ]
    if issues:
        for issue in issues:
            lines.append(f"- `{issue.get('issue')}` {issue}")
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check AI Native paper-shadow readiness without changing runtime state."
    )
    parser.add_argument("--env-path", default=str(DEFAULT_ENV), help="Env file path")
    parser.add_argument("--journal", default=str(DEFAULT_JOURNAL), help="Action journal JSONL path")
    parser.add_argument(
        "--broker-positions",
        default=str(DEFAULT_BROKER_POSITIONS),
        help="binance_virtual position state path",
    )
    parser.add_argument(
        "--local-state",
        default=str(DEFAULT_LOCAL_STATE),
        help="local position state path",
    )
    parser.add_argument("--min-dry-run-records", type=int, default=30)
    parser.add_argument("--max-dry-run-age-hours", type=float, default=24.0)
    parser.add_argument(
        "--require-paper-shadow",
        action="store_true",
        help="Treat disabled AI Native dry-run as a blocker for paper-shadow-only collection",
    )
    parser.add_argument(
        "--allow-missing-regime-metadata",
        action="store_true",
        help="Allow legacy pre-metadata records to count toward the evidence floor",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--strict", action="store_true", help="Exit nonzero when issues exist")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    report = build_report(
        env_path=Path(args.env_path),
        journal_path=Path(args.journal),
        broker_positions_path=Path(args.broker_positions),
        local_state_path=Path(args.local_state),
        min_dry_run_records=args.min_dry_run_records,
        max_dry_run_age_hours=args.max_dry_run_age_hours,
        require_paper_shadow=bool(args.require_paper_shadow),
        require_regime_metadata=not bool(args.allow_missing_regime_metadata),
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(report), end="")
    return 1 if args.strict and report["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
