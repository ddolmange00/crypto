"""Atomic in-process approval consumption core.

The durable store in X3 will implement the same transition contract. This
implementation exists to pin identity and concurrency semantics first.
"""

from __future__ import annotations

import threading
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from auto_trade.execute.models import ApprovedOrder


class ApprovalConflict(RuntimeError):
    pass


class ApprovalState(str, Enum):
    READY = "ready"
    SUBMITTING = "submitting"
    DENIED = "denied"
    UNKNOWN_RECONCILE = "unknown_reconcile"
    TERMINAL = "terminal"


@dataclass(frozen=True)
class ApprovalContext:
    now: datetime
    portfolio_version: int
    reservation_version: int
    bracket_version: str
    health_version: str
    kill_epoch: int
    kill_entries: bool

    def __post_init__(self) -> None:
        if self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")


@dataclass(frozen=True)
class ConsumptionOutcome:
    acquired: bool
    state: ApprovalState
    reason: str


@dataclass
class _Record:
    payload_digest: str
    client_order_id: str
    state: ApprovalState = ApprovalState.READY
    reason: str = "ready"


class InMemoryApprovalLedger:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_approval: dict[str, _Record] = {}
        self._by_client: dict[str, str] = {}

    def prepare(self, order: ApprovedOrder) -> None:
        with self._lock:
            existing = self._by_approval.get(order.approval_id)
            if existing is not None:
                if existing.payload_digest != order.payload_digest:
                    raise ApprovalConflict("approval payload conflict")
                return
            owner = self._by_client.get(order.client_order_id)
            if owner is not None and owner != order.payload_digest:
                raise ApprovalConflict("client order payload conflict")
            self._by_approval[order.approval_id] = _Record(
                payload_digest=order.payload_digest,
                client_order_id=order.client_order_id,
            )
            self._by_client[order.client_order_id] = order.payload_digest

    def consume_once(
        self, order: ApprovedOrder, context: ApprovalContext
    ) -> ConsumptionOutcome:
        with self._lock:
            record = self._by_approval.get(order.approval_id)
            if record is None:
                raise ApprovalConflict("approval was not prepared")
            if record.payload_digest != order.payload_digest:
                raise ApprovalConflict("approval payload conflict")
            if record.state is not ApprovalState.READY:
                return ConsumptionOutcome(False, record.state, "already_consumed")

            reason = self._denial_reason(order, context)
            if reason is not None:
                record.state = ApprovalState.DENIED
                record.reason = reason
                return ConsumptionOutcome(False, record.state, reason)
            record.state = ApprovalState.SUBMITTING
            record.reason = "acquired"
            return ConsumptionOutcome(True, record.state, record.reason)

    @staticmethod
    def _denial_reason(order: ApprovedOrder, context: ApprovalContext) -> str | None:
        if context.now > order.expires_at:
            return "approval_expired"
        if context.kill_entries:
            return "kill_entries"
        if context.kill_epoch != order.kill_epoch:
            return "kill_epoch_changed"
        if context.portfolio_version != order.portfolio_version:
            return "portfolio_version_changed"
        if context.reservation_version != order.reservation_version:
            return "reservation_version_changed"
        if context.bracket_version != order.bracket_version:
            return "bracket_version_changed"
        if context.health_version != order.health_version:
            return "health_version_changed"
        return None


class SqliteApprovalLedger:
    """Durable one-row CAS ledger for pre-submit authority consumption."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS approval_effects (
                    approval_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL UNIQUE,
                    payload_digest TEXT NOT NULL,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL
                )
                """
            )

    def prepare(self, order: ApprovedOrder) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM approval_effects WHERE approval_id = ? OR client_order_id = ?",
                (order.approval_id, order.client_order_id),
            ).fetchone()
            if row is not None:
                if (
                    row["approval_id"] != order.approval_id
                    or row["client_order_id"] != order.client_order_id
                    or row["payload_digest"] != order.payload_digest
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                connection.execute("COMMIT")
                return
            connection.execute(
                """
                INSERT INTO approval_effects
                    (approval_id, client_order_id, payload_digest, state, reason)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    ApprovalState.READY.value,
                    "ready",
                ),
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def consume_once(
        self, order: ApprovedOrder, context: ApprovalContext
    ) -> ConsumptionOutcome:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM approval_effects WHERE approval_id = ?",
                (order.approval_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("approval was not prepared")
            if (
                row["payload_digest"] != order.payload_digest
                or row["client_order_id"] != order.client_order_id
            ):
                raise ApprovalConflict("approval payload conflict")
            state = ApprovalState(row["state"])
            if state is not ApprovalState.READY:
                connection.execute("COMMIT")
                return ConsumptionOutcome(False, state, "already_consumed")

            reason = InMemoryApprovalLedger._denial_reason(order, context)
            next_state = ApprovalState.DENIED if reason else ApprovalState.SUBMITTING
            next_reason = reason or "acquired"
            updated = connection.execute(
                """
                UPDATE approval_effects SET state = ?, reason = ?
                WHERE approval_id = ? AND state = ?
                """,
                (
                    next_state.value,
                    next_reason,
                    order.approval_id,
                    ApprovalState.READY.value,
                ),
            ).rowcount
            if updated != 1:
                raise RuntimeError("approval CAS did not update exactly one row")
            connection.execute("COMMIT")
            return ConsumptionOutcome(reason is None, next_state, next_reason)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()


__all__ = [
    "ApprovalConflict",
    "ApprovalContext",
    "ApprovalState",
    "ConsumptionOutcome",
    "InMemoryApprovalLedger",
    "SqliteApprovalLedger",
]
