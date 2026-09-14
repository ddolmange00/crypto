"""Architecture guard (08 plan M8/MF5): the one-tick manage service imports no broker/executor.

``manage/service.py`` is the pure one-tick orchestration spine. It elects a ManageDecision and hands
routing to ``manage/intent.py`` (which owns the typed 06/07 contract) — it must never reach the
execution/broker/effect-store mutation surfaces itself. This AST test fails closed if a future edit
imports one, so the "no raw broker/executor import" boundary is enforced, not merely documented.
"""

from __future__ import annotations

import ast
from pathlib import Path


SERVICE_PATH = Path("00_auto_trade/src/auto_trade/position/service.py")

# Broker / executor / live-effect mutation surfaces the manage service must not import. The typed
# routing CONTRACT (``auto_trade.execution.models`` ManagementApproval/OrderAction) is imported by
# ``manage/intent.py`` — the seam — never by the service directly, so banning the whole
# ``auto_trade.execution`` package here is the correct, strict boundary.
FORBIDDEN_IMPORT_PREFIXES = (
    "auto_trade.execution",
    "auto_trade.storage.effect_store",
    "trade.execute",
    "trade.manage.position_monitor",
)


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    return imported


def test_manage_service_does_not_import_broker_executor_or_effect_store():
    offenders = [
        name
        for name in _imported_modules(SERVICE_PATH)
        if name.startswith(FORBIDDEN_IMPORT_PREFIXES)
    ]
    assert offenders == [], f"manage/service.py must not import execution surfaces: {offenders}"


def test_manage_service_does_not_reference_a_broker_or_order_submission():
    text = SERVICE_PATH.read_text(encoding="utf-8")
    for token in (".submit_order(", "broker.submit", "Broker(", "EffectStore"):
        assert token not in text, f"manage/service.py must not reference {token}"
