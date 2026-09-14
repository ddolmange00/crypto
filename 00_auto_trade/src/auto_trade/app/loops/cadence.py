"""Non-overlapping monotonic cadence loop with observable failure state."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from auto_trade.app.types import LoopHealth, TickContext

logger = logging.getLogger(__name__)

# Consecutive-failure escalation budget for CRITICAL loops (codex R8 봉합, 2026-08-01).
# 5 straight failed ticks means the failure is persistent, not a blip — the loop then raises
# LoopEscalation so the worker dies and the TaskSupervisor's bounded restart budget (and, on
# exhaustion, the kill trip) takes over. Each escalation resets the streak, so the restart
# policy's rolling window — not this counter — is what ultimately decides GIVEN_UP.
DEFAULT_CONSECUTIVE_FAILURE_BUDGET = 5


class LoopEscalation(RuntimeError):
    """A critical loop exhausted its consecutive-failure budget and is escalating via worker death."""


@dataclass(frozen=True)
class LoopPolicy:
    name: str
    interval_seconds: float
    timeout_seconds: float
    critical: bool = False
    consecutive_failure_budget: int = DEFAULT_CONSECUTIVE_FAILURE_BUDGET

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("loop name must be non-empty")
        for field in ("interval_seconds", "timeout_seconds"):
            value = getattr(self, field)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{field} must be finite and positive")
        if self.consecutive_failure_budget < 1:
            raise ValueError("consecutive_failure_budget must be >= 1")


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
                # Visibility first (safety S1, 2026-08-01): every failed tick logs — the R8
                # defect was precisely a failure that lived ONLY in this string.
                logger.warning(
                    "loop %s tick failed (%d consecutive): %s",
                    self._policy.name,
                    self._consecutive_failures,
                    self._last_error,
                )
                if (
                    self._policy.critical
                    and self._consecutive_failures >= self._policy.consecutive_failure_budget
                ):
                    # Persistent-failure escalation: die loudly so the supervisor's restart
                    # budget (and ultimately the kill trip) sees this, instead of the failure
                    # living forever as a swallowed `_last_error` string. The streak resets so
                    # the restarted worker gets a fresh budget window; the supervisor's rolling
                    # restart window bounds how many escalations are tolerated.
                    streak = self._consecutive_failures
                    self._consecutive_failures = 0
                    logger.error(
                        "loop %s escalating after %d consecutive failed ticks (worker death "
                        "-> supervisor restart budget)",
                        self._policy.name,
                        streak,
                    )
                    raise LoopEscalation(
                        f"loop {self._policy.name} failed {streak} consecutive ticks; "
                        f"last error: {self._last_error}"
                    ) from exc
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

