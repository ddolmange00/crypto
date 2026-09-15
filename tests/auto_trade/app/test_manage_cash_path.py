"""Actual manage -> source-WAL -> exit-review -> merged reader, without network/runtime."""
from dataclasses import replace
from datetime import timedelta
import json

import pytest

from auto_trade.research.learn.exit_review import SqliteExitReviewStore, read_reviews_with_cash_capture
from auto_trade.market_data.models import FundingScheduleFact, OrderBookSnapshot, BookLevel
from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_execution import _manage_pipeline, _mark_snapshot, _WATERMARK


_HOLD_MARK = 64_200.0  # below the declared target and break-even threshold


def _observed_source(symbol, *, streamed, historical, received_at, quantity=100):
    from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource, DEPTH_PATH
    from auto_trade.market_data.sources.binance_streams import MarketStreamCache, StreamBackedPublicSource
    from auto_trade.research.replay.clock import VirtualClock
    from auto_trade.research.replay.transport import (
        CAPTURED_DEPTH_SERIES, CapturedDepthSnapshot, HistoricalTransport, SeriesKey,
        captured_depth_content_digest,
    )
    from tests.auto_trade.market_data.test_binance_rest import RecordingTransport, _response

    payload = {"lastUpdateId": 731, "bids": [["65000", str(quantity)]],
               "asks": [["65001", str(quantity)]]}
    if historical:
        basis = "passive_measurement_decision_book"
        captured = CapturedDepthSnapshot(
            symbol, basis, None, received_at, json.dumps(payload),
            captured_depth_content_digest(symbol=symbol, source=basis, event_time=None,
                                          received_at=received_at, payload=payload),
        )
        clock = VirtualClock(_WATERMARK - timedelta(days=1))
        inner = HistoricalTransport(
            clock=clock, dataset={SeriesKey(CAPTURED_DEPTH_SERIES, symbol): (captured,)},
            captured_depth_symbols=(symbol,),
        )
        clock.advance_to(max(_WATERMARK, received_at))
    else:
        inner = RecordingTransport({DEPTH_PATH: replace(
            _response(json.dumps(payload)), received_time=received_at)})

    class CountedTransport:
        def __init__(self):
            self.requests = []

        def fetch(self, request):
            self.requests.append(request)
            return inner.fetch(request)

    transport = CountedTransport()
    source = (StreamBackedPublicSource(transport, cache=MarketStreamCache()) if streamed
              else BinancePublicRestSource(transport))
    return source, transport


@pytest.mark.parametrize("streamed", [False, True], ids=["rest-source", "stream-wrapper"])
@pytest.mark.parametrize("historical", [False, True], ids=["rest-response", "historical-input"])
def test_already_read_depth_flows_through_hold_to_cash_without_another_get(
    tmp_path, monkeypatch, streamed, historical,
):
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    source, transport = _observed_source(
        intent.symbol, streamed=streamed, historical=historical, received_at=_WATERMARK)
    monkeypatch.setattr(pipeline, "_book_source", source)
    monkeypatch.setattr(assembled.effect_store, "_knowledge_clock", lambda: _WATERMARK)
    book = source.depth(intent.symbol, 100)
    assert book.received_at == _WATERMARK
    if streamed:
        assert source.local_book_census(intent.symbol) is None
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _HOLD_MARK))
    report = pipeline.run_once(_WATERMARK)
    assert not report.position_errors and report.held == 1
    assert len(transport.requests) == 1
    position = assembled.effect_store.read_open_protective_positions()[0]
    row = assembled.effect_store.read_cash_path(
        pipeline._position_id(position), as_of=_WATERMARK).observations[0]
    assert row["status"] == "recorded", row["reason"]
    shadow = pipeline._shadow_book(intent.symbol, book)
    assert row["book"]["as_of"] == book.received_at.isoformat()
    assert row["book"]["digest"] == shadow.content_digest
    assert row["book"]["source_frame_id"] == shadow.source_frame_id
    assert row["open_quantity"] == position.open_quantity
    # Accessor re-reads neither fetch nor stamp the current time onto the prior receipt.
    for _ in range(3):
        assert source.observed_depth(intent.symbol) is book
    assert len(transport.requests) == 1


