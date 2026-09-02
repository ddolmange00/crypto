#!/usr/bin/env python3
"""Audit active CRYPTO_PROJECT instructions for stale prompt patterns.

The audit is intentionally narrow: it checks active agent instructions and
prompt files for wording that tends to make new sessions follow old workflows.
It does not scan historical reports by default.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._console import configure_utf8_console
DEFAULT_PATTERNS = [
    "AGENTS.md",
    "pipeline/orchestrator.md",
    "pipeline/prompts/*.md",
    "pipeline/results/ROLE_OUTPUT_CONTRACT.md",
    "pipeline/results/SESSION_RESULT_TEMPLATE.md",
    # Subagent/command wrappers are live instruction surfaces too — the 2026-07-19
    # doc-stack overhaul left 11 stale phase-board references here precisely because
    # they were outside this scan (doc-curator finding S1-2).
    ".claude/agents/*.md",
    ".claude/commands/*.md",
]


@dataclass(frozen=True)
class Rule:
    rule_id: str
    severity: str
    pattern: re.Pattern[str]
    message: str


@dataclass(frozen=True)
class RequiredMarker:
    rule_id: str
    file: str
    marker: str
    message: str


RULES: Sequence[Rule] = (
    Rule(
        "stale_honorific",
        "error",
        re.compile(r"주인님"),
        "Use 대표님 as the only user honorific.",
    ),
    Rule(
        "legacy_role_json_output",
        "error",
        re.compile(r"pipeline/results/(coder|qa|backtester)\.json"),
        "Use session result Markdown or a role section inside the lead session result.",
    ),
    Rule(
        "stale_claude_section_reference",
        "error",
        re.compile(r"CLAUDE\.md\s*(§|section|섹션)"),
        "Active prompts must reference AGENTS.md / PHASE.md / 01_flow_V3, not CLAUDE.md sections.",
    ),
    Rule(
        "stale_phase_authority",
        "error",
        re.compile(r"pipeline/board/(?:pipeline/board/)?phase/PROGRESS\.md"),
        "PHASE.md is the product roadmap SSOT; 01_flow_V3 owns V3 detail.",
    ),
    Rule(
        "duplicated_board_path",
        "error",
        re.compile(r"pipeline/board/pipeline/board/"),
        "Remove the duplicated pipeline/board path segment.",
    ),
    Rule(
        "embedded_old_round_brief",
        "error",
        re.compile(r"라운드\s*\d+\s*브리핑\s*초안"),
        "Do not keep old task bundles embedded in the active orchestrator.",
    ),
    Rule(
        "obsolete_cli_example",
        "error",
        re.compile(r"--mode\s+paper|--paper-execute|--binance-virtual-execute"),
        "Verify current main.py parser before documenting old CLI examples.",
    ),
    Rule(
        "long_only_broker_wording",
        "warning",
        re.compile(r"Long-only paper broker", re.IGNORECASE),
        "Avoid stale long-only broker wording in active instructions.",
    ),
    Rule(
        "old_round_task_id",
        "warning",
        re.compile(r"\b(C-\d{2}|IR-P0-\d+|H-\d{2})\b"),
        "Do not keep old round task IDs in active prompts unless marked historical.",
    ),
)

REQUIRED_MARKERS: Sequence[RequiredMarker] = (
    RequiredMarker(
        "missing_absence_claim_gate",
        "AGENTS.md",
        "Absence / Missing-Implementation Claim Gate",
        "AGENTS.md must keep the absence-claim verification gate.",
    ),
    RequiredMarker(
        "missing_researcher_absence_output",
        "pipeline/prompts/researcher.md",
        "Absence Claim Verification",
        "Researcher prompt must require absence-claim evidence.",
    ),
    RequiredMarker(
        "missing_role_absence_contract",
        "pipeline/results/ROLE_OUTPUT_CONTRACT.md",
        "absence_claim_verification",
        "Role output contract must include absence-claim evidence.",
    ),
    RequiredMarker(
        "missing_session_absence_section",
        "pipeline/results/SESSION_RESULT_TEMPLATE.md",
        "Absence / missing-implementation claims checked",
        "Session result template must include absence-claim evidence.",
    ),
)


def default_target_paths(root: Path = ROOT) -> List[Path]:
    paths: List[Path] = []
    for pattern in DEFAULT_PATTERNS:
        matches = sorted(root.glob(pattern))
        paths.extend(path for path in matches if path.is_file())
    return paths


def scan_text(path: Path, text: str, rules: Sequence[Rule] = RULES) -> List[Dict[str, object]]:
    issues: List[Dict[str, object]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for rule in rules:
            if rule.pattern.search(line):
                issues.append(
                    {
                        "file": str(path),
                        "line": line_no,
                        "rule_id": rule.rule_id,
                        "severity": rule.severity,
                        "message": rule.message,
                        "excerpt": line.strip(),
                    }
                )
    return issues


def check_required_markers(file_texts: Dict[str, str]) -> List[Dict[str, object]]:
    issues: List[Dict[str, object]] = []
    for marker in REQUIRED_MARKERS:
        if marker.file not in file_texts:
            continue
        text = file_texts[marker.file]
        if marker.marker not in text:
            issues.append(
                {
                    "file": marker.file,
                    "line": 0,
                    "rule_id": marker.rule_id,
                    "severity": "error",
                    "message": marker.message,
                    "excerpt": "",
                }
            )
    return issues


def audit_paths(paths: Iterable[Path], root: Path = ROOT) -> List[Dict[str, object]]:
    issues: List[Dict[str, object]] = []
    file_texts: Dict[str, str] = {}
    for raw_path in paths:
        path = raw_path if raw_path.is_absolute() else root / raw_path
        rel = str(path.relative_to(root) if path.exists() and path.is_relative_to(root) else path)
        if not path.exists() or not path.is_file():
            issues.append(
                {
                    "file": str(path),
                    "line": 0,
                    "rule_id": "missing_target",
                    "severity": "error",
                    "message": "Audit target does not exist or is not a file.",
                    "excerpt": "",
                }
            )
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            issues.append(
                {
                    "file": str(path),
                    "line": 0,
                    "rule_id": "decode_error",
                    "severity": "error",
                    "message": "Could not read file as UTF-8.",
                    "excerpt": "",
                }
            )
            continue
        file_texts[rel] = text
        issues.extend(scan_text(Path(rel), text))
    issues.extend(check_required_markers(file_texts))
    return issues


def format_text(issues: Sequence[Dict[str, object]]) -> str:
    if not issues:
        return "prompt drift audit: PASS"
    lines = ["prompt drift audit: FAIL"]
    for issue in issues:
        lines.append(
            "{file}:{line} [{severity}] {rule_id} - {message}\n  {excerpt}".format(
                **issue
            )
        )
    return "\n".join(lines)


def run_self_test() -> int:
    bad = "\n".join(
        [
            "운영전확인사항: 주인님 확인 필요",
            "결과 저장: pipeline/results/coder.json",
            "수정 전 강제 확인 절차 (CLAUDE.md §0-A 준수)",
            "## 7. 라운드 2 브리핑 초안",
            "main.py --mode paper",
            "Long-only paper broker",
            "C-03 old task",
        ]
    )
    issues = scan_text(Path("sample.md"), bad)
    found = {str(issue["rule_id"]) for issue in issues}
    expected = {
        "stale_honorific",
        "legacy_role_json_output",
        "stale_claude_section_reference",
        "embedded_old_round_brief",
        "obsolete_cli_example",
        "long_only_broker_wording",
        "old_round_task_id",
    }
    missing = expected - found
    marker_issues = check_required_markers({"AGENTS.md": "No absence gate here."})
    good = (
        "Do not infer active Phase from CLAUDE.md or old reports.\n"
        "Recommended mode is binance_virtual; paper is offline smoke only.\n"
        "Save role details in pipeline/results/session_YYYYMMDD_HHMM_topic.md."
    )
    false_positive = scan_text(Path("good.md"), good)
    if missing or false_positive or not marker_issues:
        print("prompt drift audit self-test: FAIL")
        if missing:
            print("missing rules:", ", ".join(sorted(missing)))
        if false_positive:
            print(json.dumps(false_positive, ensure_ascii=False, indent=2))
        if not marker_issues:
            print("missing required-marker self-test issue")
        return 1
    print("prompt drift audit self-test: PASS")
    return 0


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit active prompt files for stale instructions")
    parser.add_argument("--json", action="store_true", help="Emit JSON issue list")
    parser.add_argument("--self-test", action="store_true", help="Run built-in rule self-test")
    parser.add_argument(
        "--paths",
        nargs="*",
        help="Optional explicit paths to audit. Defaults to AGENTS, orchestrator, and prompts.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    if args.self_test:
        return run_self_test()
    paths = [Path(path) for path in args.paths] if args.paths else default_target_paths()
    issues = audit_paths(paths)
    if args.json:
        print(json.dumps(issues, ensure_ascii=False, indent=2))
    else:
        print(format_text(issues))
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
