from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import json

import pytest

from auto_trade.execution.passive_measurement import (
    PASSIVE_MEASUREMENT_MODEL_VERSION,
    PassiveMeasurementSpec,
    PassiveMeasurementState,
    advance_passive_measurement,
    passive_measurement_sample,
    start_passive_measurement,
)
from auto_trade.execution.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 9, tzinfo=timezone.utc)
DEADLINE = NOW + timedelta(seconds=10)


def _book(*, at=NOW, bid=99.0, ask=101.0, bid_qty=10.0, ask_qty=10.0):
    return ShadowBook(
        bids=(ShadowLevel(bid, bid_qty),), asks=(ShadowLevel(ask, ask_qty),),
        source_frame_id=f"received:{at.isoformat()}", as_of=at,
    )


def _spec(side=Side.LONG, **changes):
    book = _book(bid_qty=1 if side is Side.LONG else 10,
                 ask_qty=1 if side is Side.SHORT else 10)
    return replace(PassiveMeasurementSpec(
        observation_id="root-client:1", symbol="BTCUSDT", side=side,
        requested_quantity=2.0, limit_price=99.0 if side is Side.LONG else 101.0,
        accepted_at=NOW, deadline=DEADLINE, decision_book=book,
        context_key="trigger:breakout|horizon:10|policy:1", taker_fee_rate=0.001,
        maker_fee_rate=0.0002, latency_adverse_move_bps=0.0,
    ), **changes)


def _trade(index, *, side=Side.LONG, price=None, quantity=1.0, at=None, **changes):
    return PublicAggregateTrade(
        symbol="BTCUSDT", aggregate_id=index, first_trade_id=index * 2,
        last_trade_id=index * 2 + 1, price=price or (99 if side is Side.LONG else 101),
        quantity=quantity, event_time=at or NOW + timedelta(seconds=index),
        buyer_is_maker=side is Side.LONG, **changes,
    )