def test_wired_capture_manifest_still_writes_the_cash_row_on_a_manage_tick(
    tmp_path, monkeypatch, caplog,
):
    """The composition root ALWAYS wires a capture manifest — cover that lane, not just None.

    Regression: the coordinator branch called ``expectation.receipt_intent()`` on a @property
    (``learn/capture_completeness.py``), so every observation raised ``TypeError`` into the
    per-position catch and ``position_cash_observations_v1`` stayed empty while the log filled
    with warnings (146,636 of them on the live bot from its 2026-09-11 boot). Every other test
    in this file leaves the manifest None, so the coordinator branch was never executed.
    """
    import sqlite3

    from auto_trade.storage.capture_receipts import CapturePlane
    from auto_trade.research.learn.capture_completeness import SqliteCaptureCompletenessManifest

    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    capture_path = tmp_path / "cash-capture.sqlite3"
    manifest = SqliteCaptureCompletenessManifest(capture_path, knowledge_clock=lambda: _WATERMARK)
    pipeline = _manage_pipeline(assembled, capture_manifest=manifest)
    source, _transport = _observed_source(
        intent.symbol, streamed=False, historical=False, received_at=_WATERMARK)
    monkeypatch.setattr(pipeline, "_book_source", source)
    monkeypatch.setattr(assembled.effect_store, "_knowledge_clock", lambda: _WATERMARK)
    source.depth(intent.symbol, 100)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _HOLD_MARK))

    with caplog.at_level("ERROR"):
        report = pipeline.run_once(_WATERMARK)

    assert not report.position_errors and report.held == 1
    position = assembled.effect_store.read_open_protective_positions()[0]
    observations = assembled.effect_store.read_cash_path(
        pipeline._position_id(position), as_of=_WATERMARK).observations
    assert len(observations) == 1 and observations[0]["status"] == "recorded", observations
    assert observations[0]["open_quantity"] == position.open_quantity
    # The expectation was opened AND the source write carried its receipt intent through.
    with sqlite3.connect(capture_path) as connection:
        planes = [row[0] for row in connection.execute("SELECT plane FROM capture_expectations")]
        reconciled = connection.execute(
            "SELECT COUNT(*) FROM reconciled_capture_receipts WHERE plane = ?",
            (CapturePlane.CASH_PATH.value,)).fetchone()[0]
    assert planes == [CapturePlane.CASH_PATH.value]
    assert reconciled == 1
    assert "cash path" not in caplog.text


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("fault,reason", [
    ("missing", "book_unavailable"), ("future", "book_future"),
    ("before_entry", "book_cross_vintage"),
])
def test_hold_does_not_fetch_or_project_unavailable_books_onto_current_economics(
    tmp_path, monkeypatch, streamed, fault, reason,
):
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    receipt = (_WATERMARK + timedelta(seconds=1) if fault == "future"
               else _WATERMARK - timedelta(hours=1))
    source, transport = _observed_source(
        intent.symbol, streamed=streamed, historical=True, received_at=receipt)
    monkeypatch.setattr(pipeline, "_book_source", source)
    monkeypatch.setattr(assembled.effect_store, "_knowledge_clock", lambda: _WATERMARK)
    if fault != "missing":
        source.depth(intent.symbol, 100)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _HOLD_MARK))
    report = pipeline.run_once(_WATERMARK)
    assert not report.position_errors and report.held == 1
    assert len(transport.requests) == (0 if fault == "missing" else 1)
    position = assembled.effect_store.read_open_protective_positions()[0]
    row = assembled.effect_store.read_cash_path(
        pipeline._position_id(position), as_of=_WATERMARK).observations[0]
    assert row["status"] == "unavailable" and row["reason"] == reason
    if fault != "missing":
        assert row["book"]["as_of"] == receipt.isoformat()


