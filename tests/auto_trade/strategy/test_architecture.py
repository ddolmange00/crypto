import ast
from pathlib import Path


STRATEGY_ROOT = Path("00_auto_trade/src/auto_trade/strategy")
FORBIDDEN_IMPORT_PREFIXES = (
    "trade.execute",
    "trade.risk",
    "trade.manage",
    "auto_trade.execute",
    "auto_trade.risk",
    "auto_trade.manage",
)


def test_strategy_package_cannot_import_execution_risk_or_management():
    offenders = []
    for path in STRATEGY_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        if any(name.startswith(FORBIDDEN_IMPORT_PREFIXES) for name in imported):
            offenders.append(str(path))
    assert offenders == []


def test_strategy_package_does_not_read_env_or_submit_orders():
    offenders = []
    forbidden = ("os.getenv", "os.environ", ".submit(", "broker.submit")
    for path in STRATEGY_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if any(token in text for token in forbidden):
            offenders.append(str(path))
    assert offenders == []
