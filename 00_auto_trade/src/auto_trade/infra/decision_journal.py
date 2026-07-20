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


# The learning attribution plane is SUBORDINATE to the manage tick: a durable write here must never
# delay the tick that protects an open position. So the connect timeout is SHORT (the tick's fail-soft
# swallow fires in ~1s under lock contention, not the sqlite default) AND the plane lives on its own
# db file (bootstrap wires ``learning_db``), so it never contends with the effect store's execution
# writes in the first place. 1s is ample for a quick BEGIN IMMEDIATE append when uncontended.
_CONNECT_TIMEOUT_SECONDS = 1.0


class DecisionJournalConflict(RuntimeError):
    """A different record payload was recorded under an already-used ``decision_id``.

    The decision_id is the invariant logical decision identity; a divergent payload for the same id
    means a crash-replay wrote a different decision under the same logical key. The append-only journal
    fails closed rather than overwrite the already-attributed decision.
    """


class DecisionJournalCorruption(RuntimeError):
    """A stored row's recomputed digest disagrees with its persisted ``payload_digest``.

    The append-only journal stamps every row with ``payload_digest`` = digest(record_json). On read,
    the record is re-derived from ``record_json`` and its digest recomputed; a mismatch means the row
    was mutated out of band (an append-only-bypass edit to either column). Reading fails closed rather
    than hand a silently-tampered decision to replay / attribution.
    """


class SqliteDecisionJournal:
    """Durable append-only manage decision journal with idempotent, conflict-detecting records."""

    def __init__(
        self, path: str | Path, *, connect_timeout: float = _CONNECT_TIMEOUT_SECONDS
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ManageDecisionRecord:
        """Deserialize a row and cross-check its recomputed digest against the stored one.

        Append-only integrity guard: a mismatch between ``payload_digest`` and the digest recomputed
        from ``record_json`` is out-of-band tampering — raise :class:`DecisionJournalCorruption`
        rather than return a row whose content no longer matches its committed identity.
        """
        record = deserialize_decision_record(row["record_json"])
        recomputed = decision_record_digest(record)
        if recomputed != row["payload_digest"]:
            raise DecisionJournalCorruption(
                f"decision row digest mismatch stored={row['payload_digest']} "
                f"recomputed={recomputed}"
            )
        return record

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
                    available_at TEXT,
                    payload_digest TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    seq INTEGER
                );
                CREATE TABLE IF NOT EXISTS manage_decisions_seq (
                    id INTEGER PRIMARY KEY AUTOINCREMENT
                );
                """
            )
            self._migrate_available_at(connection)

    @staticmethod
    def _migrate_available_at(connection: sqlite3.Connection) -> None:
        """Idempotent Slice-10 migration: add the ``available_at`` column + rewrite legacy rows.

        A pre-Slice-10 db has no ``available_at`` column AND its stored ``record_json`` predates the
        record's ``available_at`` field, so its ``payload_digest`` was computed over the OLD payload.
        Teaching the codec the new field would make every legacy row fail the read-time digest
        cross-check (:class:`DecisionJournalCorruption`). So each legacy row is rewritten ONCE at
        construction: re-serialized with ``available_at = observed_at`` (the conservative no-lookahead
        backfill the deserializer applies) and its digest recomputed, so the round-trip stays
        byte-stable and the integrity guard passes. The ``available_at IS NULL`` guard makes it a no-op
        on a clean / already-migrated db (idempotent); the whole rewrite is one BEGIN IMMEDIATE
        transaction so a crash mid-migration re-runs it wholesale rather than stranding half the rows.
        """
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(manage_decisions)"
            ).fetchall()
        }
        if "available_at" not in columns:
            connection.execute(
                "ALTER TABLE manage_decisions ADD COLUMN available_at TEXT"
            )
        connection.execute("BEGIN IMMEDIATE")
        try:
            legacy = connection.execute(
                "SELECT decision_id, record_json FROM manage_decisions "
                "WHERE available_at IS NULL"
            ).fetchall()
            for row in legacy:
                # Tolerant deserialize backfills available_at = observed_at for a legacy payload.
                record = deserialize_decision_record(row["record_json"])
                connection.execute(
                    "UPDATE manage_decisions "
                    "SET record_json = ?, payload_digest = ?, available_at = ? "
                    "WHERE decision_id = ?",
                    (
                        serialize_decision_record(record),
                        decision_record_digest(record),
                        record.available_at.isoformat(),
                        row["decision_id"],
                    ),
                )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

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
                    decision_id, position_id, observed_at, available_at,
                    payload_digest, record_json, seq
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.decision_id,
                    record.position_id,
                    record.observed_at.isoformat(),
                    record.available_at.isoformat(),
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
        """Reconstruct a single recorded decision by id (digest cross-checked), or ``None``."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT record_json, payload_digest FROM manage_decisions WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_record(row)

    def records(self) -> Tuple[ManageDecisionRecord, ...]:
        """Return every recorded decision in durable append order (oldest first, digest-checked)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json, payload_digest FROM manage_decisions ORDER BY seq, decision_id"
            ).fetchall()
        return tuple(self._row_to_record(row) for row in rows)

    def records_for_position(self, position_id: str) -> Tuple[ManageDecisionRecord, ...]:
        """Return one position's recorded decisions in durable append order (M9-c replay input)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT record_json, payload_digest FROM manage_decisions "
                "WHERE position_id = ? ORDER BY seq, decision_id",
                (position_id,),
            ).fetchall()
        return tuple(self._row_to_record(row) for row in rows)


__all__ = [
    "DecisionJournalConflict",
    "DecisionJournalCorruption",
    "SqliteDecisionJournal",
]
