"""I-3b scenario watch tick: store-backed leg advancement with mandatory freshness.

The tick reads active (non-expired) scenarios from the store, evaluates each leg via
``watch_leg`` with the freshness triple ALWAYS injected (no un-injected path), and
reflects the verdict: NOOP/DEFER leave the row untouched, EVENT/INTENT reduce+CAS-write
the leg runtime, and INTENT additionally returns the emitted intent (no prepare/06/07 —
that is the I-3c order lane). Expired scenarios are reaped (row deletion).
"""

from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.app.opportunity_gate import AdmissionReport, AdmitAllGate
from auto_trade.app.loops.watch_loop import WatchTickReport, run_scenario_watch_tick
from auto_trade.entry.invalidation import (
    InvalidationEvaluatorRegistry,
    closed_boundary_invalidation_evaluator,
)
from auto_trade.entry.lifecycle import LegState
from auto_trade.storage.scenario_store import SqliteScenarioStore, WRITE_SUPERSEDED
from auto_trade.market_data.quality import FreshnessPolicy

from tests.auto_trade.entry.test_watcher import (
    _invalidation_registry,
    _registry,
    _scenario as _original_scenario,
    _snapshot as _original_snapshot,
)


POLICY = FreshnessPolicy(5.0, 5.0)


def _scenario():
    # The store-backed watcher now proves a real UTC candle grid. Birth just
    # before noon makes the noon close post-birth; the original trigger deadline
    # still starts at noon, independently of the invalidation birth boundary.
    base = _original_scenario()
    return replace(base, created_at=base.created_at - timedelta(minutes=1), legs=tuple(
        replace(leg, trigger=replace(leg.trigger, not_before=base.created_at)) for leg in base.legs
    ))


def _snapshot(**kwargs):
    from auto_trade.market_data.models import Timeframe
    snapshot = _original_snapshot(**kwargs)
    end = snapshot.captured_at.replace(minute=0, second=0, microsecond=0)
    candle = replace(snapshot.candles[Timeframe.H1][0], open_time=end - timedelta(hours=1), close_time=end)
    return replace(snapshot, candles={Timeframe.H1: (candle,)})


def _store(tmp_path) -> SqliteScenarioStore:
    return SqliteScenarioStore(tmp_path / "scenarios.db")


def _tick(store, snapshots, **overrides):
    kwargs = dict(
        now=None, monotonic_now=2.0, mark_freshness_policy=POLICY,
        opportunity_gate=AdmitAllGate(),
    )
    kwargs.update(overrides)
    return run_scenario_watch_tick(
        store,
        snapshots,
        _registry(),
        _invalidation_registry(),
        **kwargs,
    )


# ── freshness triple is mandatory (no un-injected path — I-3a ownership) ──


