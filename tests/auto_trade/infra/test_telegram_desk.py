"""Unit tests for the V3 Telegram command desk (read-only status + killclear)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from auto_trade.infra.kill import AuthorityVersionStore, clear_manual, trip_manual
from auto_trade.infra.telegram_desk import (
    DeskPaths,
    RuntimeStatusFormatter,
    TelegramCommandDesk,
    build_telegram_desk_from_env,
)

_NOW = datetime(2026, 7, 25, 12, 0, tzinfo=timezone.utc)


class RecordingTransport:
    def __init__(self, responses=None) -> None:
        self.requests = []
        self._responses = list(responses or [])

    def __call__(self, request, timeout):
        self.requests.append(request)
        if self._responses:
            response = self._responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return b'{"ok": true, "result": []}'

    @property
    def texts(self) -> list:
        out = []
        for request in self.requests:
            if not request.data:
                continue
            fields = parse_qs(request.data.decode("utf-8"))
            if "text" in fields:
                out.append(fields["text"][0])
        return out


def _seed_runtime_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE shadow_account_state (
          singleton_id INTEGER PRIMARY KEY,
          seed_equity REAL, cash_balance REAL, realized_pnl REAL, fees_paid REAL,
          funding_pnl REAL, equity_peak REAL, peak_sanity_max REAL, peak_guard_reason TEXT,
          utc_day TEXT, daily_start_equity REAL, last_equity REAL, last_reduced_at TEXT
        );
        CREATE TABLE shadow_account_positions (
          position_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, quantity REAL,
          average_entry_price REAL, position_version INTEGER,
          peak_favorable_price REAL, tp1_consumed_at TEXT, tp1_residual_floor REAL
        );
        CREATE TABLE shadow_account_fills (
          event_id TEXT, client_order_id TEXT, position_id TEXT, action TEXT, side TEXT,
          quantity REAL, price REAL, realized_pnl REAL, fee_quote REAL,
          initial_risk_cash REAL, allocated_entry_fee_quote REAL, net_pnl REAL, net_r REAL,
          observed_at TEXT, liquidity_role TEXT, simulated_fee_quote REAL,
          allocated_funding_quote REAL
        );
        INSERT INTO shadow_account_state VALUES (
          1, 10000, 9500, -10, 50, 0.1, 10000, 0.25, '', '2026-07-25', 9600, 9550, NULL
        );
        INSERT INTO shadow_account_positions VALUES (
          'scenario-abc:leg1:BTCUSDT:short', 'BTCUSDT', 'short', 0.01,
          64000.0, 1, 63800.0, NULL, NULL
        );
        INSERT INTO shadow_account_fills VALUES (
          'e1', 'c1', 'scenario-abc:leg1:BTCUSDT:short', 'entry', 'short',
          0.01, 64000.0, 0, 1, 0, 0, NULL, NULL,
          '2026-07-25T01:00:00+00:00', 'taker', 1, 0
        );
        """
    )
    con.commit()
    con.close()


