"""Repo-native entry facade.

The entry package owns the pre-execution decision contract:

MarketContext -> signal functions -> scenarios -> entry decision -> entry plan.

It intentionally stays data-only and does not submit orders or import broker,
risk, or execution submit helpers.
"""

from engine.execute.entry.types import (
    EntryDecision,
    EntryPlan,
    EntryScenario,
    MarketContext,
    SignalFunction,
    SignalResult,
)
from engine.execute.entry.pipeline import EntryPipelineResult, evaluate_entry_plans
from engine.execute.entry.plugins import EntrySignalPlugin

__all__ = [
    "EntryDecision",
    "EntryPlan",
    "EntryPipelineResult",
    "EntryScenario",
    "EntrySignalPlugin",
    "MarketContext",
    "SignalFunction",
    "SignalResult",
    "evaluate_entry_plans",
]
