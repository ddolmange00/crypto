"""Monotonic execution and protection projection reducers.

I-3c brief (carried, not resolved here): the X6/X7 fee-carrying event_id scheme
stays distinct from feeless ids (digest-collision contract) · fee-producer +
monotonic-epoch wiring · non-empty arming_state invariant.
"""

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


class ProtectionEventKind(str, Enum):
    ACKNOWLEDGED = "acknowledged"
    LOST = "lost"
    CONSUMED = "consumed"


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
    # Simulated fill economics carried from the fill model (X6 taker / X7 maker) so
    # the shadow ledger persists the maker/taker fee the simulator computed instead
    # of re-deriving one blended rate (fee dualization). Both are provided together
    # or not at all; legacy / protective-trigger events leave them None and keep a
    # byte-identical digest (fee keys are added only when present).
    #
    # CONTRACT — fee_quote is the fee for THIS event's fill *delta* (the incremental
    # quantity this event adds), never the order's cumulative running fee. The shadow
    # ledger (_record_shadow_fill) SUMS fee_quote across an order's fills, so loading a
    # cumulative fee onto a PARTIALLY_FILLED->FILLED sequence re-charges the earlier
    # partials' units (double count). See test_shadow_account_ledger for the
    # delta-vs-cumulative pin that fixes this contract's reason to exist.
    fee_quote: Optional[float] = None
    liquidity_role: Optional[str] = None
    # Physical/source knowledge clock.  Backfilled market events intentionally keep an older
    # ``observed_at``; consumers must gate on this clock to avoid learning from a late insert at an
    # earlier PIT cut.  ``None`` is legacy compatibility and is stored as observed_at.
    available_at: Optional[datetime] = None
    slippage_bps: Optional[float] = None
    source_frame_id: Optional[str] = None
    book_observed_at: Optional[datetime] = None
    benchmark_price: Optional[float] = None
    book_digest: Optional[str] = None
    book_available_at: Optional[datetime] = None
    # E-6: top-of-book of the book this fill executed against. Additive and optional — every
    # legacy / protective-trigger / passive event leaves them None and keeps a byte-identical
    # digest (the payload only adds keys that are present). Observation metadata for drift
    # decomposition; deliberately NOT part of the ledger's economics digest.
    book_best_bid: Optional[float] = None
    book_best_ask: Optional[float] = None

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
        if self.available_at is not None:
            _aware(self.available_at, "available_at")
            if self.available_at < self.observed_at:
                raise ValueError("available_at must not precede observed_at")
        if self.slippage_bps is not None:
            if not math.isfinite(self.slippage_bps):
                raise ValueError("slippage_bps must be finite")
            object.__setattr__(
                self, "source_frame_id", _text(self.source_frame_id or "", "source_frame_id")
            )
        elif self.source_frame_id is not None:
            object.__setattr__(
                self, "source_frame_id", _text(self.source_frame_id, "source_frame_id")
            )
        if self.book_observed_at is not None:
            _aware(self.book_observed_at, "book_observed_at")
        if self.book_available_at is not None:
            _aware(self.book_available_at, "book_available_at")
            if self.book_observed_at is None:
                raise ValueError("book_available_at requires book_observed_at")
            if self.book_available_at < self.book_observed_at:
                raise ValueError("book_available_at cannot precede book_observed_at")
        if self.benchmark_price is not None and (
            not math.isfinite(self.benchmark_price) or self.benchmark_price <= 0
        ):
            raise ValueError("benchmark_price must be finite and positive")
        if self.book_digest is not None:
            object.__setattr__(self, "book_digest", _text(self.book_digest, "book_digest"))
            if self.source_frame_id is None:
                raise ValueError("book_digest requires source_frame_id")
        # E-6: both sides or neither, and never a crossed/absurd pair — a half-recorded or
        # inverted top-of-book would silently corrupt the drift decomposition it exists for.
        if (self.book_best_bid is None) != (self.book_best_ask is None):
            raise ValueError("book_best_bid and book_best_ask are recorded together")
        if self.book_best_bid is not None:
            for name in ("book_best_bid", "book_best_ask"):
                value = getattr(self, name)
                if not math.isfinite(value) or value <= 0:
                    raise ValueError(f"{name} must be finite and positive")
            if self.book_best_bid >= self.book_best_ask:
                raise ValueError("recorded top-of-book must not be crossed")
        if (self.fee_quote is None) != (self.liquidity_role is None):
            raise ValueError("fee_quote and liquidity_role must be provided together")
        if self.fee_quote is not None:
            if not math.isfinite(self.fee_quote) or self.fee_quote < 0:
                raise ValueError("fee_quote must be finite and non-negative")
            role = _text(self.liquidity_role, "liquidity_role")
            if role not in ("maker", "taker"):
                raise ValueError("liquidity_role must be 'maker' or 'taker'")
            object.__setattr__(self, "liquidity_role", role)

    @property
    def digest(self) -> str:
        payload = {
            "event_id": self.event_id,
            "client_order_id": self.client_order_id,
            "exchange_order_id": self.exchange_order_id,
            "status": self.status.value,
            "cumulative_filled_quantity": self.cumulative_filled_quantity,
            "average_fill_price": self.average_fill_price,
            "source_sequence": self.source_sequence,
            "observed_at": self.observed_at.isoformat(),
        }
        if self.fee_quote is not None:
            payload["fee_quote"] = self.fee_quote
            payload["liquidity_role"] = self.liquidity_role
        for name in (
            "slippage_bps",
            "source_frame_id",
            "benchmark_price",
            "book_digest",
        ):
            value = getattr(self, name)
            if value is not None:
                payload[name] = value
        if self.book_observed_at is not None:
            payload["book_observed_at"] = self.book_observed_at.isoformat()
        if self.book_available_at is not None:
            payload["book_available_at"] = self.book_available_at.isoformat()
        return _digest(payload)

    @property
    def legacy_digest(self) -> str:
        payload = {
            "event_id": self.event_id,
            "client_order_id": self.client_order_id,
            "exchange_order_id": self.exchange_order_id,
            "status": self.status.value,
            "cumulative_filled_quantity": self.cumulative_filled_quantity,
            "average_fill_price": self.average_fill_price,
            "source_sequence": self.source_sequence,
            "observed_at": self.observed_at.isoformat(),
        }
        if self.fee_quote is not None:
            payload["fee_quote"] = self.fee_quote
            payload["liquidity_role"] = self.liquidity_role
        return _digest(payload)


