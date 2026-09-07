"""Field provenance and freshness classification for market observations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Generic, Optional, Tuple, TypeVar


T = TypeVar("T")


class FieldQuality(str, Enum):
    VALID = "valid"
    STALE = "stale"
    MISSING = "missing"
    INVALID = "invalid"
    GAPPED = "gapped"
    UNKNOWN_TIME = "unknown_time"
    UNAVAILABLE = "unavailable"


class ReceptionStatus(str, Enum):
    """What the collector actually knew about reception at ``available_at``.

    A transport being connected is deliberately not equivalent to a field being delivered.
    ``NO_EVENT`` is reserved for event-driven feeds whose whole coverage window was observed;
    ``NO_DELIVERY`` means an expected-cadence stream was connected but produced no frames.
    """

    DELIVERED = "delivered"
    CONNECTED = "connected"
    NO_DELIVERY = "no_delivery"
    NO_EVENT = "no_event"
    DISCONNECTED = "disconnected"
    MISSING = "missing"


def _is_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


@dataclass(frozen=True)
class FieldMeta:
    source: str
    event_time: Optional[datetime]
    received_time: datetime
    received_monotonic: float
    sequence: Optional[int]
    quality: FieldQuality
    errors: Tuple[str, ...] = ()
    available_at: Optional[datetime] = None
    reception_status: ReceptionStatus = ReceptionStatus.DELIVERED
    coverage: str = "point"
    calculation_version: str = "raw_v1"

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("source must be non-empty")
        if not _is_aware(self.received_time):
            raise ValueError("received_time must be timezone-aware")
        if self.event_time is not None and not _is_aware(self.event_time):
            raise ValueError("event_time must be timezone-aware")
        if self.available_at is None:
            object.__setattr__(self, "available_at", self.received_time)
        elif not _is_aware(self.available_at):
            raise ValueError("available_at must be timezone-aware")
        if not isinstance(self.reception_status, ReceptionStatus):
            try:
                object.__setattr__(
                    self, "reception_status", ReceptionStatus(self.reception_status)
                )
            except ValueError as exc:
                raise ValueError("invalid reception_status") from exc
        if not self.coverage.strip():
            raise ValueError("coverage must be non-empty")
        if not self.calculation_version.strip():
            raise ValueError("calculation_version must be non-empty")
        if not math.isfinite(self.received_monotonic) or self.received_monotonic < 0:
            raise ValueError("received_monotonic must be finite and non-negative")
        if self.sequence is not None and self.sequence < 0:
            raise ValueError("sequence must be non-negative")


@dataclass(frozen=True)
class Observed(Generic[T]):
    value: Optional[T]
    meta: FieldMeta


@dataclass(frozen=True)
class FreshnessPolicy:
    max_transport_age_seconds: float
    max_cache_age_seconds: float
    max_future_skew_seconds: float = 1.0

    def __post_init__(self) -> None:
        values = (
            self.max_transport_age_seconds,
            self.max_cache_age_seconds,
            self.max_future_skew_seconds,
        )
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("freshness limits must be finite and non-negative")


def _value_is_invalid(value: object) -> bool:
    return isinstance(value, float) and not math.isfinite(value)


def assess_quality(
    observed: Observed[object],
    policy: FreshnessPolicy,
    *,
    now: datetime,
    monotonic_now: float,
) -> FieldQuality:
    """Return effective quality without mutating the source observation."""
    if not _is_aware(now):
        raise ValueError("now must be timezone-aware")
    if not math.isfinite(monotonic_now) or monotonic_now < 0:
        raise ValueError("monotonic_now must be finite and non-negative")

    source_quality = observed.meta.quality
    if source_quality is not FieldQuality.VALID:
        return source_quality
    if observed.meta.reception_status in {
        ReceptionStatus.CONNECTED,
        ReceptionStatus.NO_DELIVERY,
        ReceptionStatus.DISCONNECTED,
        ReceptionStatus.MISSING,
    }:
        return FieldQuality.UNAVAILABLE
    if observed.value is None:
        return FieldQuality.MISSING
    if _value_is_invalid(observed.value):
        return FieldQuality.INVALID
    if observed.meta.event_time is None:
        return FieldQuality.UNKNOWN_TIME

    available_at = observed.meta.available_at
    if available_at is None:  # construction invariant; explicit for type checkers.
        return FieldQuality.UNKNOWN_TIME
    # ``available_at`` is stamped by the receive clock, while ``now`` is the frame capture clock.
    # An exchange-clock refresh can move the latter backwards between those reads, so apply the
    # same explicit skew allowance used for event time. Anything beyond it remains future knowledge.
    if available_at > now + timedelta(seconds=policy.max_future_skew_seconds):
        return FieldQuality.INVALID

    transport_age = (now - observed.meta.event_time).total_seconds()
    cache_age = monotonic_now - observed.meta.received_monotonic
    if transport_age < -policy.max_future_skew_seconds or cache_age < 0:
        return FieldQuality.INVALID
    if (
        transport_age > policy.max_transport_age_seconds
        or cache_age > policy.max_cache_age_seconds
    ):
        return FieldQuality.STALE
    return FieldQuality.VALID


__all__ = [
    "FieldMeta",
    "FieldQuality",
    "FreshnessPolicy",
    "Observed",
    "ReceptionStatus",
    "assess_quality",
]

