from datetime import datetime, timedelta, timezone
from dataclasses import replace
import inspect

import pytest

from auto_trade.entry.invalidation import InvalidationEvaluatorRegistry
from auto_trade.entry.lifecycle import LegRuntime, LegState, reduce_leg
from auto_trade.entry.trigger import TriggerAssessment, TriggerEvaluatorRegistry
from auto_trade.entry.watcher import WatchAction, watch_leg
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, FreshnessPolicy, Observed
from auto_trade.strategies.trend_resume.A_pullback_swing.blueprint import PullbackSwingBlueprint
from auto_trade.strategies.models import (
    EvidenceGroup,
    OpinionDisposition,
    Side,
    SignalDetection,
    StrategyOpinion,
)


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _scenario():
    from tests.auto_trade.setup.test_materializer import _book, _opinion, _snapshot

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


def _touch_reclaim_stub(leg, side, snapshot) -> TriggerAssessment:
    """Test-owned fixture evaluator (the production un-guarded ``touch_reclaim_evaluator`` was
    deleted 2026-08-01 — quant S2-6 not_before gap). Watcher tests exercise ORCHESTRATION, not
    evaluator semantics, so this stub reproduces the old shape byte-for-byte to keep every
    watcher expectation unchanged."""
    mark_observed = snapshot.fields.get("mark")
    if (
        mark_observed is None
        or mark_observed.meta.quality is not FieldQuality.VALID
        or not isinstance(mark_observed.value, (int, float))
    ):
        raise ValueError("valid mark is required for trigger evaluation")
    mark = float(mark_observed.value)
    approached = leg.band.low <= mark <= leg.band.high
    candles = snapshot.candles.get(Timeframe(leg.trigger.timeframe), ())
    if not candles:
        return TriggerAssessment(approached, False, (), {"mark": mark})
    candle = candles[-1]
    if side is Side.LONG:
        touched = candle.low <= leg.band.high
        confirmed = touched and candle.close > leg.band.high
    else:
        touched = candle.high >= leg.band.low
        confirmed = touched and candle.close < leg.band.low
    approached = approached or touched
    refs = (
        f"closed_bar:{leg.trigger.timeframe}:{candle.close_time.isoformat()}",
        leg.anchor_id,
    ) if confirmed else ()
    return TriggerAssessment(
        approached=approached,
        confirmed=confirmed,
        evidence_refs=refs,
        facts={
            "mark": mark,
            "bar_low": candle.low,
            "bar_high": candle.high,
            "bar_close": candle.close,
        },
    )


def _registry():
    return TriggerEvaluatorRegistry(
        {("touch_anchor", "close_reclaims_anchor"): _touch_reclaim_stub}
    )


def _production_reclaim_registry():
    """The REAL ``new_closed_reclaim_evaluator``, not the orchestration stub.

    적대검수 S2 (2026-08-11): every other watcher test wires ``_touch_reclaim_stub``, which never
    sets ``confirmed_beyond_band`` — so mutating the production wire in ``watcher.py`` to a literal
    ``False`` left the WHOLE suite green while silently reinstating the live entry blocker (11 무기가
    확정될 때마다 BAND_DRIFTED). A green suite must not be able to mean that, so exactly one test
    drives the production evaluator through ``watch_leg`` all the way to the emitted intent.
    """
    from auto_trade.entry.trigger import new_closed_reclaim_evaluator

    return TriggerEvaluatorRegistry(
        {("touch_anchor", "close_reclaims_anchor"): new_closed_reclaim_evaluator}
    )


def test_a_production_reclaim_confirmation_marks_the_intent_beyond_band() -> None:
    """트리거의 확정 위치 선언이 실제로 intent 까지 실려 나가는가 (배선 실증)."""
    scenario = _scenario()
    leg = scenario.legs[0]
    # 실제 평가기는 스텁과 달리 봉 cadence 를 검사한다 — 1h 트리거에는 1h 정렬 확정봉이 필요하다.
    # 이 봉은 밴드 상단(101)을 아래로 찍고 그 위에서 닫는다 = closed-reclaim 확정 형태.
    snapshot = _snapshot(at=NOW + timedelta(hours=1))

    result = watch_leg(
        scenario,
        leg,
        _runtime(scenario, LegState.ARMED),
        snapshot,
        _production_reclaim_registry(),
        _invalidation_registry(),
    )

    assert result.action is WatchAction.INTENT
    assert result.intent is not None
    # 이 확정은 '닫힌 봉 종가가 밴드 밖' 이므로 집행 영역이 밴드가 아니라 그 바깥이어야 한다.
    assert result.intent.trigger_evidence.confirmed_beyond_band is True
    facts = result.intent.trigger_evidence.facts
    assert (facts["trigger_event"], facts["trigger_confirmation"], facts["trigger_timeframe"]) == (
        leg.trigger.event, leg.trigger.confirmation, leg.trigger.timeframe,
    )


def _invalidation_registry():
    try:
        module = __import__(
            "auto_trade.entry.invalidation",
            fromlist=[
                "InvalidationEvaluatorRegistry",
                "closed_boundary_invalidation_evaluator",
            ],
        )
    except ModuleNotFoundError as exc:
        raise AssertionError(f"typed invalidation registry is unavailable: {exc}") from exc
    return module.InvalidationEvaluatorRegistry(
        {
            "closed_bar_beyond_boundary": module.closed_boundary_invalidation_evaluator,
        }
    )


