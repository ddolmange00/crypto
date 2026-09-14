"""Approval-bound execution contracts."""

from auto_trade.execution.models import (
    ApprovedOrder,
    OrderAction,
    OrderKind,
    WorkingType,
    build_approved_order,
)
from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    ProtectionEventKind,
    apply_execution_event,
    apply_protection_event,
)
from auto_trade.execution.shadow import (
    ProtectivePositionSnapshot,
    PublicCandle,
    PublicTrade,
    ShadowBook,
    ShadowFill,
    ShadowLevel,
    simulate_aggressive_fill,
    simulate_protective_triggers,
)
from auto_trade.execution.queue_model import (
    PassiveAdvance,
    PassiveOutcome,
    PassiveTapeState,
    advance_passive_fill,
    open_passive_state,
)

__all__ = [
    "ApprovedOrder",
    "ExecutionEvent",
    "ExecutionProjection",
    "ExecutionStatus",
    "OrderAction",
    "OrderKind",
    "WorkingType",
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
    "simulate_protective_triggers",
]