def test_freshness_triple_params_are_required_keyword_only() -> None:
    params = inspect.signature(run_scenario_watch_tick).parameters
    for name in ("now", "monotonic_now", "mark_freshness_policy", "opportunity_gate"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY
        assert params[name].default is inspect.Parameter.empty


def test_missing_freshness_policy_raises_instead_of_watching(tmp_path) -> None:
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    with pytest.raises(ValueError, match="freshness"):
        run_scenario_watch_tick(
            store,
            {scenario.symbol: snapshot},
            _registry(),
            _invalidation_registry(),
            now=snapshot.captured_at,
            monotonic_now=2.0,
            mark_freshness_policy=None,
            opportunity_gate=AdmitAllGate(),
        )


def test_tick_defers_a_stale_mark_because_freshness_is_injected(tmp_path) -> None:
    # The mark was VALID at capture; evaluating it against a later decision clock (still
    # inside the scenario TTL) must re-grade it STALE and DEFER — proving the tick fed the
    # freshness triple into watch_leg rather than bypassing the gate.
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    stale_now = snapshot.captured_at + timedelta(minutes=2)  # < expires (12:05), > 5s bound

    report = _tick(store, {scenario.symbol: snapshot}, now=stale_now)

    assert report.deferred == 1
    assert report.events_applied == 0
    assert report.intents == ()
    # The watcher's own DEFER is reported per leg too (stage=watch) — the census that lets the
    # daily report tell "stale mark" from "held at the gate" from "no setup".
    assert [(item.stage, item.code) for item in report.leg_dispositions] == [("watch", "mark_stale")]
    assert report.leg_dispositions[0].scenario_id == scenario.scenario_id
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.WAITING
    assert leg.runtime.revision == 0


# ── EVENT reflection: reduce -> CAS write -> re-query consistency ──


def test_tick_advances_waiting_leg_and_persists_event(tmp_path) -> None:
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()

    report = _tick(store, {scenario.symbol: snapshot}, now=snapshot.captured_at)

    assert isinstance(report, WatchTickReport)
    assert report.events_applied == 1
    assert report.intents == ()
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.APPROACHING
    assert leg.runtime.revision == 1


def test_add_role_leg_is_never_armed_by_the_entry_watch(tmp_path) -> None:
    # 대표님 2026-07-21: an ADD-role rung is an 08-managed second entry, NEVER a 05 entry. The entry
    # watch must skip it so it can never emit an EntryIntent / open a phantom isolated position — it
    # stays LegState.WAITING for the manage tick (_planned_add_leg) to surface. A_pullback now ladders.
    from auto_trade.setup.models import LegRole

    store = _store(tmp_path)
    scenario = _scenario()
    add_legs = [leg for leg in scenario.legs if leg.role is LegRole.ADD]
    assert add_legs, "fixture must carry a planned ADD rung for this guard to be meaningful"
    store.write_candidate(scenario)
    snapshot = _snapshot()

    # Walk the tick three times: enough to drive LEG1 WAITING->APPROACHING->ARMED->INTENT_EMITTED.
    for _ in range(3):
        report = _tick(store, {scenario.symbol: snapshot}, now=snapshot.captured_at)
        # Only ONE leg is ever evaluated/advanced per tick — the ADD leg is skipped before evaluation.
        assert report.events_applied == 1

    add_leg = store.read_leg(scenario.scenario_id, add_legs[0].leg_id)
    assert add_leg.runtime.state is LegState.WAITING  # never armed, never an entry
    assert add_leg.runtime.revision == 0


def test_tick_walks_leg_to_intent_and_returns_emission(tmp_path) -> None:
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    snapshots = {scenario.symbol: snapshot}
    kw = dict(now=snapshot.captured_at)

    first = _tick(store, snapshots, **kw)  # WAITING -> APPROACHING
    assert first.events_applied == 1 and first.intents == ()
    second = _tick(store, snapshots, **kw)  # APPROACHING -> ARMED
    assert second.events_applied == 1 and second.intents == ()
    third = _tick(store, snapshots, **kw)  # ARMED -> INTENT_EMITTED (+ emit)

    assert len(third.intents) == 1
    intent = third.intents[0]
    assert intent.scenario_id == scenario.scenario_id
    assert intent.leg_id == scenario.legs[0].leg_id
    assert intent.cell_key.strategy_id == scenario.strategy_id
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.INTENT_EMITTED


def test_tick_persists_post_intent_closed_bar_invalidation_without_reemitting(tmp_path):
    """Real watch producer stores the terminal fact after handoff; it emits no second intent."""
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    live = _snapshot()
    snapshots = {scenario.symbol: live}
    for _ in range(3):
        _tick(store, snapshots, now=live.captured_at)
    ready_before = store.read_ready_intents()
    assert len(ready_before) == 1

    invalidating = _snapshot(
        at=live.captured_at + timedelta(hours=1),
        mark=100.0,
        close=93.5,
    )
    report = _tick(
        store,
        {scenario.symbol: invalidating},
        now=invalidating.captured_at,
    )

    assert report.events_applied == 1
    assert report.intents == ()
    stored = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert stored.runtime.state is LegState.INVALIDATED
    # Watch owns the setup fact; the order lane atomically consumes the already-emitted intent.
    assert store.read_ready_intents() == ready_before

    replay = _tick(
        store,
        {scenario.symbol: invalidating},
        now=invalidating.captured_at,
    )
    assert replay.events_applied == 0
    assert replay.intents == ()


def test_legacy_l4_trigger_key_survives_store_restart_and_production_registry(tmp_path):
    """Pre-rename durable scenarios resolve through the production weapon assembly alias."""
    from auto_trade.app.composition import assemble_weapons
    from auto_trade.strategies.mean_reversion.L4_scalp3m_mr_scalp.evaluators import (
        LEGACY_MARK_WINDOW_TRIGGER_KEY,
    )

    store = _store(tmp_path)
    scenario = _scenario()
    legacy_leg = replace(
        scenario.legs[0],
        trigger=replace(
            scenario.legs[0].trigger,
            event=LEGACY_MARK_WINDOW_TRIGGER_KEY[0],
            confirmation=LEGACY_MARK_WINDOW_TRIGGER_KEY[1],
        ),
    )
    legacy = replace(scenario, legs=(legacy_leg,) + scenario.legs[1:])
    store.write_candidate(legacy)

    restarted = SqliteScenarioStore(tmp_path / "scenarios.db")
    assembly = assemble_weapons()
    snapshot = _snapshot()
    report = run_scenario_watch_tick(
        restarted,
        {legacy.symbol: snapshot},
        assembly.trigger_evaluator_registry,
        assembly.invalidation_evaluator_registry,
        now=snapshot.captured_at,
        monotonic_now=2.0,
        mark_freshness_policy=POLICY,
        opportunity_gate=AdmitAllGate(),
    )

    assert report.events_applied == 1
    stored = restarted.read_leg(legacy.scenario_id, legacy_leg.leg_id)
    assert stored.runtime.state is LegState.APPROACHING


def test_tick_skips_scenarios_without_a_snapshot(tmp_path) -> None:
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)

    report = _tick(store, {}, now=scenario.created_at + timedelta(minutes=2))

    assert report.legs_evaluated == 0
    assert report.missing_snapshot == 1
    assert report.intents == ()


# ── per-leg isolation + reverse-snapshot guard (grok S1 / quant #2) ──


