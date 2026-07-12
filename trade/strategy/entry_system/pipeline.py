from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

from trade.strategy.entry_system.context import build_market_context
from trade.strategy.entry_system.entry_engine import EntryEngine
from trade.strategy.entry_system.entry_plan import EntryPlanBuilder
from trade.strategy.entry_system.scenario_generator import ScenarioGenerator
from trade.strategy.entry_system.signal_registry import build_signal_functions
from trade.strategy.entry_system.types import EntryDecision, EntryPlan, EntryScenario, MarketContext


@dataclass(frozen=True)
class EntryPipelineResult:
    context: MarketContext
    scenarios: tuple[EntryScenario, ...]
    decisions: tuple[EntryDecision, ...]
    plans: tuple[EntryPlan, ...]


def _attach_plan_to_signal(plan: EntryPlan) -> EntryPlan:
    if plan.signal is None:
        return plan
    try:
        signal = replace(plan.signal, entry_plan=plan)
    except TypeError:
        return plan
    return replace(plan, signal=signal)


def evaluate_entry_plans(
    snapshot: Any,
    engines: Iterable[Any],
    *,
    entry_engine: EntryEngine | None = None,
    plan_builder: EntryPlanBuilder | None = None,
) -> EntryPipelineResult:
    """Run market context -> signals -> scenarios -> decisions -> plans.

    Scan handoff (no ``entry_engine`` given): the executor owns the real entry
    gates, so every candidate is approved directly and the DORMANT facade gate is
    skipped (via-negativa — removes the per-candidate ``EntryEngine`` no-op; see the
    :mod:`engine.execute.entry` module docstring). Passing an explicit
    ``entry_engine`` runs the full gate path (non-scan callers / unit tests).
    """
    context = build_market_context(snapshot)
    signal_functions = build_signal_functions(engines)
    scenarios = tuple(ScenarioGenerator(signal_functions).generate(context))
    builder = plan_builder or EntryPlanBuilder()
    decisions: list[EntryDecision] = []
    plans: list[EntryPlan] = []
    for scenario in scenarios:
        if entry_engine is None:
            # Handoff: approve directly (risk_pct=0 — sizing is executor-owned here).
            decision = EntryDecision(True, "approved", scenario=scenario)
        else:
            decision = entry_engine.evaluate(context, (scenario,))
        decisions.append(decision)
        plan = builder.build(decision)
        if plan is not None:
            plans.append(_attach_plan_to_signal(plan))
    return EntryPipelineResult(
        context=context,
        scenarios=scenarios,
        decisions=tuple(decisions),
        plans=tuple(plans),
    )


__all__ = (
    "EntryPipelineResult",
    "evaluate_entry_plans",
)
