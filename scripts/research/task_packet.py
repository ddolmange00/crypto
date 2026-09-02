#!/usr/bin/env python3
"""Generate a standard work-start packet for CRYPTO_PROJECT tasks."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.diagnostics.impact_scope import classify_paths
from scripts._console import configure_utf8_console


PHASE_PATH = ROOT / "PHASE.md"


def parse_phase_status(text: str) -> Dict[str, str]:
    fields = {
        "active_phase": "",
        "immediate_next_task": "",
        "runtime_baseline": "",
        "mainnet_live": "",
    }
    mapping = {
        "Active Phase": "active_phase",
        "Immediate next task": "immediate_next_task",
        "V3 target runtime": "runtime_baseline",
        "Mainnet/live trading": "mainnet_live",
    }
    for line in text.splitlines():
        match = re.match(r"\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|", line)
        if not match:
            continue
        key = match.group(1).strip()
        value = match.group(2).strip().strip("`")
        if key in mapping:
            fields[mapping[key]] = value
    return fields


def load_phase_fields(path: Path = PHASE_PATH) -> Dict[str, str]:
    return parse_phase_status(path.read_text(encoding="utf-8"))


def build_task_packet(goal: str, paths: Sequence[str], notes: str = "") -> str:
    phase = load_phase_fields()
    impact = classify_paths(paths)
    lines = [
        "# CRYPTO_PROJECT Task Packet",
        "",
        "## Goal",
        "",
        f"- {goal}",
        "",
        "## Phase Context",
        "",
        f"- Active Phase: {phase.get('active_phase') or 'unknown'}",
        f"- Immediate next task: {phase.get('immediate_next_task') or 'unknown'}",
        f"- Runtime baseline: `{phase.get('runtime_baseline') or 'unknown'}`",
        f"- Mainnet/live trading: {phase.get('mainnet_live') or 'unknown'}",
        "",
        "## Target Files",
        "",
    ]
    for path in impact["paths"]:
        lines.append(f"- `{path}`")
    lines.extend(
        [
            "",
            "## Impact Scope",
            "",
            "- Scopes: `" + "`, `".join(impact["scopes"]) + "`",
            f"- Backtest required: `{str(impact['backtest_required']).lower()}`",
            f"- Safety review required: `{str(impact['safety_review_required']).lower()}`",
            f"- Prompt audit required: `{str(impact['prompt_audit_required']).lower()}`",
            "",
            "## Required Roles",
            "",
        ]
    )
    for role in impact["required_roles"]:
        lines.append(f"- {role}")
    lines.extend(
        [
            "",
            "## Safety Boundaries",
            "",
            "- V3 permits only internal paper-shadow effects over public market data.",
            "- Do not add account/order/signing or testnet/demo execution adapters or fallbacks.",
            "- Do not bypass risk gate, kill switch, duplicate guard, or deterministic clamps.",
            "- Do not edit `.env` values, API keys, credentials, or private tokens.",
            "- Keep stock-side files out of scope unless 대표님 explicitly names them.",
            "- Keep one idea in one final disposition section only.",
            "",
            "## Required Checks",
            "",
        ]
    )
    for check in impact["recommended_checks"]:
        lines.append(f"- `{check}`" if check.startswith("python3 ") else f"- {check}")
    if notes:
        lines.extend(["", "## Notes", "", notes.strip()])
    lines.extend(
        [
            "",
            "## Output Contract",
            "",
            "- Save a session result under `pipeline/results/session_YYYYMMDD_HHMM_<topic>.md` for meaningful work.",
            "- Include files inspected, changed files, exact tests, safety checks, Phase impact, applied items, and deferred items.",
            "- Do not mark Phase complete without implementation evidence and passing relevant tests.",
        ]
    )
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a CRYPTO_PROJECT task packet")
    parser.add_argument("--goal", required=True, help="Work goal")
    parser.add_argument("--paths", nargs="+", required=True, help="Target or changed files")
    parser.add_argument("--notes", default="", help="Optional extra context")
    parser.add_argument("--out", help="Optional output Markdown path")
    parser.add_argument("--json", action="store_true", help="Emit JSON with packet text")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    packet = build_task_packet(args.goal, args.paths, args.notes)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(packet, encoding="utf-8")
    if args.json:
        print(json.dumps({"packet": packet, "out": args.out}, ensure_ascii=False, indent=2))
    else:
        print(packet, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
