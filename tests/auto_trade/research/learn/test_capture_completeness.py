from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.capture_completeness import (
    CaptureCompletenessConflict,
    CaptureExpectation,
    CapturePlane,
    CaptureReceipt,
    CaptureStatus,
    SqliteCaptureCompletenessManifest as _SqliteCaptureCompletenessManifest,
    install_capture_receipt_schema,
    record_capture_receipt,
)
from auto_trade.storage.capture_receipts import read_capture_receipt


UTC = timezone.utc
T0 = datetime(2026, 8, 9, 0, 0, tzinfo=UTC)


def SqliteCaptureCompletenessManifest(path, **kwargs):
    kwargs.setdefault("knowledge_clock", lambda: T0 + timedelta(seconds=2))
    return _SqliteCaptureCompletenessManifest(path, **kwargs)


def _expectation(
    *,
    attempt_id: str = "attempt-1",
    sequence: int = 1,
    expected: int = 3,
    opened_at: datetime = T0,
) -> CaptureExpectation:
    return CaptureExpectation(
        attempt_id=attempt_id,
        runtime_id="runtime-a",
        worker="scan",
        worker_sequence=sequence,
        tick_id=f"scan:{sequence}",
        plane=CapturePlane.SCAN_DISPOSITION,
        source_store="scan_dispositions.sqlite3",
        scope_key="BTCUSDT",
        expected=expected,
        expected_digest=f"expected-{sequence}",
        opened_at=opened_at,
        settle_after=opened_at + timedelta(seconds=30),
    )


def _receipt(
    *,
    attempt_id: str = "attempt-1",
    written: int = 3,
    duplicate: int = 0,
    conflict: int = 0,
    error: int = 0,
    expectation_digest: str = "expected-1",
) -> CaptureReceipt:
    return CaptureReceipt(
        attempt_id=attempt_id,
        plane=CapturePlane.SCAN_DISPOSITION,
        source_store="scan_dispositions.sqlite3",
        source_key="BTCUSDT",
        source_digest="source-digest",
        expectation_digest=expectation_digest,
        written=written,
        duplicate=duplicate,
        conflict=conflict,
        error=error,
        committed_at=T0 + timedelta(seconds=1),
    )


def test_manifest_rows_are_not_visible_before_the_postcommit_seal(tmp_path) -> None:
    visible_at = T0 + timedelta(seconds=20)
    store = _SqliteCaptureCompletenessManifest(
        tmp_path / "physical-cut.sqlite3",
        knowledge_clock=lambda: visible_at,
    )
    expectation = _expectation(expected=3)
    receipt = _receipt()
    assert store.expect(expectation, committed_at=T0 + timedelta(seconds=1))
    assert store.reconcile(receipt, reconciled_at=T0 + timedelta(seconds=2))

    assert store.result("attempt-1", as_of=T0 + timedelta(seconds=10)) is None
    result = store.result("attempt-1", as_of=visible_at)
    assert result is not None
    assert result.status is CaptureStatus.COMPLETE


def _expect_committed(store, expectation, *, committed_at: datetime | None = None):
    return store.expect(expectation, committed_at=committed_at or expectation.opened_at)


def _reconcile(
    store,
    receipt: CaptureReceipt,
    *,
    reconciled_at: datetime | None = None,
):
    return store.reconcile(
        receipt, reconciled_at=reconciled_at or T0 + timedelta(seconds=2)
    )


def test_source_receipt_is_atomic_with_the_source_transaction(tmp_path) -> None:
    path = tmp_path / "source.sqlite3"
    connection = sqlite3.connect(path, isolation_level=None)
    install_capture_receipt_schema(connection)

    connection.execute("CREATE TABLE facts (value TEXT NOT NULL)")
    connection.execute("BEGIN IMMEDIATE")
    connection.execute("INSERT INTO facts VALUES ('x')")
    record_capture_receipt(connection, _receipt())
    connection.execute("ROLLBACK")

    assert connection.execute("SELECT COUNT(*) FROM facts").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM capture_receipts").fetchone()[0] == 0
    connection.close()


def test_source_receipt_refuses_autocommit() -> None:
    connection = sqlite3.connect(":memory:", isolation_level=None)
    install_capture_receipt_schema(connection)
    with pytest.raises(RuntimeError, match="active source transaction"):
        record_capture_receipt(connection, _receipt())
    connection.close()