def test_reverse_snapshot_defers_instead_of_regressing_and_tick_survives(tmp_path) -> None:
    # grok reproduction: a late tick advances a leg (last_occurred_at moves forward), then
    # an EARLIER snapshot arrives. Without the guard the out-of-order snapshot would drive
    # reduce_leg past its "event time cannot regress" check and raise; the guard must DEFER
    # that leg instead so the tick survives — while a still-fresh leg advances normally.
    store = _store(tmp_path)
    advanced = _scenario()
    store.write_candidate(advanced)

    late = _snapshot()  # captured_at = 12:02 (default)
    first = _tick(store, {advanced.symbol: late}, now=late.captured_at)
    assert first.events_applied == 1
    adv_leg = store.read_leg(advanced.scenario_id, advanced.legs[0].leg_id)
    assert adv_leg.runtime.state is LegState.APPROACHING
    assert adv_leg.runtime.last_occurred_at == late.captured_at

    # A second scenario added after the first advanced, so it is still WAITING.
    # 04-6 dedup: 공존 전제라 setup 키 분리(같은 키면 진행 보존 규칙이 fresh 를 skip 한다)
    fresh = replace(advanced, scenario_id="scenario-fresh-000000", strategy_id="strat:fresh")
    store.write_candidate(fresh)

    early_at = advanced.created_at + timedelta(minutes=1)  # 12:01: after created, before 12:02
    early = _snapshot(at=early_at)
    report = _tick(store, {advanced.symbol: early}, now=early_at)

    # Tick survived with NO leg_error (the guard deferred cleanly rather than letting
    # reduce_leg raise into the per-leg net): advanced leg deferred, fresh leg advanced.
    assert report.leg_errors == ()
    assert report.deferred == 1
    assert report.events_applied == 1
    assert report.active_scenarios == 2
    adv_after = store.read_leg(advanced.scenario_id, advanced.legs[0].leg_id)
    assert adv_after.runtime.state is LegState.APPROACHING  # unchanged (deferred, not regressed)
    assert adv_after.runtime.revision == 1
    fresh_after = store.read_leg("scenario-fresh-000000", fresh.legs[0].leg_id)
    assert fresh_after.runtime.state is LegState.APPROACHING  # advanced WAITING -> APPROACHING


def test_tick_isolates_a_raising_leg_and_continues_the_others(tmp_path) -> None:
    # A leg whose evaluation raises an unexpected exception (not the KeyError/ValueError
    # watch_leg itself catches) must be surfaced in leg_errors and skipped — the tick and
    # every other leg keep going (fail-closed per-leg isolation, mirrors scan's per-weapon).
    store = _store(tmp_path)
    good = _scenario()
    boom = replace(
        good,
        scenario_id="scenario-boom-0000000",
        strategy_id="strat:boom",  # 04-6 dedup: 공존 전제 setup 키 분리
        invalidation=replace(good.invalidation, observation_rule="boom_rule"),
    )
    store.write_candidate(good)
    store.write_candidate(boom)

    def _explode(_scenario, _leg, _snapshot):
        raise RuntimeError("evaluator blew up")

    invalidations = InvalidationEvaluatorRegistry(
        {
            "closed_bar_beyond_boundary": closed_boundary_invalidation_evaluator,
            "boom_rule": _explode,
        }
    )
    snapshot = _snapshot()
    report = run_scenario_watch_tick(
        store,
        {good.symbol: snapshot},
        _registry(),
        invalidations,
        now=snapshot.captured_at,
        monotonic_now=2.0,
        mark_freshness_policy=POLICY,
        opportunity_gate=AdmitAllGate(),
    )

    assert len(report.leg_errors) == 1
    assert report.leg_errors[0][0] == "scenario-boom-0000000"
    assert report.leg_errors[0][1] == boom.legs[0].leg_id
    assert "RuntimeError" in report.leg_errors[0][2]
    # The healthy scenario still advanced despite the sibling raising.
    assert report.events_applied == 1
    assert store.read_leg(good.scenario_id, good.legs[0].leg_id).runtime.state is (
        LegState.APPROACHING
    )
    # The failing leg was left untouched (skipped, not half-written).
    assert store.read_leg("scenario-boom-0000000", boom.legs[0].leg_id).runtime.state is (
        LegState.WAITING
    )


# ── TTL reaper wired into the tick ──


def test_the_clock_alone_never_reaps_a_live_setup(tmp_path) -> None:
    """대표님 2026-07-22: "수명을 없애 ... 그러고 무효화되면 없애."

    blueprint 가 만든 시나리오는 ``expires_at is None`` 이므로, 시간이 아무리 흘러도 시계만으로는
    청소되지 않는다. 셋업을 죽이는 것은 가격이 invalidation 경계를 깨는 것뿐이다.
    """
    store = _store(tmp_path)
    scenario = _scenario()
    assert scenario.expires_at is None
    store.write_candidate(scenario)

    far_future = scenario.created_at + timedelta(days=30)
    report = _tick(store, {}, now=far_future)

    assert report.reaped == 0
    assert [
        item.candidate.scenario_id for item in store.active_scenarios(far_future)
    ] == [scenario.scenario_id]


def test_a_setup_with_an_explicit_expiry_is_still_reaped(tmp_path) -> None:
    """수명 필드 자체는 남아 있다 — 명시적으로 넣은 만료는 여전히 청소된다(회귀 가드)."""
    store = _store(tmp_path)
    base = _scenario()
    scenario = replace(base, expires_at=base.created_at + timedelta(minutes=30))
    store.write_candidate(scenario)

    past = scenario.expires_at + timedelta(minutes=1)
    report = _tick(store, {}, now=past)

    assert report.reaped == 1
    assert store.active_scenarios(past) == ()


# ── S2a quarter-boundary cooloff: tick-level dial threading ──


def test_tick_threads_the_quarter_cooloff_dial_into_watch_leg(tmp_path) -> None:
    # Walk the leg to ARMED at 3s past the 12:00 boundary (EVENT transitions are not gated),
    # then prove the emission is deferred under the default window and emitted when the dial
    # is explicitly narrowed — i.e. run_scenario_watch_tick actually threads the dial.
    from datetime import datetime, timezone

    boundary_now = datetime(2026, 7, 16, 12, 0, 3, tzinfo=timezone.utc)
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot(at=boundary_now)
    snapshots = {scenario.symbol: snapshot}

    first = _tick(store, snapshots, now=boundary_now)  # WAITING -> APPROACHING
    second = _tick(store, snapshots, now=boundary_now)  # APPROACHING -> ARMED
    assert first.events_applied == 1 and second.events_applied == 1

    held = _tick(store, snapshots, now=boundary_now)  # ARMED, inside default 10s window
    assert held.deferred >= 1
    assert held.intents == ()
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.ARMED  # not lost, not expired — just delayed

    released = _tick(
        store, snapshots, now=boundary_now, quarter_cooloff_seconds=2.0
    )  # dial narrowed below 3s -> the same tick coordinates now emit
    assert len(released.intents) == 1


