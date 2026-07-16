"""Strategy-owned scenario blueprints and immutable trade-plan geometry."""

from auto_trade.scenario.arbiter import (
    ArbitrationAction,
    ArbitrationDecision,
    OpportunityArbiter,
    OpportunityCandidate,
)
from auto_trade.scenario.blueprint import ScenarioBlueprint
from auto_trade.scenario.geometry import validate_scenario_geometry
from auto_trade.scenario.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.scenario.materializer import (
    MaterializationAction,
    MaterializationResult,
    materialize_scenario,
)
from auto_trade.scenario.defaults import build_default_blueprint_registry

__all__ = [
    "AllocationPlan",
    "ArbitrationAction",
    "ArbitrationDecision",
    "BlueprintRegistry",
    "InvalidationSpec",
    "EdgeEstimate",
    "ExecutionFeasibility",
    "FeasibilityQuality",
    "LegRole",
    "LegSpec",
    "MaterializationAction",
    "MaterializationResult",
    "PayoffPlan",
    "OpportunityArbiter",
    "OpportunityCandidate",
    "PriceBand",
    "ScenarioBlueprint",
    "ScenarioCandidate",
    "TargetSpec",
    "ThesisPlan",
    "TriggerSpec",
    "materialize_scenario",
    "validate_scenario_geometry",
    "build_default_blueprint_registry",
]
