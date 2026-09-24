"""C10-14 (ARCHITECTURE.md §4-3): the Arm A manual-kill bottlenecks feed the v3 operator inbox.

trip_manual → KILL_FLATTEN / KILL_ENTRIES (``entries_only``) and clear_manual → KILL_CLEAR, each AFTER
the Arm A store write. An inbox failure raises (CLI exit != 0, Telegram failure reply) while the Arm A
write stands. Every store here sits at ``<tmp>/auto_trade_runtime/runtime.sqlite3``, so the inbox it
derives is ``<tmp>/runtime_v3/...`` — per test, never the repository's ``data/``.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import auto_trade.app.__main__ as entry
from auto_trade.storage.kill import (
    MANUAL_ENTRIES_KILL_REASON_PREFIX,
    MANUAL_KILL_REASON_PREFIX,
    AuthorityVersionStore,
    OperatorInboxWriteError,
    clear_manual,
    snapshot_demands_flatten,
    trip_manual,
)
from auto_trade.storage.telegram_desk import DeskPaths, RuntimeStatusFormatter, TelegramCommandDesk

#: ARCH §3-2 row e below the data root (the writer's layout — read here, never written).
_INBOX = Path("runtime_v3", "control_inbox.sqlite3")
_TRIP_SOURCE = "arm_a:storage.kill.trip_manual"
_CLEAR_SOURCE = "arm_a:storage.kill.clear_manual"


def _ready_store(data_root: Path) -> AuthorityVersionStore:
    """A published, entries-open Arm A authority at ``<data_root>/auto_trade_runtime/runtime.sqlite3``."""
    runtime_dir = data_root / "auto_trade_runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    store = AuthorityVersionStore(runtime_dir / "runtime.sqlite3")
    store.initialize(
        kill_epoch=5, portfolio_version=9, bracket_version="brackets-v1", health_version="health-v2"
    )
    assert not store.clear().kill_entries
    return store


def _inbox_rows(data_root: Path) -> list[tuple]:
    path = data_root / _INBOX
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(
            "SELECT command, reason, requested_by FROM operator_command ORDER BY seq"
        ).fetchall()


def _block_inbox(data_root: Path) -> None:
    """A directory where the inbox file belongs: SQLite cannot open it (a real write failure)."""
    (data_root / _INBOX).mkdir(parents=True)


def _desk(store: AuthorityVersionStore, data_root: Path) -> TelegramCommandDesk:
    return TelegramCommandDesk(
        token="t",
        chat_id="1",
        formatter=RuntimeStatusFormatter(DeskPaths(data_root / "auto_trade_runtime")),
        authority_store=store,
        transport=lambda request, timeout: b'{"ok": true, "result": []}',
    )


def test_trip_manual_records_kill_flatten_after_the_arm_a_latch(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)

    snapshot = trip_manual(store, " operator drill ")

    assert snapshot.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}operator drill"
    assert snapshot.kill_epoch == 6 and snapshot_demands_flatten(snapshot)
    assert _inbox_rows(tmp_path) == [("KILL_FLATTEN", "operator drill", _TRIP_SOURCE)]


def test_entries_only_blocks_entries_without_flatten_and_records_kill_entries(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)

    snapshot = trip_manual(store, "news risk", entries_only=True)

    assert snapshot.manual_reason == f"{MANUAL_ENTRIES_KILL_REASON_PREFIX}news risk"
    assert snapshot.kill_entries is True
    assert snapshot_demands_flatten(snapshot) is False  # entries blocked, nothing flattened
    assert _inbox_rows(tmp_path) == [("KILL_ENTRIES", "news risk", _TRIP_SOURCE)]


def test_entries_only_never_downgrades_an_active_flatten_latch(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    trip_manual(store, "panic")

    with pytest.raises(ValueError, match="FLATTEN kill is active"):
        trip_manual(store, "calmer", entries_only=True)

    held = store.read()
    assert held.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}panic"
    assert held.kill_epoch == 6 and snapshot_demands_flatten(held)
    assert _inbox_rows(tmp_path) == [("KILL_FLATTEN", "panic", _TRIP_SOURCE)]  # refusal wrote nothing


def test_a_full_exit_trip_upgrades_an_entries_only_kill(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    trip_manual(store, "news risk", entries_only=True)

    snapshot = trip_manual(store, "panic")

    assert snapshot.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}panic"
    assert snapshot_demands_flatten(snapshot)
    assert [row[0] for row in _inbox_rows(tmp_path)] == ["KILL_ENTRIES", "KILL_FLATTEN"]


def test_clear_manual_records_kill_clear_even_without_an_arm_a_manual_kill(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    trip_manual(store, "operator drill")

    assert clear_manual(store, note="drill over") is True
    assert store.read().kill_entries is False
    # No Arm A manual kill left: Arm A is a no-op, the operator's clear still reaches the v3 inbox.
    assert clear_manual(store) is False
    assert _inbox_rows(tmp_path) == [
        ("KILL_FLATTEN", "operator drill", _TRIP_SOURCE),
        ("KILL_CLEAR", "drill over", _CLEAR_SOURCE),
        ("KILL_CLEAR", "kill-clear", _CLEAR_SOURCE),
    ]


@pytest.mark.parametrize(
    ("entries_only", "command", "prefix"),
    [
        (False, "KILL_FLATTEN", MANUAL_KILL_REASON_PREFIX),
        (True, "KILL_ENTRIES", MANUAL_ENTRIES_KILL_REASON_PREFIX),
    ],
)
def test_an_inbox_failure_raises_with_the_arm_a_latch_left_tripped(
    tmp_path: Path, entries_only: bool, command: str, prefix: str
) -> None:
    store = _ready_store(tmp_path)
    _block_inbox(tmp_path)

    with pytest.raises(OperatorInboxWriteError) as caught:
        trip_manual(store, "operator drill", entries_only=entries_only)

    assert caught.value.command == command
    assert isinstance(caught.value.__cause__, sqlite3.OperationalError)
    latched = store.read()  # Arm A was written FIRST and is never rolled back
    assert latched.manual_reason == f"{prefix}operator drill"
    assert latched.kill_entries is True and latched.kill_epoch == 6


def test_a_clear_inbox_failure_raises_with_the_arm_a_clear_standing(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}operator drill")
    _block_inbox(tmp_path)

    with pytest.raises(OperatorInboxWriteError) as caught:
        clear_manual(store)

    assert caught.value.command == "KILL_CLEAR"
    assert "manual kill released" in str(caught.value)
    assert store.read().kill_entries is False  # Arm A cleared; v3 has no KILL_CLEAR row (stays killed)


def test_cli_entries_only_records_kill_entries(tmp_path: Path) -> None:
    _ready_store(tmp_path)
    data_dir = str(tmp_path / "auto_trade_runtime")

    entry.main(["kill-manual", "--data-dir", data_dir, "--reason", "desk drill", "--entries-only"])

    held = AuthorityVersionStore(tmp_path / "auto_trade_runtime" / "runtime.sqlite3").read()
    assert held.manual_reason == f"{MANUAL_ENTRIES_KILL_REASON_PREFIX}desk drill"
    assert _inbox_rows(tmp_path) == [("KILL_ENTRIES", "desk drill", _TRIP_SOURCE)]


@pytest.mark.parametrize(
    ("argv", "manual_reason"),
    [
        (["kill-manual", "--reason", "x"], f"{MANUAL_KILL_REASON_PREFIX}x"),
        (["kill-manual", "--reason", "x", "--entries-only"], f"{MANUAL_ENTRIES_KILL_REASON_PREFIX}x"),
        (["kill-clear", "--reason", "x"], ""),
    ],
)
def test_cli_exits_nonzero_when_the_inbox_write_fails(
    tmp_path: Path, argv: list[str], manual_reason: str
) -> None:
    store = _ready_store(tmp_path)
    if argv[0] == "kill-clear":
        store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}earlier")
    _block_inbox(tmp_path)

    with pytest.raises(SystemExit) as caught:
        entry.main([argv[0], "--data-dir", str(tmp_path / "auto_trade_runtime"), *argv[1:]])

    # SystemExit(<message>) = process exit status 1.
    assert isinstance(caught.value.code, str) and "inbox write FAILED" in caught.value.code
    assert store.read().manual_reason == manual_reason  # the Arm A half is applied as contracted


def test_cli_entries_only_under_a_flatten_latch_exits_cleanly_and_keeps_the_latch(tmp_path: Path) -> None:
    """C10-14 safety review S3 #6: the downgrade refusal ends as a clean CLI exit (not a traceback)
    and the full-exit latch stays exactly as it was."""
    store = _ready_store(tmp_path)
    store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}earlier")
    before = store.read()

    with pytest.raises(SystemExit) as caught:
        entry.main(["kill-manual", "--data-dir", str(tmp_path / "auto_trade_runtime"), "--reason", "calmer", "--entries-only"])

    assert isinstance(caught.value.code, str) and caught.value.code.startswith("kill-manual: ")
    after = store.read()
    assert after.manual_reason == f"{MANUAL_KILL_REASON_PREFIX}earlier"
    assert after.kill_epoch == before.kill_epoch


def test_cli_refuses_entries_only_outside_kill_manual(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}earlier")

    data_dir = str(tmp_path / "auto_trade_runtime")
    with pytest.raises(SystemExit, match="kill-manual only"):
        entry.main(["kill-clear", "--data-dir", data_dir, "--entries-only"])

    assert store.read().manual_reason == f"{MANUAL_KILL_REASON_PREFIX}earlier"
    assert _inbox_rows(tmp_path) == []


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["kill-clear", "--reason", "   "], "kill-clear: kill-clear note must be non-empty"),
        (["kill-clear", "--metric", "reducer:", "--reason", "x"], "kill-clear: --reason is the v3 inbox note"),
    ],
)
def test_cli_kill_clear_refuses_a_blank_note_or_a_note_a_metric_release_would_drop(
    tmp_path: Path, argv: list[str], message: str
) -> None:
    """C10-14 external review F1/F3: a blank note ends as a clean CLI exit (not a traceback), and a note
    that ``--metric`` would silently drop is refused — both before anything is released or recorded."""
    store = _ready_store(tmp_path)
    store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}earlier")

    with pytest.raises(SystemExit) as caught:
        entry.main([argv[0], "--data-dir", str(tmp_path / "auto_trade_runtime"), *argv[1:]])

    assert isinstance(caught.value.code, str) and caught.value.code.startswith(message)
    assert store.read().manual_reason == f"{MANUAL_KILL_REASON_PREFIX}earlier"
    assert _inbox_rows(tmp_path) == []


def test_telegram_kill_and_killoff_record_their_inbox_commands(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    desk = _desk(store, tmp_path)

    assert "수동 킬 ON" in desk.handle_text("/kill")
    assert "수동 킬 해제" in desk.handle_text("/killoff")

    assert _inbox_rows(tmp_path) == [
        ("KILL_FLATTEN", "telegram:/kill", _TRIP_SOURCE),
        ("KILL_CLEAR", "telegram:/killclear", _CLEAR_SOURCE),
    ]


def test_telegram_replies_with_the_inbox_failure(tmp_path: Path) -> None:
    store = _ready_store(tmp_path)
    desk = _desk(store, tmp_path)
    _block_inbox(tmp_path)

    tripped = desk.handle_text("/kill")
    assert "v3 inbox 기록 실패" in tripped and "OperationalError" in tripped
    assert store.read().manual_reason == f"{MANUAL_KILL_REASON_PREFIX}telegram:/kill"

    cleared = desk.handle_text("/killoff")
    assert "v3 inbox KILL_CLEAR 기록 실패" in cleared
    assert store.read().kill_entries is False