def _seed_snapshots(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE observation_snapshots (
          seq INTEGER PRIMARY KEY, symbol TEXT, observed_at REAL, captured_at REAL,
          frame_id TEXT, mark_price REAL, data_health TEXT, regime TEXT, overlays TEXT,
          condition_evidence TEXT, condition_revision INTEGER, level_book_quality TEXT,
          levels_json TEXT
        );
        INSERT INTO observation_snapshots VALUES (
          1, 'BTCUSDT', 1784980000.0, 1784980001.0, 'f1', 63900.0, 'healthy',
          'trend', '', '[]', 1, 'valid', '{}'
        );
        """
    )
    con.commit()
    con.close()


def test_formatter_status_and_positions(tmp_path: Path) -> None:
    data = tmp_path
    _seed_runtime_db(data / "runtime.sqlite3")
    _seed_snapshots(data / "observation_snapshots.sqlite3")
    (data / "runtime.lock").write_text("12345\n", encoding="utf-8")
    fmt = RuntimeStatusFormatter(DeskPaths(data), symbols=("BTCUSDT",))
    status = fmt.status(None)
    assert "봇 상태" in status
    assert "한국시간" in status
    assert "오픈" in status or "포지션" in status
    assert "실현" in status or "미실현" in status
    pos = fmt.positions()
    assert "BTCUSDT" in pos
    assert "미실현" in pos
    assert "USDT" in pos
    today = fmt.today()
    assert "오늘" in today
    assert "한국시간" in today
    market = fmt.market()
    assert "BTCUSDT" in market


def test_handle_text_help_and_unknown(tmp_path: Path) -> None:
    fmt = RuntimeStatusFormatter(DeskPaths(tmp_path))
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=fmt,
        authority_store=None,
        transport=RecordingTransport(),
    )
    help_text = desk.handle_text("/help")
    assert "도움말" in help_text and "한국시간" in help_text
    assert "모르는 명령" in desk.handle_text("/nope")


def test_stop_retains_live_poll_thread_until_a_later_bounded_retry(tmp_path: Path) -> None:
    release = threading.Event()
    started = threading.Event()

    def blocked_poll() -> None:
        started.set()
        release.wait()

    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=None,
        transport=RecordingTransport(),
    )
    thread = threading.Thread(target=blocked_poll, daemon=True)
    desk._thread = thread
    thread.start()
    assert started.wait(timeout=1.0)

    with pytest.raises(TimeoutError, match="shutdown deadline"):
        desk.stop(join_timeout=0.01)
    assert desk._thread is thread

    release.set()
    desk.stop(join_timeout=1.0)
    assert desk._thread is None


def test_button_label_and_v2_aliases(tmp_path: Path) -> None:
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=None,
        transport=RecordingTransport(),
    )
    assert desk.normalize_text("📊 상태") == "/status"
    assert desk.normalize_text("📍 포지션") == "/positions"
    assert desk.normalize_text("🚨 KILL") == "/kill"
    assert desk.normalize_text("🔎 스캔") == "/market"
    st = desk.handle_text("📊 상태")
    assert "봇 상태" in st or "가동" in st
    sc = desk.handle_text("/scan")
    assert "시장" in sc or "MARKET" in sc or "SCAN" in sc
    assert "stop" in desk.handle_text("/stop").lower() or "ctl" in desk.handle_text("/stop")


def test_killclear_requires_confirm_and_clears_manual(tmp_path: Path) -> None:
    db = tmp_path / "runtime.sqlite3"
    store = AuthorityVersionStore(db)
    # publish a baseline so trip works — use trip_manual after initialize
    trip_manual(store, "phone test")
    snap = store.read()
    assert snap.manual_reason.startswith("manual:")

    fmt = RuntimeStatusFormatter(DeskPaths(tmp_path))
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=fmt,
        authority_store=store,
        transport=RecordingTransport(),
    )
    assert "킬 해제" in desk.handle_text("/killclear")
    assert "수동 킬 해제" in desk.handle_text("/killoff")
    assert not store.read().manual_reason


def test_kill_and_killall_trip_manual(tmp_path: Path) -> None:
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=store,
        transport=RecordingTransport(),
    )
    assert "수동 킬 ON" in desk.handle_text("/kill")
    assert store.read().manual_reason
    assert "수동 킬 해제" in desk.handle_text("/killoff")
    assert "수동 킬 ON" in desk.handle_text("/killall")


def test_kill_status_line_states_whether_the_kill_also_flattens(tmp_path: Path) -> None:
    """S2 (2026-07-27): ``/status`` 가 모든 kill 을 "entries 차단"으로만 설명하던 잔여 표면.

    재무 축이 청산 권한을 가진 뒤로 이 문장은 청산 중인 계좌를 "진입만 막힘"으로 보고했다. 문구는
    이제 정책 SSOT(``snapshot_demands_flatten``)에 물어서 갈린다 — 문자열 복제 0.
    """
    from auto_trade.infra.kill import snapshot_demands_flatten

    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")
    formatter = RuntimeStatusFormatter(DeskPaths(tmp_path))
    # 청산하는 축(운영자 manual): 그 사실을 말해야 한다.
    trip_manual(store, "phone test")
    assert snapshot_demands_flatten(store.read()) is True
    assert "전 포지션 청산" in formatter.kill_status(store)

    # 해제하면 다시 OFF.
    clear_manual(store)
    assert "kill OFF" in formatter.kill_status(store)

    # 청산하지 않는 축(관찰 전용 drawdown): 진입만 막힌다는 기존 문구 유지.
    store.trip("drawdown:limit")
    assert snapshot_demands_flatten(store.read()) is False
    observed = formatter.kill_status(store)
    assert "entries 차단" in observed
    assert "전 포지션 청산" not in observed


def test_killclear_metric_rejects_financial(tmp_path: Path) -> None:
    store = AuthorityVersionStore(tmp_path / "runtime.sqlite3")
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=store,
        transport=RecordingTransport(),
    )
    out = desk.handle_text("/killclear metric daily_loss")
    assert "거부" in out or "not an operator-clearable" in out


def test_foreign_chat_ignored(tmp_path: Path) -> None:
    transport = RecordingTransport(
        responses=[
            json.dumps(
                {
                    "ok": True,
                    "result": [
                        {
                            "update_id": 10,
                            "message": {
                                "chat": {"id": 999},
                                "text": "/status",
                            },
                        }
                    ],
                }
            ).encode(),
            b'{"ok": true, "result": []}',
        ]
    )
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=None,
        transport=transport,
        poll_timeout_seconds=0.1,
        request_timeout_seconds=1.0,
        offset_path=tmp_path / "offset.json",
        min_command_interval_seconds=0.0,
    )
    # one iteration worth: call consume via public path
    desk._consume_update(
        {
            "update_id": 10,
            "message": {"chat": {"id": 999}, "text": "/status"},
        }
    )
    assert transport.texts == []  # no reply to foreign chat


def test_allowlisted_chat_replies(tmp_path: Path) -> None:
    transport = RecordingTransport()
    desk = TelegramCommandDesk(
        token="t",
        chat_id="42",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=None,
        transport=transport,
        min_command_interval_seconds=0.0,
    )
    desk._consume_update(
        {
            "update_id": 1,
            "message": {"chat": {"id": 42}, "text": "/help"},
        }
    )
    assert len(transport.texts) == 1
    assert "관제" in transport.texts[0]
    # reply keyboard attached (V2 button board)
    assert any(
        b"reply_markup" in (req.data or b"") for req in transport.requests
    )


def test_build_from_env_inert_without_credentials(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    desk = build_telegram_desk_from_env(
        data_dir=tmp_path,
        authority_store=None,
    )
    assert desk.configured is False
