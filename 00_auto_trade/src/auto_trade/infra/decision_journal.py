"""Durable append-only manage decision journal (M9-a).

Persists one :class:`~auto_trade.manage.journal.ManageDecisionRecord` per elected manage decision.
It is the CONTENT SSOT for manage-decision attribution — the elected + suppressed situations, the R
coordinates, and the assembled directive / add-intent parameters live here and nowhere else (the 09
point-in-time event ledger holds only a digest reference back to a row here, never a copy).

A separate lightweight store (not an ``effect_store`` table) is the natural home: the effect store is
LIVE-PAPER execution truth (reservations / approvals / shadow fills), a different domain with a
different retention/replay contract. This store mirrors the ``scenario_store`` durability discipline
instead — a WAL database, ``BEGIN IMMEDIATE`` write transactions, append-only rows, and an idempotent
re-record keyed on ``decision_id``:

  * ``manage_decisions`` — one row per elected decision, ``decision_id`` PRIMARY KEY, the serialized
    record verbatim + its digest + the point-in-time identity columns (``position_id`` /
    ``observed_at``) queryable without deserializing.

Append-only + idempotent (M9-a contract): ``decision_id`` is the invariant logical decision identity
(``Goal §2`` — it folds the frame id + position version + facts, so it is unique per position per
tick and stable across a crash-resume of the SAME tick). Re-recording the SAME decision is a no-op;
re-recording a DIFFERENT payload under the same ``decision_id`` is a crash-replay divergence and
raises :class:`DecisionJournalConflict` (mirrors the event ledger / scenario intent-outbox discipline)
— never a silent overwrite of an already-attributed decision.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Tuple

from auto_trade.manage.journal import (
    ManageDecisionRecord,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)


class DecisionJournalConflict(RuntimeError):
    """A different record payload was recorded under an already-used ``decision_id``.

    The decision_id is the invariant logical decision identity; a divergent payload for the same id
    means a crash-replay wrote a different decision under the same logical key. The append-only journal
    fails closed rather than overwrite the already-attributed decision.
    """


class SqliteDecisionJournal:
    """Durable append-only manage decision journal with idempotent, conflict-detecting records."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS manage_decisions (
                    decision_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    seq INTEGER
                );
                CREATE TABLE IF NOT EXISTS manage_decisions_seq (
                    id INTEGER PRIMARY KEY AUTOINCREMENT
                );
                """
            )

    def record(self, record: ManageDecisionRecord) -> bool:
        """Append one decision record (append-only, idempotent on ``decision_id``).

        Returns ``True`` when a NEW row was written, ``False`` when the SAME record was already
        stored (idempotent no-op — a crash-resume of the same tick). Raises
        :class:`DecisionJournalConflict` when a DIFFERENT payload is presented for an existing
        ``decision_id`` (a divergence the append-only journal never overwrites).
        """
        digest = decision_record_digest(record)
        encoded = serialize_decision_record(record)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload_digest FROM manage_decisions WHERE decision_id = ?",
                (record.decision_id,),
            ).fetchone()
            if existing is not None:
                if existing["payload_digest"] != digest:
                    raise DecisionJournalConflict(
                        f"decision_id {record.decision_id} already recorded with a different payload"
                    )
                connection.execute("COMMIT")
                return False
            # Monotonic append ordering: a dedicated AUTOINCREMENT table hands out the seq so
            # ``records`` can return rows in durable append order (a decision_id is a content hash,
            # not ordered). The insert is inside the same transaction, so a rolled-back record burns
            # no seq that a committed row later reuses.
            cursor = connection.execute(
                "INSERT INTO manage_decisions_seq DEFAULT VALUES"
            )
            seq = cursor.lastrowid
            connection.execute(
                """
                INSERT INTO manage_decisions (
                    decision_id, position_id, observed_at, payload_digest, record_json, seq
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.decision_id,
                    record.position_id,
                    record.observed_at.isoformat(),
                    digest,
                    encoded,
                    seq,
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read(self, decision_id: str) -> "ManageDecisionRecord | None":
        """Reconstruct a single recorded decision by id, or ``None`` when absent."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT record_json FROM manage_decisions WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
        if row is None:
            return None
        return deserialize_decision_record(row["record_json"])

    def records(self) -> Tuple[ManageDecisionRecord, ...]:
        """Return every recorded decision in durable append order (oldest first)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json FROM manage_decisions ORDER BY seq, decision_id"
            ).fetchall()
        return tuple(deserialize_decision_record(row["record_json"]) for row in rows)

    def records_for_position(self, position_id: str) -> Tuple[ManageDecisionRecord, ...]:
        """Return one position's recorded decisions in durable append order (M9-c replay input)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json FROM manage_decisions "
                "WHERE position_id = ? ORDER BY seq, decision_id",
                (position_id,),
            ).fetchall()
        return tuple(deserialize_decision_record(row["record_json"]) for row in rows)


__all__ = ["DecisionJournalConflict", "SqliteDecisionJournal"]