@pytest.mark.parametrize("fault,reason", [
    ("previous_slot", "book_cross_vintage"), ("thin", "book_depth_incomplete"),
])
def test_retained_historical_book_must_cover_the_slot_and_full_liquidation_quantity(
    tmp_path, monkeypatch, fault, reason,
):
    from auto_trade.research.learn.attribution import derive_cash_path_capture

    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    clock = [_WATERMARK]
    pipeline._cash_observation_clock = lambda: clock[0]
    store = assembled.effect_store
    monkeypatch.setattr(store, "_knowledge_clock", lambda: clock[0])
    position_id = pipeline._position_id(store.read_open_protective_positions()[0])
    receipt = _WATERMARK - timedelta(seconds=5) if fault == "previous_slot" else _WATERMARK
    source, transport = _observed_source(
        intent.symbol, streamed=True, historical=True, received_at=receipt,
        quantity=1e-12 if fault == "thin" else 100,
    )
    monkeypatch.setattr(pipeline, "_book_source", source)
    source.depth(intent.symbol, 100)
    schedule = FundingScheduleFact(
        interval_hours=8,
        anchor_settlement_at=_WATERMARK.replace(hour=8, minute=0, second=0, microsecond=0),
        available_at=_WATERMARK,
    )
    assembled.snapshot_registry.publish(replace(
        _mark_snapshot(intent.symbol, _HOLD_MARK), funding_schedule=schedule))
    report = pipeline.run_once(clock[0])
    assert not report.position_errors and report.held == 1
    assert len(transport.requests) == 1
    observation = store.read_cash_path(position_id, as_of=clock[0]).observations[0]
    assert observation["status"] == "recorded"  # raw evidence retained, no availability claim
    assert observation["book"]["as_of"] == receipt.isoformat()
    # Close through the existing shadow execution path to test the real learning consumer.
    clock[0] += timedelta(seconds=5)
    original_depth = assembled.source.depth
    monkeypatch.setattr(assembled.source, "depth", lambda symbol, limit: replace(
        original_depth(symbol, limit), received_at=clock[0]))
    monkeypatch.setattr(pipeline, "_book_source", assembled.source)
    assembled.snapshot_registry.publish(replace(
        _mark_snapshot(intent.symbol, 61000, captured_at=clock[0]), funding_schedule=schedule))
    report = pipeline.run_once(clock[0])
    assert not report.position_errors and report.flattened == 1
    as_of = clock[0] + timedelta(hours=2)
    fills = store.read_shadow_fills(as_of=as_of)
    assert len(fills) == 2 and fills[-1].funding_complete
    path = store.read_cash_path(position_id, as_of=as_of)
    capture = derive_cash_path_capture(fills, path)
    assert capture.status == "unavailable" and capture.ratio is None
    assert capture.reason == reason
    assert capture.sample_count == 0


@pytest.mark.parametrize("has_accessor", [False, True])
def test_cash_legacy_census_fallback_only_when_common_accessor_is_absent(
    tmp_path, monkeypatch, has_accessor,
):
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    calls = []

    class LegacySource:
        def local_book_census(self, symbol):
            calls.append(symbol)
            return OrderBookSnapshot(
                last_update_id=1, bids=(BookLevel(65000, 100),), asks=(BookLevel(65001, 100),),
                received_at=_WATERMARK,
            )

    source = LegacySource()
    if has_accessor:
        source.observed_depth = lambda symbol: None
    monkeypatch.setattr(pipeline, "_book_source", source)
    monkeypatch.setattr(assembled.effect_store, "_knowledge_clock", lambda: _WATERMARK)
    positions = assembled.effect_store.read_open_protective_positions()
    pipeline._record_cash_observations(positions, _WATERMARK)
    row = assembled.effect_store.read_cash_path(
        pipeline._position_id(positions[0]), as_of=_WATERMARK).observations[0]
    assert calls == ([] if has_accessor else [intent.symbol])
    assert row["status"] == ("unavailable" if has_accessor else "recorded")


def test_retained_book_before_an_actual_add_cannot_value_the_larger_position(
    tmp_path, monkeypatch,
):
    from tests.auto_trade.app.test_manage_add_execution import (
        _ADD_NOW, _FutureDepth, _add_intent, _add_pipeline, _run_add,
        # These helpers are built against THIS parent: a small initial leg that leaves room in
        # the first root budget, so the sized add clears the meaningful-unit floor. A
        # default-limit parent leaves only dust and the add is denied ``add_below_min_unit``.
        _open_bracketed_position as _open_add_sized_position,
    )

    assembled, intent, _, _ = _open_add_sized_position(tmp_path)
    store = assembled.effect_store
    before = store.read_open_protective_positions()[0]
    source, transport = _observed_source(
        intent.symbol, streamed=True, historical=True, received_at=_ADD_NOW)
    original = source.depth(intent.symbol, 100)
    fill_at = _ADD_NOW + timedelta(seconds=1)
    monkeypatch.setattr(store, "_knowledge_clock", lambda: fill_at)
    pipeline = _add_pipeline(assembled)
    monkeypatch.setattr(pipeline, "_book_source", _FutureDepth(assembled.source, fill_at))
    assert _run_add(assembled, pipeline, _add_intent(before))
    after = store.read_open_protective_positions()[0]
    assert after.open_quantity > before.open_quantity
    monkeypatch.setattr(pipeline, "_book_source", source)
    pipeline._record_cash_observations((after,), fill_at + timedelta(seconds=1))
    row = store.read_cash_path(
        pipeline._position_id(after), as_of=fill_at + timedelta(seconds=1)).observations[0]
    assert row["open_quantity"] == after.open_quantity
    assert row["status"] == "unavailable" and row["reason"] == "book_cross_vintage"
    assert row["last_effect_at"] == fill_at.isoformat()
    assert row["book"]["as_of"] == original.received_at.isoformat()
    assert source.observed_depth(intent.symbol) is original
    assert len(transport.requests) == 1


