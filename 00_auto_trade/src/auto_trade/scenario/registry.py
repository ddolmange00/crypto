"""Exact fail-closed ScenarioBlueprint registry."""

from __future__ import annotations

from types import MappingProxyType
from typing import Iterable

from auto_trade.scenario.blueprint import ScenarioBlueprint


class BlueprintRegistry:
    def __init__(self, blueprints: Iterable[ScenarioBlueprint]) -> None:
        by_id = {}
        by_strategy = {}
        for blueprint in blueprints:
            if blueprint.blueprint_id in by_id:
                raise ValueError("duplicate blueprint_id")
            if blueprint.owner_strategy_id in by_strategy:
                raise ValueError("strategy has multiple blueprint owners")
            by_id[blueprint.blueprint_id] = blueprint
            by_strategy[blueprint.owner_strategy_id] = blueprint
        if not by_id:
            raise ValueError("blueprint registry must be non-empty")
        self._by_id = MappingProxyType(by_id)
        self._by_strategy = MappingProxyType(by_strategy)

    def require(self, blueprint_id: str) -> ScenarioBlueprint:
        try:
            return self._by_id[blueprint_id]
        except KeyError:
            raise KeyError(f"unknown blueprint_id: {blueprint_id}") from None

    def require_for_strategy(self, strategy_id: str) -> ScenarioBlueprint:
        try:
            return self._by_strategy[strategy_id]
        except KeyError:
            raise KeyError(f"unknown strategy_id: {strategy_id}") from None

    def require_exact(self, strategy_id: str, blueprint_id: str) -> ScenarioBlueprint:
        blueprint = self.require_for_strategy(strategy_id)
        if blueprint.blueprint_id != blueprint_id:
            raise ValueError("strategy and blueprint mismatch")
        return blueprint


__all__ = ["BlueprintRegistry"]
