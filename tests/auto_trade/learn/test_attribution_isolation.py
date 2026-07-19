"""Architecture guard: the M9-c attribution core is imported by NO decision/entry path.

``learn/attribution.py`` computes post-hoc markout from candles AFTER the exit. That is safe ONLY
because it is a pure post-hoc consumer that can never feed a decision. This AST test makes the
attribution module's own docstring claim ("imported by NO decision/entry path") load-bearing: if a
future edit imports ``learn.attribution`` from the observe/scenario/strategy/entry/manage packages
(the decision-forming plane), the lookahead firewall is breached and this test fails closed.
"""

from __future__ import annotations

import ast
from pathlib import Path


SRC_ROOT = Path("00_auto_trade/src/auto_trade")
DECISION_PLANE_PACKAGES = ("observe", "scenario", "strategy", "entry", "manage")
FORBIDDEN_IMPORTS = (
    "auto_trade.learn.attribution",
    "trade.learn.attribution",
)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def test_decision_plane_does_not_import_the_attribution_core():
    offenders = []
    for package in DECISION_PLANE_PACKAGES:
        for path in (SRC_ROOT / package).rglob("*.py"):
            if any(name.startswith(FORBIDDEN_IMPORTS) for name in _imports(path)):
                offenders.append(str(path))
    assert offenders == [], (
        f"attribution core (post-exit markout) must not be imported by the decision plane: {offenders}"
    )
