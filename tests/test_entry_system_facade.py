from __future__ import annotations

import inspect
import logging
import types

from trade.strategy.entry_system.adapters import signal_engine_to_function, trade_signal_to_signal_result
from trade.strategy.entry_system.context import build_market_context
from trade.strategy.entry_system.entry_engine import EntryEngine
from trade.strategy.entry_system.entry_plan import EntryPlanBuilder
from trade.strategy.entry_system.pipeline import evaluate_entry_plans
from trade.strategy.entry_system.scenario_generator import ScenarioGenerator
from trade.strategy.entry_system.signal_registry import (
    build_signal_functions,
    evaluate_signal_results,
    evaluate_trade_signals,
)
from trade.strategy.entry_system.types import EntryScenario, MarketContext, SignalResult
from trade.strategy.engines.trend_pullback import TradeSignal


def _trade_signal(
    *,
    symbol: str = "BTCUSDT",
    side: str = "long",
    score: int = 82,
    engine_name: str = "UnitEngine",
    entry_price: float = 100.0,
) -> TradeSignal:
    return TradeSignal(
        symbol=symbol,
        side=side,
        entry_price=entry_price,
        stop_loss=95.0 if side == "long" else 105.0,
        take_profit_1=110.0 if side == "long" else 90.0,
        take_profit_2=120.0 if side == "long" else 80.0,
        reason="unit-test",
        analysis_score=score,
        analysis_verdict="GO",
        analysis_reasons=("setup", "trigger"),
        trade_style="scalp",
        engine_name=engine_name,
    )


def test_market_context_builder_preserves_snapshot_and_market_fields():
    snapshot = types.SimpleNamespace(
        symbol="ETHUSDT",
        mark_price=2222.5,
        regime="on",
        news_risk=0.15,
        vol_state="normal",
    )

    context = build_market_context(snapshot)

    assert context.symbol == "ETHUSDT"
    assert context.price == 2222.5
    assert context.snapshot is snapshot
    assert context.regime == "on"
    assert context.news_risk == 0.15
    assert context.features["vol_state"] == "normal"


def test_trade_signal_adapter_preserves_existing_signal_as_source():
    signal = _trade_signal(score=88, engine_name="BreakoutX")

    result = trade_signal_to_signal_result(signal)

    assert result.name == "BreakoutX"
    assert result.symbol == "BTCUSDT"
    assert result.side == "long"
    assert result.score == 88
    assert result.confidence == 0.88
    assert result.trigger_price == 100.0
    assert result.stop_loss == 95.0
    assert result.take_profit_1 == 110.0
    assert result.take_profit_2 == 120.0
    assert result.reasons == ("setup", "trigger")
    assert result.source_signal is signal


def test_signal_engine_adapter_calls_existing_evaluate_contract_once():
    class FakeEngine:
        engine_name = "AdapterEngine"

        def __init__(self) -> None:
            self.calls = []

        def evaluate(self, snapshot):
            self.calls.append(snapshot)
            return _trade_signal(engine_name="AdapterEngine")

    snapshot = object()
    context = MarketContext(symbol="BTCUSDT", price=100.0, snapshot=snapshot)
    engine = FakeEngine()

    fn = signal_engine_to_function(engine)
    result = fn(context)

    assert engine.calls == [snapshot]
    assert result is not None
    assert result.name == "AdapterEngine"
    assert result.source_signal.engine_name == "AdapterEngine"


def test_signal_engine_adapter_isolates_per_engine_evaluate_failure(caplog):
    """F-1: a raising engine is fail-soft (None) and does not take down peers."""

    class BoomEngine:
        engine_name = "Boom"

        def evaluate(self, snapshot):
            raise RuntimeError("boom")

    class OkEngine:
        engine_name = "Ok"

        def evaluate(self, snapshot):
            return _trade_signal(engine_name="Ok")

    snapshot = types.SimpleNamespace(symbol="BTCUSDT", mark_price=100.0, regime="neutral")
    context = build_market_context(snapshot)
    fns = build_signal_functions([BoomEngine(), OkEngine()])

    with caplog.at_level(logging.WARNING, logger="trade.strategy.entry_system.adapters"):
        results = evaluate_signal_results(context, fns)

    assert [result.name for result in results] == ["Ok"]
    assert "BoomEngine" in caplog.text


def test_entry_pipeline_isolates_failing_engine_and_keeps_other_candidates(caplog):
    """F-1 end-to-end: one engine raising in the scan handoff keeps the rest alive."""

    class BoomEngine:
        engine_name = "Boom"

        def evaluate(self, snapshot):
            raise RuntimeError("kaboom")

    class OkEngine:
        engine_name = "Ok"

        def evaluate(self, snapshot):
            return _trade_signal(engine_name="Ok", score=88)

    snapshot = types.SimpleNamespace(
        symbol="BTCUSDT", mark_price=100.0, regime="neutral", news_risk=0.0
    )

    with caplog.at_level(logging.WARNING, logger="trade.strategy.entry_system.adapters"):
        result = evaluate_entry_plans(snapshot, [BoomEngine(), OkEngine()])

    assert [plan.signal.engine_name for plan in result.plans] == ["Ok"]
    assert "BoomEngine" in caplog.text


