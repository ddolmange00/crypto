"""P8 Tier4 추출 계약.

(a) handle_start/handle_status → bot_status.py 합류(=_build_status_message 래퍼).
(b) admin 함수 5종 + 전용 상수 2개 → bot_background_admin.py 신설.
behavior-preserving: bot.py 재노출 동일객체, bot_state(leaf) 만 의존(순환 없음).
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path


STATUS_HANDLERS = ("handle_start", "handle_status")
ADMIN_FUNCS = (
    "_maybe_export_crypto_dashboard",
    "_load_alerted_review_codes",
    "_persist_alerted_review_codes",
    "_format_review_ready_alert",
    "_maybe_alert_review_readiness",
)


def test_status_handlers_in_bot_status_and_reexported():
    bot = importlib.import_module("bot")
    st = importlib.import_module("bot_app.status")
    for name in STATUS_HANDLERS:
        assert hasattr(st, name)
        assert getattr(bot, name) is getattr(st, name)


def test_admin_funcs_in_background_admin_and_reexported():
    bot = importlib.import_module("bot")
    adm = importlib.import_module("bot_app.background_admin")
    for name in ADMIN_FUNCS:
        assert hasattr(adm, name)
        assert getattr(bot, name) is getattr(adm, name)
    # 전용 상수도 admin 모듈로 이동
    assert hasattr(adm, "_ENFORCE_READY_ALERT_PATH")
    assert hasattr(adm, "_last_readiness_check_ts")


def test_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in STATUS_HANDLERS + ADMIN_FUNCS:
        assert name not in defined
    # 상수도 bot.py 에 없어야
    assigns = {
        t.id
        for n in tree.body if isinstance(n, ast.Assign)
        for t in n.targets if isinstance(t, ast.Name)
    }
    assert "_ENFORCE_READY_ALERT_PATH" not in assigns


def test_background_admin_no_circular():
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "background_admin.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" in src
