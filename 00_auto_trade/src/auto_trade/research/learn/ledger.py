"""Append-only reference event ledger with correction-chain integrity.

Two implementations of ONE contract (append idempotently, reject a conflicting id / source-sequence /
missing prior, expose the append-ordered events):

  * :class:`InMemoryEventLedger` — the pure in-process ledger the schema tests drive.
  * :class:`SqliteEventLedger` — the durable (WAL) runtime ledger the composition root assembles
    (M9-b). It is the 09 point-in-time evidence plane: entry / manage decisions and deny reasons are
    appended as :class:`~auto_trade.research.learn.events.EventEnvelope` rows, each carrying its own
    availability clock so a later replay can filter to ``available_at <= decision instant`` (no
    lookahead). For a MANAGE decision the event payload holds only a digest REFERENCE to the M9-a
    :class:`~auto_trade.position.journal.ManageDecisionRecord` (the content SSOT) plus routing labels —
    never a copy of the suppressed set / R coordinates / directive parameters (the dualization
    boundary).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Tuple

from auto_trade.research.learn.events import EventEnvelope, build_event


# Same subordinate-plane discipline as the decision journal: the 09 evidence ledger is a learning
# sink, never on the tick's critical path, so its connect timeout is short (fail-soft in ~1s under
# contention) and it lives on the dedicated ``learning_db`` (bootstrap) away from the effect store.
_CONNECT_TIMEOUT_SECONDS = 1.0


class EventConflict(RuntimeError):
    pass


def _prefix(value: str) -> str:
    """Validate a ``source_sequence`` namespace prefix (an empty one = a full-table scan)."""
    normalized = value.strip()
    if not normalized:
        raise ValueError("source sequence prefix must be non-empty")
    return normalized


def _reject_non_monotonic_correction(event: EventEnvelope, prior: EventEnvelope) -> None:
    """A correction (``prior_event_id`` set) may not carry an availability clock that runs
    behind the event it supersedes — time cannot go backwards along a correction chain, or a
    replay would surface the correction *before* the original was even observable (lookahead).
    Enforced identically by both ledger implementations (single shared predicate)."""
    if (
        event.observed_at < prior.observed_at
        or event.ingested_at < prior.ingested_at
        or event.available_at < prior.available_at
    ):
        raise EventConflict("correction event clock precedes superseded event")


class InMemoryEventLedger:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: list[EventEnvelope] = []
        self._by_id: dict[str, EventEnvelope] = {}
        self._by_source_sequence: dict[tuple[str, str], EventEnvelope] = {}

    def append(self, event: EventEnvelope) -> EventEnvelope:
        with self._lock:
            existing = self._by_id.get(event.event_id)
            if existing is not None:
                if existing != event:
                    raise EventConflict("event id payload conflict")
                return existing
            source_key = (event.source, event.source_sequence)
            source_event = self._by_source_sequence.get(source_key)
            if source_event is not None:
                raise EventConflict("source sequence payload conflict")
            if event.prior_event_id is not None:
                prior = self._by_id.get(event.prior_event_id)
                if prior is None:
                    raise EventConflict("superseded event does not exist")
                _reject_non_monotonic_correction(event, prior)
            self._events.append(event)
            self._by_id[event.event_id] = event
            self._by_source_sequence[source_key] = event
            return event

    def events(self) -> tuple[EventEnvelope, ...]:
        with self._lock:
            return tuple(self._events)

    def events_by_source_prefix(
        self, source: str, prefix: str
    ) -> tuple[EventEnvelope, ...]:
        """Events of ``source`` whose ``source_sequence`` starts with ``prefix`` (append order)."""
        prefix = _prefix(prefix)
        with self._lock:
            return tuple(
                event
                for event in self._events
                if event.source == source and event.source_sequence.startswith(prefix)
            )


# ── EventEnvelope codec (durable JSON, deterministic; reconstructs via build_event) ──


def _plain(value: object) -> object:
    """Convert a (possibly frozen) payload value into a json-serializable plain structure."""
    if isinstance(value, (Mapping, MappingProxyType)):
        return {str(key): _plain(nested) for key, nested in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(nested) for nested in value]
    return value


_REFERENCE_FIELDS = (
    "frame_id",
    "decision_id",
    "scenario_id",
    "thesis_id",
    "strategy_id",
    "position_id",
    "approval_id",
    "reservation_id",
    "client_order_id",
    "venue_order_id",
    "prior_event_id",
    "code_version",
    "policy_version",
    "model_version",
    "config_digest",
)


def serialize_event(event: EventEnvelope) -> str:
    """Serialize an envelope to the deterministic build_event input set (byte-stable round-trip)."""
    payload = {
        "event_type": event.event_type,
        "source": event.source,
        "source_sequence": event.source_sequence,
        "schema_version": event.schema_version,
        "payload": _plain(event.payload),
        "event_time": event.event_time.isoformat(),
        "observed_at": event.observed_at.isoformat(),
        "ingested_at": event.ingested_at.isoformat(),
        "available_at": event.available_at.isoformat(),
        "references": {name: getattr(event, name) for name in _REFERENCE_FIELDS},
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)


def deserialize_event(encoded: str) -> EventEnvelope:
    """Rebuild an envelope from :func:`serialize_event` via ``build_event`` (recomputes id/digest).

    Reconstructing through the canonical constructor re-freezes the payload and RECOMPUTES the
    deterministic ``event_id`` / ``payload_digest`` from the stored inputs — so a corrupted row can
    never masquerade as a valid event (the caller asserts the recomputed id matches the stored PK).
    """
    payload = json.loads(encoded)
    references = payload["references"]
    return build_event(
        event_type=payload["event_type"],
        source=payload["source"],
        source_sequence=payload["source_sequence"],
        payload=payload["payload"],
        event_time=datetime.fromisoformat(payload["event_time"]),
        observed_at=datetime.fromisoformat(payload["observed_at"]),
        ingested_at=datetime.fromisoformat(payload["ingested_at"]),
        available_at=datetime.fromisoformat(payload["available_at"]),
        schema_version=payload["schema_version"],
        **{name: references.get(name) for name in _REFERENCE_FIELDS},
    )


class SqliteEventLedger:
    """Durable (WAL) append-only event ledger — the InMemory contract with sqlite persistence."""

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
                CREATE TABLE IF NOT EXISTS evidence_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL,
                    source_sequence TEXT NOT NULL,
                    prior_event_id TEXT,
                    event_json TEXT NOT NULL,
                    UNIQUE (source, source_sequence)
                );
                """
            )

    def append(self, event: EventEnvelope) -> EventEnvelope:
        """Append one event (idempotent on ``event_id``; contract-identical to InMemory).

        Raises :class:`EventConflict` on: the same ``event_id`` carrying different content, the same
        ``(source, source_sequence)`` bound to a different event, or a ``prior_event_id`` that is not
        yet stored (the correction chain must reference an existing event).
        """
        encoded = serialize_event(event)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT event_json FROM evidence_events WHERE event_id = ?",
                (event.event_id,),
            ).fetchone()
            if existing is not None:
                if existing["event_json"] != encoded:
                    raise EventConflict("event id payload conflict")
                connection.execute("COMMIT")
                return event
            source_clash = connection.execute(
                "SELECT event_id FROM evidence_events "
                "WHERE source = ? AND source_sequence = ?",
                (event.source, event.source_sequence),
            ).fetchone()
            if source_clash is not None:
                raise EventConflict("source sequence payload conflict")
            if event.prior_event_id is not None:
                prior_row = connection.execute(
                    "SELECT event_json FROM evidence_events WHERE event_id = ?",
                    (event.prior_event_id,),
                ).fetchone()
                if prior_row is None:
                    raise EventConflict("superseded event does not exist")
                _reject_non_monotonic_correction(
                    event, deserialize_event(prior_row["event_json"])
                )
            connection.execute(
                """
                INSERT INTO evidence_events (
                    event_id, source, source_sequence, prior_event_id, event_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.source,
                    event.source_sequence,
                    event.prior_event_id,
                    encoded,
                ),
            )
            connection.execute("COMMIT")
            return event
        except Exception:
            # Only roll back a transaction that actually began. When ``BEGIN IMMEDIATE`` itself
            # failed (SQLITE_BUSY — another writer held the lock past ``timeout``), no transaction
            # is active, and an unconditional ROLLBACK raises "cannot rollback - no transaction is
            # active", masking the real "database is locked" cause the caller needs to see.
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def events(self) -> Tuple[EventEnvelope, ...]:
        """Return every appended event in durable append order (oldest first)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT event_id, event_json FROM evidence_events ORDER BY seq"
            ).fetchall()
        return self._rebuild(rows)

    def events_by_source_prefix(
        self, source: str, prefix: str
    ) -> Tuple[EventEnvelope, ...]:
        """Events of ``source`` whose ``source_sequence`` starts with ``prefix`` (append order).

        A narrow, INDEXED read (the P2-KX kill-counterfactual join's access path): the half-open
        range ``[prefix, prefix+\\uffff)`` on the ``UNIQUE (source, source_sequence)`` index selects
        one namespace without a LIKE scan, so the join never deserializes the whole ledger (26k rows
        live-measured 2026-07-26) to find a handful of kill events. An empty prefix is rejected —
        that would be the full scan this read exists to avoid.
        """
        prefix = _prefix(prefix)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT event_id, event_json FROM evidence_events "
                "WHERE source = ? AND source_sequence >= ? AND source_sequence < ? "
                "ORDER BY seq",
                (source, prefix, prefix + "￿"),
            ).fetchall()
        return self._rebuild(rows)

    @staticmethod
    def _rebuild(rows) -> Tuple[EventEnvelope, ...]:
        rebuilt: list[EventEnvelope] = []
        for row in rows:
            event = deserialize_event(row["event_json"])
            if event.event_id != row["event_id"]:
                raise EventConflict(
                    f"stored event {row['event_id']} does not match its recomputed identity"
                )
            rebuilt.append(event)
        return tuple(rebuilt)


__all__ = [
    "EventConflict",
    "InMemoryEventLedger",
    "SqliteEventLedger",
    "deserialize_event",
    "serialize_event",
]
