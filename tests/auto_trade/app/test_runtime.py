from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from auto_trade.app.composition import assemble_weapons
from auto_trade.app.ports import ReconcileReport
from auto_trade.app.runtime import RuntimeCleanupError, RuntimeController
from auto_trade.app.types import RuntimePhase
from auto_trade.storage.config import RuntimeConfig, RuntimeMode


WEAPON_ASSEMBLY = assemble_weapons()


@dataclass
class Lease:
    events: list[str]

    async def release(self) -> None:
        self.events.append("lease.release")


class BootSpy:
    def __init__(
        self,
        *,
        fail_reconcile: bool = False,
        report: ReconcileReport | None = None,
    ) -> None:
        self.events: list[str] = []
        self.fail_reconcile = fail_reconcile
        self.report = report or ReconcileReport.ready()
        self.weapon_ids: frozenset[str] | None = None

    async def acquire_singleton(self) -> Lease:
        self.events.append("singleton.acquire")
        return Lease(self.events)

    async def open_store(self) -> None:
        self.events.append("store.open")

    async def close_store(self) -> None:
        self.events.append("store.close")

    async def set_weapon_ids(self, weapon_ids: frozenset[str]) -> None:
        self.events.append("weapons.set")
        self.weapon_ids = weapon_ids

    async def reconcile(self) -> ReconcileReport:
        self.events.append("reconcile")
        if self.fail_reconcile:
            raise RuntimeError("reconcile failed")
        return self.report

    async def publish_health(self, phase: RuntimePhase) -> None:
        self.events.append(f"health.{phase.value}")


class WorkerSpy:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.started = False
        self.stopped = False
        self.allow_new = None

    async def start(self, *, allow_new: bool) -> None:
        self.events.append("workers.start")
        self.started = True
        self.allow_new = allow_new

    async def stop(self) -> None:
        self.events.append("workers.stop")
        self.stopped = True


class ScanSpy:
    def __init__(self) -> None:
        self.calls = 0

    async def run_scan(self, tick: object) -> str:
        self.calls += 1
        return "scan-result"


def test_runtime_rejects_unvalidated_weapon_id_set() -> None:
    boot = BootSpy()

    with pytest.raises(TypeError, match="validated WeaponAssembly"):
        RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=WorkerSpy(boot.events),
            scan_runner=ScanSpy().run_scan,
            weapons=frozenset({"A_pullback_swing"}),  # type: ignore[arg-type]
        )


def test_boot_order_reconciles_before_workers_and_stop_cleans_up_in_reverse() -> None:
    async def exercise() -> tuple[RuntimeController, BootSpy, WorkerSpy]:
        boot = BootSpy()
        workers = WorkerSpy(boot.events)
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=ScanSpy().run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        await controller.start()
        await controller.stop("test")
        return controller, boot, workers

    controller, boot, workers = asyncio.run(exercise())

    assert boot.events == [
        "singleton.acquire",
        "store.open",
        "health.reconciling",
        "weapons.set",
        "reconcile",
        "health.running",
        "workers.start",
        "health.stopping",
        "workers.stop",
        "store.close",
        "lease.release",
        "health.stopped",
    ]
    assert controller.health().phase is RuntimePhase.STOPPED
    assert workers.started and workers.stopped
    assert boot.weapon_ids == WEAPON_ASSEMBLY.weapon_ids
    assert boot.events.index("weapons.set") < boot.events.index("reconcile")


def test_boot_failure_never_starts_workers_and_releases_resources() -> None:
    async def exercise() -> tuple[RuntimeController, BootSpy, WorkerSpy]:
        boot = BootSpy(fail_reconcile=True)
        workers = WorkerSpy(boot.events)
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=ScanSpy().run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        with pytest.raises(RuntimeError, match="reconcile failed"):
            await controller.start()
        return controller, boot, workers

    controller, boot, workers = asyncio.run(exercise())

    assert "workers.start" not in boot.events
    assert boot.events[-3:] == ["store.close", "lease.release", "health.failed"]
    assert controller.health().phase is RuntimePhase.FAILED
    assert not workers.started


