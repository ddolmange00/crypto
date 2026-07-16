"""Data-health aggregation from field requirements and provenance."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Mapping, Tuple

from auto_trade.observe.quality import FreshnessPolicy, Observed, FieldQuality, assess_quality


class DataHealthState(str, Enum):
    HEALTHY = "healthy"
    PARTIAL = "partial"
    DEGRADED = "degraded"
    UNUSABLE = "unusable"


@dataclass(frozen=True)
class FieldRequirement:
    name: str
    max_transport_age_seconds: float
    max_cache_age_seconds: float
    required: bool = True

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("requirement name must be non-empty")
        limits = (self.max_transport_age_seconds, self.max_cache_age_seconds)
        if any(not math.isfinite(value) or value < 0 for value in limits):
            raise ValueError("requirement freshness limits must be finite and non-negative")


@dataclass(frozen=True)
class DataHealth:
    state: DataHealthState
    missing_fields: Tuple[str, ...] = ()
    stale_fields: Tuple[str, ...] = ()
    invalid_fields: Tuple[str, ...] = ()
    gapped_fields: Tuple[str, ...] = ()


def assess_fields(
    fields: Mapping[str, Observed[object]],
    requirements: Tuple[FieldRequirement, ...],
    *,
    now: datetime,
    monotonic_now: float,
) -> DataHealth:
    missing = []
    stale = []
    invalid = []
    gapped = []
    required_failure = False

    for requirement in requirements:
        observed = fields.get(requirement.name)
        if observed is None:
            missing.append(requirement.name)
            required_failure = required_failure or requirement.required
            continue
        quality = assess_quality(
            observed,
            FreshnessPolicy(
                requirement.max_transport_age_seconds,
                requirement.max_cache_age_seconds,
            ),
            now=now,
            monotonic_now=monotonic_now,
        )
        if quality in (FieldQuality.MISSING, FieldQuality.UNAVAILABLE):
            missing.append(requirement.name)
        elif quality is FieldQuality.STALE:
            stale.append(requirement.name)
        elif quality is FieldQuality.GAPPED:
            gapped.append(requirement.name)
        elif quality is not FieldQuality.VALID:
            invalid.append(requirement.name)
        else:
            continue
        required_failure = required_failure or requirement.required

    if required_failure:
        state = DataHealthState.UNUSABLE
    elif missing or stale or invalid or gapped:
        state = DataHealthState.PARTIAL
    else:
        state = DataHealthState.HEALTHY
    return DataHealth(
        state=state,
        missing_fields=tuple(missing),
        stale_fields=tuple(stale),
        invalid_fields=tuple(invalid),
        gapped_fields=tuple(gapped),
    )