def test_manage_produces_cash_book_after_effects_then_review_consumes_it(tmp_path, monkeypatch):
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    clock = [_WATERMARK]
    pipeline._cash_observation_clock = lambda: clock[0]
    store = assembled.effect_store
    monkeypatch.setattr(store, "_knowledge_clock", lambda: clock[0])
    position = store.read_open_protective_positions()[0]
    position_id = pipeline._position_id(position)
    order_calls = []
    original_depth = assembled.source.depth
    def depth(symbol, limit):
        order_calls.append("execution-depth")
        return replace(original_depth(symbol, limit), received_at=clock[0])
    monkeypatch.setattr(assembled.source, "depth", depth)
    events = []
    execute = pipeline._manage_position
    def managed(*args, **kwargs):
        result = execute(*args, **kwargs)
        events.append("executed")
        return result
    monkeypatch.setattr(pipeline, "_manage_position", managed)
    def cached(symbol):
        assert events[-1] == "executed"
        events.append("cached")
        return OrderBookSnapshot(
            last_update_id=1, bids=(BookLevel(66000, 100),), asks=(BookLevel(66001, 100),),
            received_at=clock[0],
        )
    monkeypatch.setattr(assembled.source, "local_book_census", cached, raising=False)
    schedule = FundingScheduleFact(
        interval_hours=8,
        anchor_settlement_at=_WATERMARK.replace(hour=8, minute=0, second=0, microsecond=0),
        available_at=_WATERMARK,
    )
    assembled.snapshot_registry.publish(replace(
        _mark_snapshot(intent.symbol, 65000), funding_schedule=schedule,
    ))
    report = pipeline.run_once(clock[0])
    assert not report.position_errors
    raw = store.read_cash_path(position_id, as_of=clock[0])
    assert len(raw.observations) == 1
    assert raw.observations[0]["status"] == "recorded"
    assert raw.observations[0]["book"]["bids"] == [[66000, 100]]
    assert events == ["executed", "cached"]
    # A full exit still executes before the observation and uses only its own execution depth.
    clock[0] += timedelta(seconds=5)
    assembled.snapshot_registry.publish(replace(
        _mark_snapshot(intent.symbol, 61000, captured_at=clock[0]), funding_schedule=schedule,
    ))
    before = len(order_calls)
    report = pipeline.run_once(clock[0])
    assert not report.position_errors and report.flattened == 1
    assert len(order_calls) == before + 1
    class Decisions:
        def records_for_position(self, position_id, *, as_of):
            return ()
    class Marks:
        def marks_after(self, symbol, after, *, until, observed_until=None):
            return ()
    review_clock = clock[0] + timedelta(hours=2)
    fills = store.read_shadow_fills(as_of=review_clock)
    assert len(fills) == 2
    assert fills[-1].funding_complete, fills[-1]
    reviews = SqliteExitReviewStore(tmp_path / "cash-reviews.sqlite3",
                                   knowledge_clock=lambda: review_clock)
    assert reviews.review_matured_positions(
        fill_reader=store, decision_reader=Decisions(), mark_reader=Marks(), now=review_clock,
        cash_path_reader=store,
    ) == 1
    row = read_reviews_with_cash_capture(tmp_path / "cash-reviews.sqlite3", as_of=review_clock)[0]
    assert row["capture_metric_version"] == "cash_capture.v2"
    assert row["capture_peak_net_pnl"] is not None
    assert row["capture_ratio"] is None  # boot-to-first-manage history was not observed
    assert row["capture_coverage"] == "sampled_incomplete"


def test_missing_cache_never_causes_a_rest_observation_request(tmp_path, monkeypatch):
    assembled, _, _, _ = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    positions = assembled.effect_store.read_open_protective_positions()
    monkeypatch.setattr(pipeline, "_book_source", object())
    pipeline._record_cash_observations(positions, _WATERMARK)
    path = assembled.effect_store.read_cash_path(
        pipeline._position_id(positions[0]), as_of=_WATERMARK + timedelta(days=365))
    assert path.observations[0]["reason"] == "book_unavailable"