# ── 04-6 Phase 2: two-phase watch + opportunity gate (2026-08-05) ──


class _DeferAllGate:
    """Arbitration stub that admits nothing — every pending intent is held."""

    def __init__(self) -> None:
        self.batches: list[tuple] = []

    def admit(self, pending, *, now):
        del now
        self.batches.append(tuple(item.key for item in pending))
        return AdmissionReport(
            admitted=frozenset(),
            deferred={item.key: "arbiter_deferred" for item in pending},
        )


class _BoomGate:
    def admit(self, pending, *, now):
        raise RuntimeError("gate blew up")


@pytest.mark.parametrize("advance_ticks", [1, 2])
def test_declared_entry_withdrawal_retires_preintent_and_allows_new_episode(tmp_path, advance_ticks):
    scenario = _scenario()
    snapshot = _snapshot()
    store = SqliteScenarioStore(tmp_path / "scenarios.db", knowledge_clock=lambda: snapshot.captured_at)
    store.write_candidate(scenario)
    snapshots = {scenario.symbol: snapshot}
    for _ in range(advance_ticks):
        assert _tick(store, snapshots, now=snapshot.captured_at).events_applied == 1
    revised = replace(scenario, scenario_id="revised-entry-episode",
                      created_at=snapshot.captured_at, blueprint_version=scenario.blueprint_version + 1)
    assert store.write_candidate(revised) == "skipped_progress"

    report = _tick(store, snapshots, now=snapshot.captured_at)

    assert report.intents == () and report.leg_errors == ()
    assert report.events_applied == 1
    assert [(d.stage, d.code) for d in report.leg_dispositions] == [("event", "intent_semantic_stale")]
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).runtime.state is LegState.RISK_DENIED
    assert store.read_ready_intents() == ()
    repeat = _tick(store, snapshots, now=snapshot.captured_at)
    assert repeat.intents == () and repeat.events_applied == 0
    assert store.write_candidate(revised) == WRITE_SUPERSEDED
    renewed = _tick(store, snapshots, now=snapshot.captured_at)
    assert renewed.events_applied == 1 and renewed.leg_errors == ()
    assert store.read_leg(revised.scenario_id, revised.legs[0].leg_id).runtime.state is LegState.APPROACHING


def test_declaration_change_during_arbitration_cannot_commit_old_intent(tmp_path):
    scenario = _scenario()
    snapshot = _snapshot()
    store = SqliteScenarioStore(tmp_path / "scenarios.db", knowledge_clock=lambda: snapshot.captured_at)
    store.write_candidate(scenario)
    snapshots = {scenario.symbol: snapshot}
    for _ in range(2):
        assert _tick(store, snapshots, now=snapshot.captured_at).events_applied == 1
    armed = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    calls = []

    class ReviseDuringAdmission:
        def admit(self, pending, *, now):
            assert len(pending) == 1
            calls.append(now)
            revised = replace(scenario, scenario_id="arbitration-declaration-change",
                              created_at=now, blueprint_version=scenario.blueprint_version + 1)
            assert store.write_candidate(revised) == "skipped_progress"
            return AdmitAllGate().admit(pending, now=now)

    report = _tick(store, snapshots, now=snapshot.captured_at, opportunity_gate=ReviseDuringAdmission())
    assert calls == [snapshot.captured_at]
    assert report.intents == () and report.events_conflicted == 1 and report.leg_errors == ()
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id) == armed
    assert store.read_ready_intents() == ()
    retired = _tick(store, snapshots, now=snapshot.captured_at)
    assert retired.events_applied == 1 and retired.intents == () and retired.leg_errors == ()
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).runtime.state is LegState.RISK_DENIED


def test_watch_requires_an_opportunity_gate(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="opportunity gate"):
        _tick(store, {}, now=_snapshot().captured_at, opportunity_gate=None)


def test_gate_deferred_intent_leaves_the_leg_re_evaluable(tmp_path) -> None:
    """A held INTENT publishes nothing, mutates nothing, and re-fires next tick."""
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    snapshots = {scenario.symbol: snapshot}
    kw = dict(now=snapshot.captured_at)

    _tick(store, snapshots, **kw)  # WAITING -> APPROACHING
    _tick(store, snapshots, **kw)  # APPROACHING -> ARMED
    armed = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert armed.runtime.state is LegState.ARMED

    gate = _DeferAllGate()
    held = _tick(store, snapshots, **kw, opportunity_gate=gate)
    assert held.intents == ()
    assert held.deferred == 1
    assert held.defer_codes.get("arbiter_deferred") == 1
    # 2026-09-06: the held verdict is reported per LEG (stage=gate) so the tick owner can
    # persist WHICH candidate the gate held — defer_codes alone could not say (E-5 class).
    assert len(held.leg_dispositions) == 1
    held_leg = held.leg_dispositions[0]
    assert (held_leg.scenario_id, held_leg.leg_id) == (
        scenario.scenario_id, scenario.legs[0].leg_id
    )
    assert (held_leg.symbol, held_leg.strategy_id, held_leg.side) == (
        scenario.symbol, scenario.strategy_id, scenario.side.value
    )
    assert (held_leg.stage, held_leg.code) == ("gate", "arbiter_deferred")
    assert gate.batches and len(gate.batches[0]) == 1
    # Runtime untouched: same state, same revision — and NO durable READY outbox row.
    after = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert after.runtime.state is LegState.ARMED
    assert after.runtime.revision == armed.runtime.revision
    assert store.read_ready_intents() == ()

    # Next tick, an admitting gate: the SAME opportunity emits (re-arbitration works).
    released = _tick(store, snapshots, **kw)
    assert len(released.intents) == 1
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.INTENT_EMITTED