def _watch(*args):
    return watch_leg(*args, _registry(), _invalidation_registry())


def test_watcher_requires_explicit_trigger_and_invalidation_registries() -> None:
    params = tuple(inspect.signature(watch_leg).parameters)
    # Registries are explicit positional params (no module-global fallback); the
    # freshness clock/policy follow as keyword-only inputs.
    assert "trigger_evaluators" in params
    assert "invalidation_evaluators" in params
    assert params.index("trigger_evaluators") < params.index("now")
    watcher = __import__("auto_trade.entry.watcher", fromlist=["watch_leg"])
    assert not hasattr(watcher, "_INVALIDATION_EVALUATORS")


def test_freshness_gate_passes_a_fresh_mark() -> None:
    scenario = _scenario()
    snapshot = _snapshot()
    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario),
        snapshot,
        _registry(),
        _invalidation_registry(),
        now=snapshot.captured_at,
        monotonic_now=2.0,
        mark_freshness_policy=FreshnessPolicy(5.0, 5.0),
    )
    assert result.action is WatchAction.EVENT
    assert result.code == "leg_approached"


def test_freshness_gate_defers_a_stale_but_valid_mark() -> None:
    scenario = _scenario()
    snapshot = _snapshot()
    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario),
        snapshot,
        _registry(),
        _invalidation_registry(),
        now=snapshot.captured_at + timedelta(hours=1),
        monotonic_now=2.0,
        mark_freshness_policy=FreshnessPolicy(5.0, 5.0),
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "mark_stale"


def test_freshness_gate_names_invalid_mark_distinctly_from_merely_stale() -> None:
    # De-mask: a re-grade can return STALE (aged) OR INVALID (arithmetically unusable
    # / clock regression). Here the decision-time monotonic clock (1.0) regressed
    # below the mark's capture monotonic (2.0) → negative cache age → INVALID. The
    # defer code must name that true cause (mark_invalid), not collapse a clock fault
    # into the benign "mark_stale" label.
    scenario = _scenario()
    snapshot = _snapshot()  # mark received_monotonic == 2.0
    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario),
        snapshot,
        _registry(),
        _invalidation_registry(),
        now=snapshot.captured_at,
        monotonic_now=1.0,
        mark_freshness_policy=FreshnessPolicy(5.0, 5.0),
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "mark_invalid"


def test_freshness_gate_requires_all_three_inputs_together() -> None:
    scenario = _scenario()
    with pytest.raises(ValueError, match="together"):
        watch_leg(
            scenario,
            scenario.legs[0],
            _runtime(scenario),
            _snapshot(),
            _registry(),
            _invalidation_registry(),
            now=NOW,
        )


def test_decision_id_includes_arming_revision_for_cas_uniqueness() -> None:
    scenario = _scenario()
    snapshot = _snapshot()
    leg = scenario.legs[0]

    first = _watch(scenario, leg, _runtime(scenario, LegState.ARMED, revision=0), snapshot)
    second = _watch(scenario, leg, _runtime(scenario, LegState.ARMED, revision=1), snapshot)

    assert first.action is WatchAction.INTENT
    assert second.action is WatchAction.INTENT
    assert first.intent.decision_id == f"decision-{scenario.scenario_id}-{leg.leg_id}-1"
    assert second.intent.decision_id == f"decision-{scenario.scenario_id}-{leg.leg_id}-2"
    # A re-armed leg (new revision) must derive a distinct intent_id, not collide a
    # fresh payload digest onto a reused id.
    assert first.intent.intent_id != second.intent.intent_id


def test_watcher_advances_one_event_per_tick_then_emits_one_intent():
    scenario = _scenario()
    snapshot = _snapshot()
    runtime = _runtime(scenario)

    approached = _watch(scenario, scenario.legs[0], runtime, snapshot)
    assert approached.action is WatchAction.EVENT
    assert approached.intent is None
    runtime = reduce_leg(runtime, approached.event)
    assert runtime.state is LegState.APPROACHING

    armed = _watch(scenario, scenario.legs[0], runtime, snapshot)
    runtime = reduce_leg(runtime, armed.event)
    assert runtime.state is LegState.ARMED

    fired = _watch(scenario, scenario.legs[0], runtime, snapshot)
    assert fired.action is WatchAction.INTENT
    assert fired.intent is not None
    assert fired.intent.entry_band == scenario.legs[0].band
    assert fired.intent.frame_id == snapshot.frame_id
    assert fired.intent.cell_key.strategy_id == scenario.strategy_id
    assert fired.intent.cell_key.regime == MarketRegime.TREND.value
    assert fired.intent.cell_key.side is scenario.side
    assert fired.intent.cell_key.style == scenario.style
    runtime = reduce_leg(runtime, fired.event)
    assert runtime.state is LegState.INTENT_EMITTED

    repeat = _watch(scenario, scenario.legs[0], runtime, snapshot)
    assert repeat.action is WatchAction.NOOP
    assert repeat.intent is None


def test_closed_bar_invalidation_beats_trigger_and_emits_no_intent():
    scenario = _scenario()
    runtime = _runtime(scenario, LegState.APPROACHING)
    # F9 (2026-07-26): 이 시나리오의 무효화 경계는 ``anchor.lo - anchor.uncertainty`` 이고, 그
    # ``uncertainty`` 가 생산 관계식((hi-lo)/2)으로 정정되면서 94.75 -> 94.00 으로 내려갔다.
    # 종가 94.0 은 이제 경계 **위**(= 무효화 아님)이므로, 경계를 확실히 넘긴 종가를 넣는다.
    assert scenario.invalidation.boundary == 94.0
    result = _watch(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(mark=93.5, close=93.5),
    )
    assert result.action is WatchAction.EVENT
    assert result.code == "scenario_invalidated"
    assert result.intent is None
    assert reduce_leg(runtime, result.event).state is LegState.INVALIDATED


