from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.research.learn.events import build_event
from auto_trade.research.learn.ledger import (
    EventConflict,
    InMemoryEventLedger,
    SqliteEventLedger,
    deserialize_event,
    serialize_event,
)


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


# ── M9-b durable SqliteEventLedger (same contract as InMemory) ──


def test_event_serialize_round_trip_is_byte_stable_and_recomputes_identity():
    event = _event(
        payload={"record_digest": "abc", "situation": "tp1_reached", "nested": [1, 2]},
        frame_id="frame-1",
        decision_id="decision-1",
        position_id="pos-1",
    )
    encoded = serialize_event(event)
    rebuilt = deserialize_event(encoded)
    assert rebuilt == event
    assert rebuilt.event_id == event.event_id
    assert rebuilt.payload_digest == event.payload_digest
    assert serialize_event(rebuilt) == encoded


def test_sqlite_ledger_is_idempotent_and_source_sequence_collision_is_rejected(tmp_path):
    ledger = SqliteEventLedger(tmp_path / "runtime.sqlite3")
    event = _event()
    assert ledger.append(event) == event
    assert ledger.append(event) == event  # idempotent no-op (crash-resume)
    assert len(ledger.events()) == 1

    collision = _event(payload={"client_order_id": "coid-1", "cumulative_qty": 0.2})
    with pytest.raises(EventConflict, match="source sequence"):
        ledger.append(collision)


def test_sqlite_ledger_rejects_same_event_id_with_mutated_content(tmp_path):
    ledger = SqliteEventLedger(tmp_path / "runtime.sqlite3")
    event = ledger.append(_event())
    forged = replace(
        event,
        source_sequence="forged-sequence",
        payload={"client_order_id": "coid-1", "cumulative_qty": 9.9},
    )
    with pytest.raises(EventConflict, match="event id payload conflict"):
        ledger.append(forged)


def test_sqlite_ledger_correction_chain_requires_an_existing_prior(tmp_path):
    ledger = SqliteEventLedger(tmp_path / "runtime.sqlite3")
    dangling = _event(sequence="2", prior="event-does-not-exist")
    with pytest.raises(EventConflict, match="superseded event does not exist"):
        ledger.append(dangling)

    original = ledger.append(_event())
    correction = _event(
        sequence="3",
        payload={"client_order_id": "coid-1", "cumulative_qty": 0.09},
        prior=original.event_id,
    )
    ledger.append(correction)
    events = ledger.events()
    assert len(events) == 2
    assert events[1].prior_event_id == events[0].event_id


def test_sqlite_ledger_events_are_durable_and_append_ordered(tmp_path):
    path = tmp_path / "runtime.sqlite3"
    ledger = SqliteEventLedger(path)
    first = ledger.append(_event(sequence="1"))
    second = ledger.append(_event(sequence="2"))
    # A fresh handle to the same file reads the durably-persisted, append-ordered events.
    reopened = SqliteEventLedger(path)
    stored = reopened.events()
    assert [e.event_id for e in stored] == [first.event_id, second.event_id]
    assert reopened.append(first) == first  # still idempotent across the reopen


def test_correction_event_clock_cannot_precede_the_superseded_event():
    # F3: a correction (prior_event_id set) may not carry an availability clock behind the event it
    # supersedes — otherwise a replay could surface the correction before the original was observable
    # (lookahead). Enforced identically by both ledger implementations.
    ledger = InMemoryEventLedger()
    original = ledger.append(_event())
    backwards = _event(
        sequence="2",
        payload={"client_order_id": "coid-1", "cumulative_qty": 0.09},
        prior=original.event_id,
        available_at=T0 + timedelta(milliseconds=25),  # earlier than original's +30ms
    )
    with pytest.raises(EventConflict, match="precedes superseded"):
        ledger.append(backwards)
    # a monotonic correction (clocks >= the prior's) is still accepted.
    forward = _event(
        sequence="3",
        payload={"client_order_id": "coid-1", "cumulative_qty": 0.08},
        prior=original.event_id,
        available_at=T0 + timedelta(milliseconds=40),
    )
    assert ledger.append(forward) == forward


