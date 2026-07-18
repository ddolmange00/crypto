"""Thin Flow V3 application orchestration contracts."""

from auto_trade.app.loops import CadencedLoop, LoopPolicy
from auto_trade.app.entry_service import (
    EntryPreparationAction,
    EntryPreparationResult,
    EntryPreparationService,
)
from auto_trade.app.bootstrap import AssembledRuntime, build_runtime
from auto_trade.app.runtime import RuntimeCleanupError, RuntimeController
from auto_trade.app.composition import (
    WeaponAssembly,
    WeaponAssemblyError,
    assemble_weapons,
    discover_weapon_manifests,
)
from auto_trade.app.supervisor import (
    RestartPolicy,
    TaskSupervisor,
    WorkerHealth,
    WorkerSpec,
    WorkerState,
)
from auto_trade.app.types import AppHealth, LoopHealth, RuntimePhase, TickContext

__all__ = [
    "AppHealth",
    "AssembledRuntime",
    "CadencedLoop",
    "build_runtime",
    "EntryPreparationAction",
    "EntryPreparationResult",
    "EntryPreparationService",
    "LoopHealth",
    "LoopPolicy",
    "RuntimeController",
    "RuntimeCleanupError",
    "RuntimePhase",
    "RestartPolicy",
    "TaskSupervisor",
    "TickContext",
    "WorkerHealth",
    "WorkerSpec",
    "WorkerState",
    "WeaponAssembly",
    "WeaponAssemblyError",
    "assemble_weapons",
    "discover_weapon_manifests",
]
