"""Data-health aggregation from field requirements and provenance."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Mapping, Optional, Tuple

from auto_trade.market_data.quality import FreshnessPolicy, Observed, FieldQuality, assess_quality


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
    # Present fields carrying no FieldRequirement. They are not freshness-graded
    # (staleness contracts arrive with the O7 field-use registry) and never change
    # the state, but they are surfaced here so an uncontracted field can never ride
    # along silently. Future/None event_time fields are still blocked upstream.
    unassessed_fields: Tuple[str, ...] = ()


# Single no-lookahead boundary shared by builder guard and SymbolSnapshot
# invariant: reuse the quality contract's default future-skew tolerance
# (FreshnessPolicy.max_future_skew_seconds) so a field the quality layer accepts
# as normal clock skew is never rejected as "future" elsewhere (no dual standard).
FUTURE_SKEW_TOLERANCE_SECONDS: float = FreshnessPolicy.max_future_skew_seconds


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

    requirement_by_name: dict = {}
    for requirement in requirements:
        if requirement.name in requirement_by_name:
            # Fail-closed config error: a silent last-wins overwrite could demote a
            # required contract to optional (UNUSABLE -> PARTIAL regression).
            raise ValueError(f"duplicate field requirement: {requirement.name}")
        requirement_by_name[requirement.name] = requirement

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

    # Present fields without a requirement are not freshness-graded (their staleness
    # contract belongs to the O7 registry), but they are made visible instead of
    # riding along silently. Temporal integrity (future/None event_time) is enforced
    # separately by the builder guard and the SymbolSnapshot invariant.
    unassessed = tuple(sorted(name for name in fields if name not in requirement_by_name))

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
        unassessed_fields=unassessed,
    )



def describe_field_fault(
    observed: Optional[Observed[object]], *, now: datetime
) -> str:
    """One short phrase saying WHY a field is unusable — the diagnosis, not the verdict.

    ``DataHealth`` records WHICH fields failed but not why, so a live failure surfaced only
    as "mark data health is not healthy". Distinguishing a future-skew rejection from a
    stale, missing, or non-finite one is the difference between "the host clock is wrong"
    and "the feed is down" — on 2026-07-20 that distinction cost ~20 minutes of manual
    diagnosis. Kept side-effect free so callers can use it in log lines and messages.
    """
    if observed is None:
        return "absent"
    meta = observed.meta
    if meta.quality is not FieldQuality.VALID:
        # The producer's own reason (binance_rest ``_failure`` errors, e.g.
        # ``future_source_timestamp`` / ``non_finite_value:markPrice``) is the whole
        # diagnosis here — the producer grades a future event_time BEFORE the quality
        # layer ever sees it, so dropping ``errors`` would report the live clock failure
        # as a bare "invalid" and hide the cause. That is exactly what happened on
        # 2026-07-20.
        reason = f"source:{meta.quality.value}"
        if meta.errors:
            reason = f"{reason}[{','.join(meta.errors)}]"
        if any("future" in error for error in meta.errors):
            reason += " (event leads our clock — local clock behind the exchange?)"
        return reason
    if observed.value is None:
        return "value:none"
    if isinstance(observed.value, float) and not math.isfinite(observed.value):
        return "value:non-finite"
    if meta.event_time is None:
        return "event_time:unknown"
    age = (now - meta.event_time).total_seconds()
    if age < 0:
        # The signature of a clock problem: the exchange stamped this event AFTER our own
        # clock says "now". Name the local-clock hypothesis explicitly — it is by far the
        # most common cause and the least obvious one to a reader of the log.
        return (
            f"future_skew:{age:+.3f}s (event leads our clock — local clock behind the "
            f"exchange? tolerance {FUTURE_SKEW_TOLERANCE_SECONDS}s)"
        )
    return f"age:{age:+.3f}s"


def describe_data_health(
    health: DataHealth,
    fields: Mapping[str, Observed[object]],
    *,
    now: datetime,
) -> str:
    """``healthy``, or ``unusable(mark=future_skew:-1.153s ...)`` — state plus per-field why."""
    if health.state is DataHealthState.HEALTHY:
        return DataHealthState.HEALTHY.value
    faulted = tuple(
        dict.fromkeys(
            health.missing_fields
            + health.stale_fields
            + health.invalid_fields
            + health.gapped_fields
        )
    )
    if not faulted:
        return health.state.value
    detail = " ".join(
        f"{name}={describe_field_fault(fields.get(name), now=now)}" for name in faulted
    )
    return f"{health.state.value}({detail})"
