"""P8 Tier3 bot_commands_leaf 추출 계약.

bot.py 의 의존 없는 텔레그램 명령 handler 13종을 bot_commands_leaf.py 로 추출.
behavior-preserving: bot.py 재노출 동일객체(main register 호환), 모듈레벨 의존=html 만(순환 없음).
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path


LEAF_HANDLERS = (
    "handle_keyboard",
    "handle_help",
    "handle_review",
    "handle_reviews",
    "handle_threshold_advice",
    "handle_policy_lab",
    "handle_policy_enqueue",
    "handle_gate_stats",
    "handle_stats",
    "handle_bias",
    "handle_kill",
    "handle_killoff",
    "handle_killall",
)


def test_leaf_module_owns_handlers():
    mod = importlib.import_module("bot_app.commands_leaf")
    for name in LEAF_HANDLERS:
        assert hasattr(mod, name)


def test_bot_reexports_same_objects():
    bot = importlib.import_module("bot")
    mod = importlib.import_module("bot_app.commands_leaf")
    for name in LEAF_HANDLERS:
        assert getattr(bot, name) is getattr(mod, name)


def test_handlers_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in LEAF_HANDLERS:
        assert name not in defined


def test_leaf_module_has_no_bot_or_state_dependency():
    """leaf = 순수: bot/_state import 없음(html + lazy engine 만)."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "commands_leaf.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" not in src  # leaf 는 _state 도 안 씀
    tree = ast.parse(src)
    modlevel_imports = [
        n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
    ]
    # 모듈레벨 import 는 __future__ + html 만
    mods = []
    for n in modlevel_imports:
        if isinstance(n, ast.ImportFrom):
            mods.append(n.module)
        else:
            mods.extend(a.name for a in n.names)
    assert set(mods) <= {"__future__", "html"}, f"예상외 모듈레벨 import: {mods}"
