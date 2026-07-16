from datetime import datetime, timedelta, timezone
from dataclasses import replace

from auto_trade.entry.lifecycle import LegRuntime, LegState, reduce_leg
from auto_trade.entry.trigger import TriggerEvaluatorRegistry, touch_reclaim_evaluator
from auto_trade.entry.watcher import WatchAction, watch_leg
from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed
from auto_trade.scenario.blueprints.pullback import PullbackSwingBlueprint
from auto_trade.strategy.models import (
    EvidenceGroup,
    OpinionDisposition,
    OpinionGrade,
    Side,
    SignalDetection,
    StrategyOpinion,
)


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _scenario():
    from tests.auto_trade.scenario.test_materializer import _book, _opinion, _snapshot

    return PullbackSwingBlueprint().materialize(_opinion(), _book(), _snapshot())


def _snapshot(*, mark=100.5, close=101.5, health=DataHealthState.HEALTHY, overlays=(), at=None):
    at = at or NOW + timedelta(minutes=2)
    observed = Observed(
        mark,
        FieldMeta(
            source="binance_futures_public",
            event_time=at,
            received_time=at,
            received_monotonic=2.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    candle = CandleBar(
        open_time=at - timedelta(hours=1),
        close_time=at,
        open=102.0,
        high=103.0,
        low=min(99.5, close),
        close=close,
        volume=100.0,
    )
    return SymbolSnapshot(
        frame_id=f"watch-{at.isoformat()}",
        symbol="BTCUSDT",
        captured_at=at,
        coherent_watermark=at,
        fields={"mark": observed},
        candles={Timeframe.H1: (candle,)},
        data_health=DataHealth(health),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND,
            frozenset(overlays),
            ("trend",),
            NOW,
            1,
        ),
    )


def _runtime(scenario, state=LegState.WAITING, revision=0):
    return LegRuntime(
        scenario.scenario_id,
        scenario.legs[0].leg_id,
        state,
        revision,
        scenario.created_at,
        frozenset(),
    )


def _registry():
    return TriggerEvaluatorRegistry(
        {("touch_anchor", "close_reclaims_anchor"): touch_reclaim_evaluator}
    )


def test_watcher_advances_one_event_per_tick_then_emits_one_intent():
    scenario = _scenario()
    snapshot = _snapshot()
    runtime = _runtime(scenario)

    approached = watch_leg(scenario, scenario.legs[0], runtime, snapshot, _registry())
    assert approached.action is WatchAction.EVENT
    assert approached.intent is None
    runtime = reduce_leg(runtime, approached.event)
    assert runtime.state is LegState.APPROACHING

    armed = watch_leg(scenario, scenario.legs[0], runtime, snapshot, _registry())
    runtime = reduce_leg(runtime, armed.event)
    assert runtime.state is LegState.ARMED

    fired = watch_leg(scenario, scenario.legs[0], runtime, snapshot, _registry())
    assert fired.action is WatchAction.INTENT
    assert fired.intent is not None
    assert fired.intent.entry_band == scenario.legs[0].band
    assert fired.intent.frame_id == snapshot.frame_id
    runtime = reduce_leg(runtime, fired.event)
    assert runtime.state is LegState.INTENT_EMITTED

    repeat = watch_leg(scenario, scenario.legs[0], runtime, snapshot, _registry())
    assert repeat.action is WatchAction.NOOP
    assert repeat.intent is None


def test_closed_bar_invalidation_beats_trigger_and_emits_no_intent():
    scenario = _scenario()
    runtime = _runtime(scenario, LegState.APPROACHING)
    result = watch_leg(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(mark=94.0, close=94.0),
        _registry(),
    )
    assert result.action is WatchAction.EVENT
    assert result.code == "scenario_invalidated"
    assert result.intent is None
    assert reduce_leg(runtime, result.event).state is LegState.INVALIDATED


def test_intrabar_mark_breach_does_not_override_closed_bar_rule():
    scenario = _scenario()
    runtime = _runtime(scenario, LegState.APPROACHING)
    result = watch_leg(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(mark=94.0, close=101.5),
        _registry(),
    )
    assert result.code != "scenario_invalidated"


def test_unknown_invalidation_observation_rule_defers_fail_closed():
    scenario = _scenario()
    scenario = replace(
        scenario,
        invalidation=replace(
            scenario.invalidation,
            observation_rule="unregistered_observation_rule",
        ),
    )
    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario),
        _snapshot(mark=94.0, close=94.0),
        _registry(),
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "invalidation_rule_unavailable"


def test_degraded_or_unsupported_market_state_defers_new_risk():
    scenario = _scenario()
    runtime = _runtime(scenario)
    degraded = watch_leg(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(health=DataHealthState.DEGRADED),
        _registry(),
    )
    assert degraded.action is WatchAction.DEFER
    assert degraded.event is None

    shock = watch_leg(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(overlays=(MarketOverlay.VOL_SHOCK,)),
        _registry(),
    )
    assert shock.action is WatchAction.DEFER
    assert shock.code == "market_state_unsupported"


def test_expiry_is_terminal_before_trigger_evaluation():
    scenario = _scenario()
    runtime = _runtime(scenario)
    result = watch_leg(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(at=scenario.expires_at + timedelta(seconds=1)),
        _registry(),
    )
    assert result.code == "scenario_expired"
    assert reduce_leg(runtime, result.event).state is LegState.EXPIRED
