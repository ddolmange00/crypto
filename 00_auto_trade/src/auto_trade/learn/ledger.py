"""Append-only reference event ledger with correction-chain integrity."""

from __future__ import annotations

import threading

from auto_trade.learn.events import EventEnvelope


class EventConflict(RuntimeError):
    pass


class InMemoryEventLedger:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: list[EventEnvelope] = []
        self._by_id: dict[str, EventEnvelope] = {}
        self._by_source_sequence: dict[tuple[str, str], EventEnvelope] = {}

    def append(self, event: EventEnvelope) -> EventEnvelope:
        with self._lock:
            existing = self._by_id.get(event.event_id)
            if existing is not None:
                if existing != event:
                    raise EventConflict("event id payload conflict")
                return existing
            source_key = (event.source, event.source_sequence)
            source_event = self._by_source_sequence.get(source_key)
            if source_event is not None:
                raise EventConflict("source sequence payload conflict")
            if (
                event.prior_event_id is not None
                and event.prior_event_id not in self._by_id
            ):
                raise EventConflict("superseded event does not exist")
            self._events.append(event)
            self._by_id[event.event_id] = event
            self._by_source_sequence[source_key] = event
            return event

    def events(self) -> tuple[EventEnvelope, ...]:
        with self._lock:
            return tuple(self._events)


__all__ = ["EventConflict", "InMemoryEventLedger"]
