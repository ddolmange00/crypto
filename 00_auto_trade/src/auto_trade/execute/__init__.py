"""Approval-bound execution contracts."""

from auto_trade.execute.models import (
    ApprovedOrder,
    OrderAction,
    OrderKind,
    build_approved_order,
)
from auto_trade.execute.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    apply_execution_event,
    apply_protection_event,
)
from auto_trade.execute.shadow import (
    ShadowBook,
    ShadowFill,
    ShadowLevel,
    simulate_aggressive_fill,
)

__all__ = [
    "ApprovedOrder",
    "ExecutionEvent",
    "ExecutionProjection",
    "ExecutionStatus",
    "OrderAction",
    "OrderKind",
    "ProtectionEvent",
    "ShadowBook",
    "ShadowFill",
    "ShadowLevel",
    "apply_execution_event",
    "apply_protection_event",
    "build_approved_order",
    "simulate_aggressive_fill",
]
