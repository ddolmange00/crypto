"""Approval-bound execution contracts."""

from auto_trade.execute.models import (
    ApprovedOrder,
    OrderAction,
    OrderKind,
    WorkingType,
    build_approved_order,
)
from auto_trade.execute.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    ProtectionEventKind,
    apply_execution_event,
    apply_protection_event,
)
from auto_trade.execute.shadow import (
    ProtectivePositionSnapshot,
    PublicCandle,
    PublicTrade,
    ShadowBook,
    ShadowFill,
    ShadowLevel,
    simulate_aggressive_fill,
    simulate_protective_triggers,
)
from auto_trade.execute.queue_model import (
    PassiveFill,
    PassiveOutcome,
    PassiveAdvance,
    PassiveTapeState,
    advance_passive_fill,
    open_passive_state,
    simulate_passive_fill,
)

__all__ = [
    "ApprovedOrder",
    "ExecutionEvent",
    "ExecutionProjection",
    "ExecutionStatus",
    "OrderAction",
    "OrderKind",
    "WorkingType",
    "PassiveFill",
    "PassiveOutcome",
    "ProtectionEvent",
    "ProtectionEventKind",
    "ProtectivePositionSnapshot",
    "PublicCandle",
    "PublicTrade",
    "ShadowBook",
    "ShadowFill",
    "ShadowLevel",
    "apply_execution_event",
    "apply_protection_event",
    "build_approved_order",
    "simulate_aggressive_fill",
    "PassiveAdvance",
    "PassiveTapeState",
    "advance_passive_fill",
    "open_passive_state",
    "simulate_passive_fill",
    "simulate_protective_triggers",
]
