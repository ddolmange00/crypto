"""Coherent cross-layer runtime health snapshot."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class HealthSnapshot:
    revision: int
    as_of: datetime
    coherent_watermark: datetime
    market_fresh: bool
    market_baseline_ready: bool
    account_known: bool
    store_healthy: bool
    reconcile_complete: bool
    protection_debt_quantity: float
    owner_fenced: bool
    rate_budget_available: bool
    consecutive_healthy_samples: int

    def __post_init__(self) -> None:
        if self.revision < 0:
            raise ValueError("health revision must be non-negative")
        for name in ("as_of", "coherent_watermark"):
            value = getattr(self, name)
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.coherent_watermark > self.as_of:
            raise ValueError("coherent watermark cannot be after as_of")
        if (
            not math.isfinite(self.protection_debt_quantity)
            or self.protection_debt_quantity < 0
        ):
            raise ValueError("protection debt must be finite and non-negative")
        if self.consecutive_healthy_samples < 0:
            raise ValueError("healthy sample count must be non-negative")

    @property
    def ready(self) -> bool:
        return all(
            (
                self.market_fresh,
                self.market_baseline_ready,
                self.account_known,
                self.store_healthy,
                self.reconcile_complete,
                self.protection_debt_quantity == 0,
                self.owner_fenced,
                self.rate_budget_available,
                self.consecutive_healthy_samples >= 3,
            )
        )

