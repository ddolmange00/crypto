"""Fail-closed strategy registry and strategy-blueprint bijection."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Tuple

from auto_trade.strategy.spec import StrategySpec, StrategyState


@dataclass(frozen=True)
class StrategyRegistry:
    specs: Tuple[StrategySpec, ...]
    blueprint_ids: frozenset[str]
    revision: int

    def __post_init__(self) -> None:
        if self.revision < 0:
            raise ValueError("registry revision must be non-negative")
        specs = tuple(self.specs)
        if not specs:
            raise ValueError("strategy registry must be non-empty")
        by_strategy = {}
        by_blueprint = {}
        detector_owners = {}
        for spec in specs:
            if spec.strategy_id in by_strategy:
                raise ValueError("duplicate strategy_id")
            if spec.blueprint_id in by_blueprint:
                raise ValueError("duplicate blueprint owner")
            by_strategy[spec.strategy_id] = spec
            by_blueprint[spec.blueprint_id] = spec.strategy_id
            for detector_id in spec.detector_ids:
                if detector_id in detector_owners:
                    raise ValueError("detector_id has multiple strategy owners")
                detector_owners[detector_id] = spec.strategy_id

        declared = frozenset(value.strip() for value in self.blueprint_ids if value.strip())
        owned = frozenset(by_blueprint)
        if declared != owned:
            if declared - owned:
                raise ValueError("blueprint exists without a strategy owner")
            raise ValueError("strategy references an undeclared blueprint")

        object.__setattr__(self, "specs", specs)
        object.__setattr__(self, "blueprint_ids", declared)
        object.__setattr__(self, "_by_strategy", MappingProxyType(by_strategy))
        object.__setattr__(self, "_by_blueprint", MappingProxyType(by_blueprint))

    @property
    def active_specs(self) -> Tuple[StrategySpec, ...]:
        return tuple(spec for spec in self.specs if spec.state is StrategyState.ACTIVE)

    @property
    def disabled_specs(self) -> Tuple[StrategySpec, ...]:
        return tuple(
            spec for spec in self.specs if spec.state is StrategyState.DISABLED_MAINTENANCE
        )

    def require(self, strategy_id: str) -> StrategySpec:
        try:
            return self._by_strategy[strategy_id]
        except KeyError:
            raise KeyError(f"unknown strategy_id: {strategy_id}") from None

    def owner_for_blueprint(self, blueprint_id: str) -> str:
        try:
            return self._by_blueprint[blueprint_id]
        except KeyError:
            raise KeyError(f"unknown blueprint_id: {blueprint_id}") from None


__all__ = ["StrategyRegistry"]