def test_later_received_completion_book_does_not_invent_tape_coverage():
    book = _book(at=DEADLINE + timedelta(seconds=5))
    state = advance_passive_measurement(
        start_passive_measurement(_spec()), (), DEADLINE, book,
        evaluation_as_of=book.as_of,
    )
    assert state.closed and state.coverage_as_of == DEADLINE
    assert state.completion_book.as_of == book.as_of
    assert PassiveMeasurementState.from_dict(state.to_dict()) == state


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_versioned_normal_volume_does_not_rewrite_legacy_measurements(side):
    tape = (_trade(1, side=side, quantity=3, normal_quantity=0),)
    current = start_passive_measurement(_spec(side))
    legacy = start_passive_measurement(_spec(side, model_version="paper_queue_model_v1"))
    new = advance_passive_measurement(current, tape, tape[0].event_time)
    old = advance_passive_measurement(legacy, tape, tape[0].event_time)
    assert new.tape_state.filled_quantity == 0
    assert old.tape_state.filled_quantity == 2
    assert new.spec.model_version == "paper_queue_model_v2"
    assert PassiveMeasurementState.from_dict(old.to_dict()) == old


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("partitioned", [False, True])
def test_normal_volume_conservation_rejects_unsupported_dust_after_restart(side, partitioned):
    spec = _spec(side)
    tape = (_trade(1, side=side, quantity=3., normal_quantity=.5),
            _trade(2, side=side, quantity=4., normal_quantity=2.499999999))
    state = start_passive_measurement(spec)
    if partitioned:
        state = advance_passive_measurement(state, tape[:1], tape[0].event_time)
        state = PassiveMeasurementState.from_dict(state.to_dict())
        result = advance_passive_measurement(state, tape[1:], DEADLINE)
    else:
        result = advance_passive_measurement(state, tape, DEADLINE)
    assert result.tape_state.filled_quantity == 2.
    assert result.unevaluable_reason == "passive_quantity_unmeasured"
    assert passive_measurement_sample(result) is None
    # An old q-only observation still has enough supporting total volume.
    legacy = advance_passive_measurement(start_passive_measurement(
        _spec(side, model_version="paper_queue_model_v1")), tape, DEADLINE)
    assert passive_measurement_sample(legacy).filled_quantity == 2.


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("cuts", [(), (1,), (2,), (1, 2, 3)])
def test_full_fill_is_not_measurement_completion_and_tape_partition_is_invariant(side, cuts):
    spec = _spec(side)
    direction = 1 if side is Side.LONG else -1
    tape = (
        _trade(1, side=side, quantity=3),
        _trade(2, side=side, price=spec.limit_price - direction * 2),
        _trade(3, side=side, price=spec.limit_price + direction),
        _trade(4, side=side, price=spec.limit_price - direction * 4, at=DEADLINE),
    )
    expected = advance_passive_measurement(start_passive_measurement(spec), tape, DEADLINE)
    state = start_passive_measurement(spec)
    start = 0
    for end in (*cuts, len(tape)):
        state = advance_passive_measurement(state, tape[start:end], tape[end - 1].event_time)
        if end < len(tape):
            assert state.tape_state.filled_quantity == 2
            assert not state.closed
            assert passive_measurement_sample(state) is None
            state = PassiveMeasurementState.from_dict(json.loads(json.dumps(state.to_dict(), allow_nan=False)))
        start = end
    assert state == expected
    sample = passive_measurement_sample(state)
    assert state.closed_reason == "horizon_complete"
    assert state.coverage_as_of == DEADLINE
    assert state.tape_state.last_aggregate_id == 4
    assert sample.filled_quantity == 2
    assert sample.worst_markout_bps == pytest.approx(-4 / spec.limit_price * 10000)
    assert sample.adverse_selection_bps == pytest.approx(400)
    assert sample.realized_wait_loss_bps is None
    assert advance_passive_measurement(state, (), DEADLINE + timedelta(seconds=1)) == state


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_empty_horizon_poll_completes_already_filled_measurement(side):
    state = start_passive_measurement(_spec(side))
    state = advance_passive_measurement(state, (_trade(1, side=side, quantity=3),), NOW + timedelta(seconds=1))
    assert not state.closed
    state = advance_passive_measurement(state, (), DEADLINE)
    assert state.closed and passive_measurement_sample(state).filled_quantity == 2


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("filled", [0.0, 0.5])
def test_partial_and_zero_fill_use_real_delayed_residual_book_and_frozen_initial_benchmark(side, filled):
    spec = _spec(side, latency_adverse_move_bps=100.0)
    state = start_passive_measurement(spec)
    initial = state.initial_taker_price
    tape = () if filled == 0 else (_trade(1, side=side, quantity=1 + filled),)
    state = advance_passive_measurement(state, tape, DEADLINE)
    assert not state.closed and state.unevaluable_reason == "completion_book_missing"
    assert passive_measurement_sample(state) is None
    delayed = DEADLINE + timedelta(seconds=3)
    book = _book(at=delayed, bid=103 if side is Side.LONG else 95,
                 ask=105 if side is Side.LONG else 97)
    state = advance_passive_measurement(state, (), delayed, book)
    expected = simulate_aggressive_fill(
        side=side, requested_quantity=2 - filled, reference_price=100,
        book=book, accepted_at=delayed, taker_fee_rate=0.001, latency_adverse_move_bps=100,
    )
    assert state.initial_taker_price == initial
    assert initial == pytest.approx(102.01 if side is Side.LONG else 98.01)
    assert state.fallback_taker_price == expected.average_fill_price
    assert state.completion_book == book and state.completion_book.as_of > spec.deadline
    sample = passive_measurement_sample(state)
    assert sample.filled_quantity == filled
    assert sample.realized_wait_loss_bps == pytest.approx(404.404 if side is Side.LONG else 395.604)
    assert sample.adverse_selection_bps == (0.0 if filled else None)
    assert sample.cost_basis == "decision_mid_incremental"


def test_initial_full_quantity_book_walk_not_touch_is_frozen():
    book = replace(_book(), asks=(ShadowLevel(101, 1), ShadowLevel(103, 3)))
    spec = _spec(decision_book=book, latency_adverse_move_bps=100)
    state = start_passive_measurement(spec)
    assert state.initial_taker_price == pytest.approx(103.02)  # VWAP 102 then latency
    result = advance_passive_measurement(state, (), DEADLINE, _book(at=DEADLINE, ask=106))
    assert result.initial_taker_price == state.initial_taker_price
    assert result.spec is spec


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_initial_and_residual_insufficient_full_depth_are_explicitly_unmeasured(side):
    thin = _book(bid_qty=1, ask_qty=1)
    initial = start_passive_measurement(_spec(side, decision_book=thin))
    assert initial.closed_reason == "unevaluable"
    assert initial.unevaluable_reason == "initial_taker_unmeasured"
    assert initial.initial_taker_price is None and passive_measurement_sample(initial) is None
    state = start_passive_measurement(_spec(side))
    state = advance_passive_measurement(state, (), DEADLINE, replace(thin, as_of=DEADLINE))
    assert state.closed and state.unevaluable_reason == "residual_taker_unmeasured"
    assert state.completion_book is not None and state.fallback_taker_price is None
    assert passive_measurement_sample(state) is None
    with pytest.raises(ValueError, match="closed"):
        advance_passive_measurement(state, (), DEADLINE, _book(at=DEADLINE))


