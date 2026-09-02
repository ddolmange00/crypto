#!/usr/bin/env python3
"""CRYPTO_PROJECT session bootstrap helper.

This helper prints the current Phase, next task, latest session result, and the
standard checks a new session should run before editing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._console import configure_utf8_console


PHASE_PATH = ROOT / "PHASE.md"
RESULTS_DIR = ROOT / "pipeline" / "results"
SESSION_NAME_RE = re.compile(r"session_(\d{8})(?:_(\d{4})(?=_|\.))?")


def parse_phase_fields(text: str) -> Dict[str, str]:
    mapping = {
        "Active Phase": "active_phase",
        "Immediate next task": "immediate_next_task",
        "V3 target runtime": "runtime_baseline",
        "Mainnet/live trading": "mainnet_live",
        "Phase update source": "phase_update_source",
    }
    fields = {value: "" for value in mapping.values()}
    for line in text.splitlines():
        match = re.match(r"\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|", line)
        if not match:
            continue
        key = match.group(1).strip()
        value = match.group(2).strip().replace("`", "")
        if key in mapping:
            fields[mapping[key]] = value
    return fields


def _session_sort_key(path: Path) -> tuple[str, str, float, str]:
    match = SESSION_NAME_RE.search(path.name)
    if match:
        return (match.group(1), match.group(2) or "0000", path.stat().st_mtime, path.name)
    return ("00000000", "0000", path.stat().st_mtime, path.name)


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def latest_session_results(limit: int = 3, results_dir: Path = RESULTS_DIR) -> List[str]:
    files = sorted(results_dir.glob("session_*.md"), key=_session_sort_key, reverse=True)
    return [_display_path(path) for path in files[:limit]]


def build_bootstrap(limit: int = 3) -> Dict[str, object]:
    phase_text = PHASE_PATH.read_text(encoding="utf-8")
    phase = parse_phase_fields(phase_text)
    latest = latest_session_results(limit=limit)
    return {
        "project_root": str(ROOT),
        "phase": phase,
        "latest_session_results": latest,
        "required_first_reads": [
            "AGENTS.md",
            "PHASE.md",
            "01_flow_V3/CHECKLIST.md",
            "01_flow_V3/PLAN.md",
            "latest relevant pipeline/results/session_*",
        ],
        "standard_preflight": [
            'python3 scripts/research/task_packet.py --goal "<goal>" --paths <files...>',
            "python3 scripts/diagnostics/prompt_drift_audit.py  # for prompt/process-doc changes",
            "python3 scripts/diagnostics/safety_invariant_check.py --paths <changed files>  # for execution/risk/LLM/config/runtime changes",
        ],
    }


def format_markdown(data: Dict[str, object]) -> str:
    phase = data["phase"]
    lines = [
        "# CRYPTO_PROJECT Session Bootstrap",
        "",
        f"- Project root: `{data['project_root']}`",
        f"- Active Phase: {phase.get('active_phase') or 'unknown'}",
        f"- Immediate next task: {phase.get('immediate_next_task') or 'unknown'}",
        f"- Runtime baseline: `{phase.get('runtime_baseline') or 'unknown'}`",
        f"- Mainnet/live trading: {phase.get('mainnet_live') or 'unknown'}",
        "",
        "## Latest Session Results",
        "",
    ]
    for item in data["latest_session_results"]:
        lines.append(f"- `{item}`")
    lines.extend(["", "## Required First Reads", ""])
    for item in data["required_first_reads"]:
        lines.append(f"- `{item}`")
    lines.extend(["", "## Standard Preflight", ""])
    for item in data["standard_preflight"]:
        lines.append(f"- `{item}`")
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Print CRYPTO_PROJECT session bootstrap")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--latest", type=int, default=3, help="Number of latest session results")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    data = build_bootstrap(limit=max(0, args.latest))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(data), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
