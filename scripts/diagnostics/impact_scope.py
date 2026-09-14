#!/usr/bin/env python3
"""Classify changed files into CRYPTO_PROJECT impact scopes.

The classifier is intentionally conservative. It does not decide Phase
completion; it helps the lead choose roles, checks, and safety review before
editing or before final verification.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts._console import configure_utf8_console


@dataclass(frozen=True)
class ScopeRule:
    scope: str
    prefixes: Sequence[str]
    exact: Sequence[str] = ()
    suffixes: Sequence[str] = ()


SCOPE_RULES: Sequence[ScopeRule] = (
    ScopeRule("signal", ("engine/decide/signal/",), suffixes=(".py",)),
    ScopeRule("analysis", ("engine/observe/analysis/", "00_auto_trade/src/auto_trade/market_data/",
                       "00_auto_trade/src/auto_trade/observe/"), suffixes=(".py",)),
    ScopeRule("risk", ("trade/risk/", "00_auto_trade/src/auto_trade/risk/"), suffixes=(".py",)),
    # W5-S6a(2026-07-12): execution 층 물리 이주 — 신경로가 정본, 구경로는 재생성 방어로 유지.
    ScopeRule("execution", ("trade/execute/", "engine/execute/execution/",
                        "00_auto_trade/src/auto_trade/execution/",
                        "00_auto_trade/src/auto_trade/execute/"), suffixes=(".py",)),
    # W5-S9(2026-07-13): ai_native 물리 이주 — 신경로가 정본, 구경로는 재생성 방어로 유지.
    ScopeRule("llm", ("trade/learn/ai_native/", "engine/learn/ai_native/"), suffixes=(".py",)),
    # W5-S7(2026-07-12): infra ws/backtest 물리 이주 — 신경로가 정본, 구경로는 재생성 방어로 유지.
    ScopeRule("scanner", ("engine/observe/scanner/", "trade/infra/ws/", "engine/infra/ws/"), suffixes=(".py",)),
    ScopeRule("review", ("trade/learn/",), suffixes=(".py",)),
    ScopeRule("config", ("config/",), suffixes=(".py", ".json", ".yaml", ".yml")),
    ScopeRule("runtime", ("00_auto_trade/src/auto_trade/app/",), exact=("bot.py", "main.py"), suffixes=(".py",)),
    ScopeRule("backtest", ("trade/infra/backtest/", "engine/infra/backtest/"), exact=("backtest.py",), suffixes=(".py",)),
    ScopeRule("prompt", ("pipeline/prompts/",), exact=("AGENTS.md", "CLAUDE.md", "pipeline/orchestrator.md")),
    ScopeRule(
        "docs",
        ("01_flow_V3/", "docs/", "pipeline/board/", "pipeline/results/", "pipeline/material_intake/"),
        exact=("PHASE.md", "README.md", "Home.md"),
        suffixes=(".md", ".html"),
    ),
    ScopeRule("blog", ("pipeline/blog/",), suffixes=(".md", ".json")),
    ScopeRule("tests", ("tests/",), suffixes=(".py", ".json")),
    ScopeRule("scripts", ("scripts/",), suffixes=(".py", ".sh")),
)

BACKTEST_SCOPES = {"signal", "analysis", "risk", "execution", "config"}
SAFETY_REVIEW_SCOPES = {"risk", "execution", "llm", "config", "runtime"}
PROMPT_AUDIT_SCOPES = {"prompt"}
DOC_CURATOR_SCOPES = {"prompt", "docs", "blog"}
PY_COMPILE_SCOPES = {
    "signal",
    "analysis",
    "risk",
    "execution",
    "llm",
    "scanner",
    "review",
    "runtime",
    "backtest",
    "scripts",
    "tests",
}


def normalize_path(path: str, root: Path = ROOT) -> str:
    raw = Path(path)
    try:
        if raw.is_absolute():
            return raw.resolve().relative_to(root).as_posix()
    except ValueError:
        return raw.as_posix().lstrip("./")
    return raw.as_posix().lstrip("./")


def classify_path(path: str) -> Set[str]:
    rel = normalize_path(path)
    scopes: Set[str] = set()
    for rule in SCOPE_RULES:
        exact_match = rel in rule.exact
        prefix_match = any(rel.startswith(prefix) for prefix in rule.prefixes)
        suffix_match = not rule.suffixes or any(rel.endswith(suffix) for suffix in rule.suffixes)
        if exact_match or (prefix_match and suffix_match):
            scopes.add(rule.scope)
    if not scopes:
        scopes.add("unknown")
    return scopes


def classify_paths(paths: Iterable[str]) -> Dict[str, object]:
    normalized = [normalize_path(path) for path in paths]
    file_scopes: Dict[str, List[str]] = {}
    scopes: Set[str] = set()
    for path in normalized:
        classified = sorted(classify_path(path))
        file_scopes[path] = classified
        scopes.update(classified)

    required_roles = ["Researcher"]
    if scopes & (PY_COMPILE_SCOPES | {"config"}):
        required_roles.append("Coder")
        required_roles.append("QA")
    if scopes & SAFETY_REVIEW_SCOPES:
        required_roles.append("Execution/Safety Auditor")
    if scopes & BACKTEST_SCOPES:
        required_roles.append("Backtester")
    if scopes & DOC_CURATOR_SCOPES:
        required_roles.append("Documentation Curator")

    checks: List[str] = []
    python_files = [path for path in normalized if path.endswith(".py")]
    if python_files:
        checks.append("python3 -m py_compile " + " ".join(python_files))
    if scopes & PROMPT_AUDIT_SCOPES:
        checks.append("python3 scripts/diagnostics/prompt_drift_audit.py")
    if scopes & SAFETY_REVIEW_SCOPES:
        checks.append("python3 scripts/diagnostics/safety_invariant_check.py --paths " + " ".join(normalized))
    if scopes & BACKTEST_SCOPES:
        checks.append("Run relevant pytest plus backtest/shadow checks for changed signal/risk/execution behavior")
    elif scopes & {"scripts", "tests"}:
        checks.append("Run targeted pytest for touched script/test behavior")

    return {
        "paths": normalized,
        "file_scopes": file_scopes,
        "scopes": sorted(scopes),
        "backtest_required": bool(scopes & BACKTEST_SCOPES),
        "safety_review_required": bool(scopes & SAFETY_REVIEW_SCOPES),
        "prompt_audit_required": bool(scopes & PROMPT_AUDIT_SCOPES),
        "required_roles": required_roles,
        "recommended_checks": checks,
    }


def format_markdown(result: Dict[str, object]) -> str:
    lines = ["## Impact Scope", ""]
    lines.append("- Scopes: `" + "`, `".join(result["scopes"]) + "`")
    lines.append(f"- Backtest required: `{str(result['backtest_required']).lower()}`")
    lines.append(f"- Safety review required: `{str(result['safety_review_required']).lower()}`")
    lines.append(f"- Prompt audit required: `{str(result['prompt_audit_required']).lower()}`")
    lines.append("")
    lines.append("## Files")
    lines.append("")
    lines.append("| File | Scopes |")
    lines.append("|---|---|")
    for path, scopes in result["file_scopes"].items():
        lines.append(f"| `{path}` | `{', '.join(scopes)}` |")
    lines.append("")
    lines.append("## Required Roles")
    lines.append("")
    for role in result["required_roles"]:
        lines.append(f"- {role}")
    lines.append("")
    lines.append("## Recommended Checks")
    lines.append("")
    for check in result["recommended_checks"]:
        lines.append(f"- `{check}`" if check.startswith("python3 ") else f"- {check}")
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Classify CRYPTO_PROJECT file impact scopes")
    parser.add_argument("paths", nargs="+", help="Changed or target files")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    result = classify_paths(args.paths)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(result), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
