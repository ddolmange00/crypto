import ast
import inspect

from trade.strategy.scenario import zone_scenario
from engine.execute.execution import scenario_queue
from engine.execute.execution import scenario_fire
from trade.strategy.scenario import types as scenario_types


def test_zone_scenario_uses_scenario_contract_not_execution_queue():
    source = inspect.getsource(zone_scenario)
    tree = ast.parse(inspect.getsource(zone_scenario))
    forbidden_names = {
        "ZoneScenario",
        "ST_MEAN_REVERSION",
        "ST_BREAKOUT_RETEST_LONG",
        "ST_SUPPORT_BREAKDOWN_SHORT",
        "ST_SWEEP_RECLAIM_LONG",
        "ST_SWEEP_RECLAIM_SHORT",
    }
    queue_contract_imports = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "engine.execute.execution.scenario_queue"
        for alias in node.names
        if alias.name in forbidden_names
    ]

    assert "engine.execute.execution.scenario_queue" not in source
    assert queue_contract_imports == []
    assert scenario_queue.ZoneScenario is scenario_types.ZoneScenario
    assert scenario_queue.ST_BREAKOUT_RETEST_LONG == scenario_types.ST_BREAKOUT_RETEST_LONG
    assert scenario_queue.ST_MEAN_REVERSION == scenario_types.ST_MEAN_REVERSION


def test_scenario_fire_uses_neutral_policy_not_zone_scenario_internals():
    source = inspect.getsource(scenario_fire)

    assert "from trade.strategy.scenario.zone_scenario import _min_sl_pct" not in source


def test_zone_scenario_no_longer_exports_enqueue_wrapper():
    source = inspect.getsource(zone_scenario)

    assert "def maybe_enqueue_scenario" not in source
    assert "maybe_enqueue_scenario" not in getattr(zone_scenario, "__all__", ())