@pytest.mark.parametrize(
    "state",
    (
        LegState.INTENT_EMITTED,
        LegState.APPROVED,
        LegState.SUBMISSION_PENDING,
        LegState.WORKING,
        LegState.PARTIALLY_FILLED,
        LegState.CANCEL_PENDING,
    ),
)
def test_post_intent_states_still_publish_closed_bar_invalidation(state):
    """The watcher owns setup facts after intent emission; only trigger production stops."""
    scenario = _scenario()
    runtime = _runtime(scenario, state, revision=3)

    result = _watch(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(mark=100.0, close=93.5),
    )

    assert result.action is WatchAction.EVENT
    assert result.code == "scenario_invalidated"
    assert result.intent is None
    assert reduce_leg(runtime, result.event).state is LegState.INVALIDATED


@pytest.mark.parametrize(
    "state",
    (
        LegState.INTENT_EMITTED,
        LegState.APPROVED,
        LegState.SUBMISSION_PENDING,
        LegState.WORKING,
        LegState.PARTIALLY_FILLED,
        LegState.CANCEL_PENDING,
    ),
)
def test_post_intent_states_do_not_reuse_the_trigger_wait_deadline(state):
    scenario = _scenario()
    leg = scenario.legs[0]
    runtime = _runtime(scenario, state, revision=3)
    after_deadline = (leg.trigger.not_before or scenario.created_at) + timedelta(
        seconds=leg.trigger.max_wait_seconds
    )

    result = _watch(
        scenario,
        leg,
        runtime,
        _snapshot(at=after_deadline),
    )

    assert result.action is WatchAction.NOOP
    assert result.code == "leg_not_triggerable"
    assert result.event is None


def test_closed_bar_invalidation_outranks_expiry_at_the_same_tick():
    scenario = _scenario()
    leg = scenario.legs[0]
    runtime = _runtime(scenario, LegState.WAITING, revision=0)
    deadline = (leg.trigger.not_before or scenario.created_at) + timedelta(
        seconds=leg.trigger.max_wait_seconds
    )

    result = _watch(
        scenario,
        leg,
        runtime,
        _snapshot(at=deadline, mark=100.0, close=93.5),
    )

    assert result.action is WatchAction.EVENT
    assert result.code == "scenario_invalidated"
    assert reduce_leg(runtime, result.event).state is LegState.INVALIDATED


def test_intrabar_mark_breach_does_not_override_closed_bar_rule():
    scenario = _scenario()
    runtime = _runtime(scenario, LegState.APPROACHING)
    result = _watch(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(mark=94.0, close=101.5),
    )
    assert result.code != "scenario_invalidated"


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("state", (
    LegState.ARMED, LegState.WORKING, LegState.PARTIALLY_FILLED, LegState.CANCEL_PENDING,
))
def test_post_birth_closed_breach_cannot_be_erased_by_recovery(side, state):
    scenario = replace(_scenario(), side=side)
    boundary = scenario.invalidation.boundary
    sign = 1 if side is Side.LONG else -1
    end = NOW + timedelta(hours=2)
    bad = CandleBar(NOW, NOW + timedelta(hours=1), boundary, boundary + 3,
                    boundary - 3, boundary - sign, 100.0)
    good = CandleBar(bad.close_time, end, boundary, boundary + 3,
                     boundary - 3, boundary + sign, 100.0)
    snapshot = replace(_snapshot(at=end), candles={Timeframe.H1: (bad, good)})
    runtime = _runtime(scenario, state, revision=3)

    result = _watch(scenario, scenario.legs[0], runtime, snapshot)

    assert result.code == "scenario_invalidated"
    assert result.intent is None
    terminal = reduce_leg(runtime, result.event)
    assert terminal.state is LegState.INVALIDATED
    assert _watch(scenario, scenario.legs[0], terminal, snapshot).action is WatchAction.NOOP
    # The manage lane deliberately tolerates a recovered latest close. Entry's
    # terminal event fold must not silently replace that current-state contract.
    from auto_trade.entry.invalidation import closed_boundary_invalidation_evaluator
    assert closed_boundary_invalidation_evaluator(scenario, scenario.legs[0], snapshot) is False


@pytest.mark.parametrize("creation_offset", (0, 30))
def test_closed_breach_at_or_before_birth_cannot_kill_a_new_setup(creation_offset):
    birth = NOW + timedelta(minutes=creation_offset)
    scenario = replace(_scenario(), created_at=birth)
    snapshot = _snapshot(at=NOW, close=93.0)
    snapshot = replace(snapshot, captured_at=birth + timedelta(seconds=20))
    result = _watch(scenario, scenario.legs[0], _runtime(scenario, LegState.WORKING), snapshot)
    assert result.action is WatchAction.NOOP
    assert result.code == "leg_not_triggerable"


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
def test_boundary_equality_is_not_a_post_birth_breach(side):
    scenario = replace(_scenario(), side=side)
    snapshot = _snapshot(close=scenario.invalidation.boundary)
    assert _invalidation_registry().evaluate_since_creation(
        scenario, scenario.legs[0], snapshot
    ) is False


