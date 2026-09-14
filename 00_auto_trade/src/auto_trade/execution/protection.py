"""Pure protection planning and acknowledgement event construction."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Iterable, Optional

from auto_trade.execution.lifecycle import (
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    ProtectionEventKind,
)

if TYPE_CHECKING:  # annotation-only (ruff F821 sweep 2026-09-05)
    from auto_trade.execution.lifecycle import ExecutionEvent


PROTECTION_QUANTITY_TOLERANCE = 1e-9


@dataclass(frozen=True)
class ProtectionExpectationV1:
    """One decision-time parent→protective-child quantity expectation."""

    parent_client_order_id: str
    protective_client_order_id: str
    protected_quantity: float

    def __post_init__(self) -> None:
        for name in ("parent_client_order_id", "protective_client_order_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be non-empty")
            object.__setattr__(self, name, value.strip())
        value = self.protected_quantity
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("protected_quantity must be finite and positive")
        normalized = float(value)
        if not math.isfinite(normalized) or normalized <= 0:
            raise ValueError("protected_quantity must be finite and positive")
        object.__setattr__(self, "protected_quantity", normalized)


def protection_child_id(idempotency_key: str, parent_client_order_id: str) -> str:
    """Return the stable protective child identity shared by planning and execution."""

    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise ValueError("idempotency_key must be non-empty")
    if not isinstance(parent_client_order_id, str) or not parent_client_order_id.strip():
        raise ValueError("parent_client_order_id must be non-empty")
    parent_tag = hashlib.sha256(parent_client_order_id.strip().encode()).hexdigest()[:12]
    return f"mng-protect:{idempotency_key.strip()}:{parent_tag}"


def plan_protection_topology(
    *,
    idempotency_key: str,
    residual_quantity: float,
    funded_parents: Iterable[tuple[str, float]],
) -> tuple[ProtectionExpectationV1, ...]:
    """Allocate one residual across funded parents in deterministic identity order.

    The function owns both the allocation rule and child identity.  It fails closed when the
    decision-time parent set cannot fully cover the residual; callers must keep the existing stop
    rather than persist or execute a partial topology.
    """

    if isinstance(residual_quantity, bool) or not isinstance(
        residual_quantity, (int, float)
    ):
        raise ValueError("residual_quantity must be finite and positive")
    residual = float(residual_quantity)
    if not math.isfinite(residual) or residual <= 0:
        raise ValueError("residual_quantity must be finite and positive")

    normalized: list[tuple[str, float]] = []
    seen: set[str] = set()
    for raw_parent_id, raw_quantity in funded_parents:
        if not isinstance(raw_parent_id, str) or not raw_parent_id.strip():
            raise ValueError("funded parent id must be non-empty")
        parent_id = raw_parent_id.strip()
        if parent_id in seen:
            raise ValueError("funded parent ids must be unique")
        seen.add(parent_id)
        if isinstance(raw_quantity, bool) or not isinstance(raw_quantity, (int, float)):
            raise ValueError("funded parent quantity must be finite and positive")
        quantity = float(raw_quantity)
        if not math.isfinite(quantity):
            raise ValueError("funded parent quantity must be finite")
        if quantity <= 0:
            raise ValueError("funded parent quantity must be positive")
        normalized.append((parent_id, quantity))

    if math.fsum(quantity for _, quantity in normalized) + PROTECTION_QUANTITY_TOLERANCE < residual:
        raise ValueError("funded parent capacity cannot cover residual quantity")

    remaining = residual
    planned: list[ProtectionExpectationV1] = []
    for parent_id, capacity in sorted(normalized):
        if remaining <= PROTECTION_QUANTITY_TOLERANCE:
            break
        credit = min(remaining, capacity)
        if credit <= PROTECTION_QUANTITY_TOLERANCE:
            continue
        planned.append(
            ProtectionExpectationV1(
                parent_client_order_id=parent_id,
                protective_client_order_id=protection_child_id(idempotency_key, parent_id),
                protected_quantity=credit,
            )
        )
        remaining -= credit
    if remaining > PROTECTION_QUANTITY_TOLERANCE:
        raise ValueError("funded parent capacity cannot cover residual quantity")
    return tuple(planned)
from auto_trade.execution.models import (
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

    from auto_trade.execution.lifecycle import ExecutionEvent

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

    from auto_trade.execution.lifecycle import ExecutionEvent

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
    "PROTECTION_QUANTITY_TOLERANCE",
    "ProtectionExpectationV1",
    "plan_protection",
    "plan_protection_topology",
    "protection_child_id",
    "protection_ack_event",
    "protection_lost_event",
    "protection_lost_from_cancellation",
    "protection_consumed_from_fill",
]
