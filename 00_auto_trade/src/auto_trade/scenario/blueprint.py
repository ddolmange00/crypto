"""Strategy-owned scenario blueprint protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import FrozenSet

from auto_trade.strategy.models import Side


def _required(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


class BlueprintCannotMaterialize(ValueError):
    """Expected fail-closed blueprint outcome, not an implementation failure."""

    def __init__(self, code: str, *, defer: bool = False) -> None:
        self.code = _required(code, "blueprint rejection code")
        self.defer = defer
        super().__init__(self.code)


@dataclass(frozen=True)
class AnchorContract:
    all_of: FrozenSet[str] = frozenset()
    one_of: FrozenSet[str] = frozenset()

    def __post_init__(self) -> None:
        all_of = frozenset(_required(value, "mandatory anchor kind") for value in self.all_of)
        one_of = frozenset(_required(value, "alternative anchor kind") for value in self.one_of)
        if not all_of and not one_of:
            raise ValueError("anchor contract must declare all_of or one_of")
        object.__setattr__(self, "all_of", all_of)
        object.__setattr__(self, "one_of", one_of)

    def is_satisfied_by(self, available_kinds: FrozenSet[str]) -> bool:
        return self.all_of.issubset(available_kinds) and (
            not self.one_of or bool(self.one_of & available_kinds)
        )


@dataclass(frozen=True)
class ScenarioBlueprint(ABC):
    blueprint_id: str
    version: int
    owner_strategy_id: str
    supported_sides: FrozenSet[Side]
    anchor_contract: AnchorContract

    def __post_init__(self) -> None:
        object.__setattr__(self, "blueprint_id", _required(self.blueprint_id, "blueprint_id"))
        object.__setattr__(
            self,
            "owner_strategy_id",
            _required(self.owner_strategy_id, "owner_strategy_id"),
        )
        if self.version <= 0:
            raise ValueError("blueprint version must be positive")
        if not self.supported_sides:
            raise ValueError("blueprint must support at least one side")
        if not isinstance(self.anchor_contract, AnchorContract):
            raise ValueError("blueprint requires a typed anchor contract")
        object.__setattr__(self, "supported_sides", frozenset(self.supported_sides))

    @abstractmethod
    def materialize(self, opinion, level_book, snapshot):
        raise NotImplementedError


__all__ = ["AnchorContract", "BlueprintCannotMaterialize", "ScenarioBlueprint"]