def test_scenario_generator_collects_signals_and_sorts_by_score():
    low = SignalResult(
        name="LowScore",
        symbol="BTCUSDT",
        side="long",
        score=71,
        confidence=0.71,
        trigger_price=101.0,
        stop_loss=95.0,
        take_profit_1=110.0,
        take_profit_2=120.0,
        reasons=("low",),
    )
    high = SignalResult(
        name="HighScore",
        symbol="BTCUSDT",
        side="long",
        score=93,
        confidence=0.93,
        trigger_price=99.0,
        stop_loss=94.0,
        take_profit_1=115.0,
        take_profit_2=130.0,
        reasons=("high",),
    )
    context = MarketContext(symbol="BTCUSDT", price=100.0, snapshot=object())

    generator = ScenarioGenerator([
        lambda _ctx: low,
        lambda _ctx: None,
        lambda _ctx: high,
    ])

    scenarios = generator.generate(context)

    assert [scenario.primary_signal for scenario in scenarios] == ["HighScore", "LowScore"]
    assert scenarios[0].source_signals == ("HighScore",)
    assert scenarios[0].score == 93
    assert scenarios[0].confidence == 0.93


def test_entry_engine_blocks_weak_or_unreached_scenarios_and_approves_valid():
    context = MarketContext(symbol="BTCUSDT", price=100.0, snapshot=object(), news_risk=0.2)
    engine = EntryEngine(min_score=75, min_confidence=0.70, max_news_risk=0.80)
    weak = EntryScenario(
        symbol="BTCUSDT",
        side="long",
        primary_signal="Weak",
        score=74,
        confidence=0.80,
        trigger_price=100.0,
        stop_loss=95.0,
        take_profit_1=110.0,
        take_profit_2=120.0,
    )
    unreached = EntryScenario(
        symbol="BTCUSDT",
        side="short",
        primary_signal="ShortWait",
        score=85,
        confidence=0.85,
        trigger_price=105.0,
        stop_loss=110.0,
        take_profit_1=90.0,
        take_profit_2=80.0,
    )
    valid = EntryScenario(
        symbol="BTCUSDT",
        side="long",
        primary_signal="Valid",
        score=91,
        confidence=0.91,
        trigger_price=101.0,
        stop_loss=95.0,
        take_profit_1=110.0,
        take_profit_2=120.0,
    )

    assert engine.evaluate(context, [weak]).approved is False
    assert engine.evaluate(context, [weak]).reason == "score_below_min"
    assert engine.evaluate(context, [unreached]).reason == "trigger_not_reached"

    decision = engine.evaluate(context, [valid])

    assert decision.approved is True
    assert decision.scenario is valid
    assert decision.risk_pct == 0.01


def test_entry_engine_checks_next_scenario_when_top_candidate_is_not_reached():
    context = MarketContext(symbol="BTCUSDT", price=100.0, snapshot=object(), news_risk=0.0)
    engine = EntryEngine(min_score=75, min_confidence=0.70)
    unreached_top = EntryScenario(
        symbol="BTCUSDT",
        side="short",
        primary_signal="ShortWait",
        score=95,
        confidence=0.95,
        trigger_price=105.0,
    )
    reached_second = EntryScenario(
        symbol="BTCUSDT",
        side="long",
        primary_signal="LongReady",
        score=80,
        confidence=0.80,
        trigger_price=101.0,
    )

    decision = engine.evaluate(context, [unreached_top, reached_second])

    assert decision.approved is True
    assert decision.scenario is reached_second


def test_plan_builder_keeps_original_trade_signal_for_existing_executor_path():
    signal = _trade_signal(score=86)
    result = trade_signal_to_signal_result(signal)
    scenario = ScenarioGenerator([lambda _ctx: result]).generate(
        MarketContext(symbol="BTCUSDT", price=100.0, snapshot=object())
    )[0]
    decision = EntryEngine(min_score=75, min_confidence=0.70).evaluate(
        MarketContext(symbol="BTCUSDT", price=100.0, snapshot=object()),
        [scenario],
    )

    plan = EntryPlanBuilder().build(decision)

    assert plan is not None
    assert plan.signal is signal
    assert plan.symbol == "BTCUSDT"
    assert plan.side == "long"


def test_signal_registry_returns_trade_signals_for_bot_compatibility():
    signal_a = _trade_signal(score=81, engine_name="A")
    signal_b = _trade_signal(score=83, engine_name="B")
    snapshot = object()

    class Engine:
        def __init__(self, signal):
            self.signal = signal

        def evaluate(self, snap):
            assert snap is snapshot
            return self.signal

    context = MarketContext(symbol="BTCUSDT", price=100.0, snapshot=snapshot)
    fns = build_signal_functions([Engine(signal_a), Engine(signal_b)])

    assert evaluate_trade_signals(context, fns) == [signal_a, signal_b]


