"""Dependency protocols consumed by the V3 application shell."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from auto_trade.app.types import RuntimePhase, ScanReport, TickContext
from auto_trade.risk.models import PortfolioRiskSnapshot


@dataclass(frozen=True)
class ReconcileReport:
    unknown_order_count: int
    protection_debt_quantity: float
    baseline_ready: bool
    state_parity: bool

    def __post_init__(self) -> None:
        if self.unknown_order_count < 0:
            raise ValueError("unknown order count must be non-negative")
        if (
            not math.isfinite(self.protection_debt_quantity)
            or self.protection_debt_quantity < 0
        ):
            raise ValueError("protection debt must be finite and non-negative")

    @classmethod
    def ready(cls) -> "ReconcileReport":
        return cls(0, 0.0, True, True)

    @property
    def ready_for_new_entries(self) -> bool:
        return (
            self.unknown_order_count == 0
            and self.protection_debt_quantity == 0
            and self.baseline_ready
            and self.state_parity
        )


class BootProtectionReconcilerPort(Protocol):
    """The I5 protection re-arm the boot reconcile delegates (implemented by the manage lane).

    Kept a narrow port so :class:`~auto_trade.app.boot.AppBoot` depends on ONE method — the
    per-position protection re-derivation — not the full manage pipeline, and the actual re-arm
    mechanics live ONCE in ``ManageExecutionPipeline`` (no dualization with the manage tick).
    """

    def reconcile_boot_protection(self, now: datetime) -> "ReconcileReport": ...


class LeasePort(Protocol):
    async def release(self) -> None: ...


class BootPort(Protocol):
    async def acquire_singleton(self) -> LeasePort: ...
    async def open_store(self) -> None: ...
    async def close_store(self) -> None: ...
    async def set_weapon_ids(self, weapon_ids: frozenset[str]) -> None: ...
    async def reconcile(self) -> ReconcileReport: ...
    async def publish_health(self, phase: RuntimePhase) -> None: ...


class WorkerGroupPort(Protocol):
    async def start(self, *, allow_new: bool) -> None: ...
    async def stop(self) -> None: ...


class ScanPipelinePort(Protocol):
    async def run_scan(self, tick: TickContext) -> ScanReport: ...


class PortfolioSnapshotPort(Protocol):
    def current(self, watermark: datetime) -> PortfolioRiskSnapshot:
        """Checkpoint-on-read durable state for one single consumer.

        Calls require a monotonically nondecreasing watermark because reading
        also advances the durable portfolio checkpoint.
        """
        ...