def test_invalidation_birth_bound_is_independent_of_trigger_not_before():
    scenario = _scenario()
    leg = replace(scenario.legs[0], trigger=replace(
        scenario.legs[0].trigger, not_before=NOW + timedelta(minutes=5)
    ))
    scenario = replace(scenario, legs=(leg, *scenario.legs[1:]))
    result = _watch(scenario, leg, _runtime(scenario), _snapshot(close=93.0))
    assert result.code == "scenario_invalidated"


def test_missing_closed_history_still_defers_entry():
    scenario = _scenario()
    snapshot = replace(_snapshot(), candles={})
    result = _watch(scenario, scenario.legs[0], _runtime(scenario), snapshot)
    assert result.code == "invalidation_rule_unavailable"


@pytest.mark.parametrize("history", ("absent", "at_birth"))
@pytest.mark.parametrize("value", (False, True, None))
def test_non_candle_callback_keeps_its_contract_without_post_birth_bars(history, value):
    scenario = _scenario()
    snapshot = _snapshot(at=NOW)
    if history == "absent":
        snapshot = replace(snapshot, candles={})
    calls = []

    def field_predicate(_scenario, _leg, current):
        calls.append(current)
        return value

    registry = InvalidationEvaluatorRegistry({scenario.invalidation.observation_rule: field_predicate})
    if value is None:
        with pytest.raises(TypeError, match="invalidation evaluator must return bool"):
            registry.evaluate_since_creation(scenario, scenario.legs[0], snapshot)
    else:
        assert registry.evaluate_since_creation(scenario, scenario.legs[0], snapshot) is value
    assert calls == [snapshot]


def test_terminal_registry_preserves_multi_bar_predicate_context():
    from auto_trade.entry.invalidation import ClosedBarTerminalEvaluator
    scenario = _scenario()
    before = _snapshot(at=NOW).candles[Timeframe.H1][0]
    after = _snapshot(at=NOW + timedelta(hours=1)).candles[Timeframe.H1][0]
    snapshot = replace(_snapshot(at=after.close_time), candles={Timeframe.H1: (before, after)})
    seen = []

    def needs_context(_scenario, _leg, evidence):
        seen.append(evidence.candles[Timeframe.H1])
        return len(seen[-1]) == 2

    registry = InvalidationEvaluatorRegistry({
        scenario.invalidation.observation_rule: ClosedBarTerminalEvaluator(needs_context)
    })
    assert registry.evaluate_since_creation(scenario, scenario.legs[0], snapshot) is True
    assert seen == [(before, after)]
    assert registry.validation_contract(scenario, scenario.legs[0]) is None


def test_missed_breach_terminal_survives_store_restart(tmp_path):
    from auto_trade.storage.scenario_store import SqliteScenarioStore

    scenario = _scenario()
    leg = scenario.legs[0]
    first = _snapshot(at=NOW + timedelta(hours=1), close=93.0)
    recovered = _snapshot(at=NOW + timedelta(hours=2))
    snapshot = replace(recovered, candles={
        Timeframe.H1: (*first.candles[Timeframe.H1], *recovered.candles[Timeframe.H1])
    })
    path = tmp_path / "terminal.sqlite3"
    store = SqliteScenarioStore(path, knowledge_clock=lambda: snapshot.captured_at)
    try:
        store.write_candidate(scenario)
        original = store.read_leg(scenario.scenario_id, leg.leg_id)
        result = _watch(scenario, leg, original.runtime, snapshot)
        assert result.code == "scenario_invalidated"
        terminal = reduce_leg(original.runtime, result.event)
        assert store.apply_leg_event(
            scenario.scenario_id, leg.leg_id, terminal, expected_revision=original.revision
        )
        assert not store.apply_leg_event(
            scenario.scenario_id, leg.leg_id, terminal, expected_revision=original.revision
        )
    finally:
        store.close()
    restarted = SqliteScenarioStore(path, knowledge_clock=lambda: snapshot.captured_at)
    try:
        restored = restarted.read_leg(scenario.scenario_id, leg.leg_id)
        assert restored.runtime == terminal
        assert _watch(scenario, leg, restored.runtime, recovered).action is WatchAction.NOOP
        assert restarted.read_ready_intents() == ()
    finally:
        restarted.close()


@pytest.mark.parametrize("event_kind", ("boundary_break", "poc_touch", "prebirth_touch"))
def test_terminal_registry_keeps_l2_composite_event_semantics(event_kind):
    from tests.auto_trade.strategies.weapons.test_l2_naked_poc_evaluators import (
        NOW as birth, _candle_snapshot, _m15, _scenario as l2_scenario,
    )
    from auto_trade.strategies.mean_reversion.L2_naked_poc_magnet_scalp.evaluators import (
        INVALIDATION_EVALUATORS as l2_invalidations,
    )

    scenario = l2_scenario(Side.LONG)
    if event_kind == "boundary_break":
        event_bar = _m15(birth, 100.0, 100.5, 98.5, 99.0)
    else:
        start = birth - timedelta(minutes=15) if event_kind == "prebirth_touch" else birth
        event_bar = _m15(start, 101.0, 102.1, 100.9, 101.5)
    clean = _m15(event_bar.close_time, 101.0, 101.5, 100.5, 101.0)
    snapshot = _candle_snapshot((event_bar, clean), clean.close_time)
    registry = InvalidationEvaluatorRegistry(l2_invalidations)
    assert registry.evaluate_since_creation(scenario, scenario.legs[0], snapshot) is (
        event_kind != "prebirth_touch"
    )


