"""Pure, replayable leg lifecycle reducer."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import FrozenSet


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


class LegState(str, Enum):
    WAITING = "waiting"
    APPROACHING = "approaching"
    ARMED = "armed"
    INTENT_EMITTED = "intent_emitted"
    RISK_DENIED = "risk_denied"
    APPROVED = "approved"
    SUBMISSION_PENDING = "submission_pending"
    WORKING = "working"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCEL_PENDING = "cancel_pending"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"
    EXPIRED = "expired"
    PROTECTIVE_RECONCILE_REQUIRED = "protective_reconcile_required"


class EntryEventType(str, Enum):
    APPROACHED = "approached"
    ARMED = "armed"
    INTENT_EMITTED = "intent_emitted"
    RISK_DENIED = "risk_denied"
    RISK_APPROVED = "risk_approved"
    SUBMISSION_PENDING = "submission_pending"
    ORDER_WORKING = "order_working"
    PARTIAL_FILL = "partial_fill"
    FILLED = "filled"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"
    EXPIRED = "expired"
    LATE_FILL = "late_fill"


@dataclass(frozen=True)
class EntryEvent:
    event_id: str
    scenario_id: str
    leg_id: str
    kind: EntryEventType
    revision: int
    occurred_at: datetime

    def __post_init__(self) -> None:
        for name in ("event_id", "scenario_id", "leg_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.revision <= 0:
            raise ValueError("event revision must be positive")
        _aware(self.occurred_at, "occurred_at")


@dataclass(frozen=True)
class LegRuntime:
    scenario_id: str
    leg_id: str
    state: LegState
    revision: int
    last_occurred_at: datetime
    seen_event_ids: FrozenSet[str]

    def __post_init__(self) -> None:
        for name in ("scenario_id", "leg_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.revision < 0:
            raise ValueError("runtime revision must be non-negative")
        _aware(self.last_occurred_at, "last_occurred_at")
        seen = frozenset(_text(value, "seen event id") for value in self.seen_event_ids)
        object.__setattr__(self, "seen_event_ids", seen)


_TRANSITIONS = {
    (LegState.WAITING, EntryEventType.APPROACHED): LegState.APPROACHING,
    (LegState.APPROACHING, EntryEventType.ARMED): LegState.ARMED,
    (LegState.ARMED, EntryEventType.INTENT_EMITTED): LegState.INTENT_EMITTED,
    # An execution declaration can be withdrawn before an intent exists. This is a
    # permission denial, not a fabricated structural INVALIDATED or clock EXPIRED fact.
    (LegState.WAITING, EntryEventType.RISK_DENIED): LegState.RISK_DENIED,
    (LegState.APPROACHING, EntryEventType.RISK_DENIED): LegState.RISK_DENIED,
    (LegState.ARMED, EntryEventType.RISK_DENIED): LegState.RISK_DENIED,
    (LegState.INTENT_EMITTED, EntryEventType.RISK_DENIED): LegState.RISK_DENIED,
    (LegState.INTENT_EMITTED, EntryEventType.RISK_APPROVED): LegState.APPROVED,
    (LegState.APPROVED, EntryEventType.SUBMISSION_PENDING): LegState.SUBMISSION_PENDING,
    (LegState.SUBMISSION_PENDING, EntryEventType.ORDER_WORKING): LegState.WORKING,
    (LegState.SUBMISSION_PENDING, EntryEventType.PARTIAL_FILL): LegState.PARTIALLY_FILLED,
    (LegState.SUBMISSION_PENDING, EntryEventType.FILLED): LegState.FILLED,
    (LegState.SUBMISSION_PENDING, EntryEventType.REJECTED): LegState.REJECTED,
    (LegState.WORKING, EntryEventType.PARTIAL_FILL): LegState.PARTIALLY_FILLED,
    (LegState.WORKING, EntryEventType.FILLED): LegState.FILLED,
    (LegState.WORKING, EntryEventType.CANCEL_REQUESTED): LegState.CANCEL_PENDING,
    (LegState.PARTIALLY_FILLED, EntryEventType.PARTIAL_FILL): LegState.PARTIALLY_FILLED,
    (LegState.PARTIALLY_FILLED, EntryEventType.FILLED): LegState.FILLED,
    (LegState.PARTIALLY_FILLED, EntryEventType.CANCEL_REQUESTED): LegState.CANCEL_PENDING,
    (LegState.CANCEL_PENDING, EntryEventType.CANCELLED): LegState.CANCELLED,
    # A partial fill changes exposure but does not revoke the already-issued cancel request.
    # Keeping the sticky state preserves the legal CANCELLED acknowledgement that follows.
    (LegState.CANCEL_PENDING, EntryEventType.PARTIAL_FILL): LegState.CANCEL_PENDING,
    (LegState.CANCEL_PENDING, EntryEventType.FILLED): LegState.FILLED,
}

_INVALIDATABLE = {
    LegState.WAITING,
    LegState.APPROACHING,
    LegState.ARMED,
    LegState.INTENT_EMITTED,
    LegState.APPROVED,
    LegState.SUBMISSION_PENDING,
    LegState.WORKING,
    LegState.PARTIALLY_FILLED,
    LegState.CANCEL_PENDING,
    # CANCELLED is a RE-OPENABLE terminal for a planned add rung (a zero-fill clean-cancel leaves the
    # rung re-available for a fresh add — manage_execution ``_ADD_LEG_REOPEN_STATES``). INVALIDATED is
    # the permanent-death of exactly such a re-openable state, so the 42j-b CANCEL_RESTING retirement
    # (thesis invalidated -> retire the planned rung) must be able to move CANCELLED -> INVALIDATED.
    # Blast radius is retirement-only: the entry watcher emits INVALIDATED solely for legs it is
    # actively watching ({WAITING, APPROACHING, ARMED} — watcher.py), never a CANCELLED leg, so the
    # entry lane's behavior is unchanged; this only unlocks the manage-lane retirement (grok REFUTE
    # batch-2 S2-1). CANCELLED retains its LATE_FILL -> PROTECTIVE_RECONCILE path (_LATE_FILL_STATES).
    LegState.CANCELLED,
}
_LATE_FILL_STATES = {
    LegState.RISK_DENIED,
    LegState.CANCELLED,
    LegState.REJECTED,
    LegState.INVALIDATED,
    LegState.EXPIRED,
}


def can_publish_setup_terminal(state: LegState) -> bool:
    """Whether the watch lane may still publish setup invalidation/expiry for ``state``.

    Trigger production stops after ``ARMED``, but the setup facts remain observable through
    cancellation. ``CANCELLED`` is invalidatable only by the manage lane's explicit rung
    retirement; the entry watcher must not resurrect that separate ownership path.
    """
    return state in _INVALIDATABLE and state is not LegState.CANCELLED


def reduce_leg(runtime: LegRuntime, event: EntryEvent) -> LegRuntime:
    if event.event_id in runtime.seen_event_ids:
        return runtime
    if event.scenario_id != runtime.scenario_id or event.leg_id != runtime.leg_id:
        raise ValueError("event does not belong to leg runtime")
    if event.revision != runtime.revision + 1:
        raise ValueError("event revision must advance by exactly one")
    if event.occurred_at < runtime.last_occurred_at:
        raise ValueError("event time cannot regress")

    if event.kind is EntryEventType.INVALIDATED and runtime.state in _INVALIDATABLE:
        next_state = LegState.INVALIDATED
    elif event.kind is EntryEventType.EXPIRED and runtime.state in _INVALIDATABLE:
        next_state = LegState.EXPIRED
    elif event.kind is EntryEventType.LATE_FILL and runtime.state in _LATE_FILL_STATES:
        next_state = LegState.PROTECTIVE_RECONCILE_REQUIRED
    else:
        next_state = _TRANSITIONS.get((runtime.state, event.kind))
    if next_state is None:
        raise ValueError(f"illegal leg transition: {runtime.state.value}+{event.kind.value}")

    return LegRuntime(
        scenario_id=runtime.scenario_id,
        leg_id=runtime.leg_id,
        state=next_state,
        revision=event.revision,
        last_occurred_at=event.occurred_at,
        seen_event_ids=runtime.seen_event_ids | {event.event_id},
    )


__all__ = [
    "EntryEvent",
    "EntryEventType",
    "LegRuntime",
    "LegState",
    "can_publish_setup_terminal",
    "reduce_leg",
]
