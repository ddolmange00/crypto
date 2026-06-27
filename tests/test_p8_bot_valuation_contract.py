"""P8 bot_valuation 추출 계약.

bot.py(orchestrator) 의 가격/valuation helper 6종을 bot_valuation.py 로 추출.
behavior-preserving: bot.py 는 동일 객체를 재노출(기존 호출부·테스트 monkeypatch 정합).
공유 상태는 bot_state(leaf) 경유 → bot.py 와 순환 없음.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path


VAL_FUNCS = (
    "_price_authority",
    "_get_mark_price",
    "_valuation_use_last",
    "_valuation_ws_max_age_sec",
    "_ws_price_for_monitor_enabled",
    "_get_valuation_price",
)


def test_bot_valuation_owns_functions():
    val = importlib.import_module("bot_app.valuation")
    for name in VAL_FUNCS:
        assert hasattr(val, name), f"bot_valuation 에 {name} 없음"


def test_bot_reexports_same_objects():
    bot = importlib.import_module("bot")
    val = importlib.import_module("bot_app.valuation")
    for name in VAL_FUNCS:
        assert getattr(bot, name) is getattr(val, name), (
            f"bot.{name} 가 bot_valuation 과 다른 객체 — 호출부/monkeypatch 정합 깨짐"
        )


def test_functions_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in VAL_FUNCS:
        assert name not in defined, f"{name} 가 bot.py 에 def 로 중복 잔존"


def test_bot_valuation_does_not_import_bot():
    """순환 방지: bot_valuation 은 bot 을 import 하지 않는다(bot_state leaf 만)."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "valuation.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" in src