def test_sqlite_correction_event_clock_cannot_precede_the_superseded_event(tmp_path):
    ledger = SqliteEventLedger(tmp_path / "runtime.sqlite3")
    original = ledger.append(_event())
    backwards = _event(
        sequence="2",
        payload={"client_order_id": "coid-1", "cumulative_qty": 0.09},
        prior=original.event_id,
        available_at=T0 + timedelta(milliseconds=25),
    )
    with pytest.raises(EventConflict, match="precedes superseded"):
        ledger.append(backwards)
    assert len(ledger.events()) == 1  # the rejected correction left no partial row


def test_append_surfaces_the_real_lock_error_not_a_rollback_mask(tmp_path):
    # Same defect class as the 2026-07-25 scenario_store fix: when BEGIN IMMEDIATE itself times out
    # (another writer holds the lock), no transaction is active, so an UNCONDITIONAL ROLLBACK raises
    # "cannot rollback - no transaction is active" and the caller's fail-soft handler logs THAT
    # instead of "database is locked" — the real cause of a starved evidence write.
    import sqlite3

    db = tmp_path / "learning.sqlite3"
    ledger = SqliteEventLedger(db)

    def _fast_connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db), timeout=0.2, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    ledger._connect = _fast_connect  # type: ignore[method-assign]

    holder = sqlite3.connect(str(db), timeout=5, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "INSERT INTO evidence_events (event_id, source, source_sequence, prior_event_id, event_json)"
        " VALUES ('lock-holder', 's', 'seq', NULL, '{}')"
    )
    try:
        with pytest.raises(sqlite3.OperationalError) as excinfo:
            ledger.append(_event())
        message = str(excinfo.value)
        assert "locked" in message, message
        assert "cannot rollback" not in message, message  # the masking bug is fixed
    finally:
        holder.execute("ROLLBACK")
        holder.close()


# ── P2-KX indexed prefix read (the kill-counterfactual join's ledger access path) ──


def _prefixed(sequence, **references):
    return build_event(
        event_type="kill_exit.would_flatten",
        source="manage",
        source_sequence=sequence,
        payload={"reason": "drawdown:limit"},
        event_time=T0,
        observed_at=T0,
        ingested_at=T0,
        available_at=T0,
        schema_version=1,
        **references,
    )


@pytest.mark.parametrize("factory", ["memory", "sqlite"])
def test_events_by_source_prefix_selects_only_the_matching_namespace(tmp_path, factory):
    # The 09 kill-counterfactual join must not deserialize the whole (26k-row live) ledger to find a
    # handful of kill events. Both implementations expose the SAME narrow read: one source + one
    # source_sequence namespace, in durable append order.
    ledger = (
        InMemoryEventLedger()
        if factory == "memory"
        else SqliteEventLedger(tmp_path / "learning.sqlite3")
    )
    first = ledger.append(_prefixed("kill_exit_would_flatten:1:drawdown:limit:pos-a"))
    second = ledger.append(_prefixed("kill_exit_would_flatten:2:drawdown:limit:pos-b"))
    ledger.append(_prefixed("kill_exit_flatten_estimate:2:drawdown:limit:pos-b"))
    ledger.append(_event(sequence="other-source-sequence"))  # different source AND namespace

    selected = ledger.events_by_source_prefix("manage", "kill_exit_would_flatten:")

    assert [e.event_id for e in selected] == [first.event_id, second.event_id]
    # A neighbouring namespace is not swept in by a loose match, and a wrong source selects nothing.
    assert len(ledger.events_by_source_prefix("manage", "kill_exit_")) == 3
    assert ledger.events_by_source_prefix("shadow-broker", "kill_exit_") == ()


@pytest.mark.parametrize("factory", ["memory", "sqlite"])
def test_events_by_source_prefix_rejects_an_empty_prefix(tmp_path, factory):
    # An empty prefix would silently degrade to a full-table scan (the cost this read exists to avoid).
    ledger = (
        InMemoryEventLedger()
        if factory == "memory"
        else SqliteEventLedger(tmp_path / "learning.sqlite3")
    )
    with pytest.raises(ValueError):
        ledger.events_by_source_prefix("manage", "  ")
