from __future__ import annotations

import ast
from pathlib import Path


OBSERVE = Path(__file__).resolve().parents[3] / "00_auto_trade" / "src" / "auto_trade" / "market_data"


def test_observe_imports_no_strategy_risk_execute_or_bot_app():
    forbidden = ("auto_trade.strategies", "auto_trade.risk", "auto_trade.execution", "bot_app", "trade.")
    violations = []
    for path in OBSERVE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            module = None
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(forbidden):
                        violations.append(f"{path}:{node.lineno}:{alias.name}")
            if module and module.startswith(forbidden):
                violations.append(f"{path}:{node.lineno}:{module}")
    assert not violations, violations

