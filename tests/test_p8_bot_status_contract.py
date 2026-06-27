"""P8 Tier2 bot_status 추출 계약.

bot.py 의 상태/손익 메시지 빌더 2종을 bot_status.py 로 추출.
behavior-preserving: bot.py 재노출 동일객체, bot_state(leaf)/bot_valuation 만 의존(순환 없음).
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path


STATUS_FUNCS = ("_build_pnl_summary", "_build_status_message")


def test_bot_status_owns_functions():
    mod = importlib.import_module("bot_app.status")
    for name in STATUS_FUNCS:
        assert hasattr(mod, name)


def test_bot_reexports_same_objects():
    bot = importlib.import_module("bot")
    mod = importlib.import_module("bot_app.status")
    for name in STATUS_FUNCS:
        assert getattr(bot, name) is getattr(mod, name)


def test_functions_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in STATUS_FUNCS:
        assert name not in defined


def test_bot_status_does_not_import_bot():
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "status.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" in src
    assert "from bot_app.valuation import" in src