def test_gate_fault_publishes_nothing_fail_closed(tmp_path) -> None:
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    snapshots = {scenario.symbol: snapshot}
    kw = dict(now=snapshot.captured_at)
    _tick(store, snapshots, **kw)
    _tick(store, snapshots, **kw)

    report = _tick(store, snapshots, **kw, opportunity_gate=_BoomGate())
    assert report.intents == ()
    assert store.read_ready_intents() == ()
    assert report.defer_codes.get("opportunity_gate_error") == 1
    assert any(scenario_id == "<gate>" for scenario_id, _, _ in report.leg_errors)
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.ARMED  # untouched — retried next tick


def test_non_intent_events_apply_even_when_the_gate_defers(tmp_path) -> None:
    """Lifecycle FACTS (approach etc.) are not opportunities — they CAS regardless of the gate."""
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    snapshots = {scenario.symbol: snapshot}

    gate = _DeferAllGate()
    first = _tick(
        store, snapshots, now=snapshot.captured_at, opportunity_gate=gate
    )  # WAITING -> APPROACHING under a defer-all gate
    assert first.events_applied == 1
    assert gate.batches == []  # no INTENT verdict this tick -> the gate is never consulted
    leg = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert leg.runtime.state is LegState.APPROACHING


# ── funnel census: lifecycle EVENTs and NOOPs are reported per leg too (2026-09-06) ──


def test_lifecycle_events_and_noops_are_reported_per_leg_for_the_funnel_census(tmp_path) -> None:
    """Scenario rows are reaped when they die and no ledger keeps their leg events, so the per-leg
    dispositions are the only durable trace of materialized -> approached -> armed -> intent.
    NOOP ticks (alive, not at the band) are reported too, so a leg that never approaches is visible."""
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot()
    snapshots = {scenario.symbol: snapshot}
    kw = dict(now=snapshot.captured_at)

    first = _tick(store, snapshots, **kw)  # WAITING -> APPROACHING
    second = _tick(store, snapshots, **kw)  # APPROACHING -> ARMED
    third = _tick(store, snapshots, **kw)  # ARMED -> INTENT_EMITTED

    def codes(report):
        return [
            (item.stage, item.code)
            for item in report.leg_dispositions
            if item.leg_id == scenario.legs[0].leg_id
        ]

    assert codes(first) == [("event", "leg_approached")]
    assert codes(second) == [("event", "leg_armed")]
    assert codes(third) == [("event", "intent_emitted")]
    # the identity travels with every disposition
    for report in (first, second, third):
        assert {item.scenario_id for item in report.leg_dispositions} == {scenario.scenario_id}
        assert {item.symbol for item in report.leg_dispositions} == {scenario.symbol}

    # a fourth tick after emission is a NOOP (leg_not_triggerable) — recorded, not silent
    fourth = _tick(store, snapshots, **kw)
    assert fourth.intents == ()
    assert codes(fourth) == [("noop", "leg_not_triggerable")]


class _HistorySource:
    def __init__(self, bars):
        self.bars = bars
        self.calls = []

    def closed_candles(self, symbol, timeframe, start, stop):
        self.calls.append((symbol, timeframe, start, stop))
        return tuple(bar for bar in self.bars if start <= bar.open_time and bar.close_time <= stop)


def _coverage_setup(*, side=None, count=3, breach=None):
    from auto_trade.market_data.models import CandleBar, Timeframe
    from auto_trade.strategies.models import Side
    scenario = _original_scenario()
    scenario = replace(scenario, side=side or Side.LONG, legs=tuple(
        replace(leg, trigger=replace(leg.trigger, max_wait_seconds=86400)) for leg in scenario.legs
    ))
    boundary = scenario.invalidation.boundary
    sign = 1 if scenario.side is Side.LONG else -1
    bars = tuple(CandleBar(
        scenario.created_at + timedelta(hours=index),
        scenario.created_at + timedelta(hours=index + 1),
        boundary, boundary + 3, boundary - 3,
        boundary - sign if index == breach else boundary + sign, 100,
    ) for index in range(count))
    snapshot = replace(_original_snapshot(at=bars[-1].close_time + timedelta(seconds=20)),
                       candles={Timeframe.H1: (bars[-1],)})
    return scenario, snapshot, bars


def _set_state(store, scenario, state):
    prior = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    runtime = replace(prior.runtime, state=state, revision=prior.revision + 1)
    assert store.apply_leg_event(scenario.scenario_id, prior.leg_id, runtime, expected_revision=prior.revision)


