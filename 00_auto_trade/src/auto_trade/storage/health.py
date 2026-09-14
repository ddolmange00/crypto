"""Coherent cross-layer runtime health snapshot."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from auto_trade.market_data.health import DataHealthState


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


def build_health_snapshot(
    *,
    revision: int,
    as_of: datetime,
    coherent_watermark: datetime,
    market_data_health: DataHealthState,
    market_baseline_ready: bool,
    account_known: bool,
    store_healthy: bool,
    reconcile_complete: bool,
    protection_debt_quantity: float,
    owner_fenced: bool,
    rate_budget_available: bool,
    consecutive_healthy_samples: int,
) -> HealthSnapshot:
    """Assemble a coherent :class:`HealthSnapshot` from measured runtime inputs (I-4a).

    The kill/recovery tick (I-4b) feeds ``decide_recovery`` (``infra/recovery.py:40``) with a
    HealthSnapshot; this is the single assembly point that maps measured facts onto it. Nothing
    is invented — the only derivation is ``market_fresh`` := the aggregated market-data health
    is HEALTHY (a PARTIAL/DEGRADED/UNUSABLE read is not "fresh"). Every other flag is passed
    through from what its owning subsystem actually measured this tick:
      * ``market_baseline_ready`` — reconcile established the warm-start baseline.
      * ``account_known`` / ``store_healthy`` — the durable effect store was read without error
        and carries the shadow-account row.
      * ``reconcile_complete`` — boot reconciliation converged (no unknown orders, state parity).
      * ``protection_debt_quantity`` — current uncovered open quantity (0 == fully protected).
      * ``owner_fenced`` — this process holds the singleton owner lease.
      * ``consecutive_healthy_samples`` — loop-tracked run of consecutive ready samples.
    ``rate_budget_available`` has no central meter yet (the scan transport self-throttles per
    symbol via CooldownRetryPolicy rather than exposing a global budget). It is therefore a
    REQUIRED keyword injection with NO optimistic default: the assembly must pass an explicit
    optimistic pass-through until a central rate signal exists, so a forgotten wiring fails
    loud instead of silently reading "budget available". I-4b duty: connect a measured
    rate-budget signal here derived from the scan transport's ``CooldownRequired`` observations
    (a global "exhausted" state) once a central rate meter exists. All range/temporal
    invariants are enforced by ``HealthSnapshot.__post_init__`` and are not re-checked here.
    """
    return HealthSnapshot(
        revision=revision,
        as_of=as_of,
        coherent_watermark=coherent_watermark,
        market_fresh=market_data_health is DataHealthState.HEALTHY,
        market_baseline_ready=market_baseline_ready,
        account_known=account_known,
        store_healthy=store_healthy,
        reconcile_complete=reconcile_complete,
        protection_debt_quantity=protection_debt_quantity,
        owner_fenced=owner_fenced,
        rate_budget_available=rate_budget_available,
        consecutive_healthy_samples=consecutive_healthy_samples,
    )

