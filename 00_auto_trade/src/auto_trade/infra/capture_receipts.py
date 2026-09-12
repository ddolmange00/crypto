"""Source-WAL capture receipts shared by evidence and execution stores.

The receipt row is written on the caller's already-open source transaction.  It is therefore proof
that the source evidence and its accounting marker committed (or rolled back) together.  The
learning-plane manifest imports these primitives; execution infrastructure never imports learning.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple


CAPTURE_RECEIPT_SCHEMA_VERSION = 1


class CaptureReceiptConflict(RuntimeError):
    """One receipt identity was presented with different semantic content."""


class CapturePlane(str, Enum):
    SCAN_DISPOSITION = "scan_disposition"
    MANAGE_DECISION = "manage_decision"
    RISK_DECISION = "risk_decision"
    EFFECT = "effect"
    FILL = "fill"
    FUNDING_SETTLEMENT = "funding_settlement"
    CASH_PATH = "cash_path"
    EXIT_REVIEW = "exit_review"
    OUTCOME = "outcome"
    COUNTERFACTUAL_OUTCOME = "counterfactual_outcome"


def _text(value: str, name: str) -> str:
    result = str(value).strip()
    if not result:
        raise ValueError(f"{name} must be non-empty")
    return result


def _aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    if not math.isfinite(value.timestamp()):
        raise ValueError(f"{name} must be finite")


def _count(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int")
    return value


def _canonical_json(value: object) -> str:
    def normalize(item: object) -> object:
        if isinstance(item, datetime):
            return item.isoformat()
        if isinstance(item, Enum):
            return item.value
        if isinstance(item, dict):
            return {str(key): normalize(nested) for key, nested in item.items()}
        if isinstance(item, (list, tuple)):
            return [normalize(nested) for nested in item]
        return item

    return json.dumps(
        normalize(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CaptureReceiptIntent:
    """Minimal expectation binding safe for an infra source store to consume."""

    attempt_id: str
    plane: CapturePlane
    source_store: str
    scope_key: str
    expected: int
    expectation_digest: str

    def __post_init__(self) -> None:
        for name in ("attempt_id", "source_store", "scope_key", "expectation_digest"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not isinstance(self.plane, CapturePlane):
            raise ValueError("plane must be CapturePlane")
        if _count(self.expected, "expected") < 1:
            raise ValueError("expected must be positive")


@dataclass(frozen=True)
class CaptureReceipt:
    attempt_id: str
    plane: CapturePlane
    source_store: str
    source_key: str
    source_digest: str
    expectation_digest: str
    written: int
    duplicate: int
    conflict: int
    error: int
    committed_at: datetime
    source_available_at: Optional[datetime] = None
    schema_version: int = CAPTURE_RECEIPT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "attempt_id",
            "source_store",
            "source_key",
            "source_digest",
            "expectation_digest",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not isinstance(self.plane, CapturePlane):
            raise ValueError("plane must be CapturePlane")
        for name in ("written", "duplicate", "conflict", "error"):
            _count(getattr(self, name), name)
        _aware(self.committed_at, "committed_at")
        if self.source_available_at is not None:
            _aware(self.source_available_at, "source_available_at")
            if self.committed_at < self.source_available_at:
                raise ValueError("committed_at cannot precede source_available_at")
        if self.schema_version != CAPTURE_RECEIPT_SCHEMA_VERSION:
            raise ValueError("unsupported capture receipt schema_version")

    @property
    def accounted(self) -> int:
        return self.written + self.duplicate + self.conflict + self.error

    @property
    def payload_json(self) -> str:
        return _canonical_json(asdict(self))

    @property
    def semantic_json(self) -> str:
        payload = asdict(self)
        payload.pop("committed_at")
        return _canonical_json(payload)

    @property
    def semantic_digest(self) -> str:
        return _digest(self.semantic_json)


def install_capture_receipt_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS capture_receipts (
            attempt_id TEXT PRIMARY KEY,
            plane TEXT NOT NULL,
            source_store TEXT NOT NULL,
            source_key TEXT NOT NULL,
            source_digest TEXT NOT NULL,
            expectation_digest TEXT NOT NULL,
            written INTEGER NOT NULL,
            duplicate_count INTEGER NOT NULL,
            conflict_count INTEGER NOT NULL,
            error_count INTEGER NOT NULL,
            committed_at REAL NOT NULL,
            source_available_at REAL,
            schema_version INTEGER NOT NULL,
            receipt_json TEXT NOT NULL,
            receipt_digest TEXT NOT NULL
        )
        """
    )