def test_semantic_receipt_retry_preserves_first_write_clock(tmp_path) -> None:
    path = tmp_path / "source.sqlite3"
    connection = sqlite3.connect(path, isolation_level=None)
    install_capture_receipt_schema(connection)
    first = _receipt()
    later = CaptureReceipt(
        attempt_id=first.attempt_id,
        plane=first.plane,
        source_store=first.source_store,
        source_key=first.source_key,
        source_digest=first.source_digest,
        expectation_digest=first.expectation_digest,
        written=first.written,
        duplicate=first.duplicate,
        conflict=first.conflict,
        error=first.error,
        committed_at=first.committed_at + timedelta(seconds=10),
        source_available_at=first.source_available_at,
    )
    connection.execute("BEGIN IMMEDIATE")
    assert record_capture_receipt(connection, first) is True
    connection.execute("COMMIT")
    connection.execute("BEGIN IMMEDIATE")
    assert record_capture_receipt(connection, later) is False
    connection.execute("COMMIT")
    stored = connection.execute(
        "SELECT committed_at FROM capture_receipts WHERE attempt_id = ?",
        (first.attempt_id,),
    ).fetchone()[0]
    assert stored == first.committed_at.timestamp()
    connection.close()


def test_manifest_reconciles_a_complete_source_receipt(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    expectation = _expectation()
    assert _expect_committed(store, expectation) is True
    assert _expect_committed(store, expectation) is False

    receipt = _receipt()
    assert _reconcile(store, receipt) is True
    assert _reconcile(store, receipt) is False

    result = store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=60))
    assert result is not None
    assert result.status is CaptureStatus.COMPLETE
    assert result.expected == 3
    assert result.accounted == 3
    assert result.missing == 0


def test_late_reconcile_is_not_visible_at_an_earlier_cut(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    expectation = _expectation()
    _expect_committed(store, expectation)
    _reconcile(
        store, _receipt(), reconciled_at=T0 + timedelta(seconds=30)
    )

    before = store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=20))
    after = store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=30))
    assert before is not None and before.status is CaptureStatus.PENDING
    assert after is not None and after.status is CaptureStatus.COMPLETE


def test_manifest_rejects_divergent_expectation_or_receipt(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    expectation = _expectation()
    _expect_committed(store, expectation)

    with pytest.raises(CaptureCompletenessConflict):
        _expect_committed(store, _expectation(expected=4))

    _reconcile(store, _receipt())
    with pytest.raises(CaptureCompletenessConflict):
        _reconcile(store, _receipt(written=2, error=1))


def test_unsettled_and_partial_attempts_become_explicit_gaps(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    pending = _expectation(attempt_id="pending", sequence=1)
    partial = _expectation(attempt_id="partial", sequence=2)
    _expect_committed(store, pending)
    _expect_committed(store, partial)
    _reconcile(store,
        _receipt(attempt_id="partial", written=2, expectation_digest="expected-2")
    )

    before_deadline = store.result("pending", as_of=T0 + timedelta(seconds=10))
    assert before_deadline is not None
    assert before_deadline.status is CaptureStatus.PENDING

    after_deadline = store.result("pending", as_of=T0 + timedelta(seconds=60))
    partial_result = store.result("partial", as_of=T0 + timedelta(seconds=60))
    assert after_deadline is not None and after_deadline.status is CaptureStatus.GAP
    assert after_deadline.missing == 3
    assert partial_result is not None and partial_result.status is CaptureStatus.GAP
    assert partial_result.missing == 1


def test_orphan_source_receipt_is_preserved_until_expectation_arrives(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    _reconcile(store, _receipt(attempt_id="orphan"))

    orphan = store.result("orphan", as_of=T0 + timedelta(seconds=2))
    assert orphan is not None
    assert orphan.status is CaptureStatus.ORPHAN_RECEIPT

    expectation = _expectation(attempt_id="orphan")
    _expect_committed(store, expectation)
    closed = store.result("orphan", as_of=T0 + timedelta(seconds=2))
    assert closed is not None
    assert closed.status is CaptureStatus.COMPLETE


def test_gap_intervals_merge_only_adjacent_worker_sequences(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    for sequence in (1, 2, 4):
        _expect_committed(store,
            _expectation(
                attempt_id=f"attempt-{sequence}",
                sequence=sequence,
                opened_at=T0 + timedelta(seconds=sequence),
            )
        )

    intervals = store.gap_intervals(as_of=T0 + timedelta(minutes=2))
    assert [(item.first_sequence, item.last_sequence) for item in intervals] == [
        (1, 2),
        (4, 4),
    ]
    assert [item.missing for item in intervals] == [6, 3]


def test_future_receipt_clock_is_rejected() -> None:
    with pytest.raises(ValueError, match="committed_at"):
        CaptureReceipt(
            attempt_id="future",
            plane=CapturePlane.SCAN_DISPOSITION,
            source_store="scan.sqlite3",
            source_key="key",
            source_digest="digest",
            expectation_digest="expected",
            written=1,
            duplicate=0,
            conflict=0,
            error=0,
            committed_at=T0 - timedelta(seconds=1),
            source_available_at=T0,
        )


def test_as_of_read_never_exposes_future_expectation_or_receipt(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    expectation = _expectation(opened_at=T0 + timedelta(seconds=10))
    _expect_committed(store, expectation, committed_at=T0 + timedelta(seconds=12))
    _reconcile(store,
        CaptureReceipt(
            attempt_id=expectation.attempt_id,
            plane=expectation.plane,
            source_store=expectation.source_store,
            source_key=expectation.scope_key,
            source_digest="source",
            expectation_digest=expectation.expected_digest,
            written=3,
            duplicate=0,
            conflict=0,
            error=0,
            committed_at=T0 + timedelta(seconds=20),
            source_available_at=T0 + timedelta(seconds=10),
        ), reconciled_at=T0 + timedelta(seconds=20)
    )

    assert store.result(expectation.attempt_id, as_of=T0) is None
    pending = store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=15))
    assert pending is not None and pending.status is CaptureStatus.PENDING
    complete = store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=20))
    assert complete is not None and complete.status is CaptureStatus.COMPLETE


def test_same_worker_sequence_accepts_distinct_scopes(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    first = _expectation(attempt_id="btc")
    second = CaptureExpectation(
        attempt_id="eth",
        runtime_id=first.runtime_id,
        worker=first.worker,
        worker_sequence=first.worker_sequence,
        tick_id=first.tick_id,
        plane=first.plane,
        source_store=first.source_store,
        scope_key="ETHUSDT",
        expected=first.expected,
        expected_digest="eth-expected",
        opened_at=first.opened_at,
        settle_after=first.settle_after,
    )
    assert _expect_committed(store, first) is True
    assert _expect_committed(store, second) is True


def test_receipt_must_bind_to_expectation_scope_and_digest(tmp_path) -> None:
    store = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    expectation = _expectation()
    _expect_committed(store, expectation)
    _reconcile(store,
        CaptureReceipt(
            attempt_id=expectation.attempt_id,
            plane=expectation.plane,
            source_store=expectation.source_store,
            source_key="ETHUSDT",
            source_digest="source",
            expectation_digest="wrong",
            written=3,
            duplicate=0,
            conflict=0,
            error=0,
            committed_at=T0 + timedelta(seconds=1),
        )
    )
    result = store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=2))
    assert result is not None and result.status is CaptureStatus.CONFLICT


