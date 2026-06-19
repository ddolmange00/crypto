from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.decide.signal.base import engine_logical_name


@dataclass(frozen=True)
class EntrySignalPlugin:
    """Signal-function plugin wrapper inside the fixed entry pipeline."""

    plugin_id: str
    env_key: str
    engine: Any
    stage: str = "signal_functions"

    @property
    def engine_class_name(self) -> str:
        return type(self.engine).__name__

    @property
    def engine_name(self) -> str:
        return engine_logical_name(self.engine)

    def evaluate(self, snapshot: Any) -> Any:
        return self.engine.evaluate(snapshot)


def engine_class_name(item: Any) -> str:
    return str(getattr(item, "engine_class_name", "") or type(item).__name__)


__all__ = ("EntrySignalPlugin", "engine_class_name")
