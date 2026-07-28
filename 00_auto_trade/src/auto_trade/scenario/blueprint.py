"""Strategy-owned scenario blueprint protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar, FrozenSet, Tuple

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


class BlueprintDeclarationError(ValueError):
    """A blueprint emitted runtime keys outside its static contract."""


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
    declared_trigger_keys: ClassVar[FrozenSet[Tuple[str, str]]]
    declared_invalidation_rules: ClassVar[FrozenSet[str]]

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

    def assert_declared_emissions(self, candidate) -> None:
        declared_triggers = getattr(self, "declared_trigger_keys", None)
        declared_invalidations = getattr(self, "declared_invalidation_rules", None)
        if (
            not isinstance(declared_triggers, frozenset)
            or not declared_triggers
            or any(
                not isinstance(key, tuple)
                or len(key) != 2
                or any(not isinstance(value, str) or not value.strip() for value in key)
                for key in declared_triggers or ()
            )
        ):
            raise BlueprintDeclarationError("blueprint trigger declaration is missing or malformed")
        if (
            not isinstance(declared_invalidations, frozenset)
            or not declared_invalidations
            or any(
                not isinstance(value, str) or not value.strip()
                for value in declared_invalidations or ()
            )
        ):
            raise BlueprintDeclarationError(
                "blueprint invalidation declaration is missing or malformed"
            )

        emitted_triggers = frozenset(
            (leg.trigger.event, leg.trigger.confirmation) for leg in candidate.legs
        )
        emitted_invalidations = frozenset(
            {candidate.invalidation.observation_rule}
        )
        undeclared_triggers = emitted_triggers - declared_triggers
        undeclared_invalidations = emitted_invalidations - declared_invalidations
        if undeclared_triggers or undeclared_invalidations:
            raise BlueprintDeclarationError(
                "blueprint emitted undeclared keys: "
                f"triggers={sorted(undeclared_triggers)!r}, "
                f"invalidations={sorted(undeclared_invalidations)!r}"
            )

    def resolve_external_deadline(self, opinion):
        """The instant an OUTSIDE event ends this thesis, or ``None`` (the default for every weapon).

        This is the declaration seam for a premise with a real external clock — an option expiry,
        a scheduled settlement — as distinct from the position's own age, which
        ``ScenarioCandidate.expires_at``/``max_holding_seconds`` describe and which the manage lane
        deliberately suppresses for signal-driven scenarios (the 2026-07-22 churn fix).

        It takes the OPINION rather than the candidate because the instant is an observation the
        detector measured, and the weapon that measured it is the only layer allowed to know which
        of its own facts carries it — the materialization boundary must stay weapon-agnostic. The
        default returns ``None`` so every existing blueprint is untouched, and a raise of
        :class:`BlueprintCannotMaterialize` from an override is handled like any other geometry
        refusal (the boundary calls this inside its materialization guard).
        """
        del opinion
        return None

    @abstractmethod
    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        raise NotImplementedError


__all__ = [
    "AnchorContract",
    "BlueprintCannotMaterialize",
    "BlueprintDeclarationError",
    "ScenarioBlueprint",
]
