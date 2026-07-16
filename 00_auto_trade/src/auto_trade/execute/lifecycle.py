"""Monotonic execution and protection projection reducers."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple


class ExecutionStatus(str, Enum):
    PREPARED = "prepared"
    UNKNOWN = "unknown"
    NEW = "new"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"
    EXPIRED = "expired"


_TERMINAL = frozenset(
    {
        ExecutionStatus.FILLED,
        ExecutionStatus.CANCELED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.EXPIRED,
    }
)

_LEGAL_TRANSITIONS = {
    ExecutionStatus.PREPARED: frozenset(
        {
            ExecutionStatus.UNKNOWN,
            ExecutionStatus.NEW,
            ExecutionStatus.PARTIALLY_FILLED,
            ExecutionStatus.FILLED,
            ExecutionStatus.CANCELED,
            ExecutionStatus.REJECTED,
            ExecutionStatus.EXPIRED,
        }
    ),
    ExecutionStatus.UNKNOWN: frozenset(
        {
            ExecutionStatus.UNKNOWN,
            ExecutionStatus.NEW,
            ExecutionStatus.PARTIALLY_FILLED,
            ExecutionStatus.FILLED,
            ExecutionStatus.CANCELED,
            ExecutionStatus.REJECTED,
            ExecutionStatus.EXPIRED,
        }
    ),
    ExecutionStatus.NEW: frozenset(
        {
            ExecutionStatus.NEW,
            ExecutionStatus.PARTIALLY_FILLED,
            ExecutionStatus.FILLED,
            ExecutionStatus.CANCELED,
            ExecutionStatus.EXPIRED,
        }
    ),
    ExecutionStatus.PARTIALLY_FILLED: frozenset(
        {
            ExecutionStatus.PARTIALLY_FILLED,
            ExecutionStatus.FILLED,
            ExecutionStatus.CANCELED,
            ExecutionStatus.EXPIRED,
        }
    ),
}


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _digest(payload: dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class ExecutionEvent:
    event_id: str
    client_order_id: str
    exchange_order_id: Optional[str]
    status: ExecutionStatus
    cumulative_filled_quantity: float
    average_fill_price: Optional[float]
    source_sequence: int
    observed_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_id", _text(self.event_id, "event_id"))
        object.__setattr__(
            self, "client_order_id", _text(self.client_order_id, "client_order_id")
        )
        if self.exchange_order_id is not None:
            object.__setattr__(
                self,
                "exchange_order_id",
                _text(self.exchange_order_id, "exchange_order_id"),
            )
        if self.status is ExecutionStatus.PREPARED:
            raise ValueError("PREPARED is a projection state, not an external event")
        if (
            not math.isfinite(self.cumulative_filled_quantity)
            or self.cumulative_filled_quantity < 0
        ):
            raise ValueError("cumulative filled quantity must be finite and non-negative")
        if self.cumulative_filled_quantity > 0:
            if self.average_fill_price is None or not math.isfinite(self.average_fill_price):
                raise ValueError("filled event requires a finite average fill price")
            if self.average_fill_price <= 0:
                raise ValueError("average fill price must be positive")
        elif self.average_fill_price is not None:
            raise ValueError("zero-fill event cannot carry an average fill price")
        if self.source_sequence < 1:
            raise ValueError("source sequence must be positive")
        _aware(self.observed_at, "observed_at")

    @property
    def digest(self) -> str:
        return _digest(
            {
                "event_id": self.event_id,
                "client_order_id": self.client_order_id,
                "exchange_order_id": self.exchange_order_id,
                "status": self.status.value,
                "cumulative_filled_quantity": self.cumulative_filled_quantity,
                "average_fill_price": self.average_fill_price,
                "source_sequence": self.source_sequence,
                "observed_at": self.observed_at.isoformat(),
            }
        )


@dataclass(frozen=True)
class ProtectionEvent:
    event_id: str
    client_order_id: str
    protected_quantity: float
    observed_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_id", _text(self.event_id, "event_id"))
        object.__setattr__(
            self, "client_order_id", _text(self.client_order_id, "client_order_id")
        )
        if not math.isfinite(self.protected_quantity) or self.protected_quantity < 0:
            raise ValueError("protected quantity must be finite and non-negative")
        _aware(self.observed_at, "observed_at")

    @property
    def digest(self) -> str:
        return _digest(
            {
                "event_id": self.event_id,
                "client_order_id": self.client_order_id,
                "protected_quantity": self.protected_quantity,
                "observed_at": self.observed_at.isoformat(),
            }
        )


@dataclass(frozen=True)
class ExecutionProjection:
    client_order_id: str
    requested_quantity: float
    exchange_order_id: Optional[str]
    status: ExecutionStatus
    cumulative_filled_quantity: float
    average_fill_price: Optional[float]
    protected_quantity: float
    last_source_sequence: int
    execution_event_digests: Tuple[Tuple[str, str], ...]
    protection_event_digests: Tuple[Tuple[str, str], ...]

    @classmethod
    def new(cls, client_order_id: str, *, requested_quantity: float) -> "ExecutionProjection":
        order_id = _text(client_order_id, "client_order_id")
        if not math.isfinite(requested_quantity) or requested_quantity <= 0:
            raise ValueError("requested quantity must be finite and positive")
        return cls(
            client_order_id=order_id,
            requested_quantity=requested_quantity,
            exchange_order_id=None,
            status=ExecutionStatus.PREPARED,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            protected_quantity=0.0,
            last_source_sequence=0,
            execution_event_digests=(),
            protection_event_digests=(),
        )

    @property
    def terminal(self) -> bool:
        return self.status in _TERMINAL

    @property
    def protection_debt_quantity(self) -> float:
        return self.cumulative_filled_quantity - self.protected_quantity


def _replay_or_conflict(
    records: Tuple[Tuple[str, str], ...], event_id: str, digest: str
) -> bool:
    for existing_id, existing_digest in records:
        if existing_id == event_id:
            if existing_digest != digest:
                raise ValueError("event id payload conflict")
            return True
    return False


def apply_execution_event(
    projection: ExecutionProjection,
    event: ExecutionEvent,
) -> ExecutionProjection:
    if event.client_order_id != projection.client_order_id:
        raise ValueError("client order id mismatch")
    if _replay_or_conflict(
        projection.execution_event_digests, event.event_id, event.digest
    ):
        return projection
    late_fill_after_terminal = (
        projection.status in {
            ExecutionStatus.CANCELED,
            ExecutionStatus.REJECTED,
            ExecutionStatus.EXPIRED,
        }
        and event.status in {
            ExecutionStatus.PARTIALLY_FILLED,
            ExecutionStatus.FILLED,
        }
        and event.cumulative_filled_quantity > projection.cumulative_filled_quantity
    )
    if projection.status is ExecutionStatus.FILLED:
        raise ValueError("terminal execution projection cannot transition")
    if projection.terminal and not late_fill_after_terminal:
        raise ValueError("terminal execution projection cannot transition")
    if not late_fill_after_terminal and event.status not in _LEGAL_TRANSITIONS.get(
        projection.status, frozenset()
    ):
        raise ValueError("illegal execution transition")
    if event.source_sequence <= projection.last_source_sequence:
        raise ValueError("source sequence must increase")
    if event.cumulative_filled_quantity < projection.cumulative_filled_quantity:
        raise ValueError("cumulative fill cannot regress")
    if event.cumulative_filled_quantity > projection.requested_quantity:
        raise ValueError("cumulative fill cannot exceed requested quantity")
    if (
        projection.exchange_order_id is not None
        and event.exchange_order_id is not None
        and event.exchange_order_id != projection.exchange_order_id
    ):
        raise ValueError("exchange order id cannot change")
    if event.status is ExecutionStatus.FILLED and not math.isclose(
        event.cumulative_filled_quantity,
        projection.requested_quantity,
        rel_tol=1e-12,
        abs_tol=1e-12,
    ):
        raise ValueError("FILLED requires the full requested quantity")
    if event.status is ExecutionStatus.PARTIALLY_FILLED and not (
        0 < event.cumulative_filled_quantity < projection.requested_quantity
    ):
        raise ValueError("PARTIALLY_FILLED requires a strict partial quantity")

    return replace(
        projection,
        exchange_order_id=event.exchange_order_id or projection.exchange_order_id,
        status=event.status,
        cumulative_filled_quantity=event.cumulative_filled_quantity,
        average_fill_price=event.average_fill_price,
        last_source_sequence=event.source_sequence,
        execution_event_digests=projection.execution_event_digests
        + ((event.event_id, event.digest),),
    )


def apply_protection_event(
    projection: ExecutionProjection,
    event: ProtectionEvent,
) -> ExecutionProjection:
    if event.client_order_id != projection.client_order_id:
        raise ValueError("client order id mismatch")
    if _replay_or_conflict(
        projection.protection_event_digests, event.event_id, event.digest
    ):
        return projection
    if event.protected_quantity < projection.protected_quantity:
        raise ValueError("protected quantity cannot regress")
    if event.protected_quantity > projection.cumulative_filled_quantity:
        raise ValueError("protected quantity cannot exceed filled quantity")
    return replace(
        projection,
        protected_quantity=event.protected_quantity,
        protection_event_digests=projection.protection_event_digests
        + ((event.event_id, event.digest),),
    )
