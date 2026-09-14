"""Thin lifecycle controller; all trading decisions remain in lower-layer ports."""

from __future__ import annotations

import asyncio
import signal
import time
from collections.abc import Awaitable, Callable
from typing import Any, Optional

from auto_trade.app.composition import WeaponAssembly
from auto_trade.app.ports import BootPort, LeasePort, WorkerGroupPort
from auto_trade.app.types import (
    DEFAULT_SCAN_TIMEOUT_SECONDS,
    AppHealth,
    RuntimePhase,
    TickContext,
)
from auto_trade.storage.config import APP_SCAN_TIMEOUT_KEY, RuntimeConfig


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
        scan_runner: Callable[[TickContext], Awaitable[Any]],
        weapons: WeaponAssembly,
    ) -> None:
        self._config = config
        self._boot = boot
        self._workers = workers
        # RuntimeTicks.scan_tick is the production port: manual and scheduled scans must share its
        # single-flight/quiescence lane. There is deliberately no raw ScanPipeline fallback.
        if not callable(scan_runner):
            raise TypeError("scan_runner must be callable")
        self._scan_runner = scan_runner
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
        # Locks are created lazily inside a running loop: Python 3.9 binds asyncio.Lock to the
        # loop at construction, so building the controller (via composition) before the loop
        # starts must not eagerly construct them. Every user (start/stop/run_once_scan) runs
        # inside the loop, and the create-if-None has no await between check and set (no race).
        self._transition_lock: Optional[asyncio.Lock] = None
        self._scan_lock: Optional[asyncio.Lock] = None
        self._scan_counter = 0

    def _get_transition_lock(self) -> asyncio.Lock:
        if self._transition_lock is None:
            self._transition_lock = asyncio.Lock()
        return self._transition_lock

    def _get_scan_lock(self) -> asyncio.Lock:
        if self._scan_lock is None:
            self._scan_lock = asyncio.Lock()
        return self._scan_lock

    async def start(self) -> None:
        async with self._get_transition_lock():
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

    async def run_forever(
        self,
        *,
        shutdown: Optional[asyncio.Event] = None,
        install_signal_handlers: bool = True,
    ) -> None:
        """Start the runtime and run until a shutdown signal, then stop cleanly.

        ``start()`` kicks off the supervised worker loops in the background (they run on the
        event loop); this coroutine then blocks on a shutdown signal and drives an orderly
        ``stop()``. When ``shutdown`` is injected (tests), the caller owns the stop event and
        no OS signal handlers are installed; otherwise SIGINT/SIGTERM set an internal event.
        A ``start()`` failure propagates after its own reverse cleanup (no second stop()).
        """
        await self.start()
        stop_event = shutdown if shutdown is not None else asyncio.Event()
        installed: list[int] = []
        if shutdown is None and install_signal_handlers:
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, stop_event.set)
                    installed.append(sig)
                except (NotImplementedError, RuntimeError):
                    # Signal handlers can be unavailable (non-main thread / some platforms);
                    # fall back to the injected event or an external stop() call.
                    pass
        try:
            await stop_event.wait()
        finally:
            loop = asyncio.get_running_loop()
            for sig in installed:
                try:
                    loop.remove_signal_handler(sig)
                except (NotImplementedError, RuntimeError):
                    pass
            await self.stop("shutdown")

    async def run_once_scan(self) -> Any:
        if self._phase is not RuntimePhase.RUNNING:
            raise RuntimeError("scan requires a running runtime")
        async with self._get_scan_lock():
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
            return await self._scan_runner(context)

    async def stop(self, reason: str) -> None:
        async with self._get_transition_lock():
            if self._phase is RuntimePhase.STOPPED:
                return
            # FAILED can still own a live worker, open store, or singleton lease after a bounded
            # quiescence timeout. A later stop is the recovery path once the real operation exits.
            if self._phase is RuntimePhase.FAILED and not (
                self._workers_started or self._store_open or self._lease is not None
            ):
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
        loops = ()
        if self._workers_started:
            try:
                loops = tuple(self._workers.loop_health().values())
            except Exception:  # noqa: BLE001 — health reporting must never raise
                loops = ()
        return AppHealth(
            phase=self._phase,
            mode=self._config.mode.value,
            stop_reason=self._stop_reason,
            loops=loops,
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
        workers_quiesced = True
        if self._workers_started:
            try:
                await self._workers.stop()
            except BaseException as exc:
                errors.append(exc)
                # A failed worker stop means executor quiescence was not proved. Closing a pooled
                # store or releasing its ownership lease can let a new process acquire the same DB
                # while the old writer is alive. Keep the whole ownership chain for a retry.
                workers_quiesced = False
            else:
                self._workers_started = False
        if self._store_open and workers_quiesced:
            try:
                await self._boot.close_store()
            except BaseException as exc:
                errors.append(exc)
            else:
                self._store_open = False
        if self._lease is not None and workers_quiesced and not self._store_open:
            lease = self._lease
            try:
                await lease.release()
            except BaseException as exc:
                errors.append(exc)
            else:
                self._lease = None
        return errors


__all__ = ["RuntimeCleanupError", "RuntimeController"]
