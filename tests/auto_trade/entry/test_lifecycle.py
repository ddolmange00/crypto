from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegRuntime,
    LegState,
    reduce_leg,
)


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _runtime(state=LegState.WAITING, revision=0, seen=frozenset()):
    return LegRuntime(
        scenario_id="scenario-1",
        leg_id="leg1",
        state=state,
        revision=revision,
        last_occurred_at=NOW,
        seen_event_ids=seen,
    )


def _event(kind, revision, event_id=None, at=None):
    return EntryEvent(
        event_id=event_id or f"event-{revision}-{kind.value}",
        scenario_id="scenario-1",
        leg_id="leg1",
        kind=kind,
        revision=revision,
        occurred_at=at or NOW + timedelta(seconds=revision),
    )


def test_happy_path_uses_explicit_legal_transitions():
    runtime = _runtime()
    path = (
        (EntryEventType.APPROACHED, LegState.APPROACHING),
        (EntryEventType.ARMED, LegState.ARMED),
        (EntryEventType.INTENT_EMITTED, LegState.INTENT_EMITTED),
        (EntryEventType.RISK_APPROVED, LegState.APPROVED),
        (EntryEventType.SUBMISSION_PENDING, LegState.SUBMISSION_PENDING),
        (EntryEventType.ORDER_WORKING, LegState.WORKING),
        (EntryEventType.PARTIAL_FILL, LegState.PARTIALLY_FILLED),
        (EntryEventType.FILLED, LegState.FILLED),
    )
    for revision, (kind, expected) in enumerate(path, start=1):
        runtime = reduce_leg(runtime, _event(kind, revision))
        assert runtime.state is expected


def test_duplicate_event_is_idempotent_before_revision_check():
    event = _event(EntryEventType.APPROACHED, 1, event_id="same-event")
    advanced = reduce_leg(_runtime(), event)
    assert reduce_leg(advanced, event) == advanced


def test_revision_gap_time_regression_and_illegal_transition_fail_closed():
    with pytest.raises(ValueError, match="revision"):
        reduce_leg(_runtime(), _event(EntryEventType.APPROACHED, 2))
    with pytest.raises(ValueError, match="time"):
        reduce_leg(
            _runtime(),
            _event(EntryEventType.APPROACHED, 1, at=NOW - timedelta(seconds=1)),
        )
    with pytest.raises(ValueError, match="illegal"):
        reduce_leg(_runtime(), _event(EntryEventType.FILLED, 1))


def test_terminal_state_cannot_rearm_and_late_fill_requires_protective_reconcile():
    invalid = reduce_leg(_runtime(), _event(EntryEventType.INVALIDATED, 1))
    with pytest.raises(ValueError, match="illegal"):
        reduce_leg(invalid, _event(EntryEventType.ARMED, 2))

    late = reduce_leg(invalid, _event(EntryEventType.LATE_FILL, 2))
    assert late.state is LegState.PROTECTIVE_RECONCILE_REQUIRED


def test_invalidation_is_legal_from_every_nonterminal_risk_increasing_state():
    for state in (
        LegState.WAITING,
        LegState.APPROACHING,
        LegState.ARMED,
        LegState.INTENT_EMITTED,
        LegState.APPROVED,
        LegState.SUBMISSION_PENDING,
        LegState.WORKING,
        LegState.PARTIALLY_FILLED,
    ):
        runtime = _runtime(state=state)
        assert reduce_leg(runtime, _event(EntryEventType.INVALIDATED, 1)).state is LegState.INVALIDATED
