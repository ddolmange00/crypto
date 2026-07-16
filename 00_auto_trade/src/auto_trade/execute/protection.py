"""Pure protection planning and acknowledgement event construction."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from auto_trade.execute.lifecycle import (
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
)
from auto_trade.execute.models import (
    ApprovedOrder,
    ManagementApproval,
    OrderAction,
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
    if protective_order.stop_price is None:
        raise ValueError("protection acknowledgement requires a stop-side order")
    if projection.cumulative_filled_quantity <= 0:
        raise ValueError("protection acknowledgement requires a filled quantity")
    return ProtectionEvent(
        event_id=f"protection-ack:{projection.client_order_id}:{source_sequence}",
        client_order_id=projection.client_order_id,
        protected_quantity=protective_order.quantity,
        observed_at=observed_at,
    )


__all__ = ["plan_protection", "protection_ack_event"]
