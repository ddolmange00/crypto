from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass

from trade.strategy.registry import _CRYPTO_ENTRY_PLUGIN_SPECS

ENTRY_SYSTEM_STAGE_ORDER = (
    "market_context",
    "signal_functions",
    "scenario_generator",
    "entry_plan_builder",
    "entry_engine",
    "risk_router",
    "order_executor",
)


@dataclass(frozen=True)
class EntrySystemComponent:
    name: str
    stage: str
    kind: str
    module_path: str
    class_name: str = ""
    env_key: str = ""
    enabled_by_default: bool = True
    notes: str = ""


def _static_components() -> tuple[EntrySystemComponent, ...]:
    return (
        EntrySystemComponent(
            name="MarketContext",
            stage="market_context",
            kind="context_builder",
            module_path="trade.strategy.entry_system.context",
            class_name="MarketContext",
        ),
        EntrySystemComponent(
            name="SignalRegistry",
            stage="signal_functions",
            kind="registry",
            module_path="trade.strategy.entry_system.signal_registry",
        ),
        EntrySystemComponent(
            name="EntryPipeline",
            stage="signal_functions",
            kind="pipeline_orchestrator",
            module_path="trade.strategy.entry_system.pipeline",
        ),
        EntrySystemComponent(
            name="ScenarioGenerator",
            stage="scenario_generator",
            kind="scenario_generator",
            module_path="trade.strategy.entry_system.scenario_generator",
            class_name="ScenarioGenerator",
        ),
        EntrySystemComponent(
            name="EntryPlanBuilder",
            stage="entry_plan_builder",
            kind="plan_builder",
            module_path="trade.strategy.entry_system.entry_plan",
            class_name="EntryPlanBuilder",
        ),
        EntrySystemComponent(
            name="EntryEngine",
            stage="entry_engine",
            kind="entry_decision",
            module_path="trade.strategy.entry_system.entry_engine",
            class_name="EntryEngine",
        ),
        EntrySystemComponent(
            name="ExecutorRiskGates",
            stage="risk_router",
            kind="risk_gate_router",
            module_path="trade.entry.executor",
        ),
        EntrySystemComponent(
            name="OrderExecutor",
            stage="order_executor",
            kind="order_executor",
            module_path="trade.entry.executor",
        ),
    )


def _entry_plugin_components() -> tuple[EntrySystemComponent, ...]:
    return tuple(
        EntrySystemComponent(
            name=spec.class_name,
            stage="signal_functions",
            kind="entry_plugin",
            module_path=spec.module_path,
            class_name=spec.class_name,
            env_key=spec.flag,
            enabled_by_default=spec.default_enabled,   # C-5: folklore=False(default-OFF)
            notes="plugin inclusion switch; fixed entry flow remains unchanged",
        )
        for spec in _CRYPTO_ENTRY_PLUGIN_SPECS
    )


def entry_system_components() -> tuple[EntrySystemComponent, ...]:
    return _static_components() + _entry_plugin_components()


def components_by_stage(
    components: Iterable[EntrySystemComponent] | None = None,
) -> "OrderedDict[str, tuple[EntrySystemComponent, ...]]":
    source = tuple(components if components is not None else entry_system_components())
    grouped: "OrderedDict[str, list[EntrySystemComponent]]" = OrderedDict(
        (stage, []) for stage in ENTRY_SYSTEM_STAGE_ORDER
    )
    for component in source:
        grouped.setdefault(component.stage, []).append(component)
    return OrderedDict((stage, tuple(items)) for stage, items in grouped.items())


__all__ = (
    "ENTRY_SYSTEM_STAGE_ORDER",
    "EntrySystemComponent",
    "components_by_stage",
    "entry_system_components",
)
