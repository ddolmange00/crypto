"""P8 Tier8 bot_loops 추출 계약 (백그라운드 데몬 loop + WS observe).

bot.py 의 데몬 thread 본체 12종 + WS observe 6종 + 전용 모듈상태 5개 → bot_loops.py.
main()(잔류)이 spawn — loop 는 main 미참조 → bot_loops 가 bot 미import = 순환/이중import 없음.
behavior-preserving: bot.py 재노출 동일객체, 완전폐쇄(외부 bot.py 참조 0).
"""

from __future__ import annotations

import ast
import builtins
import importlib
import symtable
from pathlib import Path


LOOPS = (
    "_ws_kline_consumer",
    "_heartbeat_loop",
    "_live_dd_monitor_loop",
    "_freq_kill_prune_loop",
    "_dashboard_export_loop",
    "_data_rollup_loop",
    "_scan_loop",
    "_reconcile_snapshot_loop",
    "_pending_maker_lifecycle_loop",
    "_monitor_loop",
    "_safety_monitor_loop",
    "_morning_bias_loop",
)
WS_HELPERS = (
    "_build_monitor_atr_by_symbol",
    "_lookup_ai_native_signal_scores",
    "_sync_position_state_from_broker",
    "_log_ws_gate_observe",
    "_ensure_ws_alt_observe_filter",
    "_log_ws_aux_gate_observe",
)
STATE_VARS = (
    "_ws_alt_observe_tls",
    "_ws_alt_observe_filter_attached",
    "_monitor_last_good_price",
    "_monitor_glitch_count",
    "_monitor_divergence_count",
)


def test_loops_owned_and_reexported():
    bot = importlib.import_module("bot")
    L = importlib.import_module("bot_app.loops")
    for name in LOOPS + WS_HELPERS:
        assert hasattr(L, name), f"bot_loops 에 {name} 없음"
        assert getattr(bot, name) is getattr(L, name), f"{name} 재노출 불일치"
    # 클래스 + 모듈상태는 bot_loops 소유
    assert hasattr(L, "_WSAltObserveLogFilter")
    for sv in STATE_VARS:
        assert hasattr(L, sv), f"bot_loops 에 모듈상태 {sv} 없음"


def test_not_duplicated_in_bot():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "bot.py").read_text())
    defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    for name in LOOPS + WS_HELPERS + ("_WSAltObserveLogFilter",):
        assert name not in defined
    # Assign + AnnAssign 둘 다 검사(Codex S2: _monitor_divergence_count 가 AnnAssign 이라 누락됐던 버그).
    assigns = {
        t.id for n in tree.body if isinstance(n, ast.Assign)
        for t in n.targets if isinstance(t, ast.Name)
    }
    assigns |= {
        n.target.id for n in tree.body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
    }
    for sv in STATE_VARS:
        assert sv not in assigns, f"{sv} 가 bot.py 에 stale 잔존(AnnAssign 포함)"


def test_no_circular_and_closure_complete():
    root = Path(__file__).resolve().parents[1]
    src = (root / "bot_app" / "loops.py").read_text()
    assert "import bot\n" not in src and "from bot import" not in src
    assert "from bot_app.state import" in src
    # 완전폐쇄: 미해결 global 0(5a 교훈 — global+assign masking 까지 symtable 로 검증)
    st = symtable.symtable(src, "bot_app/loops.py", "exec")
    top = set(st.get_identifiers())
    bset = set(dir(builtins))
    undef = set()

    def walk(table):
        for child in table.get_children():
            if child.get_type() in ("function", "class"):
                for sym in child.get_symbols():
                    if sym.is_global() and not sym.is_local():
                        nm = sym.get_name()
                        if nm not in top and nm not in bset:
                            undef.add(nm)
                walk(child)

    walk(st)
    assert undef == set(), f"미해결 global: {sorted(undef)}"


def test_daily_digest_due_gate(monkeypatch):
    """S5: 일일 결산 게이트 — 지정 UTC 시각·1일1회 dedup·env 비활성 준수."""
    import datetime as _dt
    import bot_app.loops as bot_loops

    monkeypatch.delenv("CRYPTO_DAILY_DIGEST_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_DAILY_DIGEST_UTC_HOUR", raising=False)
    monkeypatch.delenv("CRYPTO_DAILY_DIGEST_UTC_MINUTE", raising=False)

    at_time = _dt.datetime(2026, 7, 19, 15, 5, tzinfo=_dt.timezone.utc)  # 00:05 KST
    off_time = _dt.datetime(2026, 7, 19, 15, 6, tzinfo=_dt.timezone.utc)

    # 기본 15:05 UTC 에 발송, 다른 분엔 미발송
    assert bot_loops._daily_digest_due(at_time, None) is True
    assert bot_loops._daily_digest_due(off_time, None) is False
    # 같은 날 이미 발송했으면(dedup) 미발송
    assert bot_loops._daily_digest_due(at_time, at_time.date()) is False
    # env 비활성이면 미발송
    monkeypatch.setenv("CRYPTO_DAILY_DIGEST_ENABLED", "0")
    assert bot_loops._daily_digest_due(at_time, None) is False


def test_ws_scalp_joins_single_path_via_build_entry_decision():
    """W1(2026-06-21): WS-scalp 가 dead-end 대신 build_entry_decision(단일경로 enqueue)로 합류."""
    import inspect

    import bot_app.loops as bot_loops
    src = inspect.getsource(bot_loops._ws_kline_consumer)
    # REST scan(bot_scan) 과 동일한 enqueue 경로 — scenario watcher 가 zone 좌표 fire(즉시진입 폐기 유지)
    assert "build_entry_decision" in src
