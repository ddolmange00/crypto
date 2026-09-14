from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass

import pytest

from auto_trade.app.ports import ReconcileReport
from auto_trade.app.composition import assemble_weapons
from auto_trade.app.runtime import RuntimeCleanupError, RuntimeController
from auto_trade.app.ticks import RuntimeQuiescenceTimeout, RuntimeTicks
from auto_trade.app.types import RuntimePhase, ScanReport, TickContext
from auto_trade.app.worker_group import AppWorkerGroup
from auto_trade.storage.config import RuntimeConfig, RuntimeMode


@dataclass
class _Lease:
    events: list[str]

    async def release(self) -> None:
        self.events.append("lease.release")


class _BootSpy:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def acquire_singleton(self) -> _Lease:
        self.events.append("singleton.acquire")
        return _Lease(self.events)

    async def open_store(self) -> None:
        self.events.append("store.open")

    async def close_store(self) -> None:
        self.events.append("store.close")

    async def set_weapon_ids(self, weapon_ids: frozenset[str]) -> None:
        self.events.append("weapons.set")

    async def reconcile(self) -> ReconcileReport:
        self.events.append("reconcile")
        return ReconcileReport.ready()

    async def publish_health(self, phase: RuntimePhase) -> None:
        self.events.append(f"health.{phase.value}")


class _ScanSpy:
    async def run_scan(self, tick: object) -> None:
        return None


class _AuthoritySpy:
    def trip_if_clear(self, reason: str) -> None:
        return None


class _NestedDefaultExecutorScan:
    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        self._started = started
        self._release = release

    async def run_scan(self, tick: TickContext) -> ScanReport:
        def block() -> None:
            self._started.set()
            self._release.wait()

        await asyncio.get_running_loop().run_in_executor(None, block)
        return ScanReport(tick_id=tick.tick_id, outcomes=())


class _CountingNestedScan(_NestedDefaultExecutorScan):
    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        super().__init__(started, release)
        self.calls = 0

    async def run_scan(self, tick: TickContext) -> ScanReport:
        self.calls += 1
        return await super().run_scan(tick)


def test_cancelled_await_keeps_real_executor_job_tracked_and_store_open() -> None:
    """A cancelled asyncio wrapper cannot make its still-running thread look quiescent."""

    started = threading.Event()
    release = threading.Event()

    def blocked_job() -> None:
        started.set()
        release.wait()

    async def exercise() -> tuple[_BootSpy, RuntimeCleanupError]:
        config = RuntimeConfig(mode=RuntimeMode.SHADOW)
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        ticks._initialize_runtime_state()
        workers = AppWorkerGroup(
            ticks=ticks,
            config=config,
            authority_store=_AuthoritySpy(),  # type: ignore[arg-type]
            shutdown_deadline_seconds=0.05,
        )
        # Exercise the real AppWorkerGroup shutdown seam without starting unrelated cadence jobs.
        workers._loops.clear()
        boot = _BootSpy()
        controller = RuntimeController(
            config=config,
            boot=boot,
            workers=workers,
            scan_runner=_ScanSpy().run_scan,
            weapons=assemble_weapons(),
        )
        try:
            await controller.start()
            awaiter = asyncio.create_task(
                ticks.run_background("blocked-test-job", blocked_job)
            )
            while not started.is_set():
                await asyncio.sleep(0.001)

            # This is the production failure shape: CadencedLoop cancellation finishes the
            # asyncio wrapper while the executor callable remains alive.
            awaiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await awaiter

            with pytest.raises(RuntimeCleanupError) as captured:
                await controller.stop("test")

            error = captured.value
            assert len(error.errors) == 1
            quiescence = error.errors[0]
            assert isinstance(quiescence, RuntimeQuiescenceTimeout)
            assert quiescence.labels == ("blocked-test-job",)
            assert "deadline exceeded" in str(quiescence)
            assert "store.close" not in boot.events
            assert "lease.release" not in boot.events

            with pytest.raises(RuntimeError, match="admission is closed"):
                await ticks.run_background("late-job", lambda: None)
            release.set()
            await controller.stop("retry-after-quiescence")
            return boot, error
        finally:
            # Only after the real callable exits may the owned executors and SQLite pools close.
            release.set()

    boot, error = asyncio.run(exercise())
    assert boot.events.index("store.close") < boot.events.index("lease.release")
    assert isinstance(error.errors[0], RuntimeQuiescenceTimeout)


def test_cancelled_scan_tracks_its_nested_default_executor_until_real_completion() -> None:
    started = threading.Event()
    release = threading.Event()

    async def exercise() -> None:
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        ticks._initialize_runtime_state()
        ticks._notifier = None
        ticks._scan_pipeline = _NestedDefaultExecutorScan(started, release)
        task = asyncio.create_task(
            ticks.scan_tick(
                TickContext(
                    tick_id="scan-test",
                    started_monotonic=0.0,
                    deadline_monotonic=1.0,
                )
            )
        )
        try:
            while not started.is_set():
                await asyncio.sleep(0.001)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            with pytest.raises(RuntimeQuiescenceTimeout) as captured:
                await ticks.wait_for_quiescence(0.02)
            assert captured.value.labels == ("scan:scan-test",)
        finally:
            release.set()
            await ticks.wait_for_quiescence(1.0)
            ticks.close()

    asyncio.run(exercise())


