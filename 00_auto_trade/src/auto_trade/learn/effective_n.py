"""Conservative effective sample size for dependent position outcomes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class EffectiveObservation:
    """One completed position outcome with its dependence coordinates."""

    position_id: str
    net_r: float
    opened_at: datetime
    closed_at: datetime
    correlation_cluster: str

    def __post_init__(self) -> None:
        for name in ("position_id", "correlation_cluster"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be non-empty")
            object.__setattr__(self, name, value.strip())
        if isinstance(self.net_r, bool) or not isinstance(self.net_r, (int, float)):
            raise TypeError("net_r must be numeric")
        if not math.isfinite(float(self.net_r)):
            raise ValueError("net_r must be finite")
        object.__setattr__(self, "net_r", float(self.net_r))
        _aware(self.opened_at, "opened_at")
        _aware(self.closed_at, "closed_at")
        if self.closed_at < self.opened_at:
            raise ValueError("closed_at must not precede opened_at")


def _temporal_effective_n(observations: tuple[EffectiveObservation, ...]) -> float:
    count = len(observations)
    if count <= 1:
        return float(count)
    values = [item.net_r for item in observations]
    mean = sum(values) / count
    denominator = sum((value - mean) ** 2 for value in values)
    if denominator <= 1e-15:
        return float(count)
    lag_one = sum(
        (values[index - 1] - mean) * (values[index] - mean)
        for index in range(1, count)
    ) / denominator
    positive_rho = min(0.99, max(0.0, lag_one))
    return max(1.0, count * (1.0 - positive_rho) / (1.0 + positive_rho))


def _cluster_concurrent_n(observations: tuple[EffectiveObservation, ...]) -> float:
    """Collapse overlapping positions inside each correlation cluster.

    Greedy interval scheduling returns the maximum number of non-overlapping
    outcomes in each cluster. It is deterministic and never treats concurrent
    same-shock positions as independent samples.
    """

    by_cluster: dict[str, list[EffectiveObservation]] = {}
    for observation in observations:
        by_cluster.setdefault(observation.correlation_cluster, []).append(observation)
    independent = 0
    for cluster_observations in by_cluster.values():
        last_close: datetime | None = None
        for observation in sorted(
            cluster_observations,
            key=lambda item: (item.closed_at, item.opened_at, item.position_id),
        ):
            if last_close is None or observation.opened_at >= last_close:
                independent += 1
                last_close = observation.closed_at
    return float(independent)


def effective_sample_size(
    observations: Iterable[EffectiveObservation],
) -> float:
    """Return the conservative minimum of temporal and cluster adjustments."""

    supplied = tuple(observations)
    if any(not isinstance(item, EffectiveObservation) for item in supplied):
        raise TypeError("observations must contain EffectiveObservation values")
    ordered = tuple(
        sorted(
            supplied,
            key=lambda item: (item.closed_at, item.opened_at, item.position_id),
        )
    )
    if not ordered:
        return 0.0
    return min(
        float(len(ordered)),
        _temporal_effective_n(ordered),
        _cluster_concurrent_n(ordered),
    )


__all__ = ["EffectiveObservation", "effective_sample_size"]
