"""Non-overlapping monotonic cadence loop with observable failure state."""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from auto_trade.app.types import LoopHealth, TickContext


@dataclass(frozen=True)
class LoopPolicy:
    name: str
    interval_seconds: float
    timeout_seconds: float

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("loop name must be non-empty")
        for field in ("interval_seconds", "timeout_seconds"):
            value = getattr(self, field)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{field} must be finite and positive")


class CadencedLoop:
    def __init__(
        self,
        *,
        policy: LoopPolicy,
        tick: Callable[[TickContext], Awaitable[None]],
    ) -> None:
        self._policy = policy
        self._tick = tick
        self._started = 0
        self._completed = 0
        self._failed = 0
        self._consecutive_failures = 0
        self._last_started: Optional[float] = None
        self._last_completed: Optional[float] = None
        self._last_error: Optional[str] = None

    async def run(self, stop: asyncio.Event) -> None:
        next_deadline = time.monotonic()
        while not stop.is_set():
            now = time.monotonic()
            if now < next_deadline:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=next_deadline - now)
                except asyncio.TimeoutError:
                    pass
                continue

            self._started += 1
            self._last_started = time.monotonic()
            context = TickContext(
                tick_id=f"{self._policy.name}:{self._started}",
                started_monotonic=self._last_started,
                deadline_monotonic=self._last_started + self._policy.timeout_seconds,
            )
            try:
                await asyncio.wait_for(
                    self._tick(context),
                    timeout=self._policy.timeout_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._failed += 1
                self._consecutive_failures += 1
                self._last_error = f"{type(exc).__name__}: {exc}"
            else:
                self._completed += 1
                self._consecutive_failures = 0
                self._last_error = None
                self._last_completed = time.monotonic()

            # A slow tick coalesces missed periods into one next execution.
            next_deadline += self._policy.interval_seconds
            now = time.monotonic()
            if next_deadline < now:
                next_deadline = now

    def health(self) -> LoopHealth:
        return LoopHealth(
            name=self._policy.name,
            started_ticks=self._started,
            completed_ticks=self._completed,
            failed_ticks=self._failed,
            consecutive_failures=self._consecutive_failures,
            last_started_monotonic=self._last_started,
            last_completed_monotonic=self._last_completed,
            last_error=self._last_error,
        )

