"""R0 purity tests: the orchestrator must not do research.

Static guarantees over research/lab/_coord/r0/*.py:
  * no imports of research engines, production tree, or legacy bots
  * no alpha/tuning/backtest/screening definitions or calls
  * the repo safety tooling itself reports zero issues on r0/*.py
"""
import ast
import sys
from pathlib import Path

COORD_ROOT = Path(__file__).resolve().parents[1]
R0_ROOT = COORD_ROOT / "r0"
if str(COORD_ROOT) not in sys.path:
    sys.path.insert(0, str(COORD_ROOT))

REPO_ROOT = COORD_ROOT.parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.diagnostics.safety_invariant_check import (  # noqa: E402
    scan_text_line,
)

BANNED_IMPORT_FRAGMENTS = (
    "strategy_campaign_bt",
    "auto_trade",
    "bot_app",
    "r3_execution",
    "r4_portfolio",
)

BANNED_DEF_FRAGMENTS = (
    "backtest",
    "tune",
    "screen",
    "oracle",
    "preregister",
)


def _trees():
    return sorted(R0_ROOT.glob("*.py"))


def test_no_research_or_production_imports():
    offenders = []
    for path in _trees():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                if any(frag in name for frag in BANNED_IMPORT_FRAGMENTS):
                    offenders.append(f"{path.name}: {name}")
    assert offenders == [], f"R0 imports research/production code: {offenders}"


def test_no_research_definitions_or_calls():
    offenders = []
    for path in _trees():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                if any(frag in node.name.lower()
                       for frag in BANNED_DEF_FRAGMENTS):
                    offenders.append(f"{path.name}: {node.name}")
            elif isinstance(node, ast.Call):
                func = node.func
                cname = ""
                if isinstance(func, ast.Name):
                    cname = func.id
                elif isinstance(func, ast.Attribute):
                    cname = func.attr
                if any(frag in cname.lower()
                       for frag in ("run_final_once", "freeze_manifest",)):
                    offenders.append(f"{path.name}: call {cname}()")
    assert offenders == [], f"R0 does research work: {offenders}"


def test_repo_safety_scan_clean_on_r0():
    issues = []
    for path in _trees():
        for i, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            issues.extend(scan_text_line(path, i, line))
    assert issues == [], f"safety scan flags R0 code: {issues}"
