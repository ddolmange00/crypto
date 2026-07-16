"""Point-in-time feature selection based on availability, not event time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class FeatureValue:
    key: str
    value: object
    observed_at: datetime
    available_at: datetime

    def __post_init__(self) -> None:
        if not self.key.strip():
            raise ValueError("feature key must be non-empty")
        _aware(self.observed_at, "observed_at")
        _aware(self.available_at, "available_at")
        if self.available_at < self.observed_at:
            raise ValueError("feature cannot be available before observation")


def latest_available(
    features: Iterable[FeatureValue],
    *,
    key: str,
    decision_at: datetime,
) -> FeatureValue:
    _aware(decision_at, "decision_at")
    candidates = tuple(
        feature
        for feature in features
        if feature.key == key and feature.available_at <= decision_at
    )
    if not candidates:
        raise ValueError(f"no point-in-time feature available for {key}")
    return max(candidates, key=lambda item: (item.available_at, item.observed_at))

