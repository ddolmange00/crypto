from __future__ import annotations

import asyncio

import pytest

from auto_trade.app.supervisor import (
    RestartPolicy,
    TaskSupervisor,
    WorkerSpec,
    WorkerState,
)


@pytest.mark.parametrize("max_restarts", (1.5, True))
def test_restart_budget_requires_a_real_integer(max_restarts) -> None:
    with pytest.raises(ValueError, match="non-negative integer"):
        RestartPolicy(
            max_restarts=max_restarts,
            window_seconds=1,
            initial_backoff_seconds=0.001,
            max_backoff_seconds=0.001,
        )


def test_duplicate_worker_name_is_rejected() -> None:
    async def worker(stop: asyncio.Event) -> None:
        await stop.wait()

    supervisor = TaskSupervisor(
        policy=RestartPolicy(
            max_restarts=1,
            window_seconds=1,
            initial_backoff_seconds=0.001,
            max_backoff_seconds=0.001,
        )
    )
    supervisor.register(WorkerSpec(name="scan", factory=worker, critical=True))

    with pytest.raises(ValueError, match="already registered"):
        supervisor.register(WorkerSpec(name="scan", factory=worker, critical=True))


def test_crashed_worker_is_restarted_without_overlap() -> None:
    async def exercise() -> tuple[int, WorkerState]:
        stop = asyncio.Event()
        starts = 0
        active = 0
        max_active = 0

        async def worker(worker_stop: asyncio.Event) -> None:
            nonlocal starts, active, max_active
            starts += 1
            active += 1
            max_active = max(max_active, active)
            try:
                if starts == 1:
                    raise RuntimeError("crash once")
                stop.set()
                await worker_stop.wait()
            finally:
                active -= 1

        supervisor = TaskSupervisor(
            policy=RestartPolicy(
                max_restarts=2,
                window_seconds=1,
                initial_backoff_seconds=0.001,
                max_backoff_seconds=0.001,
            )
        )
        supervisor.register(WorkerSpec(name="watch", factory=worker, critical=True))
        await asyncio.wait_for(supervisor.run(stop), timeout=1)
        assert max_active == 1
        return starts, supervisor.health()["watch"].state

    starts, state = asyncio.run(exercise())
    assert starts == 2
    assert state is WorkerState.STOPPED


def test_critical_restart_budget_exhaustion_notifies_entry_block() -> None:
    async def exercise() -> tuple[list[str], WorkerState, int]:
        stop = asyncio.Event()
        critical_failures: list[str] = []
        starts = 0

        async def crashing_worker(worker_stop: asyncio.Event) -> None:
            nonlocal starts
            starts += 1
            raise RuntimeError("always crashes")

        async def on_critical_failure(name: str) -> None:
            critical_failures.append(name)
            stop.set()

        supervisor = TaskSupervisor(
            policy=RestartPolicy(
                max_restarts=2,
                window_seconds=1,
                initial_backoff_seconds=0.001,
                max_backoff_seconds=0.001,
            ),
            on_critical_failure=on_critical_failure,
        )
        supervisor.register(
            WorkerSpec(name="reconcile", factory=crashing_worker, critical=True)
        )
        await asyncio.wait_for(supervisor.run(stop), timeout=1)
        return (
            critical_failures,
            supervisor.health()["reconcile"].state,
            starts,
        )

    failures, state, starts = asyncio.run(exercise())
    assert failures == ["reconcile"]
    assert state is WorkerState.GIVEN_UP
    assert starts == 3


def test_stop_cancels_worker_without_restart_or_failure_notification() -> None:
    async def exercise() -> tuple[int, list[str], WorkerState]:
        stop = asyncio.Event()
        started = asyncio.Event()
        starts = 0
        critical_failures: list[str] = []

        async def worker(worker_stop: asyncio.Event) -> None:
            nonlocal starts
            starts += 1
            started.set()
            await worker_stop.wait()

        async def on_critical_failure(name: str) -> None:
            critical_failures.append(name)

        supervisor = TaskSupervisor(
            policy=RestartPolicy(
                max_restarts=1,
                window_seconds=1,
                initial_backoff_seconds=0.001,
                max_backoff_seconds=0.001,
            ),
            on_critical_failure=on_critical_failure,
        )
        supervisor.register(WorkerSpec(name="manage", factory=worker, critical=True))
        runner = asyncio.create_task(supervisor.run(stop))
        await asyncio.wait_for(started.wait(), timeout=1)
        stop.set()
        await asyncio.wait_for(runner, timeout=1)
        return starts, critical_failures, supervisor.health()["manage"].state

    starts, failures, state = asyncio.run(exercise())
    assert starts == 1
    assert failures == []
    assert state is WorkerState.STOPPED


def test_self_cancelled_critical_worker_exhausts_restart_budget_and_notifies() -> None:
    async def exercise() -> tuple[int, list[str], WorkerState]:
        stop = asyncio.Event()
        starts = 0
        failures: list[str] = []

        async def self_cancelled(worker_stop: asyncio.Event) -> None:
            nonlocal starts
            starts += 1
            asyncio.current_task().cancel()
            await asyncio.sleep(0)

        async def on_failure(name: str) -> None:
            failures.append(name)
            stop.set()

        supervisor = TaskSupervisor(
            policy=RestartPolicy(
                max_restarts=1,
                window_seconds=1,
                initial_backoff_seconds=0.001,
                max_backoff_seconds=0.001,
            ),
            on_critical_failure=on_failure,
        )
        supervisor.register(
            WorkerSpec(name="self-cancel", factory=self_cancelled, critical=True)
        )
        await asyncio.wait_for(supervisor.run(stop), timeout=1)
        return starts, failures, supervisor.health()["self-cancel"].state

    starts, failures, state = asyncio.run(exercise())
    assert starts == 2
    assert failures == ["self-cancel"]
    assert state is WorkerState.GIVEN_UP


def test_restart_window_reaches_given_up_for_persistent_loop_failure() -> None:
    """2-lens 교차확정(2026-08-01, safety S1 + quant S2-2) 봉합 잠금 — 다이얼 관계 불변식.

    지속 실패하는 critical 루프는 ``LoopEscalation``으로만 죽는데, 그 사망 주기는
    ``budget x interval + max_backoff``다. rolling window가 최장-주기 critical 루프(scan)의
    사망 주기 x max_restarts보다 짧으면 restart 스탬프가 window 안에 모이지 못해
    GIVEN_UP/kill-trip이 산술적으로 도달 불가가 된다 — 구 60s window의 실결함.
    프로덕션 다이얼 실측 시뮬 대신 관계식 자체를 잠근다(다이얼을 바꾸면 여기가 먼저 깨진다).
    """
    from auto_trade.app.loops import DEFAULT_CONSECUTIVE_FAILURE_BUDGET
    from auto_trade.app.types import (
        DEFAULT_SCAN_INTERVAL_SECONDS,
    )
    from auto_trade.app.worker_group import _DEFAULT_RESTART_POLICY as policy

    slowest_critical_interval = DEFAULT_SCAN_INTERVAL_SECONDS  # scan = 최장 주기 critical 루프
    escalation_cycle = (
        DEFAULT_CONSECUTIVE_FAILURE_BUDGET * slowest_critical_interval
        + policy.max_backoff_seconds
    )
    assert policy.window_seconds >= policy.max_restarts * escalation_cycle, (
        "persistent critical-loop failure can never reach GIVEN_UP: "
        f"window {policy.window_seconds}s < {policy.max_restarts} x {escalation_cycle}s"
    )
