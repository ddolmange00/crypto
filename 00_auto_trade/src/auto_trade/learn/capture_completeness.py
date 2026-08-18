"""Durable expected-vs-written evidence capture accounting.

The manifest deliberately does not pretend that two SQLite WAL planes can commit atomically.
Instead a producer records an EXPECTATION first, while the source store records a receipt inside
the same transaction as the evidence row(s).  Reconciliation keeps every intermediate state
visible: pending expectation, source receipt without expectation, partial gap, conflict, or error.

This module is evidence-only.  Nothing here is imported by a decision, risk, or execution gate.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Iterable, Optional, Sequence, Tuple

from auto_trade.infra.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    CaptureReceiptIntent,
    CaptureReceiptConflict,
    install_capture_receipt_schema,
    read_capture_receipt,
    read_capture_receipts,
    record_capture_receipt,
)
from auto_trade.infra.sqlite_conn import SqliteConnectionPool


_SCHEMA_VERSION = 1


CaptureCompletenessConflict = CaptureReceiptConflict


class CaptureStatus(str, Enum):
    PENDING = "pending"
    COMPLETE = "complete"
    GAP = "gap"
    ERROR = "error"
    CONFLICT = "conflict"
    ORPHAN_RECEIPT = "orphan_receipt"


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
class CaptureExpectation:
    attempt_id: str
    runtime_id: str
    worker: str
    worker_sequence: int
    tick_id: str
    plane: CapturePlane
    source_store: str
    scope_key: str
    expected: int
    expected_digest: str
    opened_at: datetime
    settle_after: datetime
    schema_version: int = _SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in (
            "attempt_id",
            "runtime_id",
            "worker",
            "tick_id",
            "source_store",
            "scope_key",
            "expected_digest",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if not isinstance(self.plane, CapturePlane):
            raise ValueError("plane must be CapturePlane")
        _count(self.worker_sequence, "worker_sequence")
        _count(self.expected, "expected")
        if self.expected < 1:
            raise ValueError("expected must be positive")
        _aware(self.opened_at, "opened_at")
        _aware(self.settle_after, "settle_after")
        if self.settle_after < self.opened_at:
            raise ValueError("settle_after cannot precede opened_at")
        if self.schema_version != _SCHEMA_VERSION:
            raise ValueError("unsupported capture expectation schema_version")

    @property
    def payload_json(self) -> str:
        return _canonical_json(asdict(self))

    @property
    def payload_digest(self) -> str:
        return _digest(self.payload_json)

    @property
    def receipt_intent(self) -> CaptureReceiptIntent:
        return CaptureReceiptIntent(
            attempt_id=self.attempt_id,
            plane=self.plane,
            source_store=self.source_store,
            scope_key=self.scope_key,
            expected=self.expected,
            expectation_digest=self.expected_digest,
        )


@dataclass(frozen=True)
class CaptureResult:
    attempt_id: str
    status: CaptureStatus
    expected: int
    written: int
    duplicate: int
    conflict: int
    error: int
    accounted: int
    missing: int
    expectation: Optional[CaptureExpectation]
    receipt: Optional[CaptureReceipt]


@dataclass(frozen=True)
class CaptureGapInterval:
    runtime_id: str
    worker: str
    plane: CapturePlane
    source_store: str
    first_sequence: int
    last_sequence: int
    first_opened_at: datetime
    last_opened_at: datetime
    missing: int
    attempt_ids: Tuple[str, ...]


class CaptureCoordinator:
    """Small producer-side helper for expectation-first capture attempts.

    A coordinator is scoped to one runtime and worker.  Sequence allocation is monotone inside the
    process and resumes from the manifest if the same runtime identity is deliberately reused.
    Source-store receipt writes still happen in the source transaction; this helper only owns the
    expectation and reconciliation copies.
    """

    def __init__(
        self,
        manifest: "SqliteCaptureCompletenessManifest",
        *,
        runtime_id: Optional[str] = None,
        worker: str,
    ) -> None:
        self._manifest = manifest
        self.runtime_id = _text(runtime_id or uuid.uuid4().hex, "runtime_id")
        self.worker = _text(worker, "worker")
        self._lock = threading.Lock()
        self._sequence = manifest.max_worker_sequence(self.runtime_id, self.worker)

    def begin(
        self,
        *,
        tick_id: str,
        plane: CapturePlane,
        source_store: str,
        scope_key: str,
        expected: int,
        expected_digest: str,
        opened_at: datetime,
        settle_after: datetime,
        worker_sequence: Optional[int] = None,
    ) -> CaptureExpectation:
        with self._lock:
            if worker_sequence is None:
                self._sequence += 1
                sequence = self._sequence
            else:
                sequence = _count(worker_sequence, "worker_sequence")
                self._sequence = max(self._sequence, sequence)
        identity = _canonical_json(
            {
                "runtime_id": self.runtime_id,
                "worker": self.worker,
                "worker_sequence": sequence,
                "tick_id": tick_id,
                "plane": plane,
                "source_store": source_store,
                "scope_key": scope_key,
                "expected_digest": expected_digest,
            }
        )
        expectation = CaptureExpectation(
            attempt_id=_digest(identity),
            runtime_id=self.runtime_id,
            worker=self.worker,
            worker_sequence=sequence,
            tick_id=tick_id,
            plane=plane,
            source_store=source_store,
            scope_key=scope_key,
            expected=expected,
            expected_digest=expected_digest,
            opened_at=opened_at,
            settle_after=settle_after,
        )
        self._manifest.expect(expectation)
        return expectation

    def reconcile(self, receipt: CaptureReceipt) -> bool:
        return self._manifest.reconcile(receipt)

    def fail(self, attempt_id: str, *, error_stage: str, recorded_at: datetime) -> bool:
        return self._manifest.fail(
            attempt_id, error_stage=error_stage, recorded_at=recorded_at
        )


class SqliteCaptureCompletenessManifest:
    """Append-only expectation and reconciled-receipt ledger."""

    def __init__(
        self,
        path: str | Path,
        *,
        connect_timeout: float = 5.0,
        knowledge_clock=None,
    ) -> None:
        self._path = str(path)
        self._connect_timeout = float(connect_timeout)
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._pool = SqliteConnectionPool(
            self._path, timeout=self._connect_timeout, name="capture_completeness"
        )
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this store opened (teardown; safe to repeat)."""

        self._pool.close()

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS capture_expectations (
                    attempt_id TEXT PRIMARY KEY,
                    runtime_id TEXT NOT NULL,
                    worker TEXT NOT NULL,
                    worker_sequence INTEGER NOT NULL,
                    tick_id TEXT NOT NULL,
                    plane TEXT NOT NULL,
                    source_store TEXT NOT NULL,
                    scope_key TEXT NOT NULL,
                    expected_count INTEGER NOT NULL,
                    expected_digest TEXT NOT NULL,
                    opened_at REAL NOT NULL,
                    expectation_committed_at REAL,
                    expectation_visible_at REAL,
                    settle_after REAL NOT NULL,
                    schema_version INTEGER NOT NULL,
                    expectation_json TEXT NOT NULL,
                    expectation_digest TEXT NOT NULL,
                    UNIQUE(
                        runtime_id, worker, plane, source_store, worker_sequence, scope_key
                    )
                );
                CREATE TABLE IF NOT EXISTS reconciled_capture_receipts (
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
                    ,reconciled_at REAL
                    ,reconciliation_visible_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_capture_expectations_worker
                    ON capture_expectations(
                        runtime_id, worker, plane, source_store, worker_sequence
                    );
                CREATE TABLE IF NOT EXISTS capture_terminal_errors (
                    attempt_id TEXT PRIMARY KEY,
                    error_stage TEXT NOT NULL,
                    recorded_at REAL NOT NULL,
                    error_digest TEXT NOT NULL
                    ,visible_at REAL
                );
                CREATE TABLE IF NOT EXISTS capture_source_cursors (
                    source_store TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL,
                    last_rowid INTEGER NOT NULL
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(capture_expectations)")
            }
            if "expectation_committed_at" not in columns:
                connection.execute(
                    "ALTER TABLE capture_expectations ADD COLUMN expectation_committed_at REAL"
                )
            if "expectation_visible_at" not in columns:
                connection.execute(
                    "ALTER TABLE capture_expectations ADD COLUMN expectation_visible_at REAL"
                )
            receipt_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(reconciled_capture_receipts)"
                )
            }
            if "reconciled_at" not in receipt_columns:
                connection.execute(
                    "ALTER TABLE reconciled_capture_receipts ADD COLUMN reconciled_at REAL"
                )
            if "reconciliation_visible_at" not in receipt_columns:
                connection.execute(
                    "ALTER TABLE reconciled_capture_receipts "
                    "ADD COLUMN reconciliation_visible_at REAL"
                )
            error_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(capture_terminal_errors)")
            }
            if "visible_at" not in error_columns:
                connection.execute(
                    "ALTER TABLE capture_terminal_errors ADD COLUMN visible_at REAL"
                )
            # 2026-08-18 실사고: ``_seal_visibility`` 의 UPDATE 3개는 ``visible_at IS NULL``
            # 만 만지는데 그 술어에 인덱스가 없어 **호출마다 전 테이블 풀스캔**이었다.
            # 5년 리플레이에서 테이블이 수백만 행으로 자라며 봉인 비용이 선형 증가 →
            # 런이 이차적으로 느려지다 사실상 정지(87f/8af 런 41~89분 무기록 실측,
            # py-spy 스택 8표본 중 4개가 _seal_visibility). 부분 인덱스는 미봉인 행만
            # 담으므로(정상 상태 = 거의 빈 인덱스) 쓰기 비용도 무시 가능하다.
            # additive·idempotent DDL — 질의 결과·run_id·report 바이트 불변(성능 전용,
            # 캠페인 코드 동결의 채점-동질성 예외 사유). 라이브 manage 틱의 동일 스캔도
            # 함께 해소된다.
            connection.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_capture_expectations_unsealed
                    ON capture_expectations(expectation_committed_at)
                    WHERE expectation_visible_at IS NULL;
                CREATE INDEX IF NOT EXISTS idx_reconciled_receipts_unsealed
                    ON reconciled_capture_receipts(reconciled_at)
                    WHERE reconciliation_visible_at IS NULL;
                CREATE INDEX IF NOT EXISTS idx_capture_terminal_errors_unsealed
                    ON capture_terminal_errors(recorded_at)
                    WHERE visible_at IS NULL;
                """
            )
        finally:
            connection.close()

    def _seal_visibility(self) -> None:
        visible_at = self._knowledge_clock()
        _aware(visible_at, "knowledge_clock")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cut = visible_at.timestamp()
            connection.execute(
                "UPDATE capture_expectations SET expectation_visible_at = "
                "MAX(?, expectation_committed_at) "
                "WHERE expectation_visible_at IS NULL AND expectation_committed_at IS NOT NULL",
                (cut,),
            )
            connection.execute(
                "UPDATE reconciled_capture_receipts SET reconciliation_visible_at = "
                "MAX(?, reconciled_at, committed_at) "
                "WHERE reconciliation_visible_at IS NULL AND reconciled_at IS NOT NULL",
                (cut,),
            )
            connection.execute(
                "UPDATE capture_terminal_errors SET visible_at = MAX(?, recorded_at) "
                "WHERE visible_at IS NULL",
                (cut,),
            )
            connection.execute("COMMIT")

    def expect(
        self,
        expectation: CaptureExpectation,
        *,
        committed_at: Optional[datetime] = None,
    ) -> bool:
        # Default to the INJECTED clock, not the wall clock: this store already takes a
        # ``knowledge_clock`` and stamps ``visible_at`` from it, so a hardcoded wall clock here would
        # put the commit stamp on a different timeline than the visibility stamp — which is exactly
        # what stranded effect_store's transitions outside every replay cut (2026-08-10). Floored at
        # ``opened_at`` for the same reason the effect store floors its own stamps: the injected clock
        # is exchange-corrected (or virtual) and can read fractionally before the attempt it is
        # recording, which would trip the causality check below on skew alone.
        committed_at = committed_at or max(
            self._knowledge_clock(), expectation.opened_at
        )
        _aware(committed_at, "committed_at")
        if committed_at < expectation.opened_at:
            raise ValueError("expectation commit cannot precede opened_at")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT expectation_digest FROM capture_expectations WHERE attempt_id = ?",
                (expectation.attempt_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != expectation.payload_digest:
                    raise CaptureCompletenessConflict(
                        f"capture expectation divergence for {expectation.attempt_id}"
                    )
                connection.execute("COMMIT")
                return False
            try:
                connection.execute(
                    """
                    INSERT INTO capture_expectations (
                        attempt_id, runtime_id, worker, worker_sequence, tick_id, plane,
                        source_store, scope_key, expected_count, expected_digest, opened_at,
                        expectation_committed_at, settle_after, schema_version,
                        expectation_json, expectation_digest
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        expectation.attempt_id,
                        expectation.runtime_id,
                        expectation.worker,
                        expectation.worker_sequence,
                        expectation.tick_id,
                        expectation.plane.value,
                        expectation.source_store,
                        expectation.scope_key,
                        expectation.expected,
                        expectation.expected_digest,
                        expectation.opened_at.timestamp(),
                        committed_at.timestamp(),
                        expectation.settle_after.timestamp(),
                        expectation.schema_version,
                        expectation.payload_json,
                        expectation.payload_digest,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise CaptureCompletenessConflict(
                    "worker capture sequence was reused by a different attempt"
                ) from exc
            connection.execute("COMMIT")
            self._seal_visibility()
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def max_worker_sequence(self, runtime_id: str, worker: str) -> int:
        connection = self._connect()
        try:
            row = connection.execute(
                """SELECT COALESCE(MAX(worker_sequence), 0) FROM capture_expectations
                   WHERE runtime_id = ? AND worker = ?""",
                (_text(runtime_id, "runtime_id"), _text(worker, "worker")),
            ).fetchone()
            return int(row[0])
        finally:
            connection.close()

    def reconcile(
        self, receipt: CaptureReceipt, *, reconciled_at: Optional[datetime] = None
    ) -> bool:
        # Immediate same-process reconciliation is known no earlier than the source commit. Restart
        # import passes its actual publication clock so a late import cannot appear in an older cut.
        # The receipt clock is assigned inside the source transaction and therefore cannot prove
        # physical COMMIT visibility.  Reconciliation runs only after that source call returned;
        # its own wall clock is the earliest defensible cross-WAL publication time.
        # Floored at the source commit. The receipt's ``committed_at`` is stamped by ANOTHER store's
        # clock, and even with both on the injected clock a measured exchange offset can put this
        # store's read of it fractionally earlier — which would trip the invariant below purely from
        # clock skew rather than from an actual out-of-order reconcile (2026-08-10).
        reconciled_at = reconciled_at or max(
            self._knowledge_clock(), receipt.committed_at
        )
        _aware(reconciled_at, "reconciled_at")
        if reconciled_at < receipt.committed_at:
            raise ValueError("reconciled_at cannot precede source commit")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT receipt_digest FROM reconciled_capture_receipts WHERE attempt_id = ?",
                (receipt.attempt_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != receipt.semantic_digest:
                    raise CaptureCompletenessConflict(
                        f"reconciled capture divergence for {receipt.attempt_id}"
                    )
                connection.execute("COMMIT")
                return False
            connection.execute(
                """
                INSERT INTO reconciled_capture_receipts (
                    attempt_id, plane, source_store, source_key, source_digest,
                    expectation_digest, written,
                    duplicate_count, conflict_count, error_count, committed_at,
                    source_available_at, schema_version, receipt_json, receipt_digest,
                    reconciled_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    reconciled_at.timestamp(),
                ),
            )
            connection.execute("COMMIT")
            self._seal_visibility()
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def fail(self, attempt_id: str, *, error_stage: str, recorded_at: datetime) -> bool:
        """Close an expected unit that intentionally had no source transaction."""

        attempt_id = _text(attempt_id, "attempt_id")
        error_stage = _text(error_stage, "error_stage")
        _aware(recorded_at, "recorded_at")
        error_digest = _digest(
            _canonical_json(
                {"attempt_id": attempt_id, "error_stage": error_stage}
            )
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            expectation_row = connection.execute(
                "SELECT opened_at FROM capture_expectations WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if expectation_row is None:
                raise CaptureCompletenessConflict(
                    f"terminal capture error has no expectation for {attempt_id}"
                )
            if recorded_at.timestamp() < float(expectation_row["opened_at"]):
                raise ValueError("terminal capture error cannot precede its expectation")
            existing = connection.execute(
                "SELECT error_digest FROM capture_terminal_errors WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != error_digest:
                    raise CaptureCompletenessConflict(
                        f"capture terminal error divergence for {attempt_id}"
                    )
                connection.execute("COMMIT")
                return False
            connection.execute(
                """INSERT INTO capture_terminal_errors(
                       attempt_id, error_stage, recorded_at, error_digest
                   ) VALUES (?, ?, ?, ?)""",
                (attempt_id, error_stage, recorded_at.timestamp(), error_digest),
            )
            connection.execute("COMMIT")
            self._seal_visibility()
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reconcile_source(
        self, source_store: str, source_path: str | Path, *, limit: int = 1000
    ) -> int:
        """Import source-WAL receipts after a restart or a reconcile crash window."""

        source_store = _text(source_store, "source_store")
        normalized_path = str(Path(source_path).resolve())
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT source_path, last_rowid FROM capture_source_cursors WHERE source_store = ?",
                (source_store,),
            ).fetchone()
        finally:
            connection.close()
        if row is not None and row["source_path"] != normalized_path:
            raise CaptureCompletenessConflict(
                f"capture source path changed for {source_store}"
            )
        cursor = 0 if row is None else int(row["last_rowid"])
        total = 0
        while True:
            next_cursor, receipts = read_capture_receipts(
                normalized_path, after_cursor=cursor, limit=limit
            )
            for receipt in receipts:
                if receipt.source_store != source_store:
                    raise CaptureCompletenessConflict(
                        f"receipt source mismatch for {receipt.attempt_id}"
                    )
                self.reconcile(receipt, reconciled_at=self._knowledge_clock())
            total += len(receipts)
            if next_cursor == cursor:
                break
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """INSERT INTO capture_source_cursors(source_store, source_path, last_rowid)
                       VALUES (?, ?, ?)
                       ON CONFLICT(source_store) DO UPDATE SET last_rowid = excluded.last_rowid
                       WHERE capture_source_cursors.source_path = excluded.source_path
                         AND capture_source_cursors.last_rowid <= excluded.last_rowid""",
                    (source_store, normalized_path, next_cursor),
                )
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
            cursor = next_cursor
            if len(receipts) < limit:
                break
        return total

    def result(self, attempt_id: str, *, as_of: datetime) -> Optional[CaptureResult]:
        _aware(as_of, "as_of")
        self._seal_visibility()
        connection = self._connect()
        try:
            expectation_row = connection.execute(
                """SELECT * FROM capture_expectations
                   WHERE attempt_id = ? AND opened_at <= ?
                     AND expectation_committed_at IS NOT NULL
                     AND expectation_committed_at <= ?
                     AND expectation_visible_at IS NOT NULL
                     AND expectation_visible_at <= ?""",
                (attempt_id, as_of.timestamp(), as_of.timestamp(), as_of.timestamp()),
            ).fetchone()
            receipt_row = connection.execute(
                """SELECT * FROM reconciled_capture_receipts
                   WHERE attempt_id = ? AND committed_at <= ?
                     AND reconciled_at IS NOT NULL AND reconciled_at <= ?
                     AND reconciliation_visible_at IS NOT NULL
                     AND reconciliation_visible_at <= ?""",
                (attempt_id, as_of.timestamp(), as_of.timestamp(), as_of.timestamp()),
            ).fetchone()
            error_row = connection.execute(
                """SELECT error_stage, recorded_at, error_digest
                   FROM capture_terminal_errors
                   WHERE attempt_id = ? AND recorded_at <= ?
                     AND visible_at IS NOT NULL AND visible_at <= ?""",
                (attempt_id, as_of.timestamp(), as_of.timestamp()),
            ).fetchone()
        finally:
            connection.close()
        expectation = (
            None
            if expectation_row is None
            else _expectation_from_row(expectation_row)
        )
        receipt = None if receipt_row is None else _receipt_from_manifest_row(receipt_row)
        if expectation is None and receipt is None and error_row is None:
            return None
        if expectation is None:
            if receipt is None:
                return None
            assert receipt is not None
            return CaptureResult(
                attempt_id=attempt_id,
                status=CaptureStatus.ORPHAN_RECEIPT,
                expected=0,
                written=receipt.written,
                duplicate=receipt.duplicate,
                conflict=receipt.conflict,
                error=receipt.error,
                accounted=receipt.accounted,
                missing=0,
                expectation=None,
                receipt=receipt,
            )
        if error_row is not None:
            expected_error_digest = _digest(
                _canonical_json(
                    {"attempt_id": attempt_id, "error_stage": error_row["error_stage"]}
                )
            )
            if expected_error_digest != error_row["error_digest"]:
                raise CaptureCompletenessConflict(
                    f"capture terminal error digest mismatch for {attempt_id}"
                )
            return CaptureResult(
                attempt_id=attempt_id,
                status=CaptureStatus.ERROR,
                expected=expectation.expected,
                written=0 if receipt is None else receipt.written,
                duplicate=0 if receipt is None else receipt.duplicate,
                conflict=0 if receipt is None else receipt.conflict,
                error=expectation.expected if receipt is None else receipt.error,
                accounted=0 if receipt is None else receipt.accounted,
                missing=expectation.expected
                if receipt is None
                else max(0, expectation.expected - receipt.accounted),
                expectation=expectation,
                receipt=receipt,
            )
        if receipt is None:
            status = (
                CaptureStatus.PENDING
                if as_of < expectation.settle_after
                else CaptureStatus.GAP
            )
            return CaptureResult(
                attempt_id=attempt_id,
                status=status,
                expected=expectation.expected,
                written=0,
                duplicate=0,
                conflict=0,
                error=0,
                accounted=0,
                missing=expectation.expected,
                expectation=expectation,
                receipt=None,
            )
        mismatch = (
            receipt.plane is not expectation.plane
            or receipt.source_store != expectation.source_store
            or receipt.source_key != expectation.scope_key
            or receipt.expectation_digest != expectation.expected_digest
            or receipt.accounted > expectation.expected
        )
        missing = max(0, expectation.expected - receipt.accounted)
        if mismatch or receipt.conflict:
            status = CaptureStatus.CONFLICT
        elif receipt.error:
            status = CaptureStatus.ERROR
        elif missing:
            status = CaptureStatus.GAP
        else:
            status = CaptureStatus.COMPLETE
        return CaptureResult(
            attempt_id=attempt_id,
            status=status,
            expected=expectation.expected,
            written=receipt.written,
            duplicate=receipt.duplicate,
            conflict=receipt.conflict,
            error=receipt.error,
            accounted=receipt.accounted,
            missing=missing,
            expectation=expectation,
            receipt=receipt,
        )

    def results(
        self,
        *,
        as_of: datetime,
        runtime_id: Optional[str] = None,
        worker: Optional[str] = None,
        tick_id: Optional[str] = None,
    ) -> Tuple[CaptureResult, ...]:
        """Read all visible attempt results under optional producer identity filters."""

        _aware(as_of, "as_of")
        clauses = [
            "opened_at <= ?",
            "expectation_committed_at IS NOT NULL",
            "expectation_committed_at <= ?",
        ]
        params = [as_of.timestamp(), as_of.timestamp()]
        for column, value in (
            ("runtime_id", runtime_id),
            ("worker", worker),
            ("tick_id", tick_id),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(_text(value, column))
        connection = self._connect()
        try:
            attempt_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT attempt_id FROM capture_expectations WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY worker_sequence, scope_key",
                    tuple(params),
                ).fetchall()
            ]
        finally:
            connection.close()
        return tuple(
            result
            for result in (self.result(item, as_of=as_of) for item in attempt_ids)
            if result is not None
        )

    def gap_intervals(self, *, as_of: datetime) -> Tuple[CaptureGapInterval, ...]:
        _aware(as_of, "as_of")
        connection = self._connect()
        try:
            attempt_ids = [
                row[0]
                for row in connection.execute(
                    """
                    SELECT attempt_id FROM capture_expectations
                    ORDER BY runtime_id, worker, plane, source_store, worker_sequence
                    """
                ).fetchall()
            ]
        finally:
            connection.close()
        gaps = []
        for attempt_id in attempt_ids:
            result = self.result(attempt_id, as_of=as_of)
            if result is not None and result.missing > 0 and result.status is not CaptureStatus.PENDING:
                gaps.append(result)
        intervals = []
        current = None
        for result in gaps:
            expectation = result.expectation
            assert expectation is not None
            key = (
                expectation.runtime_id,
                expectation.worker,
                expectation.plane,
                expectation.source_store,
            )
            if (
                current is not None
                and current[0] == key
                and expectation.worker_sequence == current[2] + 1
            ):
                current[2] = expectation.worker_sequence
                current[4] = expectation.opened_at
                current[5] += result.missing
                current[6].append(expectation.attempt_id)
                continue
            if current is not None:
                intervals.append(_gap_from_accumulator(current))
            current = [
                key,
                expectation.worker_sequence,
                expectation.worker_sequence,
                expectation.opened_at,
                expectation.opened_at,
                result.missing,
                [expectation.attempt_id],
            ]
        if current is not None:
            intervals.append(_gap_from_accumulator(current))
        return tuple(intervals)


def _gap_from_accumulator(values: Sequence[object]) -> CaptureGapInterval:
    runtime_id, worker, plane, source_store = values[0]
    return CaptureGapInterval(
        runtime_id=runtime_id,
        worker=worker,
        plane=plane,
        source_store=source_store,
        first_sequence=int(values[1]),
        last_sequence=int(values[2]),
        first_opened_at=values[3],
        last_opened_at=values[4],
        missing=int(values[5]),
        attempt_ids=tuple(values[6]),
    )


def _expectation_from_json(payload: str) -> CaptureExpectation:
    value = json.loads(payload)
    return CaptureExpectation(
        attempt_id=value["attempt_id"],
        runtime_id=value["runtime_id"],
        worker=value["worker"],
        worker_sequence=int(value["worker_sequence"]),
        tick_id=value["tick_id"],
        plane=CapturePlane(value["plane"]),
        source_store=value["source_store"],
        scope_key=value["scope_key"],
        expected=int(value["expected"]),
        expected_digest=value["expected_digest"],
        opened_at=datetime.fromisoformat(value["opened_at"]),
        settle_after=datetime.fromisoformat(value["settle_after"]),
        schema_version=int(value["schema_version"]),
    )


def _expectation_from_row(row: sqlite3.Row) -> CaptureExpectation:
    expectation = _expectation_from_json(row["expectation_json"])
    if expectation.payload_digest != row["expectation_digest"]:
        raise CaptureCompletenessConflict(
            f"capture expectation digest mismatch for {expectation.attempt_id}"
        )
    expected_columns = (
        expectation.attempt_id,
        expectation.runtime_id,
        expectation.worker,
        expectation.worker_sequence,
        expectation.tick_id,
        expectation.plane.value,
        expectation.source_store,
        expectation.scope_key,
        expectation.expected,
        expectation.expected_digest,
        expectation.opened_at.timestamp(),
        expectation.settle_after.timestamp(),
        expectation.schema_version,
    )
    actual_columns = tuple(
        row[name]
        for name in (
            "attempt_id",
            "runtime_id",
            "worker",
            "worker_sequence",
            "tick_id",
            "plane",
            "source_store",
            "scope_key",
            "expected_count",
            "expected_digest",
            "opened_at",
            "settle_after",
            "schema_version",
        )
    )
    if expected_columns != actual_columns:
        raise CaptureCompletenessConflict(
            f"capture expectation column mismatch for {expectation.attempt_id}"
        )
    return expectation


def _receipt_from_manifest_row(row: sqlite3.Row) -> CaptureReceipt:
    receipt = _receipt_from_json(row["receipt_json"])
    if receipt.semantic_digest != row["receipt_digest"]:
        raise CaptureCompletenessConflict(
            f"capture receipt digest mismatch for {receipt.attempt_id}"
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
        raise CaptureCompletenessConflict(
            f"capture receipt column mismatch for {receipt.attempt_id}"
        )
    return receipt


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


__all__ = [
    "CaptureCompletenessConflict",
    "CaptureCoordinator",
    "CaptureExpectation",
    "CaptureGapInterval",
    "CapturePlane",
    "CaptureReceipt",
    "CaptureResult",
    "CaptureStatus",
    "SqliteCaptureCompletenessManifest",
    "install_capture_receipt_schema",
    "record_capture_receipt",
    "read_capture_receipt",
]