def test_unknown_invalidation_observation_rule_raises_loudly():
    """E3b 협소화(2026-08-01): 미등록 rule은 조용한 defer가 아니라 KeyError로 크게 죽는다.

    구계약(defer 'invalidation_rule_unavailable')은 레지스트리 갭을 '시장 조용'으로 위장시켜
    5/8 blueprint가 침묵 사망한 병의 경로였다(quant S2-3). boot 불변식 ⑧이 이 경로를 기동
    시점에 차단하므로, 런타임 도달 = 구성 오류 = loud crash가 정답이다.
    """
    scenario = _scenario()
    scenario = replace(
        scenario,
        invalidation=replace(
            scenario.invalidation,
            observation_rule="unregistered_observation_rule",
        ),
    )
    with pytest.raises(KeyError):
        _watch(
            scenario,
            scenario.legs[0],
            _runtime(scenario),
            _snapshot(mark=94.0, close=94.0),
        )


def test_non_bool_invalidation_result_raises_instead_of_deferring():
    scenario = _scenario()
    invalidations = InvalidationEvaluatorRegistry(
        {
            "closed_bar_beyond_boundary": (
                lambda _scenario, _leg, _snapshot: None
            )
        }
    )

    with pytest.raises(TypeError, match="invalidation evaluator must return bool"):
        watch_leg(
            scenario,
            scenario.legs[0],
            _runtime(scenario),
            _snapshot(),
            _registry(),
            invalidations,
        )


def test_invalidation_evaluator_value_error_still_defers_fail_closed():
    scenario = _scenario()

    def unavailable(_scenario, _leg, _snapshot):
        raise ValueError("invalidation input unavailable")

    invalidations = InvalidationEvaluatorRegistry(
        {"closed_bar_beyond_boundary": unavailable}
    )

    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario),
        _snapshot(),
        _registry(),
        invalidations,
    )

    assert result.action is WatchAction.DEFER
    assert result.code == "invalidation_rule_unavailable"


def test_unusable_data_defers_new_risk():
    """UNUSABLE is the fail-closed boundary: builder.py forces it on any temporal-integrity
    violation, so this single gate is what keeps lookahead out of the entry lane."""
    scenario = _scenario()
    runtime = _runtime(scenario)
    unusable = _watch(
        scenario,
        scenario.legs[0],
        runtime,
        _snapshot(health=DataHealthState.UNUSABLE),
    )
    assert unusable.action is WatchAction.DEFER
    assert unusable.code == "data_unusable"
    assert unusable.event is None


@pytest.mark.parametrize("health", (DataHealthState.PARTIAL, DataHealthState.DEGRADED))
def test_partial_data_still_emits_intent(health):
    """PARTIAL means only that an OPTIONAL field is missing/stale (observe/health.py:111-116).

    The entry decision reads exactly two inputs — the ``mark`` field and candles — and both
    carry their own, stricter gates (mark: VALID + freshness re-grade at watcher; candles:
    watermark truncation). Blocking an armed leg on an unrelated optional field starves the
    intent ledger for no safety gain.
    """
    scenario = _scenario()
    runtime = _runtime(scenario, LegState.ARMED)
    result = _watch(scenario, scenario.legs[0], runtime, _snapshot(health=health))
    assert result.action is WatchAction.INTENT
    assert result.intent is not None


def test_active_overlay_no_longer_blanket_blocks_the_entry_lane():
    """Overlay policy is a STRATEGY declaration owned by 03 detectors and the 04 blueprint
    (scenario/materializer._unsupported_overlays); the entry lane has no blueprint in hand and
    must not re-apply a blanket veto that would silence every declared weapon."""
    scenario = _scenario()
    runtime = _runtime(scenario, LegState.ARMED)
    for overlay in (MarketOverlay.VOL_SHOCK, MarketOverlay.DERIVATIVE_DISLOCATION):
        result = _watch(
            scenario,
            scenario.legs[0],
            runtime,
            _snapshot(overlays=(overlay,)),
        )
        assert result.action is WatchAction.INTENT, overlay
        assert result.code == "entry_intent_emitted"


def test_mark_freshness_gate_survives_the_degraded_relaxation():
    """The relaxation is about OPTIONAL-field health, never about the decision input itself:
    a mark that has aged past its bound still cannot arm new risk."""
    scenario = _scenario()
    snapshot = _snapshot(health=DataHealthState.PARTIAL)
    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario, LegState.ARMED),
        snapshot,
        _registry(),
        _invalidation_registry(),
        now=snapshot.captured_at + timedelta(seconds=600),
        monotonic_now=2.0 + 600.0,
        mark_freshness_policy=FreshnessPolicy(5.0, 5.0),
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "mark_stale"


def test_a_setup_no_longer_dies_of_old_age():
    """대표님 2026-07-22: "수명을 없애 ... 그러고 무효화되면 없애."

    셋업은 시계가 아니라 **가격이 전제를 깰 때** 죽는다. blueprint 가 만든 시나리오는 이제
    ``expires_at is None`` 이라, 아무리 시간이 지나도 그것만으로는 만료되지 않는다.
    (라이브 근거: scenario_expired 5444 vs structural_invalidation 14 — 타이머가 실제 논제
    검증을 388:1 로 앞질러 죽여, 진입 10건이 전부 1차만 하고 2차가 0건이었다.)
    """
    scenario = _scenario()
    assert scenario.expires_at is None