@dataclass(frozen=True)
class ProtectionEvent:
    event_id: str
    client_order_id: str
    protected_quantity: float
    observed_at: datetime
    protective_client_order_id: Optional[str] = None
    kind: ProtectionEventKind = ProtectionEventKind.ACKNOWLEDGED

    def __post_init__(self) -> None:
        object.__setattr__(self, "event_id", _text(self.event_id, "event_id"))
        object.__setattr__(
            self, "client_order_id", _text(self.client_order_id, "client_order_id")
        )
        protective_client_order_id = self.protective_client_order_id
        if protective_client_order_id is None:
            protective_client_order_id = f"legacy:{self.event_id}"
        object.__setattr__(
            self,
            "protective_client_order_id",
            _text(protective_client_order_id, "protective_client_order_id"),
        )
        if not isinstance(self.kind, ProtectionEventKind):
            raise ValueError("protection event kind must be a ProtectionEventKind")
        if not math.isfinite(self.protected_quantity) or self.protected_quantity < 0:
            raise ValueError("protected quantity must be finite and non-negative")
        _aware(self.observed_at, "observed_at")

    @property
    def digest(self) -> str:
        return _digest(
            {
                "event_id": self.event_id,
                "client_order_id": self.client_order_id,
                "protective_client_order_id": self.protective_client_order_id,
                "kind": self.kind.value,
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
    active_protection_quantities: Tuple[Tuple[str, float], ...] = ()
    retired_protection_ids: Tuple[str, ...] = ()
    close_position: bool = False
    last_observed_at: Optional[datetime] = None

    @classmethod
    def new(
        cls,
        client_order_id: str,
        *,
        requested_quantity: float,
        close_position: bool = False,
    ) -> "ExecutionProjection":
        order_id = _text(client_order_id, "client_order_id")
        if not math.isfinite(requested_quantity) or requested_quantity <= 0:
            raise ValueError("requested quantity must be finite and positive")
        if not isinstance(close_position, bool):
            raise ValueError("close_position must be boolean")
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
            active_protection_quantities=(),
            retired_protection_ids=(),
            close_position=close_position,
            last_observed_at=None,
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
    if (
        projection.last_observed_at is not None
        and event.observed_at < projection.last_observed_at
    ):
        raise ValueError("observed_at cannot regress")
    if event.cumulative_filled_quantity < projection.cumulative_filled_quantity:
        raise ValueError("cumulative fill cannot regress")
    if (
        not projection.close_position
        and event.cumulative_filled_quantity > projection.requested_quantity
    ):
        raise ValueError("cumulative fill cannot exceed requested quantity")
    if (
        projection.exchange_order_id is not None
        and event.exchange_order_id is not None
        and event.exchange_order_id != projection.exchange_order_id
    ):
        raise ValueError("exchange order id cannot change")
    if (
        event.status is ExecutionStatus.FILLED
        and not projection.close_position
        and not math.isclose(
            event.cumulative_filled_quantity,
            projection.requested_quantity,
            rel_tol=1e-12,
            abs_tol=1e-12,
        )
    ):
        raise ValueError("FILLED requires the full requested quantity")
    if (
        event.status is ExecutionStatus.FILLED
        and projection.close_position
        and event.cumulative_filled_quantity <= 0
    ):
        raise ValueError("close-position FILLED requires a positive filled quantity")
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
        last_observed_at=event.observed_at,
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
    if (
        event.kind is ProtectionEventKind.ACKNOWLEDGED
        and event.protected_quantity > projection.cumulative_filled_quantity
    ):
        raise ValueError("protected quantity cannot exceed filled quantity")
    active = dict(projection.active_protection_quantities)
    retired = set(projection.retired_protection_ids)
    protective_id = event.protective_client_order_id
    if protective_id is None:  # normalized by ProtectionEvent.__post_init__
        raise RuntimeError("protective client order id is unavailable")
    if event.kind is ProtectionEventKind.ACKNOWLEDGED:
        if protective_id in retired:
            raise ValueError("retired protection identity cannot be acknowledged")
        existing_quantity = active.get(protective_id)
        if existing_quantity is not None and existing_quantity != event.protected_quantity:
            raise ValueError("protective order quantity cannot change")
        active[protective_id] = event.protected_quantity
    else:
        existing_quantity = active.get(protective_id)
        if existing_quantity is None:
            raise ValueError("lost protection is not active")
        if existing_quantity != event.protected_quantity:
            raise ValueError("lost protection quantity mismatch")
        del active[protective_id]
        retired.add(protective_id)
    active_items = tuple(sorted(active.items()))
    return replace(
        projection,
        protected_quantity=max(active.values(), default=0.0),
        protection_event_digests=projection.protection_event_digests
        + ((event.event_id, event.digest),),
        active_protection_quantities=active_items,
        retired_protection_ids=tuple(sorted(retired)),
    )