def test_cancelled_background_operation_logs_its_late_root_exception(caplog) -> None:
    started = threading.Event()
    release = threading.Event()

    def fail_late() -> None:
        started.set()
        release.wait()
        raise RuntimeError("late-root-cause")

    async def exercise() -> None:
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        task = asyncio.create_task(ticks.run_background("late-failure", fail_late))
        while not started.is_set():
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        await ticks.wait_for_quiescence(1.0)
        ticks.close()

    with caplog.at_level(logging.ERROR, logger="auto_trade.app.ticks"):
        asyncio.run(exercise())
    matching = [record for record in caplog.records if "late-failure" in record.message]
    assert len(matching) == 1
    assert matching[0].exc_info is not None
    assert str(matching[0].exc_info[1]) == "late-root-cause"


def test_timed_out_scan_is_joined_instead_of_overlapping_the_next_scan() -> None:
    started = threading.Event()
    release = threading.Event()

    async def exercise() -> None:
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        ticks._initialize_runtime_state()
        ticks._notifier = None
        scan = _CountingNestedScan(started, release)
        ticks._scan_pipeline = scan
        first = asyncio.create_task(
            ticks.scan_tick(TickContext("scan-1", 0.0, 1.0))
        )
        while not started.is_set():
            await asyncio.sleep(0.001)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

        second = asyncio.create_task(
            ticks.scan_tick(TickContext("scan-2", 1.0, 2.0))
        )
        await asyncio.sleep(0.02)
        assert scan.calls == 1
        assert not second.done()

        release.set()
        await second
        await ticks.wait_for_quiescence(1.0)
        ticks.close()

    asyncio.run(exercise())


def test_manual_scan_uses_runtime_tracker_and_blocks_store_and_lease_teardown() -> None:
    started = threading.Event()
    release = threading.Event()

    async def exercise() -> _BootSpy:
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        ticks._initialize_runtime_state()
        ticks._notifier = None
        scan = _CountingNestedScan(started, release)
        ticks._scan_pipeline = scan
        config = RuntimeConfig(mode=RuntimeMode.SHADOW)
        workers = AppWorkerGroup(
            ticks=ticks,
            config=config,
            authority_store=_AuthoritySpy(),  # type: ignore[arg-type]
            shutdown_deadline_seconds=0.03,
        )
        workers._loops.clear()
        boot = _BootSpy()
        controller = RuntimeController(
            config=config,
            boot=boot,
            workers=workers,
            scan_runner=ticks.scan_tick,
            weapons=assemble_weapons(),
        )
        await controller.start()
        manual = asyncio.create_task(controller.run_once_scan())
        while not started.is_set():
            await asyncio.sleep(0.001)

        with pytest.raises(RuntimeCleanupError):
            await controller.stop("manual-scan-race")
        assert "store.close" not in boot.events
        assert "lease.release" not in boot.events

        release.set()
        await manual
        await controller.stop("retry-after-manual-scan")
        return boot

    boot = asyncio.run(exercise())
    assert boot.events.index("store.close") < boot.events.index("lease.release")


def test_desk_join_timeout_preserves_runtime_ownership_until_retry() -> None:
    class _Desk:
        def __init__(self) -> None:
            self.fail = True
            self.requested = False
            self.join_timeouts: list[float] = []

        def start(self) -> None:
            return None

        def request_stop(self) -> None:
            self.requested = True

        def stop(self, *, join_timeout: float) -> None:
            self.join_timeouts.append(join_timeout)
            if self.fail:
                raise TimeoutError("desk still running")

    async def exercise() -> tuple[_BootSpy, _Desk]:
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        ticks._initialize_runtime_state()
        config = RuntimeConfig(mode=RuntimeMode.SHADOW)
        desk = _Desk()
        workers = AppWorkerGroup(
            ticks=ticks,
            config=config,
            authority_store=_AuthoritySpy(),  # type: ignore[arg-type]
            shutdown_deadline_seconds=0.05,
            telegram_desk=desk,
        )
        workers._loops.clear()
        boot = _BootSpy()
        controller = RuntimeController(
            config=config,
            boot=boot,
            workers=workers,
            scan_runner=_ScanSpy().run_scan,
            weapons=assemble_weapons(),
        )
        await controller.start()
        with pytest.raises(RuntimeCleanupError, match="desk still running"):
            await controller.stop("desk-timeout")
        assert desk.requested
        assert 0.0 <= desk.join_timeouts[0] <= 0.051
        assert "store.close" not in boot.events
        assert "lease.release" not in boot.events

        desk.fail = False
        await controller.stop("desk-retry")
        return boot, desk

    boot, desk = asyncio.run(exercise())
    assert len(desk.join_timeouts) == 2
    assert boot.events.index("store.close") < boot.events.index("lease.release")