def test_the_leg_still_stops_waiting_for_its_own_trigger():
    """유예 제거가 "영원히 기다린다"가 되면 안 된다 — leg 는 자기 트리거 대기 상한을 유지한다.

    이것은 셋업의 수명(제거됨)과 다른 축이다: "이 셋업은 죽었다"가 아니라 "이 leg 는 트리거를
    기다리는 것을 그만둔다"이다.
    """
    scenario = _scenario()
    runtime = _runtime(scenario)
    leg = scenario.legs[0]
    past_wait = scenario.created_at + timedelta(
        seconds=leg.trigger.max_wait_seconds + 1
    )

    result = _watch(scenario, leg, runtime, _snapshot(at=past_wait))

    assert result.code == "scenario_expired"
    assert reduce_leg(runtime, result.event).state is LegState.EXPIRED


def test_trigger_evaluation_skips_only_while_snapshot_precedes_not_before():
    scenario = _scenario()
    not_before = scenario.created_at + timedelta(minutes=5)
    leg = replace(
        scenario.legs[0],
        trigger=replace(scenario.legs[0].trigger, not_before=not_before),
    )
    # Keep any planned ADD rung (A_pullback now ladders) so the allocation-role invariant holds;
    # only leg1's not_before is under test here.
    scenario = replace(scenario, legs=(leg, *scenario.legs[1:]))

    before = _watch(
        scenario,
        leg,
        _runtime(scenario),
        _snapshot(at=not_before - timedelta(seconds=1)),
    )

    assert before.action is WatchAction.DEFER
    assert before.code == "trigger_not_before_pending"

    exact = _watch(
        scenario,
        leg,
        _runtime(scenario),
        _snapshot(at=not_before),
    )
    assert exact.code != "trigger_not_before_pending"


def _reclaim_snapshot(*, close_time, band_high):
    """One cadence-valid closed H1 reclaim bar (low grazes, close reclaims ``band_high``) closing at
    ``close_time``; watermark == close_time and mark VALID so the only thing gating the bar is the
    trigger's ``not_before`` boundary."""
    observed = Observed(
        band_high + 0.5,
        FieldMeta(
            source="binance_futures_public",
            event_time=close_time,
            received_time=close_time,
            received_monotonic=2.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    candle = CandleBar(
        open_time=close_time - timedelta(hours=1),
        close_time=close_time,
        open=band_high - 1.0,
        high=band_high + 1.0,
        low=band_high - 2.0,
        close=band_high + 0.5,
        volume=100.0,
    )
    return SymbolSnapshot(
        frame_id=f"reclaim-{close_time.isoformat()}",
        symbol="BTCUSDT",
        captured_at=close_time,
        coherent_watermark=close_time,
        fields={"mark": observed},
        candles={Timeframe.H1: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("trend",), NOW, 1
        ),
    )


def test_a_pullback_trigger_ignores_reclaim_bars_closed_before_the_scenario_boundary() -> None:
    # F7: the pullback leg trigger pins ``not_before`` to the detection boundary and is wired to the
    # new-closed-reclaim evaluator, so a reclaim bar that had ALREADY closed when the scenario was
    # detected can never (re)fire the entry — only a genuinely new closed reclaim confirms. (Before
    # the fix the leg used ``touch_reclaim_evaluator`` with no ``not_before`` and fired on that stale
    # bar.)
    from auto_trade.entry.trigger import new_closed_reclaim_evaluator
    from auto_trade.strategies.trend_resume.A_pullback_swing.evaluators import TRIGGER_EVALUATORS
    from tests.auto_trade.setup.test_materializer import _opinion

    scenario = _scenario()
    leg = scenario.legs[0]
    boundary = max(detection.observed_at for detection in _opinion().detections)

    # contract: not_before is the detection boundary and the evaluator is the new-closed one.
    assert leg.trigger.not_before == boundary
    assert (
        TRIGGER_EVALUATORS[("touch_anchor", "close_reclaims_anchor")]
        is new_closed_reclaim_evaluator
    )

    registry = TriggerEvaluatorRegistry(dict(TRIGGER_EVALUATORS))
    band_high = leg.band.high

    # a reclaim bar that closed AT the boundary (already history when detected) must not confirm.
    pre = _reclaim_snapshot(close_time=boundary, band_high=band_high)
    assert registry.evaluate(leg, scenario.side, pre).confirmed is False

    # a NEW reclaim bar that closed strictly after the boundary confirms.
    post = _reclaim_snapshot(close_time=boundary + timedelta(hours=1), band_high=band_high)
    assert registry.evaluate(leg, scenario.side, post).confirmed is True


def test_each_evaluator_declares_where_its_confirmation_places_the_market() -> None:
    """확정 위치는 트리거가 선언한다 — 진입 레인의 집행시점 영역 재확인이 소비하는 계약.

    closed-reclaim 계열은 "닫힌 봉 종가가 밴드 **밖**"일 때만 확정하므로 확정과 inside-band 가
    구조적으로 상호배타다. mark-inside-band 계열은 그 반대다. 두 계열을 하나의 술어로 보면
    reclaim 확정이 전부 BAND_DRIFTED 로 묶인다(라이브 진입 차단) — 그 혼동의 재발 방지 잠금."""
    from auto_trade.entry.trigger import (
        mark_inside_band_evaluator,
        new_closed_reclaim_evaluator,
    )
    from tests.auto_trade.setup.test_materializer import _opinion

    scenario = _scenario()
    leg = scenario.legs[0]
    boundary = max(detection.observed_at for detection in _opinion().detections)
    band_high = leg.band.high

    reclaimed = new_closed_reclaim_evaluator(
        leg,
        scenario.side,
        _reclaim_snapshot(close_time=boundary + timedelta(hours=1), band_high=band_high),
    )
    assert reclaimed.confirmed is True
    assert reclaimed.confirmed_beyond_band is True

    # 확정하지 않은 같은 evaluator 는 위치를 선언하지 않는다(보수 기본값).
    pending = new_closed_reclaim_evaluator(
        leg, scenario.side, _reclaim_snapshot(close_time=boundary, band_high=band_high)
    )
    assert pending.confirmed is False
    assert pending.confirmed_beyond_band is False

    # mark-inside-band 확정 = 밴드 안이 곧 확정이라 beyond 아님(밴드 [99,101], mark 100.5).
    inside = mark_inside_band_evaluator(leg, scenario.side, _snapshot())
    assert inside.confirmed is True
    assert inside.confirmed_beyond_band is False


def test_a_beyond_band_placement_cannot_be_declared_without_a_confirmation() -> None:
    """위치 선언은 확정의 속성이다 — 미확정 assessment 에 실리면 fail-closed 로 거부."""
    with pytest.raises(ValueError, match="beyond-band placement"):
        TriggerAssessment(
            approached=True,
            confirmed=False,
            evidence_refs=(),
            facts={},
            confirmed_beyond_band=True,
        )


# ── S2a quarter-boundary cooloff (:00/:15/:30/:45 직후 진입 지연 — skip 아님) ──


def _watch_at(now, *, state=LegState.ARMED, cooloff=None):
    scenario = _scenario()
    snapshot = _snapshot(at=now)
    kwargs = dict(
        now=now,
        monotonic_now=2.0,
        mark_freshness_policy=FreshnessPolicy(5.0, 5.0),
    )
    if cooloff is not None:
        kwargs["quarter_cooloff_seconds"] = cooloff
    return watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario, state),
        snapshot,
        _registry(),
        _invalidation_registry(),
        **kwargs,
    )


