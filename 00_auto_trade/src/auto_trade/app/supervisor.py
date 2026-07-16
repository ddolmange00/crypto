"""Bounded async worker supervision for the thin application shell."""

from __future__ import annotations

import asyncio
import inspect
import math
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable, Deque, Dict, Mapping, Optional


class WorkerState(str, Enum):
    REGISTERED = "registered"
    RUNNING = "running"
    BACKING_OFF = "backing_off"
    GIVEN_UP = "given_up"
    STOPPED = "stopped"


WorkerFactory = Callable[[asyncio.Event], Awaitable[None]]
CriticalFailureHandler = Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class RestartPolicy:
    max_restarts: int
    window_seconds: float
    initial_backoff_seconds: float
    max_backoff_seconds: float

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_restarts, bool)
            or not isinstance(self.max_restarts, int)
            or self.max_restarts < 0
        ):
            raise ValueError("max_restarts must be a non-negative integer")
        for name in (
            "window_seconds",
            "initial_backoff_seconds",
            "max_backoff_seconds",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.initial_backoff_seconds > self.max_backoff_seconds:
            raise ValueError("initial backoff cannot exceed maximum backoff")


@dataclass(frozen=True)
class WorkerSpec:
    name: str
    factory: WorkerFactory
    critical: bool

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("worker name must be non-empty")
        if not callable(self.factory):
            raise TypeError("worker factory must be callable")


@dataclass(frozen=True)
class WorkerHealth:
    name: str
    state: WorkerState
    critical: bool
    starts: int
    restarts_in_window: int
    last_error: Optional[str]


@dataclass
class _WorkerRuntime:
    spec: WorkerSpec
    state: WorkerState = WorkerState.REGISTERED
    starts: int = 0
    restart_times: Deque[float] = None  # type: ignore[assignment]
    last_error: Optional[str] = None

    def __post_init__(self) -> None:
        self.restart_times = deque()


async def _noop_critical_failure(name: str) -> None:
    return None


class TaskSupervisor:
    def __init__(
        self,
        *,
        policy: RestartPolicy,
        on_critical_failure: CriticalFailureHandler = _noop_critical_failure,
    ) -> None:
        self._policy = policy
        self._on_critical_failure = on_critical_failure
        self._workers: Dict[str, _WorkerRuntime] = {}
        self._running = False

    def register(self, spec: WorkerSpec) -> None:
        if self._running:
            raise RuntimeError("workers cannot be registered after supervisor start")
        name = spec.name.strip()
        if name in self._workers:
            raise ValueError(f"worker {name!r} is already registered")
        self._workers[name] = _WorkerRuntime(spec=spec)

    async def run(self, stop: asyncio.Event) -> None:
        if self._running:
            raise RuntimeError("supervisor is already running")
        self._running = True
        supervisors = [
            asyncio.create_task(self._supervise(worker, stop), name=f"supervise:{name}")
            for name, worker in self._workers.items()
        ]
        try:
            if supervisors:
                await asyncio.gather(*supervisors)
            else:
                await stop.wait()
        finally:
            for task in supervisors:
                if not task.done():
                    task.cancel()
            if supervisors:
                await asyncio.gather(*supervisors, return_exceptions=True)
            self._running = False

    def health(self) -> Mapping[str, WorkerHealth]:
        now = time.monotonic()
        return {
            name: WorkerHealth(
                name=name,
                state=worker.state,
                critical=worker.spec.critical,
                starts=worker.starts,
                restarts_in_window=sum(
                    now - restarted_at <= self._policy.window_seconds
                    for restarted_at in worker.restart_times
                ),
                last_error=worker.last_error,
            )
            for name, worker in self._workers.items()
        }

    async def _supervise(self, worker: _WorkerRuntime, stop: asyncio.Event) -> None:
        backoff = self._policy.initial_backoff_seconds
        while not stop.is_set():
            worker.state = WorkerState.RUNNING
            worker.starts += 1
            task = asyncio.create_task(worker.spec.factory(stop), name=worker.spec.name)
            stop_waiter = asyncio.create_task(stop.wait())
            try:
                done, _ = await asyncio.wait(
                    (task, stop_waiter),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if stop_waiter in done:
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    worker.state = WorkerState.STOPPED
                    return
                stop_waiter.cancel()
                await asyncio.gather(stop_waiter, return_exceptions=True)
                if task.cancelled():
                    failure = RuntimeError("worker cancelled itself")
                else:
                    failure = task.exception()
                if failure is None:
                    failure = RuntimeError("worker exited before stop")
                worker.last_error = f"{type(failure).__name__}: {failure}"
            except asyncio.CancelledError:
                task.cancel()
                stop_waiter.cancel()
                await asyncio.gather(task, stop_waiter, return_exceptions=True)
                worker.state = WorkerState.STOPPED
                raise

            now = time.monotonic()
            while (
                worker.restart_times
                and now - worker.restart_times[0] > self._policy.window_seconds
            ):
                worker.restart_times.popleft()
            if len(worker.restart_times) >= self._policy.max_restarts:
                worker.state = WorkerState.GIVEN_UP
                if worker.spec.critical:
                    result = self._on_critical_failure(worker.spec.name)
                    if inspect.isawaitable(result):
                        await result
                return

            worker.restart_times.append(now)
            worker.state = WorkerState.BACKING_OFF
            try:
                await asyncio.wait_for(stop.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            if stop.is_set():
                worker.state = WorkerState.STOPPED
                return
            backoff = min(backoff * 2.0, self._policy.max_backoff_seconds)


__all__ = [
    "RestartPolicy",
    "TaskSupervisor",
    "WorkerHealth",
    "WorkerSpec",
    "WorkerState",
]