def test_x6_absolute_dust_tolerance_does_not_fabricate_full_benchmark():
    state = start_passive_measurement(_spec(
        requested_quantity=1e-16, decision_book=_book(ask_qty=5e-17),
    ))
    assert state.unevaluable_reason == "initial_taker_unmeasured"


def test_after_deadline_tape_advances_cursor_but_never_fills_or_changes_markout():
    state = start_passive_measurement(_spec())
    state = advance_passive_measurement(state, (_trade(1, quantity=1.5),), DEADLINE)
    state = advance_passive_measurement(state, (
        _trade(2, price=1, quantity=100, at=DEADLINE + timedelta(seconds=1)),
    ), DEADLINE + timedelta(seconds=1))
    assert state.tape_state.filled_quantity == 0.5
    assert state.tape_state.worst_markout_bps == 0
    assert state.tape_state.last_aggregate_id == 2


@pytest.mark.parametrize("change", [
    {"requested_quantity": 0}, {"requested_quantity": True}, {"requested_quantity": "2"},
    {"requested_quantity": float("nan")}, {"requested_quantity": float("inf")},
    {"requested_quantity": 10 ** 1000}, {"context_key": {}}, {"context_key": " "},
    {"side": "long"}, {"limit_price": True}, {"taker_fee_rate": -0.1},
    {"maker_fee_rate": True}, {"cancellation_credit_ratio": 1},
    {"accepted_at": NOW.replace(tzinfo=None)}, {"deadline": NOW},
    {"model_version": "unknown"}, {"decision_book": _book(at=NOW + timedelta(seconds=1))},
])
def test_invalid_spec_is_rejected(change):
    with pytest.raises(ValueError):
        _spec(**change)


def test_spec_and_nested_context_are_immutable_and_json_roundtrip_is_lossless():
    spec = _spec()
    with pytest.raises(FrozenInstanceError):
        spec.context_key = "other"
    with pytest.raises(FrozenInstanceError):
        spec.decision_book.bids[0].quantity = 1
    payload = json.loads(json.dumps(spec.to_dict(), allow_nan=False))
    assert payload["provenance"] == "MODEL"
    assert payload["model_version"] == PASSIVE_MEASUREMENT_MODEL_VERSION
    assert PassiveMeasurementSpec.from_dict(payload) == spec
    for state in (
        start_passive_measurement(spec),
        advance_passive_measurement(start_passive_measurement(spec), (), DEADLINE, _book(at=DEADLINE)),
        start_passive_measurement(replace(spec, requested_quantity=100)),
    ):
        payload = json.loads(json.dumps(state.to_dict(), allow_nan=False))
        restored = PassiveMeasurementState.from_dict(payload)
        assert restored == state and restored.provenance == "MODEL"
        assert passive_measurement_sample(restored) == passive_measurement_sample(state)
    payload["provenance"] = "OBSERVED"
    with pytest.raises(ValueError, match="provenance"):
        PassiveMeasurementState.from_dict(payload)


def test_gap_symbol_preaccept_future_event_future_receipt_and_regressing_watermark_fail_closed():
    state = start_passive_measurement(_spec())
    state = advance_passive_measurement(state, (_trade(1),), NOW + timedelta(seconds=1))
    bad_batches = [
        (_trade(3),),  # gap
        (replace(_trade(2), symbol="ETHUSDT"),),
        (_trade(2, at=NOW - timedelta(seconds=1)),),
        (_trade(2, at=NOW + timedelta(seconds=4)),),
        (_trade(2, available_at=NOW + timedelta(seconds=4)),),
    ]
    for tape in bad_batches:
        with pytest.raises(ValueError):
            advance_passive_measurement(state, tape, NOW + timedelta(seconds=3))
    for at in (NOW, NOW.replace(tzinfo=None)):
        with pytest.raises(ValueError):
            advance_passive_measurement(state, (), at)
    assert state.tape_state.last_aggregate_id == 1