def test_quarter_boundary_cooloff_defers_the_confirmed_emission_inside_the_window() -> None:
    # 3s past the 12:00 boundary: the ARMED leg's confirmed emission is DEFERRED with its own
    # code — the leg stays ARMED (no event, no state write) and the next 5s watch tick retries,
    # so the entry is delayed past the congestion window, never lost.
    result = _watch_at(datetime(2026, 7, 16, 12, 0, 3, tzinfo=timezone.utc))
    assert result.action is WatchAction.DEFER
    assert result.code == "quarter_boundary_cooloff"
    assert result.event is None and result.intent is None


def test_quarter_boundary_cooloff_lets_the_emission_through_past_the_window() -> None:
    # 12s past the boundary (> default 10s): the same ARMED leg emits normally.
    result = _watch_at(datetime(2026, 7, 16, 12, 0, 12, tzinfo=timezone.utc))
    assert result.action is WatchAction.INTENT


@pytest.mark.parametrize("minute", (0, 15, 30, 45))
def test_quarter_boundary_cooloff_covers_all_four_quarter_boundaries(minute: int) -> None:
    result = _watch_at(datetime(2026, 7, 16, 12, minute, 4, tzinfo=timezone.utc))
    assert result.action is WatchAction.DEFER
    assert result.code == "quarter_boundary_cooloff"


def test_quarter_boundary_cooloff_only_gates_the_emission_not_the_walk() -> None:
    # EVENT transitions (WAITING->APPROACHING 등) are risk-neutral state walks — the cooloff
    # gates only the risk-increasing INTENT emission.
    result = _watch_at(
        datetime(2026, 7, 16, 12, 0, 3, tzinfo=timezone.utc), state=LegState.WAITING
    )
    assert result.action is WatchAction.EVENT