@pytest.mark.parametrize("side_name", ("LONG", "SHORT"))
@pytest.mark.parametrize("window", ("evicted", "interior", "empty"))
@pytest.mark.parametrize("state", (LegState.WAITING, LegState.WORKING, LegState.PARTIALLY_FILLED))
def test_history_recovery_finds_missed_breach_and_persists_terminal(tmp_path, side_name, window, state):
    from auto_trade.market_data.models import Timeframe
    from auto_trade.strategies.models import Side
    scenario, snapshot, bars = _coverage_setup(side=Side[side_name], breach=1)
    visible = {"evicted": (bars[2],), "interior": (bars[0], bars[2]), "empty": ()}[window]
    snapshot = replace(snapshot, candles={Timeframe.H1: visible})
    source = _HistorySource(bars)
    store = _store(tmp_path)
    store.write_candidate(scenario)
    _set_state(store, scenario, state)
    available = snapshot.captured_at + timedelta(seconds=1)
    report = _tick(store, {scenario.symbol: snapshot}, now=snapshot.captured_at,
                   closed_candle_source=source, decision_clock=lambda: (available, 3.0))
    assert report.leg_errors == ()
    assert report.events_applied == 1 and report.intents == ()
    reopened = _store(tmp_path)
    row = reopened.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert row.runtime.state is LegState.INVALIDATED
    assert row.runtime.last_occurred_at == available
    assert row.validation.evaluated_through == bars[0].close_time
    assert row.validation.available_at == available
    assert len(source.calls) == 1


def test_history_chunks_resume_from_durable_cut_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr("auto_trade.app.loops.watch_loop._MAX_VALIDATION_BACKFILL_BARS", 2)
    scenario, snapshot, bars = _coverage_setup(count=5)
    source = _HistorySource(bars)
    store = _store(tmp_path)
    store.write_candidate(scenario)
    kwargs = dict(now=snapshot.captured_at, closed_candle_source=source,
                  decision_clock=lambda: (snapshot.captured_at, 2.0))
    first = _tick(store, {scenario.symbol: snapshot}, **kwargs)
    row = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert first.defer_codes == {"invalidation_history_incomplete": 1}
    assert row.revision == 0 and row.runtime.state is LegState.WAITING
    assert row.validation.evaluated_through == bars[1].close_time
    store.close()
    reopened = _store(tmp_path)
    second = _tick(reopened, {scenario.symbol: snapshot}, **kwargs)
    assert second.leg_errors == () and not second.defer_codes
    final = reopened.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    assert final.validation.evaluated_through == bars[-1].close_time
    assert [(call[2], call[3]) for call in source.calls] == [
        (bars[0].open_time, bars[1].close_time), (bars[2].open_time, bars[3].close_time),
    ]
    _tick(reopened, {scenario.symbol: snapshot}, **kwargs)
    assert len(source.calls) == 2


def test_incomplete_source_never_certifies_an_interior_hole(tmp_path):
    scenario, snapshot, bars = _coverage_setup(count=4)
    source = _HistorySource((bars[0], bars[2]))
    store = _store(tmp_path)
    store.write_candidate(scenario)
    kwargs = dict(now=snapshot.captured_at, closed_candle_source=source,
                  decision_clock=lambda: (snapshot.captured_at, 2.0))
    first = _tick(store, {scenario.symbol: snapshot}, **kwargs)
    assert first.defer_codes == {"invalidation_history_incomplete": 1}
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).validation.evaluated_through == bars[0].close_time
    source.bars = bars
    second = _tick(store, {scenario.symbol: snapshot}, **kwargs)
    # The next request starts at the first unproved close, not the returned tail.
    assert source.calls[-1][2:] == (bars[1].open_time, bars[2].close_time)
    assert second.defer_codes == {}  # snapshot's final bar closes the rest of the run


def test_changed_validation_digest_restarts_at_birth_without_reusing_old_coverage(tmp_path):
    from auto_trade.entry.models import ValidationCursor
    scenario, snapshot, bars = _coverage_setup()
    source = _HistorySource(bars)
    store = _store(tmp_path)
    store.write_candidate(scenario)
    old = ValidationCursor("previous-contract", "1h", bars[-1].close_time, snapshot.captured_at)
    assert store.apply_leg_validation(scenario.scenario_id, scenario.legs[0].leg_id, old,
                                     expected_revision=0, expected_validation=None)
    report = _tick(store, {scenario.symbol: snapshot}, now=snapshot.captured_at,
                   closed_candle_source=source, decision_clock=lambda: (snapshot.captured_at, 2.0))
    assert report.leg_errors == () and not report.defer_codes
    assert source.calls[0][2] == scenario.created_at
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).validation.contract_digest != old.contract_digest


@pytest.mark.parametrize("delay", (1, 10))
def test_recovery_keeps_trigger_frame_and_regrades_mark_at_receipt(tmp_path, delay):
    from auto_trade.entry.trigger import TriggerAssessment, TriggerEvaluatorRegistry
    scenario, snapshot, bars = _coverage_setup()
    store = _store(tmp_path)
    store.write_candidate(scenario)
    _set_state(store, scenario, LegState.ARMED)
    seen = []
    def trigger(leg, side, actual):
        seen.append(actual)
        return TriggerAssessment(True, True, ("original-frame-confirmation",), {"source": "original"})
    leg = scenario.legs[0]
    registry = TriggerEvaluatorRegistry({(leg.trigger.event, leg.trigger.confirmation): trigger})
    available = snapshot.captured_at + timedelta(seconds=delay)
    report = run_scenario_watch_tick(
        store, {scenario.symbol: snapshot}, registry, _invalidation_registry(),
        now=snapshot.captured_at, monotonic_now=2.0, mark_freshness_policy=POLICY,
        opportunity_gate=AdmitAllGate(), closed_candle_source=_HistorySource(bars),
        decision_clock=lambda: (available, 2.0 + delay),
    )
    assert report.leg_errors == ()
    if delay == 10:
        assert report.defer_codes == {"mark_stale": 1}
        assert not seen and not report.intents
    else:
        assert seen == [snapshot] and seen[0] is snapshot
        intent, = report.intents
        assert intent.created_at == available
        assert intent.trigger_evidence.facts["validation_available_at"] == available.isoformat()
        assert len(snapshot.candles[next(iter(snapshot.candles))]) == 1
    assert store.read_leg(scenario.scenario_id, leg.leg_id).validation.evaluated_through == bars[-1].close_time


