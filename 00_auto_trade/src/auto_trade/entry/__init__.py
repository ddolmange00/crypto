"""Scenario-owned entry timing and intent contracts."""

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegRuntime,
    LegState,
    reduce_leg,
)
from auto_trade.entry.models import EntryIntent, TriggerEvidence
from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.trigger import TriggerEvaluatorRegistry
from auto_trade.entry.watcher import WatchAction, WatchResult, watch_leg

__all__ = [
    "EntryEvent",
    "EntryEventType",
    "EntryIntent",
    "LegRuntime",
    "LegState",
    "TriggerEvidence",
    "TriggerEvaluatorRegistry",
    "InvalidationEvaluatorRegistry",
    "WatchAction",
    "WatchResult",
    "build_entry_intent",
    "reduce_leg",
    "watch_leg",
]