def test_manifest_reader_rejects_tampered_json_or_columns(tmp_path) -> None:
    path = tmp_path / "capture.sqlite3"
    store = SqliteCaptureCompletenessManifest(path)
    expectation = _expectation()
    _expect_committed(store, expectation)
    _reconcile(store, _receipt())

    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE reconciled_capture_receipts SET written = 2 WHERE attempt_id = ?",
        (expectation.attempt_id,),
    )
    connection.commit()
    connection.close()

    with pytest.raises(CaptureCompletenessConflict, match="column mismatch"):
        store.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=2))


def test_restart_reconciler_imports_source_receipt_after_crash_window(tmp_path) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    source_path = tmp_path / "scan_dispositions.sqlite3"
    expectation = _expectation()
    _expect_committed(manifest, expectation)

    connection = sqlite3.connect(source_path, isolation_level=None)
    install_capture_receipt_schema(connection)
    connection.execute("BEGIN IMMEDIATE")
    record_capture_receipt(connection, _receipt())
    connection.execute("COMMIT")
    connection.close()

    # Simulated crash: no in-memory receipt is handed to manifest.  A restarted reconciler reads
    # authoritative source-WAL rows and converges; re-running from the saved cursor is a no-op.
    assert manifest.reconcile_source(expectation.source_store, source_path) == 1
    assert manifest.reconcile_source(expectation.source_store, source_path) == 0
    result = manifest.result(
        expectation.attempt_id,
        as_of=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    assert result is not None and result.status is CaptureStatus.COMPLETE


def test_restart_reconciler_drains_more_than_one_page(tmp_path) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    source_path = tmp_path / "scan_dispositions.sqlite3"
    connection = sqlite3.connect(source_path, isolation_level=None)
    install_capture_receipt_schema(connection)
    for index in range(5):
        connection.execute("BEGIN IMMEDIATE")
        record_capture_receipt(
            connection,
            _receipt(attempt_id=f"page-{index}"),
        )
        connection.execute("COMMIT")
    connection.close()

    assert manifest.reconcile_source(
        "scan_dispositions.sqlite3", source_path, limit=2
    ) == 5
    assert manifest.reconcile_source(
        "scan_dispositions.sqlite3", source_path, limit=2
    ) == 0


def test_known_no_source_error_closes_expectation_without_fake_receipt(tmp_path) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    expectation = _expectation()
    _expect_committed(manifest, expectation)
    assert manifest.fail(
        expectation.attempt_id,
        error_stage="deadline_skip",
        recorded_at=T0 + timedelta(seconds=1),
    ) is True
    assert manifest.fail(
        expectation.attempt_id,
        error_stage="deadline_skip",
        recorded_at=T0 + timedelta(seconds=2),
    ) is False
    result = manifest.result(expectation.attempt_id, as_of=T0 + timedelta(seconds=3))
    assert result is not None and result.status is CaptureStatus.ERROR
    assert result.receipt is None and result.missing == expectation.expected
