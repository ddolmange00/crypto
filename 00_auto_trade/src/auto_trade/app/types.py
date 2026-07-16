"""Runtime-only state carried by the thin application layer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class RuntimePhase(str, Enum):
    CREATED = "created"
    STARTING = "starting"
    RECONCILING = "reconciling"
    RUNNING = "running"
    DEGRADED = "degraded"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True)
class TickContext:
    tick_id: str
    started_monotonic: float
    deadline_monotonic: float


@dataclass(frozen=True)
class LoopHealth:
    name: str
    started_ticks: int
    completed_ticks: int
    failed_ticks: int
    consecutive_failures: int
    last_started_monotonic: Optional[float]
    last_completed_monotonic: Optional[float]
    last_error: Optional[str]


@dataclass(frozen=True)
class AppHealth:
    phase: RuntimePhase
    mode: str
    stop_reason: Optional[str]