def test_entry_pipeline_evaluates_market_context_to_entry_plans():
    approved = _trade_signal(score=82, engine_name="Approved", entry_price=101.0)
    weak = _trade_signal(score=55, engine_name="Weak", entry_price=101.0)
    snapshot = types.SimpleNamespace(
        symbol="BTCUSDT",
        mark_price=100.0,
        regime="neutral",
        news_risk=0.0,
    )

    class Engine:
        def __init__(self, signal):
            self.signal = signal

        def evaluate(self, snap):
            assert snap is snapshot
            return self.signal

    result = evaluate_entry_plans(
        snapshot,
        [Engine(approved), Engine(weak)],
        entry_engine=EntryEngine(min_score=75, min_confidence=0.70),
    )

    assert result.context.symbol == "BTCUSDT"
    assert [scenario.primary_signal for scenario in result.scenarios] == ["Approved", "Weak"]
    assert [decision.reason for decision in result.decisions] == ["approved", "score_below_min"]
    assert len(result.plans) == 1
    assert result.plans[0].signal is not approved
    assert result.plans[0].signal.entry_plan is not None
    assert result.plans[0].signal.entry_plan.symbol == "BTCUSDT"


def test_bot_scan_candidate_evaluation_uses_entry_facade():
    import bot

    low = _trade_signal(score=81, engine_name="Low")
    high = _trade_signal(score=95, engine_name="High")
    snapshot = types.SimpleNamespace(
        symbol="BTCUSDT",
        mark_price=100.0,
        regime="neutral",
        vol_state="normal",
    )

    class Engine:
        def __init__(self, signal):
            self.signal = signal

        def evaluate(self, snap):
            assert snap is snapshot
            return self.signal

    candidates = bot._evaluate_entry_facade_candidates(
        snapshot,
        [Engine(low), Engine(high)],
    )

    assert [candidate.engine_name for candidate in candidates] == ["High", "Low"]
    assert [candidate.analysis_score for candidate in candidates] == [95, 81]
    assert [candidate.entry_plan.symbol for candidate in candidates] == ["BTCUSDT", "BTCUSDT"]
    source = inspect.getsource(bot._run_scan_once_impl)
    assert "_evaluate_entry_facade_candidates(" in source
    assert "candidates = [e.evaluate(snapshot)" not in source


def test_bot_scan_candidate_evaluation_returns_entry_plan_signals():
    import bot

    source = inspect.getsource(bot._evaluate_entry_facade_candidates)

    assert "evaluate_entry_plans(" in source
    assert "ScenarioGenerator(" not in source
    assert "scenario.source_signal" not in source


def test_entry_facade_modules_do_not_import_order_or_risk_submit():
    import trade.strategy.entry_system.adapters as adapters
    import trade.strategy.entry_system.entry_engine as entry_engine
    import trade.strategy.entry_system.entry_plan as entry_plan
    import trade.strategy.entry_system.pipeline as entry_pipeline
    import trade.strategy.entry_system.scenario_generator as scenario_generator

    joined = "\n".join(
        inspect.getsource(module)
        for module in (adapters, entry_engine, entry_plan, entry_pipeline, scenario_generator)
    )

    assert "submit_order" not in joined
    assert "risk_engine" not in joined
    assert "Broker" not in joined


def test_entry_system_registry_maps_repo_files_to_single_owner_flow():
    from trade.strategy.entry_system.system_registry import (
        ENTRY_SYSTEM_STAGE_ORDER,
        components_by_stage,
        entry_system_components,
    )

    components = entry_system_components()
    by_stage = components_by_stage(components)

    assert tuple(by_stage) == ENTRY_SYSTEM_STAGE_ORDER
    assert any(
        component.stage == "market_context"
        and component.module_path == "trade.strategy.entry_system.context"
        for component in components
    )
    assert any(
        component.stage == "signal_functions"
        and component.kind == "entry_plugin"
        and component.env_key == "CRYPTO_KELTNER_RSI_ENABLED"
        and component.enabled_by_default is True
        for component in components
    )
    assert any(
        component.stage == "scenario_generator"
        and component.module_path == "trade.strategy.entry_system.scenario_generator"
        for component in components
    )
    assert any(
        component.kind == "pipeline_orchestrator"
        and component.module_path == "trade.strategy.entry_system.pipeline"
        for component in components
    )
    assert any(
        component.stage == "entry_plan_builder"
        and component.module_path == "trade.strategy.entry_system.entry_plan"
        for component in components
    )
    assert any(
        component.stage == "entry_engine"
        and component.module_path == "trade.strategy.entry_system.entry_engine"
        for component in components
    )
    assert any(component.stage == "risk_router" for component in components)
    assert any(component.stage == "order_executor" for component in components)