@pytest.mark.parametrize("fault", ("future_bar", "wall_regression", "monotonic_regression"))
def test_bad_recovery_evidence_cannot_advance_or_emit(tmp_path, fault):
    scenario, snapshot, bars = _coverage_setup()
    store = _store(tmp_path)
    store.write_candidate(scenario)
    class BadSource:
        def closed_candles(self, *args):
            return (replace(bars[0], open_time=snapshot.captured_at,
                            close_time=snapshot.captured_at + timedelta(hours=1)),) if fault == "future_bar" else bars[:2]
    now = snapshot.captured_at - timedelta(seconds=1) if fault == "wall_regression" else snapshot.captured_at
    mono = 1.0 if fault == "monotonic_regression" else 2.0
    report = _tick(store, {scenario.symbol: snapshot}, now=snapshot.captured_at,
                   closed_candle_source=BadSource(), decision_clock=lambda: (now, mono))
    assert report.intents == () and report.events_applied == 0
    expected = "invalidation_rule_unavailable" if fault == "future_bar" else "decision_clock_unavailable"
    assert report.defer_codes == {expected: 1}
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).validation is None


@pytest.mark.parametrize("value", (False, True))
def test_generic_callback_stays_current_without_candles_or_backfill(tmp_path, value):
    scenario, snapshot, _ = _coverage_setup()
    snapshot = replace(snapshot, candles={})
    store = _store(tmp_path)
    store.write_candidate(scenario)
    _set_state(store, scenario, LegState.WORKING)
    seen = []
    def predicate(candidate, leg, actual):
        seen.append(actual)
        return value
    source = _HistorySource(())
    report = run_scenario_watch_tick(
        store, {scenario.symbol: snapshot}, _registry(),
        InvalidationEvaluatorRegistry({scenario.invalidation.observation_rule: predicate}),
        now=snapshot.captured_at, monotonic_now=2.0, mark_freshness_policy=POLICY,
        opportunity_gate=AdmitAllGate(), closed_candle_source=source,
    )
    assert seen == [snapshot] and seen[0] is snapshot and not source.calls
    assert report.events_applied == int(value) and report.leg_errors == ()
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).validation is None


def test_recovered_terminal_keeps_ready_payload_after_restart(tmp_path):
    from auto_trade.market_data.models import Timeframe
    scenario, late, bars = _coverage_setup(breach=1)
    initial = _original_snapshot(at=scenario.created_at + timedelta(seconds=20))
    initial = replace(initial, candles={Timeframe.H1: (replace(
        initial.candles[Timeframe.H1][0],
        open_time=scenario.created_at - timedelta(hours=1), close_time=scenario.created_at,
    ),)})
    store = _store(tmp_path)
    store.write_candidate(scenario)
    for _ in range(3):
        report = _tick(store, {scenario.symbol: initial}, now=initial.captured_at)
        assert report.leg_errors == ()
    ready = store.read_ready_intents()
    assert len(ready) == 1
    store.close()
    reopened = _store(tmp_path)
    report = _tick(reopened, {scenario.symbol: late}, now=late.captured_at,
                   closed_candle_source=_HistorySource(bars), decision_clock=lambda: (late.captured_at, 2.0))
    assert report.leg_errors == () and report.events_applied == 1
    assert reopened.read_leg(scenario.scenario_id, scenario.legs[0].leg_id).runtime.state is LegState.INVALIDATED
    assert reopened.read_ready_intents() == ready


@pytest.mark.parametrize("recovery_first", (False, True))
@pytest.mark.parametrize("malformed", (False, True))
def test_all_candidates_use_clock_after_last_recovery_even_when_it_is_invalid(tmp_path, recovery_first, malformed):
    from auto_trade.entry.trigger import TriggerAssessment, TriggerEvaluatorRegistry
    from auto_trade.market_data.models import Timeframe
    base, snapshot, bars = _coverage_setup()
    ready = replace(base, scenario_id="a-ready" if not recovery_first else "z-ready")
    recovering = replace(base, scenario_id="z-recovering" if not recovery_first else "a-recovering", symbol="ETHUSDT")
    ready_frame = replace(snapshot, candles={Timeframe.H1: bars})
    recovering_frame = replace(snapshot, symbol=recovering.symbol)
    store = _store(tmp_path)
    for candidate in (ready, recovering):
        store.write_candidate(candidate)
        _set_state(store, candidate, LegState.ARMED)
    order = [stored.candidate.scenario_id for stored in store.active_scenarios(snapshot.captured_at)]
    assert (order[0] == recovering.scenario_id) == recovery_first
    calls = []
    class DelayedSource(_HistorySource):
        def closed_candles(self, *args):
            calls.append(args)
            if malformed:
                return (replace(bars[0], open_time=bars[0].open_time + timedelta(seconds=1)),)
            return super().closed_candles(*args)
    trigger_calls = []
    def trigger(leg, side, actual):
        trigger_calls.append(actual.symbol)
        return TriggerAssessment(True, True, ("confirmation",), {})
    leg = ready.legs[0]
    report = run_scenario_watch_tick(
        store, {ready.symbol: ready_frame, recovering.symbol: recovering_frame},
        TriggerEvaluatorRegistry({(leg.trigger.event, leg.trigger.confirmation): trigger}),
        _invalidation_registry(), now=snapshot.captured_at, monotonic_now=2.0,
        mark_freshness_policy=POLICY, opportunity_gate=AdmitAllGate(),
        closed_candle_source=DelayedSource(bars),
        decision_clock=lambda: (snapshot.captured_at + timedelta(seconds=10), 12.0),
    )
    assert len(calls) == 1 and calls[0][0] == recovering.symbol
    assert report.intents == () and store.read_ready_intents() == ()
    assert trigger_calls == []
    assert report.defer_codes["mark_stale"] == (1 if malformed else 2)
    if malformed:
        assert report.defer_codes["invalidation_rule_unavailable"] == 1