def test_start_and_stop_are_idempotent_and_scan_uses_one_public_port() -> None:
    async def exercise() -> tuple[RuntimeController, ScanSpy]:
        boot = BootSpy()
        workers = WorkerSpy(boot.events)
        scan = ScanSpy()
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=scan.run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        await controller.start()
        await controller.start()
        assert await controller.run_once_scan() == "scan-result"
        await controller.stop("first")
        await controller.stop("second")
        return controller, scan

    controller, scan = asyncio.run(exercise())

    assert scan.calls == 1
    assert controller.health().phase is RuntimePhase.STOPPED


@pytest.mark.parametrize(
    "report",
    (
        ReconcileReport(unknown_order_count=1, protection_debt_quantity=0, baseline_ready=True, state_parity=True),
        ReconcileReport(unknown_order_count=0, protection_debt_quantity=0.1, baseline_ready=True, state_parity=True),
        ReconcileReport(unknown_order_count=0, protection_debt_quantity=0, baseline_ready=False, state_parity=True),
        ReconcileReport(unknown_order_count=0, protection_debt_quantity=0, baseline_ready=True, state_parity=False),
    ),
)
def test_incomplete_reconcile_starts_protective_workers_but_never_entry(report) -> None:
    async def exercise():
        boot = BootSpy(report=report)
        workers = WorkerSpy(boot.events)
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=ScanSpy().run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        await controller.start()
        phase = controller.health().phase
        await controller.stop("test")
        return phase, workers

    phase, workers = asyncio.run(exercise())
    assert phase is RuntimePhase.DEGRADED
    assert workers.started
    assert workers.allow_new is False


def test_partial_worker_start_failure_still_stops_children_closes_store_and_releases_lease() -> None:
    class FailingStartWorkers(WorkerSpy):
        async def start(self, *, allow_new: bool) -> None:
            await super().start(allow_new=allow_new)
            raise RuntimeError("child start failed")

    async def exercise():
        boot = BootSpy()
        workers = FailingStartWorkers(boot.events)
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=ScanSpy().run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        with pytest.raises(RuntimeError, match="child start failed"):
            await controller.start()
        return controller, boot, workers

    controller, boot, workers = asyncio.run(exercise())
    assert workers.stopped
    assert "store.close" in boot.events
    assert "lease.release" in boot.events
    assert controller.health().phase is RuntimePhase.FAILED


def test_worker_stop_failure_preserves_store_and_lease_then_retry_releases_both() -> None:
    class FailingStopWorkers(WorkerSpy):
        fail = True

        async def stop(self) -> None:
            self.events.append("workers.stop")
            if self.fail:
                raise RuntimeError("stop failed")
            self.stopped = True

    async def exercise():
        boot = BootSpy()
        workers = FailingStopWorkers(boot.events)
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=ScanSpy().run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        await controller.start()
        with pytest.raises(RuntimeCleanupError) as captured:
            await controller.stop("test")
        assert "lease.release" not in boot.events
        assert "store.close" not in boot.events
        workers.fail = False
        await controller.stop("retry")
        return controller, boot, captured.value

    controller, boot, error = asyncio.run(exercise())
    assert boot.events.index("workers.stop") < boot.events.index("store.close")
    assert boot.events.index("store.close") < boot.events.index("lease.release")
    assert len(error.errors) == 1
    assert str(error.errors[0]) == "stop failed"
    assert controller.health().phase is RuntimePhase.STOPPED


def test_store_close_failure_is_still_reported_after_successful_worker_stop() -> None:
    class FailingCleanupBoot(BootSpy):
        fail = True

        async def close_store(self) -> None:
            self.events.append("store.close")
            if self.fail:
                raise RuntimeError("close failed")

    async def exercise():
        boot = FailingCleanupBoot()
        workers = WorkerSpy(boot.events)
        controller = RuntimeController(
            config=RuntimeConfig(mode=RuntimeMode.SHADOW),
            boot=boot,
            workers=workers,
            scan_runner=ScanSpy().run_scan,
            weapons=WEAPON_ASSEMBLY,
        )
        await controller.start()
        with pytest.raises(RuntimeCleanupError) as captured:
            await controller.stop("test")
        assert "lease.release" not in boot.events
        boot.fail = False
        await controller.stop("retry")
        return controller, boot, captured.value

    controller, boot, error = asyncio.run(exercise())
    assert boot.events.index("workers.stop") < boot.events.index("store.close")
    assert boot.events.index("store.close") < boot.events.index("lease.release")
    assert len(error.errors) == 1
    assert str(error.errors[0]) == "close failed"
    assert controller.health().phase is RuntimePhase.STOPPED
