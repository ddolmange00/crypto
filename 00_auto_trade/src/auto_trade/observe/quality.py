"""Field provenance and freshness classification for market observations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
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

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("source must be non-empty")
        if not _is_aware(self.received_time):
            raise ValueError("received_time must be timezone-aware")
        if self.event_time is not None and not _is_aware(self.event_time):
            raise ValueError("event_time must be timezone-aware")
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
    if observed.value is None:
        return FieldQuality.MISSING
    if _value_is_invalid(observed.value):
        return FieldQuality.INVALID
    if observed.meta.event_time is None:
        return FieldQuality.UNKNOWN_TIME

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

