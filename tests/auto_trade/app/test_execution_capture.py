from datetime import datetime, timezone

from auto_trade.app.execution_capture import ExecutionCapture
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.storage.capture_receipts import CapturePlane
from auto_trade.research.learn.capture_completeness import SqliteCaptureCompletenessManifest


NOW = datetime(2026, 8, 9, tzinfo=timezone.utc)


def _event(*, event_id: str, status: ExecutionStatus, cumulative: float) -> ExecutionEvent:
    return ExecutionEvent(
        event_id=event_id,
        client_order_id="coid-1",
        exchange_order_id="shadow-1",
        status=status,
        cumulative_filled_quantity=cumulative,
        average_fill_price=100.0 if cumulative else None,
        source_sequence=1,
        observed_at=NOW,
    )


def test_fill_expectation_tracks_incremental_delta_not_cumulative_quantity(tmp_path) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "manifest.sqlite3")
    capture = ExecutionCapture(
        manifest,
        source_path=str(tmp_path / "effect.sqlite3"),
        source_store="effect.sqlite3",
        worker="test-execution",
        filled_quantity_reader=lambda _client_order_id: 0.4,
    )

    terminal_after_partial = capture.begin(
        (_event(event_id="cancel-after-partial", status=ExecutionStatus.CANCELED, cumulative=0.4),)
    )
    incremental_fill = capture.begin(
        (_event(event_id="final-fill", status=ExecutionStatus.FILLED, cumulative=1.0),)
    )

    assert tuple(item.plane for item in terminal_after_partial.expectations) == (
        CapturePlane.EFFECT,
    )
    assert tuple(item.plane for item in incremental_fill.expectations) == (
        CapturePlane.EFFECT,
        CapturePlane.FILL,
    )


def test_manifest_failure_never_blocks_the_execution_source_write(tmp_path, monkeypatch) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "manifest.sqlite3")
    capture = ExecutionCapture(
        manifest,
        source_path=str(tmp_path / "effect.sqlite3"),
        source_store="effect.sqlite3",
        worker="test-execution",
        filled_quantity_reader=lambda _client_order_id: 0.0,
    )
    monkeypatch.setattr(
        capture._coordinator,
        "begin",
        lambda **_kwargs: (_ for _ in ()).throw(OSError("manifest locked")),
    )

    batch = capture.begin(
        (_event(event_id="fill-despite-manifest", status=ExecutionStatus.FILLED, cumulative=1.0),)
    )

    assert batch.expectations == ()


def test_retry_recovers_fill_expectation_after_manifest_begin_failed(tmp_path, monkeypatch) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "manifest.sqlite3")
    durable_fill_ids: set[str] = set()
    capture = ExecutionCapture(
        manifest,
        source_path=str(tmp_path / "effect.sqlite3"),
        source_store="effect.sqlite3",
        worker="test-execution",
        filled_quantity_reader=lambda _client_order_id: 1.0,
        fill_event_exists_reader=lambda event_id: event_id in durable_fill_ids,
    )
    original_begin = capture._coordinator.begin
    monkeypatch.setattr(
        capture._coordinator,
        "begin",
        lambda **_kwargs: (_ for _ in ()).throw(OSError("manifest locked")),
    )
    event = _event(event_id="replayed-fill", status=ExecutionStatus.FILLED, cumulative=1.0)
    assert capture.begin((event,)).expectations == ()

    durable_fill_ids.add(event.event_id)
    monkeypatch.setattr(capture._coordinator, "begin", original_begin)
    replay = capture.begin((event,))

    assert tuple(item.plane for item in replay.expectations) == (
        CapturePlane.EFFECT,
        CapturePlane.FILL,
    )