def test_quarter_boundary_cooloff_dial_widens_the_window() -> None:
    # 12s past the boundary clears the default 10s window but not a widened 30s one.
    result = _watch_at(
        datetime(2026, 7, 16, 12, 0, 12, tzinfo=timezone.utc), cooloff=30.0
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "quarter_boundary_cooloff"


def test_quarter_boundary_cooloff_zero_is_the_bar_aligned_disable_seam() -> None:
    # 0.0 is the DELIBERATE explicit-disable seam for a direct-construction caller; the operator
    # dial cannot express it (bounds lower-exclusive), so it is reachable only from code.
    # NOTE (2026-09-08): replay USED to inject it — a bar-aligned decision clock sits ON the
    # boundary by construction (VirtualClock advances to bar_close+1ms), so the gate deferred
    # every quarter-aligned step. That injection is GONE: replay now runs the live cooloff and
    # makes the cooloff EXPIRY a time coordinate instead (``replay/driver._deadline_coordinates``),
    # because disabling the gate scored a different system than the live one. No production or
    # replay caller passes 0.0 today; this test keeps the seam's semantics honest for the
    # direct-construction path.
    on_boundary = datetime(2026, 7, 16, 12, 0, 0, 1000, tzinfo=timezone.utc)
    deferred = _watch_at(on_boundary)
    assert deferred.action is WatchAction.DEFER
    assert deferred.code == "quarter_boundary_cooloff"
    disabled = _watch_at(on_boundary, cooloff=0.0)
    assert disabled.action is WatchAction.INTENT


def test_quarter_boundary_cooloff_measures_the_quarter_grid_in_utc() -> None:
    # +05:45 (Nepal) is NOT a multiple of 15 minutes — a naive ``now.minute % 15`` on the local
    # zone would sit on a different grid than the venue's UTC-aligned klines. 12:00:03 UTC
    # rendered as 17:45:03+05:45 must still defer.
    from datetime import timezone as _tz

    nepal = _tz(timedelta(hours=5, minutes=45))
    result = _watch_at(
        datetime(2026, 7, 16, 17, 45, 3, tzinfo=nepal)  # == 12:00:03 UTC
    )
    assert result.action is WatchAction.DEFER
    assert result.code == "quarter_boundary_cooloff"


@pytest.mark.parametrize("bad", (float("nan"), float("inf"), -1.0))
def test_quarter_boundary_cooloff_rejects_non_finite_or_negative_windows(bad: float) -> None:
    with pytest.raises(ValueError, match="quarter_cooloff_seconds"):
        _watch_at(datetime(2026, 7, 16, 12, 0, 3, tzinfo=timezone.utc), cooloff=bad)


def test_expiry_beats_the_quarter_cooloff_no_zombie_defer_past_deadline() -> None:
    # 상호작용 판정(2026-08-04 codex REFUTE = 의도): deadline(=trigger_reference+max_wait,
    # 픽스처 12:00+18000s=17:00)이 지난 레그는 쿨오프 창 안(17:00:03)에서도 DEFER 좀비가 되지
    # 않고 만료 EVENT 로 죽는다 — 마감 이동/연장 없음(리플레이 결정론 보존).
    at = datetime(2026, 7, 16, 17, 0, 3, tzinfo=timezone.utc)
    scenario = _scenario()
    snapshot = _snapshot(at=at)
    result = watch_leg(
        scenario,
        scenario.legs[0],
        _runtime(scenario, LegState.ARMED),
        snapshot,
        _registry(),
        _invalidation_registry(),
        now=at,
        monotonic_now=2.0,
        mark_freshness_policy=FreshnessPolicy(5.0, 5.0),
    )
    assert result.action is WatchAction.EVENT
    assert result.code == "scenario_expired"


@pytest.mark.parametrize("offset", (0, 30))
def test_validation_cursor_starts_with_bar_that_closes_after_birth(offset):
    scenario = replace(_scenario(), created_at=NOW + timedelta(minutes=offset))
    before = _snapshot(at=NOW, close=93.0).candles[Timeframe.H1][0]
    after = _snapshot(at=NOW + timedelta(hours=1), close=93.0).candles[Timeframe.H1][0]
    snapshot = _snapshot(at=after.close_time)
    registry = _invalidation_registry()
    result = registry.validate_closed_history(
        scenario, scenario.legs[0], snapshot, bars=(before, after), cursor=None,
        available_at=snapshot.captured_at,
    )
    assert result.invalidated_at == after.close_time
    assert result.cursor.evaluated_through == NOW


def test_durable_validation_does_not_certify_past_an_omitted_bar():
    scenario = _scenario()
    first = _snapshot(at=NOW + timedelta(hours=1)).candles[Timeframe.H1][0]
    last = _snapshot(at=NOW + timedelta(hours=3)).candles[Timeframe.H1][0]
    snapshot = _snapshot(at=last.close_time)
    result = _invalidation_registry().validate_closed_history(
        scenario, scenario.legs[0], snapshot, bars=(first, last), cursor=None,
        available_at=snapshot.captured_at,
    )
    assert result.invalidated_at is None
    assert result.cursor.evaluated_through == first.close_time
    assert result.missing_range == (first.close_time, last.open_time)


def test_validation_contract_change_cannot_skip_an_old_breach():
    scenario = _scenario()
    registry = _invalidation_registry()
    first = _snapshot(at=NOW + timedelta(hours=1)).candles[Timeframe.H1][0]
    last = _snapshot(at=NOW + timedelta(hours=2)).candles[Timeframe.H1][0]
    snapshot = _snapshot(at=last.close_time)
    original = registry.validate_closed_history(
        scenario, scenario.legs[0], snapshot, bars=(first, last), cursor=None,
        available_at=snapshot.captured_at,
    )
    revised = replace(scenario, invalidation=replace(scenario.invalidation, boundary=102.0))
    result = registry.validate_closed_history(
        revised, revised.legs[0], snapshot, bars=(first, last), cursor=original.cursor,
        available_at=snapshot.captured_at,
    )
    assert result.cursor.contract_digest != original.cursor.contract_digest
    assert result.invalidated_at == first.close_time


def test_validation_rejects_a_frame_older_than_its_durable_proof():
    scenario = _scenario()
    registry = _invalidation_registry()
    snapshot = _snapshot(at=NOW + timedelta(hours=1))
    proof = registry.validate_closed_history(
        scenario, scenario.legs[0], snapshot, bars=snapshot.candles[Timeframe.H1], cursor=None,
        available_at=snapshot.captured_at + timedelta(seconds=1),
    ).cursor
    with pytest.raises(ValueError, match="availability cannot move backwards"):
        registry.validate_closed_history(
            scenario, scenario.legs[0], snapshot, bars=(), cursor=proof,
            available_at=snapshot.captured_at,
        )