@pytest.mark.parametrize("at", [NOW, DEADLINE + timedelta(seconds=1)])
def test_completion_book_rejects_predeadline_and_future_book(at):
    with pytest.raises(ValueError, match="completion book"):
        advance_passive_measurement(start_passive_measurement(_spec()), (), DEADLINE, _book(at=at))


def test_opposite_aggressor_does_not_consume_queue():
    state = start_passive_measurement(_spec())
    state = advance_passive_measurement(state, (
        replace(_trade(1, quantity=100), buyer_is_maker=False),
    ), NOW + timedelta(seconds=1))
    assert state.tape_state.filled_quantity == 0
    assert state.tape_state.effective_queue_remaining == 1


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_full_page_at_inclusive_deadline_does_not_drop_same_timestamp_tail(side):
    spec = _spec(side)
    first = _trade(1, side=side, quantity=3, at=DEADLINE)
    tail = _trade(2, side=side, price=97 if side is Side.LONG else 103, at=DEADLINE)
    state = advance_passive_measurement(start_passive_measurement(spec), (first,), DEADLINE,
                                        coverage_complete=False)
    assert not state.closed and passive_measurement_sample(state) is None
    state = PassiveMeasurementState.from_dict(json.loads(json.dumps(state.to_dict())))
    state = advance_passive_measurement(state, (tail,), DEADLINE, coverage_complete=True)
    expected = advance_passive_measurement(start_passive_measurement(spec), (first, tail), DEADLINE)
    assert state == expected
    assert passive_measurement_sample(state).adverse_selection_bps == pytest.approx(200)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_x7_near_full_quantity_snap_is_explicit_unmeasured_not_fabricated_volume(side):
    spec = _spec(side, requested_quantity=1, limit_price=98 if side is Side.LONG else 102)
    state = advance_passive_measurement(start_passive_measurement(spec), (
        _trade(1, side=side, price=spec.limit_price, quantity=1 - 5e-10),
    ), DEADLINE)
    assert state.closed_reason == "unevaluable"
    assert state.unevaluable_reason == "passive_quantity_unmeasured"
    assert passive_measurement_sample(state) is None


def test_invalid_source_and_naive_tape_rejected_by_existing_public_contract():
    with pytest.raises(ValueError):
        _trade(1, source="synthetic")
    with pytest.raises(ValueError, match="timezone-aware"):
        _trade(1, at=NOW.replace(tzinfo=None))


def test_late_receipt_uses_evaluation_clock_without_advancing_coherent_coverage():
    event = NOW + timedelta(seconds=1)
    receipt = DEADLINE + timedelta(seconds=3)
    trade = _trade(1, quantity=3, at=event, available_at=receipt)
    state = advance_passive_measurement(start_passive_measurement(_spec()), (trade,), event,
                                        evaluation_as_of=receipt, coverage_complete=False)
    assert state.coverage_as_of == event and not state.closed
    assert state.tape_state.filled_quantity == 2
    assert "evaluation_as_of" not in state.to_dict()  # raw revision evidence belongs to store
    assert PassiveMeasurementState.from_dict(json.loads(json.dumps(state.to_dict()))) == state
    with pytest.raises(ValueError, match="available_at"):
        advance_passive_measurement(start_passive_measurement(_spec()), (trade,), event,
                                    evaluation_as_of=receipt - timedelta(microseconds=1))
    with pytest.raises(ValueError, match="evaluation_as_of"):
        advance_passive_measurement(start_passive_measurement(_spec()), (), event,
                                    evaluation_as_of=NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        advance_passive_measurement(start_passive_measurement(_spec()), (), event,
                                    evaluation_as_of=receipt.replace(tzinfo=None))
    with pytest.raises(ValueError, match="completion book"):
        advance_passive_measurement(state, (), event, _book(at=receipt),
                                    evaluation_as_of=receipt, coverage_complete=False)


@pytest.mark.parametrize("field", ["initial_taker_price", "fallback_taker_price"])
def test_json_restored_benchmarks_cannot_disagree_with_retained_actual_books(field):
    state = advance_passive_measurement(start_passive_measurement(_spec()), (), DEADLINE,
                                        _book(at=DEADLINE, ask=103))
    assert passive_measurement_sample(state).realized_wait_loss_bps == pytest.approx(200.2)
    payload = json.loads(json.dumps(state.to_dict()))
    payload[field] = 102
    with pytest.raises(ValueError, match="benchmark"):
        PassiveMeasurementState.from_dict(payload)
