from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.learn.events import build_event
from auto_trade.learn.ledger import EventConflict, InMemoryEventLedger


T0 = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _event(sequence="1", payload=None, prior=None, available_at=None, **references):
    return build_event(
        event_type="order.fill",
        source="shadow-broker",
        source_sequence=sequence,
        payload=payload or {"client_order_id": "coid-1", "cumulative_qty": 0.1},
        event_time=T0,
        observed_at=T0 + timedelta(milliseconds=10),
        ingested_at=T0 + timedelta(milliseconds=20),
        available_at=available_at or T0 + timedelta(milliseconds=30),
        schema_version=1,
        prior_event_id=prior,
        **references,
    )


def test_event_payload_is_immutable_and_identity_is_deterministic():
    event = _event()
    replay = _event()
    assert event.event_id == replay.event_id
    assert event.payload_digest == replay.payload_digest
    with pytest.raises(TypeError):
        event.payload["cumulative_qty"] = 0.2


@pytest.mark.parametrize(
    "secret_key",
    ("api_key", "secret", "signature", "access_token", "X-MBX-APIKEY", "Authorization"),
)
def test_secret_fields_are_rejected_at_schema_boundary(secret_key):
    with pytest.raises(ValueError, match="secret field"):
        _event(payload={secret_key: "must-not-be-logged"})


def test_ledger_is_idempotent_but_source_sequence_payload_collision_is_rejected():
    ledger = InMemoryEventLedger()
    event = _event()
    assert ledger.append(event) == event
    assert ledger.append(event) == event
    assert len(ledger.events()) == 1

    collision = _event(payload={"client_order_id": "coid-1", "cumulative_qty": 0.2})
    with pytest.raises(EventConflict, match="source sequence"):
        ledger.append(collision)


def test_same_event_id_with_mutated_content_is_rejected():
    ledger = InMemoryEventLedger()
    event = ledger.append(_event())
    forged = replace(
        event,
        source_sequence="forged-sequence",
        payload={"client_order_id": "coid-1", "cumulative_qty": 9.9},
    )

    with pytest.raises(EventConflict, match="event id payload conflict"):
        ledger.append(forged)


def test_correction_appends_a_superseding_event_without_mutating_original():
    ledger = InMemoryEventLedger()
    original = ledger.append(_event())
    correction = _event(
        sequence="2",
        payload={"client_order_id": "coid-1", "cumulative_qty": 0.09},
        prior=original.event_id,
    )
    ledger.append(correction)
    events = ledger.events()
    assert len(events) == 2
    assert events[0].payload["cumulative_qty"] == 0.1
    assert events[1].prior_event_id == events[0].event_id


def test_event_identity_binds_availability_clock_and_common_references():
    base = _event(
        frame_id="frame-1",
        decision_id="decision-1",
        client_order_id="coid-1",
        config_digest="config-1",
    )
    later = _event(
        frame_id="frame-1",
        decision_id="decision-1",
        client_order_id="coid-1",
        config_digest="config-1",
        available_at=T0 + timedelta(milliseconds=31),
    )
    another_decision = _event(
        frame_id="frame-1",
        decision_id="decision-2",
        client_order_id="coid-1",
        config_digest="config-1",
    )

    assert base.event_id != later.event_id
    assert base.event_id != another_decision.event_id
    assert base.frame_id == "frame-1"
    assert base.decision_id == "decision-1"
    with pytest.raises(EventConflict, match="source sequence"):
        ledger = InMemoryEventLedger()
        ledger.append(base)
        ledger.append(later)


def test_available_clock_cannot_precede_ingestion():
    with pytest.raises(ValueError, match="clock order"):
        build_event(
            event_type="decision",
            source="manage",
            source_sequence="1",
            payload={"decision_id": "d1"},
            event_time=T0,
            observed_at=T0,
            ingested_at=T0 + timedelta(seconds=2),
            available_at=T0 + timedelta(seconds=1),
            schema_version=1,
        )
