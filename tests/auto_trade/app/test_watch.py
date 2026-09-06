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
from auto_trade.app.watch import WatchTickReport, run_scenario_watch_tick
from auto_trade.entry.invalidation import (
    InvalidationEvaluatorRegistry,
    closed_boundary_invalidation_evaluator,
)
from auto_trade.entry.lifecycle import LegState
from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.observe.quality import FreshnessPolicy

from tests.auto_trade.entry.test_watcher import (
    _invalidation_registry,
    _registry,
    _scenario,
    _snapshot,
)


POLICY = FreshnessPolicy(5.0, 5.0)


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
    from auto_trade.scenario.models import LegRole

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
        at=live.captured_at + timedelta(seconds=1),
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
    from auto_trade.weapons.L4_scalp3m_mr_scalp.evaluators import (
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

    from tests.auto_trade.entry.test_watcher import _snapshot as _snapshot_at

    boundary_now = datetime(2026, 7, 16, 12, 0, 3, tzinfo=timezone.utc)
    store = _store(tmp_path)
    scenario = _scenario()
    store.write_candidate(scenario)
    snapshot = _snapshot_at(at=boundary_now)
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
