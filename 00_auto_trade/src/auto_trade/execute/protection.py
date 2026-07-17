"""Pure protection planning and acknowledgement event construction."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from auto_trade.execute.lifecycle import (
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    ProtectionEventKind,
)
from auto_trade.execute.models import (
    ApprovedOrder,
    ManagementApproval,
    OrderAction,
    WorkingType,
    build_protective_order,
)


def plan_protection(
    projection: ExecutionProjection,
    management_approval: ManagementApproval,
    *,
    client_order_id: str,
) -> Optional[ApprovedOrder]:
    if management_approval.action is not OrderAction.PROTECT:
        raise ValueError("protection planning requires a PROTECT management approval")
    if management_approval.stop_price is None:
        raise ValueError("protection planning requires a stop-price approval")
    if projection.status not in (
        ExecutionStatus.PARTIALLY_FILLED,
        ExecutionStatus.FILLED,
    ):
        return None
    if projection.cumulative_filled_quantity <= projection.protected_quantity:
        return None
    return build_protective_order(
        management_approval,
        projection,
        client_order_id=client_order_id,
    )


def protection_ack_event(
    projection: ExecutionProjection,
    protective_order: ApprovedOrder,
    *,
    source_sequence: int,
    observed_at: datetime,
) -> ProtectionEvent:
    """Credit protection only for an acked stop-side protective order.

    protected_quantity is the protective order's own quantity (the plan-time
    filled snapshot, same float): a fill that lands between plan and ack keeps
    debt positive so the re-arm cycle picks it up, and a take-profit-only
    order can never clear stop-side protection debt.
    """

    if isinstance(source_sequence, bool) or not isinstance(source_sequence, int):
        raise ValueError("source_sequence must be an integer")
    if source_sequence < 1:
        raise ValueError("source_sequence must be positive")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")
    if protective_order.action is not OrderAction.PROTECT:
        raise ValueError("protection acknowledgement requires a PROTECT order")
    if protective_order.parent_client_order_id != projection.client_order_id:
        raise ValueError("protection acknowledgement parent order mismatch")
    if protective_order.stop_price is None:
        raise ValueError("protection acknowledgement requires a stop-side order")
    if protective_order.working_type is not WorkingType.CONTRACT_PRICE:
        raise ValueError(
            "MARK_PRICE protection cannot be acknowledged until a mark stream is wired"
        )
    if projection.cumulative_filled_quantity <= 0:
        raise ValueError("protection acknowledgement requires a filled quantity")
    return ProtectionEvent(
        event_id=(
            f"protection-ack:{projection.client_order_id}:"
            f"{protective_order.client_order_id}:{source_sequence}"
        ),
        client_order_id=projection.client_order_id,
        protective_client_order_id=protective_order.client_order_id,
        kind=ProtectionEventKind.ACKNOWLEDGED,
        protected_quantity=protective_order.quantity,
        observed_at=observed_at,
    )


def protection_lost_event(
    entry_projection: ExecutionProjection,
    protective_order: ApprovedOrder,
    protective_projection: ExecutionProjection,
    *,
    observed_at: datetime,
) -> ProtectionEvent:
    """Remove only one canceled, zero-fill stop's active protection credit."""

    if protective_order.action is not OrderAction.PROTECT:
        raise ValueError("protection loss requires a PROTECT order")
    if protective_order.parent_client_order_id != entry_projection.client_order_id:
        raise ValueError("protection loss parent order mismatch")
    if protective_order.stop_price is None:
        raise ValueError("take-profit cancellation is not protection loss")
    if protective_projection.client_order_id != protective_order.client_order_id:
        raise ValueError("protective order projection identity mismatch")
    if protective_projection.status is not ExecutionStatus.CANCELED:
        raise ValueError("protection loss requires a canceled protective order")
    if protective_projection.cumulative_filled_quantity != 0:
        raise ValueError("filled protective order cannot produce protection loss")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")
    if not any(
        client_order_id == protective_order.client_order_id
        for client_order_id, _ in entry_projection.active_protection_quantities
    ):
        raise ValueError("canceled protective order has no active protection credit")
    return ProtectionEvent(
        event_id=(
            f"protection-lost:{protective_order.client_order_id}:"
            f"{protective_projection.last_source_sequence}"
        ),
        client_order_id=entry_projection.client_order_id,
        protective_client_order_id=protective_order.client_order_id,
        kind=ProtectionEventKind.LOST,
        protected_quantity=protective_order.quantity,
        observed_at=observed_at,
    )


def protection_lost_from_cancellation(
    entry_projection: ExecutionProjection,
    protective_projection: ExecutionProjection,
    cancellation: "ExecutionEvent",
) -> ProtectionEvent:
    """Build the durable loss fact paired atomically with a zero-fill cancel."""

    from auto_trade.execute.lifecycle import ExecutionEvent

    if not isinstance(cancellation, ExecutionEvent):
        raise ValueError("cancellation must be an ExecutionEvent")
    if cancellation.client_order_id != protective_projection.client_order_id:
        raise ValueError("cancellation and protective projection identity mismatch")
    if protective_projection.status is not ExecutionStatus.CANCELED:
        raise ValueError("protection loss requires a canceled protective projection")
    if protective_projection.cumulative_filled_quantity != 0:
        raise ValueError("filled protective order cannot produce protection loss")
    active = dict(entry_projection.active_protection_quantities)
    protected_quantity = active.get(protective_projection.client_order_id)
    if protected_quantity is None:
        raise ValueError("canceled protective order has no active protection credit")
    return ProtectionEvent(
        event_id=(
            f"protection-lost:{protective_projection.client_order_id}:"
            f"{cancellation.event_id}"
        ),
        client_order_id=entry_projection.client_order_id,
        protective_client_order_id=protective_projection.client_order_id,
        kind=ProtectionEventKind.LOST,
        protected_quantity=protected_quantity,
        observed_at=cancellation.observed_at,
    )


def protection_consumed_from_fill(
    entry_projection: ExecutionProjection,
    protective_projection: ExecutionProjection,
    fill: "ExecutionEvent",
) -> ProtectionEvent:
    """Retire an active stop credit in the same transaction as its fill."""

    from auto_trade.execute.lifecycle import ExecutionEvent

    if not isinstance(fill, ExecutionEvent):
        raise ValueError("fill must be an ExecutionEvent")
    if fill.client_order_id != protective_projection.client_order_id:
        raise ValueError("fill and protective projection identity mismatch")
    if protective_projection.status is not ExecutionStatus.FILLED:
        raise ValueError("protection consumption requires a filled projection")
    if protective_projection.cumulative_filled_quantity <= 0:
        raise ValueError("protection consumption requires a positive fill")
    active = dict(entry_projection.active_protection_quantities)
    protected_quantity = active.get(protective_projection.client_order_id)
    if protected_quantity is None:
        raise ValueError("filled protective order has no active protection credit")
    return ProtectionEvent(
        event_id=(
            f"protection-consumed:{protective_projection.client_order_id}:"
            f"{fill.event_id}"
        ),
        client_order_id=entry_projection.client_order_id,
        protective_client_order_id=protective_projection.client_order_id,
        kind=ProtectionEventKind.CONSUMED,
        protected_quantity=protected_quantity,
        observed_at=fill.observed_at,
    )


__all__ = [
    "plan_protection",
    "protection_ack_event",
    "protection_lost_event",
    "protection_lost_from_cancellation",
    "protection_consumed_from_fill",
]
