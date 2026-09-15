import ast
from pathlib import Path


ROOT = Path("00_auto_trade/src/auto_trade/entry")


def test_entry_layer_has_no_direct_risk_execution_broker_or_env_dependency():
    forbidden_modules = ("auto_trade.risk", "auto_trade.execution", "trade.risk", "trade.execute")
    offenders = []
    for path in ROOT.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported = [node.module or ""]
            else:
                imported = []
            if any(
                name == forbidden or name.startswith(f"{forbidden}.")
                for name in imported
                for forbidden in forbidden_modules
            ):
                offenders.append((path, node.lineno, imported))
            if isinstance(node, ast.Call):
                called = node.func
                if isinstance(called, ast.Name) and called.id == "submit_order":
                    offenders.append((path, node.lineno, "submit_order"))
                if (
                    isinstance(called, ast.Attribute)
                    and isinstance(called.value, ast.Name)
                    and called.value.id == "os"
                    and called.attr == "getenv"
                ):
                    offenders.append((path, node.lineno, "os.getenv"))
    assert offenders == []
