"""Unit tests for the V3 Telegram command desk (read-only status + killclear)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from auto_trade.storage.kill import AuthorityVersionStore, clear_manual, trip_manual
from auto_trade.storage.telegram_desk import (
    DEFAULT_SHUTDOWN_BUDGET_SECONDS,
    DeskPaths,
    RuntimeStatusFormatter,
    TelegramCommandDesk,
    build_telegram_desk_from_env,
    poll_timeouts_for_shutdown_budget,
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


def test_freshness_and_market_use_the_same_sealed_observation(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime, timedelta, timezone
    from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore

    now = datetime(2026, 9, 11, 12, tzinfo=timezone.utc)
    old = now - timedelta(hours=1)
    clock = [old]
    store = SqliteObservationSnapshotStore(tmp_path / "observation_snapshots.sqlite3", knowledge_clock=lambda: clock[0])
    def record(at, frame, mark):
        store.record("BTCUSDT", at, captured_at=at, frame_id=frame, mark_price=mark,
            data_health="healthy", regime="trend", overlays="", condition_evidence="[]",
            condition_revision=0, level_book_quality="valid", levels_json="{}")
    try:
        record(old, "sealed", 100.)
        def failed_seal(connection):
            raise RuntimeError("simulated post-COMMIT failure")
        monkeypatch.setattr(store, "_seal_visibility", failed_seal)
        clock[0] = now
        record(now, "unsealed", 999.)
        monkeypatch.setattr("auto_trade.storage.telegram_desk.time.time", lambda: now.timestamp())
        formatter = RuntimeStatusFormatter(DeskPaths(tmp_path), symbols=("BTCUSDT",))
        assert formatter._latest_marks() == {"BTCUSDT": 100.}
        assert "999" not in formatter.market()
        freshness = formatter._freshness_line()
        assert "오래됨" in freshness and "3600초 전" in freshness
        assert "신선" not in freshness
    finally:
        store.close()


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
    from auto_trade.storage.kill import snapshot_demands_flatten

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


# ── long-poll vs graceful-shutdown budget (2026-09-06 root cause) ───────────────────────


class _HoldingTransport:
    """getUpdates blocks for the CLIENT timeout it is handed (a quiet Telegram long-poll that the
    HTTP layer cuts), every other API call answers ok immediately — the production shape."""

    def __init__(self) -> None:
        self.polling = threading.Event()
        self.poll_timeouts: list = []

    def __call__(self, request, timeout):
        if request.full_url.endswith("/getUpdates"):
            self.poll_timeouts.append(timeout)
            self.polling.set()
            time.sleep(timeout)
            raise TimeoutError("timed out")
        return b'{"ok": true, "result": []}'


def _polling_desk(tmp_path: Path, *, poll: float, request: float):
    transport = _HoldingTransport()
    desk = TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
        authority_store=None,
        transport=transport,
        poll_timeout_seconds=poll,
        request_timeout_seconds=request,
    )
    return desk, transport


def test_poll_timeouts_are_derived_below_the_shutdown_budget() -> None:
    """budget 15s → poll 8s / HTTP 12s: the poll ends before the request, the request before the
    budget the worker group joins the desk with."""
    from auto_trade.app.worker_group import SHUTDOWN_DEADLINE_SECONDS

    assert poll_timeouts_for_shutdown_budget(15.0) == (8.0, 12.0)
    # drift lock: the desk's default budget IS the worker group's one bounded deadline
    assert DEFAULT_SHUTDOWN_BUDGET_SECONDS == SHUTDOWN_DEADLINE_SECONDS
    poll, request = poll_timeouts_for_shutdown_budget(SHUTDOWN_DEADLINE_SECONDS)
    assert poll < request < SHUTDOWN_DEADLINE_SECONDS
    with pytest.raises(ValueError, match="too small"):
        poll_timeouts_for_shutdown_budget(1.0)


def test_env_built_desk_inherits_the_shutdown_budget(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    desk = build_telegram_desk_from_env(
        data_dir=tmp_path, authority_store=None, transport=RecordingTransport(),
        shutdown_deadline_seconds=15.0,
    )
    assert desk.configured
    assert (desk._poll_timeout, desk._request_timeout) == (8.0, 12.0)


def test_request_timeout_must_exceed_the_poll_hold(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must exceed"):
        TelegramCommandDesk(
            token="t", chat_id="1", formatter=RuntimeStatusFormatter(DeskPaths(tmp_path)),
            authority_store=None, transport=RecordingTransport(),
            poll_timeout_seconds=10.0, request_timeout_seconds=8.0,
        )


def test_stop_unwinds_an_in_flight_poll_inside_the_budget(tmp_path: Path) -> None:
    """The fixed shape: HTTP timeout (0.3s) < join budget (1.5s) → stop() returns, thread gone."""
    desk, transport = _polling_desk(tmp_path, poll=0.1, request=0.3)
    desk.start()
    try:
        assert transport.polling.wait(timeout=2.0)
        assert transport.poll_timeouts[0] == 0.3
        started = time.monotonic()
        desk.stop(join_timeout=1.5)
        assert time.monotonic() - started < 1.5
        assert desk._thread is None
    finally:
        desk.request_stop()


def test_a_poll_longer_than_the_join_budget_reproduces_the_shutdown_failure(tmp_path: Path) -> None:
    """The 09-05 failure in one assertion: a hold that outlives the join budget cannot unwind."""
    desk, transport = _polling_desk(tmp_path, poll=2.0, request=3.0)
    desk.start()
    try:
        assert transport.polling.wait(timeout=2.0)
        with pytest.raises(TimeoutError, match="shutdown deadline"):
            desk.stop(join_timeout=0.2)
    finally:
        desk.request_stop()
        desk._thread.join(timeout=5.0) if desk._thread is not None else None