def test_no_new_closed_bar_keeps_cursor_and_avoids_noop_write(tmp_path, monkeypatch):
    scenario, snapshot, bars = _coverage_setup()
    store = _store(tmp_path)
    store.write_candidate(scenario)
    _set_state(store, scenario, LegState.WORKING)
    _tick(store, {scenario.symbol: snapshot}, now=snapshot.captured_at,
          closed_candle_source=_HistorySource(bars), decision_clock=lambda: (snapshot.captured_at, 2.0))
    before = store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id)
    newer = replace(snapshot, captured_at=snapshot.captured_at + timedelta(seconds=2))
    def unexpected(*args, **kwargs):
        raise AssertionError("unchanged proof must not request a write transaction")
    monkeypatch.setattr(store, "apply_leg_validation", unexpected)
    report = _tick(store, {scenario.symbol: newer}, now=newer.captured_at)
    assert report.noop == 1 and report.leg_errors == ()
    assert store.read_leg(scenario.scenario_id, scenario.legs[0].leg_id) == before


def test_final_clock_failure_preserves_known_terminal_and_unknown_rule_error(tmp_path):
    from auto_trade.market_data.models import Timeframe
    base, snapshot, bars = _coverage_setup(breach=1)
    terminal = replace(base, scenario_id="a-terminal")
    recovering = replace(base, scenario_id="b-recovery", symbol="ETHUSDT")
    unknown = replace(base, scenario_id="c-unknown", symbol="SOLUSDT",
                      invalidation=replace(base.invalidation, observation_rule="unknown-rule"))
    store = _store(tmp_path)
    for candidate in (terminal, recovering, unknown):
        store.write_candidate(candidate)
    snapshots = {
        terminal.symbol: replace(snapshot, candles={Timeframe.H1: bars}),
        recovering.symbol: replace(snapshot, symbol=recovering.symbol),
        unknown.symbol: replace(snapshot, symbol=unknown.symbol),
    }
    # B recovers a non-breaching prefix. The final completion-clock read fails.
    source = _HistorySource(tuple(replace(bar, close=base.invalidation.boundary + 1) for bar in bars))
    calls = []
    def clock():
        calls.append(1)
        if len(calls) > 1:
            raise ValueError("clock unavailable")
        return snapshot.captured_at + timedelta(seconds=1), 3.0
    report = _tick(store, snapshots, now=snapshot.captured_at,
                   closed_candle_source=source, decision_clock=clock)
    assert report.intents == ()
    assert store.read_leg(terminal.scenario_id, terminal.legs[0].leg_id).runtime.state is LegState.INVALIDATED
    assert store.read_leg(recovering.scenario_id, recovering.legs[0].leg_id).runtime.state is LegState.WAITING
    assert report.defer_codes == {"decision_clock_unavailable": 1}
    assert len(report.leg_errors) == 1 and "unknown invalidation evaluator" in report.leg_errors[0][2]


def test_arbiter_deferred_cursor_write_error_is_isolated_from_admitted_leg(tmp_path, monkeypatch):
    from auto_trade.entry.trigger import TriggerAssessment, TriggerEvaluatorRegistry
    from auto_trade.market_data.models import Timeframe
    base, snapshot, bars = _coverage_setup()
    a = replace(base, scenario_id="a-held")
    b = replace(base, scenario_id="b-admitted", symbol="ETHUSDT")
    store = _store(tmp_path)
    for candidate in (a, b):
        store.write_candidate(candidate)
        _set_state(store, candidate, LegState.ARMED)
    class Gate:
        def admit(self, pending, *, now):
            return AdmissionReport(admitted=frozenset({(b.scenario_id, b.legs[0].leg_id)}),
                                   deferred={(a.scenario_id, a.legs[0].leg_id): "arbiter_deferred"})
    original = store.apply_leg_validation
    def fail_held(scenario_id, *args, **kwargs):
        if scenario_id == a.scenario_id:
            raise OSError("isolated cursor write failure")
        return original(scenario_id, *args, **kwargs)
    monkeypatch.setattr(store, "apply_leg_validation", fail_held)
    leg = base.legs[0]
    triggers = TriggerEvaluatorRegistry({(leg.trigger.event, leg.trigger.confirmation):
        lambda *args: TriggerAssessment(True, True, ("confirmation",), {})})
    report = run_scenario_watch_tick(
        store, {candidate.symbol: replace(snapshot, symbol=candidate.symbol, candles={Timeframe.H1: bars})
                for candidate in (a, b)}, triggers, _invalidation_registry(),
        now=snapshot.captured_at, monotonic_now=2.0, mark_freshness_policy=POLICY, opportunity_gate=Gate(),
    )
    assert len(report.leg_errors) == 1 and "isolated cursor write failure" in report.leg_errors[0][2]
    assert [intent.scenario_id for intent in report.intents] == [b.scenario_id]
    assert store.read_leg(a.scenario_id, leg.leg_id).validation is None
    assert store.read_leg(b.scenario_id, leg.leg_id).runtime.state is LegState.INTENT_EMITTED
