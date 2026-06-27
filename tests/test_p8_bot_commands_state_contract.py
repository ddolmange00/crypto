"""P8 Tier7 bot_commands_state 추출 계약.

_state 접근 명령 handler 4종(handle_diagnose·handle_ai_status·handle_positions·handle_stop)을
bot_commands_state.py 로 추출. behavior-preserving: bot.py 재노출 동일객체(main register 호환),
bot_state(leaf)·bot_valuation 만 의존(순환 없음).
"""

from __future__ import annotations

import ast
import builtins
import importlib
import symtable
from pathlib import Path


STATE_HANDLERS = ("handle_diagnose", "handle_ai_status", "handle_positions", "handle_stop")


def test_handlers_owned_and_reexported():
    bot = importlib.import_module("bot")
    C = importlib.import_module("bot_app.commands_state")
    for name in STATE_HANDLERS:
        assert hasattr(C, name)
        assert getattr(bot, name) is getattr(C, name)
    # 공유 싱글톤(_state 변이/조회 정합)
    assert bot._state is C._state


def test_handlers_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in STATE_HANDLERS:
        assert name not in defined


def test_no_circular_and_closure_complete():
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "commands_state.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" in src
    # closure 회귀가드: 미해결 global 0(5a 교훈)
    st = symtable.symtable(src, "bot_app/commands_state.py", "exec")
    top = set(st.get_identifiers())
    bset = set(dir(builtins))
    undef = set()

    def walk(table):
        for child in table.get_children():
            if child.get_type() == "function":
                for sym in child.get_symbols():
                    if sym.is_global() and not sym.is_local():
                        nm = sym.get_name()
                        if nm not in top and nm not in bset:
                            undef.add(nm)
                walk(child)

    walk(st)
    assert undef == set(), f"미해결 global: {sorted(undef)}"
