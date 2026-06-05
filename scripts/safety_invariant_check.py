#!/usr/bin/env python3
"""Static safety invariant checks for execution-sensitive CRYPTO_PROJECT changes."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGETS = [
    "config/settings.py",
    "engine/execution/binance_virtual.py",
    "engine/ai_native",
]


@dataclass(frozen=True)
class Issue:
    file: str
    line: int
    severity: str
    rule_id: str
    message: str
    excerpt: str

    def as_dict(self) -> Dict[str, object]:
        return {
            "file": self.file,
            "line": self.line,
            "severity": self.severity,
            "rule_id": self.rule_id,
            "message": self.message,
            "excerpt": self.excerpt,
        }


FORBIDDEN_EXECUTION_HOSTS = (
    "https://fapi.binance.com",
    "https://api.binance.com",
    "fapi.binance.com/fapi/v1/order",
    "api.binance.com/api/v3/order",
)
LIVE_FLAG_RE = re.compile(
    r"--live(?!-data)\b|LIVE_TRADING|REAL_TRADING|PROD_EXECUTION|MAINNET_EXECUTION|"
    r"mode\s*=\s*[\"'](live|real|prod|mainnet)[\"']",
    re.IGNORECASE,
)
ROUND_ORDER_RE = re.compile(
    r"round\(\s*(qty|quantity|price|stop|stop_loss|take_profit|tp|sl)\b",
    re.IGNORECASE,
)
LLM_FREEFORM_ACTION_RE = re.compile(
    r"response\s*\[\s*[\"']action[\"']\s*\]|response\.get\(\s*[\"']action[\"']",
    re.IGNORECASE,
)


def iter_python_files(paths: Iterable[str], root: Path = ROOT) -> List[Path]:
    files: List[Path] = []
    for raw in paths:
        path = Path(raw)
        full = path if path.is_absolute() else root / path
        if full.is_dir():
            files.extend(sorted(p for p in full.rglob("*.py") if "__pycache__" not in str(p)))
        elif full.is_file():
            files.append(full)
        else:
            files.append(full)
    return files


def _rel(path: Path, root: Path = ROOT) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _is_strict_execution_path(rel_path: str) -> bool:
    return rel_path in {"config/settings.py", "engine/execution/binance_virtual.py"}


def scan_file(path: Path, root: Path = ROOT) -> List[Issue]:
    rel_path = _rel(path, root)
    if rel_path == "scripts/safety_invariant_check.py":
        return []
    if not path.exists():
        return [
            Issue(
                rel_path,
                0,
                "error",
                "missing_target",
                "Safety check target does not exist.",
                "",
            )
        ]
    text = path.read_text(encoding="utf-8")
    issues: List[Issue] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if any(host in line for host in FORBIDDEN_EXECUTION_HOSTS):
            severity = "error" if _is_strict_execution_path(rel_path) else "warning"
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    severity,
                    "forbidden_execution_endpoint",
                    "Mainnet/order endpoint string appears in execution-sensitive code.",
                    stripped,
                )
            )
        if LIVE_FLAG_RE.search(line):
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    "error",
                    "live_execution_flag",
                    "Live/mainnet/prod execution flags are forbidden.",
                    stripped,
                )
            )
        if rel_path.startswith(("engine/execution/", "engine/risk/", "engine/ai_native/")) and ROUND_ORDER_RE.search(line):
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    "warning",
                    "generic_round_order_value",
                    "Avoid generic round() for order quantity/price/TP/SL unless an exchange precision utility requires it.",
                    stripped,
                )
            )
        if rel_path.startswith("engine/ai_native/") and LLM_FREEFORM_ACTION_RE.search(line):
            issues.append(
                Issue(
                    rel_path,
                    line_no,
                    "warning",
                    "llm_freeform_action_hint",
                    "Verify LLM actions are parsed through an explicit enum/schema.",
                    stripped,
                )
            )
    return issues


def scan_paths(paths: Iterable[str], root: Path = ROOT) -> List[Dict[str, object]]:
    issues: List[Issue] = []
    for path in iter_python_files(paths, root):
        issues.extend(scan_file(path, root))
    return [issue.as_dict() for issue in issues]


def format_text(issues: Sequence[Dict[str, object]]) -> str:
    errors = [issue for issue in issues if issue["severity"] == "error"]
    warnings = [issue for issue in issues if issue["severity"] == "warning"]
    if not issues:
        return "safety invariant check: PASS"
    header = f"safety invariant check: {'FAIL' if errors else 'WARNING'} ({len(errors)} errors, {len(warnings)} warnings)"
    lines = [header]
    for issue in issues:
        lines.append(
            "{file}:{line} [{severity}] {rule_id} - {message}\n  {excerpt}".format(
                **issue
            )
        )
    return "\n".join(lines)


def run_self_test() -> int:
    bad_path = Path("engine/execution/binance_virtual.py")
    bad = (
        'BASE = "https://fapi.binance.com"\n'
        'parser.add_argument("--live")\n'
        'quantity = round(quantity, 3)\n'
    )
    issues = []
    for line_no, line in enumerate(bad.splitlines(), start=1):
        for issue in scan_text_line(bad_path, line_no, line):
            issues.append(issue)
    rule_ids = {issue.rule_id for issue in issues}
    expected = {"forbidden_execution_endpoint", "live_execution_flag", "generic_round_order_value"}
    if not expected.issubset(rule_ids):
        print("safety invariant check self-test: FAIL")
        print("missing:", ", ".join(sorted(expected - rule_ids)))
        return 1
    print("safety invariant check self-test: PASS")
    return 0


def scan_text_line(path: Path, line_no: int, line: str) -> List[Issue]:
    rel_path = path.as_posix()
    stripped = line.strip()
    issues: List[Issue] = []
    if any(host in line for host in FORBIDDEN_EXECUTION_HOSTS):
        severity = "error" if _is_strict_execution_path(rel_path) else "warning"
        issues.append(
            Issue(
                rel_path,
                line_no,
                severity,
                "forbidden_execution_endpoint",
                "Mainnet/order endpoint string appears in execution-sensitive code.",
                stripped,
            )
        )
    if LIVE_FLAG_RE.search(line):
        issues.append(
            Issue(
                rel_path,
                line_no,
                "error",
                "live_execution_flag",
                "Live/mainnet/prod execution flags are forbidden.",
                stripped,
            )
        )
    if rel_path.startswith(("engine/execution/", "engine/risk/", "engine/ai_native/")) and ROUND_ORDER_RE.search(line):
        issues.append(
            Issue(
                rel_path,
                line_no,
                "warning",
                "generic_round_order_value",
                "Avoid generic round() for order quantity/price/TP/SL unless an exchange precision utility requires it.",
                stripped,
            )
        )
    return issues


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check execution-sensitive safety invariants")
    parser.add_argument("--paths", nargs="*", help="Files or directories to scan")
    parser.add_argument("--json", action="store_true", help="Emit JSON issue list")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-test")
    parser.add_argument("--strict-warnings", action="store_true", help="Exit nonzero on warnings too")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.self_test:
        return run_self_test()
    paths = args.paths if args.paths else DEFAULT_TARGETS
    issues = scan_paths(paths)
    if args.json:
        print(json.dumps(issues, ensure_ascii=False, indent=2))
    else:
        print(format_text(issues))
    has_error = any(issue["severity"] == "error" for issue in issues)
    has_warning = any(issue["severity"] == "warning" for issue in issues)
    return 1 if has_error or (args.strict_warnings and has_warning) else 0


if __name__ == "__main__":
    raise SystemExit(main())
