"""Thin lifecycle controller; all trading decisions remain in lower-layer ports."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from auto_trade.app.composition import WeaponAssembly
from auto_trade.app.ports import BootPort, LeasePort, ScanPipelinePort, WorkerGroupPort
from auto_trade.app.types import (
    DEFAULT_SCAN_TIMEOUT_SECONDS,
    AppHealth,
    RuntimePhase,
    TickContext,
)
from auto_trade.infra.config import APP_SCAN_TIMEOUT_KEY, RuntimeConfig


class RuntimeCleanupError(RuntimeError):
    def __init__(self, errors: tuple[BaseException, ...]) -> None:
        self.errors = errors
        summary = "; ".join(f"{type(error).__name__}: {error}" for error in errors)
        super().__init__(f"runtime cleanup failed: {summary}")


class RuntimeController:
    def __init__(
        self,
        *,
        config: RuntimeConfig,
        boot: BootPort,
        workers: WorkerGroupPort,
        scan: ScanPipelinePort,
        weapons: WeaponAssembly,
    ) -> None:
        self._config = config
        self._boot = boot
        self._workers = workers
        self._scan = scan
        if not isinstance(weapons, WeaponAssembly):
            raise TypeError("weapons must be a validated WeaponAssembly")
        if not weapons.weapon_ids:
            raise ValueError("weapons must contain at least one strategy")
        self._weapons = weapons
        self._phase = RuntimePhase.CREATED
        self._stop_reason: Optional[str] = None
        self._lease: Optional[LeasePort] = None
        self._store_open = False
        self._workers_started = False
        self._transition_lock = asyncio.Lock()
        self._scan_lock = asyncio.Lock()
        self._scan_counter = 0

    async def start(self) -> None:
        async with self._transition_lock:
            if self._phase in (RuntimePhase.RUNNING, RuntimePhase.DEGRADED):
                return
            if self._phase is not RuntimePhase.CREATED:
                raise RuntimeError(f"cannot start runtime from {self._phase.value}")
            self._phase = RuntimePhase.STARTING
            try:
                self._lease = await self._boot.acquire_singleton()
                await self._boot.open_store()
                self._store_open = True
                self._phase = RuntimePhase.RECONCILING
                await self._boot.publish_health(self._phase)
                await self._boot.set_weapon_ids(self._weapons.weapon_ids)
                report = await self._boot.reconcile()
                self._phase = (
                    RuntimePhase.RUNNING
                    if report.ready_for_new_entries
                    else RuntimePhase.DEGRADED
                )
                await self._boot.publish_health(self._phase)
                self._workers_started = True
                await self._workers.start(
                    allow_new=report.ready_for_new_entries,
                )
            except BaseException:
                await self._cleanup_failed_start()
                raise

    async def run_once_scan(self) -> Any:
        if self._phase is not RuntimePhase.RUNNING:
            raise RuntimeError("scan requires a running runtime")
        async with self._scan_lock:
            self._scan_counter += 1
            started = time.monotonic()
            scan_timeout = self._config.numeric_tuning.get(
                APP_SCAN_TIMEOUT_KEY, DEFAULT_SCAN_TIMEOUT_SECONDS
            )
            context = TickContext(
                tick_id=f"scan-once:{self._scan_counter}",
                started_monotonic=started,
                # deadline = start + one scan-tick budget (was `started`, which expired
                # immediately). The dial is registered in infra.config; the default lives
                # consumer-side in app.types (DEFAULT_SCAN_TIMEOUT_SECONDS).
                deadline_monotonic=started + scan_timeout,
            )
            return await self._scan.run_scan(context)

    async def stop(self, reason: str) -> None:
        async with self._transition_lock:
            if self._phase in (RuntimePhase.STOPPED, RuntimePhase.FAILED):
                return
            self._stop_reason = reason.strip() or "unspecified"
            self._phase = RuntimePhase.STOPPING
            errors = []
            try:
                await self._boot.publish_health(self._phase)
            except BaseException as exc:
                errors.append(exc)
            errors.extend(await self._release_resources())
            if errors:
                self._phase = RuntimePhase.FAILED
                try:
                    await self._boot.publish_health(self._phase)
                except BaseException as exc:
                    errors.append(exc)
                raise RuntimeCleanupError(tuple(errors))
            self._phase = RuntimePhase.STOPPED
            await self._boot.publish_health(self._phase)

    def health(self) -> AppHealth:
        return AppHealth(
            phase=self._phase,
            mode=self._config.mode.value,
            stop_reason=self._stop_reason,
        )

    async def _cleanup_failed_start(self) -> None:
        cleanup_errors = await self._release_resources()
        self._phase = RuntimePhase.FAILED
        if cleanup_errors:
            self._stop_reason = "failed_start_cleanup:" + ";".join(
                type(error).__name__ for error in cleanup_errors
            )
        try:
            await self._boot.publish_health(self._phase)
        except BaseException:
            pass

    async def _release_resources(self) -> list[BaseException]:
        errors: list[BaseException] = []
        if self._workers_started:
            try:
                await self._workers.stop()
            except BaseException as exc:
                errors.append(exc)
            finally:
                self._workers_started = False
        if self._store_open:
            try:
                await self._boot.close_store()
            except BaseException as exc:
                errors.append(exc)
            finally:
                self._store_open = False
        if self._lease is not None:
            lease = self._lease
            self._lease = None
            try:
                await lease.release()
            except BaseException as exc:
                errors.append(exc)
        return errors


__all__ = ["RuntimeCleanupError", "RuntimeController"]
