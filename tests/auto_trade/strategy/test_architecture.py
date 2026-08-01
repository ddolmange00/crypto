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


# 01_observe Goal 계약 잠금 (2026-08-01): "02/03이 본 층 API만 읽음 — 직접 REST 우회 0."
# 사실은 이전부터 성립했으나(감사 grep 0건) 이를 강제하는 arch test가 없어 [~]로 남아 있던 항목.
# transport/소스 모듈과 저수준 네트워크 스택을 levels/strategy/weapons에서 import하는 순간 실패한다.
# (weapons의 observe.gamma_fact 등 FACT 모듈 소비는 01 API이므로 허용 — 금지는 transport 층만.)
_TRANSPORT_FORBIDDEN_PREFIXES = (
    "auto_trade.observe.sources",
    "auto_trade.infra.market_data",
    "auto_trade.infra.endpoints",
    "urllib",
    "requests",
    "http.client",
    "socket",
    "aiohttp",
    "websocket",
)
_CONSUMER_ROOTS = (
    Path("00_auto_trade/src/auto_trade/levels"),
    Path("00_auto_trade/src/auto_trade/strategy"),
    Path("00_auto_trade/src/auto_trade/weapons"),
)


def test_levels_strategy_weapons_never_import_observe_transport():
    offenders = []
    for root in _CONSUMER_ROOTS:
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            imported = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.append(node.module)
            if any(name.startswith(_TRANSPORT_FORBIDDEN_PREFIXES) for name in imported):
                offenders.append(str(path))
    assert offenders == []