def test_force_order_join_uses_common_deadline_and_preserves_ownership_on_timeout() -> None:
    class _Collector:
        def __init__(self) -> None:
            self.fail = True
            self.requested = False
            self.join_timeouts: list[float] = []

        def start(self) -> None:
            return None

        def request_stop(self) -> None:
            self.requested = True

        def stop(self, *, join_timeout: float) -> None:
            self.join_timeouts.append(join_timeout)
            if self.fail:
                raise TimeoutError("collector still running")

    async def exercise() -> tuple[_BootSpy, _Collector]:
        ticks = object.__new__(RuntimeTicks)
        ticks._initialize_executor_lifecycle()
        ticks._initialize_runtime_state()
        config = RuntimeConfig(mode=RuntimeMode.SHADOW)
        collector = _Collector()
        workers = AppWorkerGroup(
            ticks=ticks,
            config=config,
            authority_store=_AuthoritySpy(),  # type: ignore[arg-type]
            force_order_collector=collector,  # type: ignore[arg-type]
            shutdown_deadline_seconds=0.05,
        )
        workers._loops.clear()
        boot = _BootSpy()
        controller = RuntimeController(
            config=config,
            boot=boot,
            workers=workers,
            scan_runner=_ScanSpy().run_scan,
            weapons=assemble_weapons(),
        )
        await controller.start()
        with pytest.raises(RuntimeCleanupError, match="collector still running"):
            await controller.stop("collector-timeout")
        assert collector.requested
        assert 0.0 <= collector.join_timeouts[0] <= 0.051
        assert "store.close" not in boot.events
        assert "lease.release" not in boot.events

        collector.fail = False
        await controller.stop("collector-retry")
        return boot, collector

    boot, collector = asyncio.run(exercise())
    assert len(collector.join_timeouts) == 2
    assert boot.events.index("store.close") < boot.events.index("lease.release")


# ── slow-blocking-operation observability (2026-09-03 결함 B 계측 — 관측 전용) ──────────────
# entry/exit/manage/kill 은 1-스레드 reducer executor 를 직렬로 공유한다. 실가동에서 네 레인이
# 동기 TimeoutError 를 반복했지만 "무엇이 스레드를 잡았는지"가 무기록이었다 — 아래 테스트는
# 그 이름이 로그에 남는 계약과, 계측이 결과·예외 경로를 바꾸지 않는 계약을 잠근다.


def _bare_ticks() -> RuntimeTicks:
    ticks = object.__new__(RuntimeTicks)
    ticks._initialize_executor_lifecycle()
    ticks._initialize_runtime_state()
    return ticks


def _shutdown_ticks(ticks: RuntimeTicks) -> None:
    ticks._reducer_executor.shutdown(wait=True)
    ticks._background_executor.shutdown(wait=True)


def test_slow_reducer_operation_is_named_in_the_log(caplog, monkeypatch) -> None:
    from auto_trade.app import ticks as ticks_module

    monkeypatch.setattr(ticks_module, "_SLOW_REDUCER_RUN_SECONDS", 0.0)
    ticks = _bare_ticks()
    try:
        with caplog.at_level(logging.WARNING, logger="auto_trade.app.ticks"):
            result = asyncio.run(ticks._run_reducer("probe-job", lambda: 42))
        assert result == 42  # 계측은 반환값을 건드리지 않는다
        slow = [r for r in caplog.records if "slow blocking operation" in r.getMessage()]
        assert len(slow) == 1
        message = slow[0].getMessage()
        assert "probe-job" in message and "on reducer pool" in message
        assert "queue-wait" in message and "run" in message
    finally:
        _shutdown_ticks(ticks)


def test_slow_operation_warning_survives_the_original_exception(caplog, monkeypatch) -> None:
    from auto_trade.app import ticks as ticks_module

    monkeypatch.setattr(ticks_module, "_SLOW_REDUCER_RUN_SECONDS", 0.0)
    ticks = _bare_ticks()

    def explode() -> None:
        raise ValueError("boom")

    try:
        with caplog.at_level(logging.WARNING, logger="auto_trade.app.ticks"):
            with pytest.raises(ValueError, match="boom"):
                asyncio.run(ticks._run_reducer("exploding-job", explode))
        assert any(
            "slow blocking operation exploding-job" in r.getMessage() for r in caplog.records
        )
    finally:
        _shutdown_ticks(ticks)


def test_fast_operations_stay_silent_at_default_thresholds(caplog) -> None:
    ticks = _bare_ticks()
    try:
        with caplog.at_level(logging.WARNING, logger="auto_trade.app.ticks"):
            assert asyncio.run(ticks._run_reducer("quick-job", lambda: "ok")) == "ok"
            assert asyncio.run(ticks.run_background("quick-bg", lambda: "ok")) == "ok"
        assert not [r for r in caplog.records if "slow blocking operation" in r.getMessage()]
    finally:
        _shutdown_ticks(ticks)
