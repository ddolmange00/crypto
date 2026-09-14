"""Strategy-owned scenario blueprints and immutable trade-plan geometry."""

from auto_trade.setup.arbiter import (
    ArbitrationAction,
    ArbitrationDecision,
    OpportunityArbiter,
    OpportunityCandidate,
)
from auto_trade.setup.blueprint import ScenarioBlueprint
from auto_trade.setup.geometry import validate_scenario_geometry
from auto_trade.setup.models import (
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
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.setup.edge import CellKey, EdgeEstimate
from auto_trade.setup.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.setup.materializer import (
    MaterializationAction,
    MaterializationResult,
    materialize_scenario,
)

__all__ = [
    "AllocationPlan",
    "ArbitrationAction",
    "ArbitrationDecision",
    "BlueprintRegistry",
    "InvalidationSpec",
    "CellKey",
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
]