def record_capture_receipt(
    connection: sqlite3.Connection, receipt: CaptureReceipt
) -> bool:
    """Write a receipt inside the caller's active source transaction."""

    if not connection.in_transaction:
        raise RuntimeError("capture receipt requires an active source transaction")
    existing = connection.execute(
        "SELECT receipt_digest FROM capture_receipts WHERE attempt_id = ?",
        (receipt.attempt_id,),
    ).fetchone()
    if existing is not None:
        if existing[0] == receipt.semantic_digest:
            return False
        raise CaptureReceiptConflict(
            f"capture receipt divergence for {receipt.attempt_id}"
        )
    connection.execute(
        """
        INSERT INTO capture_receipts (
            attempt_id, plane, source_store, source_key, source_digest, expectation_digest,
            written, duplicate_count, conflict_count, error_count, committed_at,
            source_available_at, schema_version, receipt_json, receipt_digest
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            receipt.attempt_id,
            receipt.plane.value,
            receipt.source_store,
            receipt.source_key,
            receipt.source_digest,
            receipt.expectation_digest,
            receipt.written,
            receipt.duplicate,
            receipt.conflict,
            receipt.error,
            receipt.committed_at.timestamp(),
            None
            if receipt.source_available_at is None
            else receipt.source_available_at.timestamp(),
            receipt.schema_version,
            receipt.payload_json,
            receipt.semantic_digest,
        ),
    )
    return True


def _receipt_from_json(payload: str) -> CaptureReceipt:
    value = json.loads(payload)
    return CaptureReceipt(
        attempt_id=value["attempt_id"],
        plane=CapturePlane(value["plane"]),
        source_store=value["source_store"],
        source_key=value["source_key"],
        source_digest=value["source_digest"],
        expectation_digest=value["expectation_digest"],
        written=int(value["written"]),
        duplicate=int(value["duplicate"]),
        conflict=int(value["conflict"]),
        error=int(value["error"]),
        committed_at=datetime.fromisoformat(value["committed_at"]),
        source_available_at=None
        if value["source_available_at"] is None
        else datetime.fromisoformat(value["source_available_at"]),
        schema_version=int(value["schema_version"]),
    )


def _receipt_from_row(row: sqlite3.Row) -> CaptureReceipt:
    receipt = _receipt_from_json(row["receipt_json"])
    if receipt.semantic_digest != row["receipt_digest"]:
        raise CaptureReceiptConflict(
            f"source capture receipt digest mismatch for {receipt.attempt_id}"
        )
    expected_columns = (
        receipt.attempt_id,
        receipt.plane.value,
        receipt.source_store,
        receipt.source_key,
        receipt.source_digest,
        receipt.expectation_digest,
        receipt.written,
        receipt.duplicate,
        receipt.conflict,
        receipt.error,
        receipt.committed_at.timestamp(),
        None
        if receipt.source_available_at is None
        else receipt.source_available_at.timestamp(),
        receipt.schema_version,
    )
    actual_columns = tuple(
        row[name]
        for name in (
            "attempt_id",
            "plane",
            "source_store",
            "source_key",
            "source_digest",
            "expectation_digest",
            "written",
            "duplicate_count",
            "conflict_count",
            "error_count",
            "committed_at",
            "source_available_at",
            "schema_version",
        )
    )
    if expected_columns != actual_columns:
        raise CaptureReceiptConflict(
            f"source capture receipt column mismatch for {receipt.attempt_id}"
        )
    return receipt


def read_capture_receipt_in_transaction(
    connection: sqlite3.Connection, attempt_id: str,
) -> Optional[CaptureReceipt]:
    row = connection.execute(
        "SELECT rowid, * FROM capture_receipts WHERE attempt_id = ?",
        (_text(attempt_id, "attempt_id"),),
    ).fetchone()
    return None if row is None else _receipt_from_row(row)


def read_capture_receipt(
    path: str | Path, attempt_id: str, *, connect_timeout: float = 5.0
) -> Optional[CaptureReceipt]:
    connection = sqlite3.connect(str(path), timeout=float(connect_timeout))
    connection.row_factory = sqlite3.Row
    try:
        return read_capture_receipt_in_transaction(connection, attempt_id)
    finally:
        connection.close()


def read_capture_receipts(
    path: str | Path, *, after_cursor: int = 0, limit: int = 1000, connect_timeout: float = 5.0
) -> Tuple[int, Tuple[CaptureReceipt, ...]]:
    """Read committed source receipts monotonically for restart reconciliation."""

    _count(after_cursor, "after_cursor")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive int")
    connection = sqlite3.connect(str(path), timeout=float(connect_timeout))
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            """SELECT rowid, * FROM capture_receipts
               WHERE rowid > ? ORDER BY rowid LIMIT ?""",
            (after_cursor, limit),
        ).fetchall()
    finally:
        connection.close()
    receipts = tuple(_receipt_from_row(row) for row in rows)
    cursor = after_cursor if not rows else int(rows[-1]["rowid"])
    return cursor, receipts


__all__ = [
    "CAPTURE_RECEIPT_SCHEMA_VERSION",
    "CapturePlane",
    "CaptureReceipt",
    "CaptureReceiptIntent",
    "CaptureReceiptConflict",
    "install_capture_receipt_schema",
    "read_capture_receipt",
    "read_capture_receipts",
    "record_capture_receipt",
]
