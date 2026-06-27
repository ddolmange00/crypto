"""P8 Tier5a bot_scan_helpers 추출 계약.

scan core 가 호출하는 scan-pass helper 23종을 bot_scan_helpers.py 로 추출.
완전폐쇄(Name 참조 포함) → 외부 bot.py 의존 0 = 순환 없음.
behavior-preserving: bot.py 재노출 동일객체(core·loop 호환), bot_state(leaf) 만 의존.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path


HELPERS = (
    "_signal_engine_pool_reuse_enabled",
    "_record_ai_native_signal_scores",
    "_log_reverse_exit_fill",
    "_upsert_position_state_from_broker",
    "_apply_persona_router_to_signal",
    "_apply_llm_entry_parameters_to_signal",
    "_apply_entry_distance_floor_to_signal",
    "_maybe_log_blocked_opportunity",
    "_evaluate_news_entry_gate",
    "_log_macro_metrics",
    "_get_ws_observe_journal",
    "_ingest_news_gate_events_from_snapshots",
    "_maybe_news_force_refresh",
    "_maybe_pullback_queue_pass",
    "_maybe_scenario_pass",
    "_refresh_shadow_opportunities",
    "_build_entry_signal_plugins_from_registry",
    "_append_entry_signal_plugins",
    "_entry_engine_class_name",
    "_evaluate_entry_facade_candidates",
    "_lifecycle_active_engines",
    "_shadow_only_exec_filter",
    "_build_entry_mark_prices",
)


def test_helpers_owned_and_reexported():
    bot = importlib.import_module("bot")
    H = importlib.import_module("bot_app.scan_helpers")
    for name in HELPERS:
        assert hasattr(H, name), f"bot_scan_helpers 에 {name} 없음"
        assert getattr(bot, name) is getattr(H, name), f"{name} 재노출 불일치"
    # _ws_observe_journal_lock 도 이동 + 동일 객체(직렬화 정합)
    assert bot._ws_observe_journal_lock is H._ws_observe_journal_lock


def test_helpers_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in HELPERS:
        assert name not in defined


def test_scan_helpers_no_circular_to_bot():
    """완전폐쇄: bot_scan_helpers 는 bot/bot_scan 을 import 하지 않는다(bot_state·engine 만)."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "scan_helpers.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "import bot_app.scan as bot_scan\n" not in src and "from bot_app.scan import" not in src
    assert "from bot_app.state import" in src


def test_module_global_closure_no_nameerror():
    """Codex S1/S2 회귀가드: 이동 helper 가 쓰는 모듈전역(_entry_mark_cache·
    _ENTRY_MARK_MAX_AGE_SEC·_ws_observe_journal)이 함께 이동돼 NameError 안 남.
    identity 계약만으론 못 잡는 LOAD_GLOBAL 해소를 실제 실행으로 검증."""
    H = importlib.import_module("bot_app.scan_helpers")
    bot = importlib.import_module("bot")
    # 공유 모듈전역 존재 + scan core 와 _entry_mark_cache 공유
    assert hasattr(H, "_entry_mark_cache")
    assert hasattr(H, "_ENTRY_MARK_MAX_AGE_SEC")
    assert hasattr(H, "_ws_observe_journal")
    assert bot._entry_mark_cache is H._entry_mark_cache

    # S1 경로: open position 이 base_marks 밖 → _entry_mark_cache 참조(과거 NameError)
    class _Broker:
        positions = {"BTCUSDT": object(), "ETHUSDT": object()}

    out = H._build_entry_mark_prices(_Broker(), {"BTCUSDT": 100.0})
    assert isinstance(out, dict)  # NameError 없이 dict 반환
