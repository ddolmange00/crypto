"""Fail-closed StrategyOpinion to ScenarioCandidate materialization boundary."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from auto_trade.levels.models import LevelBook, LevelBookQuality
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.models import SymbolSnapshot
from auto_trade.scenario.blueprint import (
    BlueprintCannotMaterialize,
    BlueprintDeclarationError,
)
from auto_trade.scenario.geometry import validate_scenario_geometry
from auto_trade.scenario.models import ScenarioCandidate
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.strategy.models import OpinionDisposition, StrategyOpinion


class MaterializationAction(str, Enum):
    MATERIALIZED = "materialized"
    DEFER = "defer"
    REJECT = "reject"


@dataclass(frozen=True)
class MaterializationResult:
    action: MaterializationAction
    code: str
    candidate: Optional[ScenarioCandidate] = None

    def __post_init__(self) -> None:
        if not self.code.strip():
            raise ValueError("materialization result code must be non-empty")
        has_candidate = self.candidate is not None
        if has_candidate != (self.action is MaterializationAction.MATERIALIZED):
            raise ValueError("only MATERIALIZED results may carry a candidate")


def _result(action: MaterializationAction, code: str) -> MaterializationResult:
    return MaterializationResult(action=action, code=code)


def materialize_scenario(
    opinion: StrategyOpinion,
    level_book: LevelBook,
    snapshot: SymbolSnapshot,
    registry: BlueprintRegistry,
) -> MaterializationResult:
    if opinion.disposition is not OpinionDisposition.CANDIDATE:
        return _result(MaterializationAction.REJECT, "opinion_abstained")
    if len({opinion.symbol, level_book.symbol, snapshot.symbol}) != 1:
        return _result(MaterializationAction.REJECT, "symbol_mismatch")
    if len({opinion.frame_id, level_book.frame_id, snapshot.frame_id}) != 1:
        return _result(MaterializationAction.REJECT, "frame_mismatch")
    if snapshot.data_health.state is not DataHealthState.HEALTHY:
        return _result(MaterializationAction.DEFER, "data_degraded")
    if level_book.quality is not LevelBookQuality.VALID:
        return _result(MaterializationAction.DEFER, "level_book_degraded")
    if snapshot.market_conditions.overlays:
        return _result(MaterializationAction.DEFER, "market_state_unsupported")

    try:
        blueprint = registry.require_exact(opinion.strategy_id, opinion.blueprint_id)
    except (KeyError, ValueError):
        return _result(MaterializationAction.REJECT, "strategy_blueprint_mismatch")
    if opinion.side not in blueprint.supported_sides:
        return _result(MaterializationAction.REJECT, "side_unsupported")

    available_kinds = {
        level.kind.value
        for level in level_book.supports + level_book.resistances + level_book.nodes
    }
    available_kinds.update(anchor.kind.value for anchor in opinion.micro_anchors)
    if not blueprint.anchor_contract.is_satisfied_by(frozenset(available_kinds)):
        return _result(MaterializationAction.DEFER, "required_anchor_missing")

    try:
        candidate = blueprint.materialize(opinion, level_book, snapshot)
        blueprint.assert_declared_emissions(candidate)
        validate_scenario_geometry(candidate)
    except BlueprintCannotMaterialize as exc:
        action = MaterializationAction.DEFER if exc.defer else MaterializationAction.REJECT
        return _result(action, exc.code)
    except BlueprintDeclarationError as exc:
        return _result(
            MaterializationAction.REJECT,
            f"blueprint_declaration_error:{exc}",
        )

    return MaterializationResult(
        action=MaterializationAction.MATERIALIZED,
        code="scenario_materialized",
        candidate=candidate,
    )


__all__ = [
    "MaterializationAction",
    "MaterializationResult",
    "materialize_scenario",
]
