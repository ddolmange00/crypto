"""Operator inbox — the ONE writer of operator kill commands (ARCHITECTURE.md §4-3, appendix S-11).

``operator_command(mode, reason, source)`` appends one row to the operator inbox SQLite file
(ARCHITECTURE.md §3-2 row e: SOR_PERMANENT, append-only, writer = this function only). The v3 runtime
reads it read-only and applies the rows in ``seq`` order as ``AuthorityChanged{inbox_seq}``. No other
code opens the file — ``python/tests/test_operator_inbox_single_writer.py`` scans the repository.

Callers = the §4-3 allowlist: Arm A ``storage.kill.trip_manual`` / ``clear_manual`` (each AFTER its own
Arm A store write), later the v3 surface Telegram (subprocess) and the P7 CLI. stdlib only, so Arm A
loads it from the frozen ``.venv-win`` (no install) and the v3 tools from ``python/.venv``.

A failed write raises; the callers turn it into CLI exit != 0 / a Telegram failure reply (§4-3 실패).
Schema registry = ``rust/crypto-domain/schemas/control/operator_command.v1.json``.
"""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

KILL_ENTRIES = "KILL_ENTRIES"
KILL_FLATTEN = "KILL_FLATTEN"
KILL_CLEAR = "KILL_CLEAR"
OPERATOR_COMMANDS = frozenset({KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR})

#: The §4-3 inbox table, verbatim. SQLite keeps ``CREATE TABLE <this>`` in ``sqlite_master``.
TABLE_DEFINITION = (
    "operator_command(seq INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, "
    "command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR')), "
    "reason TEXT NOT NULL, requested_by TEXT, requested_at_us INTEGER)"
)

#: Inbox location below a data root. §3-2 row e = ``data/runtime_v3/control_inbox.sqlite3`` relative to
#: the repository root (``config/v3/storage_policy.toml`` [[store]] id "e" carries the same path).
INBOX_PATH_IN_DATA_ROOT = Path("runtime_v3", "control_inbox.sqlite3")
#: This repository's data root (this file = ``<repo>/python/src/crypto_contracts/operator_inbox.py``).
DEFAULT_DATA_ROOT = Path(__file__).resolve().parents[3] / "data"
#: Busy wait for a concurrent writer (a second operator command); mirrors the Arm A authority store's
#: connect timeout. # unverified initial
_BUSY_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class OperatorCommandRecord:
    """One inbox row (``operator_command.v1``)."""

    seq: int
    nonce: str
    command: str
    reason: str
    requested_by: str
    requested_at_us: int


def inbox_path(data_root: str | os.PathLike[str] = DEFAULT_DATA_ROOT) -> Path:
    """The inbox file under ``data_root`` (default = this repository's ``data/``)."""
    return Path(data_root) / INBOX_PATH_IN_DATA_ROOT


def operator_command(
    mode: str,
    reason: str,
    source: str,
    *,
    data_root: str | os.PathLike[str] = DEFAULT_DATA_ROOT,
    nonce: str | None = None,
) -> OperatorCommandRecord:
    """Append one operator command to the inbox (created if absent) and return its row.

    ``mode`` must be one of :data:`OPERATOR_COMMANDS`; ``reason`` (operator note) and ``source`` (the
    allowlisted caller, stored as ``requested_by``) must be non-blank text. All of it is validated
    BEFORE the disk is touched. ``data_root`` must already exist — only the inbox directory and file
    are created, so a mistyped root never grows a second, unread inbox.

    ``nonce`` (default = a fresh uuid4 hex) is the idempotency key: the same nonce with the same
    command, reason and source returns the ORIGINAL row (one row in total); the same nonce with a
    different payload raises ``ValueError``. Any SQLite or OS failure propagates — never a silent
    success.
    """
    command = _require_command(mode)
    note = _require_text(reason, "reason")
    requested_by = _require_text(source, "source")
    key = uuid.uuid4().hex if nonce is None else _require_text(nonce, "nonce")
    path = inbox_path(data_root)
    path.parent.mkdir(exist_ok=True)
    with closing(
        sqlite3.connect(path, timeout=_BUSY_TIMEOUT_SECONDS, isolation_level=None)
    ) as connection:
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(f"CREATE TABLE IF NOT EXISTS {TABLE_DEFINITION}")
            row = connection.execute(
                "SELECT seq, nonce, command, reason, requested_by, requested_at_us "
                "FROM operator_command WHERE nonce = ?",
                (key,),
            ).fetchone()
            if row is None:
                requested_at_us = time.time_ns() // 1_000
                seq = connection.execute(
                    "INSERT INTO operator_command "
                    "(nonce, command, reason, requested_by, requested_at_us) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (key, command, note, requested_by, requested_at_us),
                ).lastrowid
                record = OperatorCommandRecord(
                    seq, key, command, note, requested_by, requested_at_us
                )
            else:
                record = OperatorCommandRecord(*row)
                if (record.command, record.reason, record.requested_by) != (
                    command,
                    note,
                    requested_by,
                ):
                    raise ValueError(
                        f"nonce {key!r} is already recorded as a different command "
                        f"(seq {record.seq})"
                    )
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    return record


def _require_command(mode: object) -> str:
    if type(mode) is not str or mode not in OPERATOR_COMMANDS:
        raise ValueError(f"mode must be one of {sorted(OPERATOR_COMMANDS)}, got {mode!r}")
    return mode


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    return value.strip()


__all__ = [
    "DEFAULT_DATA_ROOT",
    "INBOX_PATH_IN_DATA_ROOT",
    "KILL_CLEAR",
    "KILL_ENTRIES",
    "KILL_FLATTEN",
    "OPERATOR_COMMANDS",
    "TABLE_DEFINITION",
    "OperatorCommandRecord",
    "inbox_path",
    "operator_command",
]
