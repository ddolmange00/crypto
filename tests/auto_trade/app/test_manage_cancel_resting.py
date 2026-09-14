"""42j-b app landing: the companion CANCEL_RESTING durably retires a planned add rung.

Drives ``ManageExecutionPipeline._execute_cancel_resting`` against a REAL ``SqliteScenarioStore`` (a
candidate carrying a WAITING ``LegRole.ADD`` rung) + a REAL empty ``SqliteEffectStore``, and proves the
"물리 주문 취소 아님 — scenario-store CAS 은퇴" contract end to end:

  * before retirement the rung is AVAILABLE (``_planned_add_leg`` returns it);
  * ``_execute_cancel_resting`` CAS-transitions the ADD leg to INVALIDATED (durable);
  * after retirement ``_planned_add_leg`` returns None on every future tick, so a LADDER can never
    re-arm the rung (``이후 LADDER 미발화``);
  * the retirement is idempotent (a second call lands nothing — the leg is already out of the
    re-open states, no double transition / crash).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.entry.lifecycle import LegRuntime, LegState
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.position.adds import AddConfig
from auto_trade.position.intent import CancelRestingDirective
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
from auto_trade.strategies.models import Side

from tests.auto_trade.scan_fixtures import BASE

_SCENARIO_ID = "scn-cr-1"
_ADD_LEG_ID = "add-leg-2"


class _Position:
    """Minimal stand-in for the OpenProtectedPosition fields _planned_add_leg reads."""

    scenario_id = _SCENARIO_ID
    leg_id = "leg-1"
    symbol = "BTCUSDT"
    position_side = Side.LONG


def _candidate() -> ScenarioCandidate:
    leg1 = LegSpec(
        leg_id="leg-1",
        role=LegRole.LEG1,
        anchor_id="a1",
        band=PriceBand(low=99.0, high=101.0, reference=100.0),
        trigger=TriggerSpec(event="reclaim", confirmation="close", max_wait_seconds=3600),
        allocation_frac=0.5,
        on_fail="abort",
    )
    add_leg = LegSpec(
        leg_id=_ADD_LEG_ID,
        role=LegRole.ADD,
        anchor_id="a2",
        band=PriceBand(low=95.0, high=99.0, reference=97.0),
        trigger=TriggerSpec(event="dip", confirmation="close", max_wait_seconds=3600),
        allocation_frac=0.5,
        on_fail="skip",
    )
    return ScenarioCandidate(
        scenario_id=_SCENARIO_ID,
        input_digest="dig-1",
        strategy_id="A_pullback_swing",
        blueprint_id="bp-1",
        blueprint_version=1,
        opinion_id="op-1",
        frame_id="fr-1",
        symbol="BTCUSDT",
        side=Side.LONG,
        style="swing",
        created_at=BASE,
        expires_at=BASE + timedelta(hours=2),
        legs=(leg1, add_leg),
        invalidation=InvalidationSpec(
            anchor_id="a1", boundary=94.0, observation_rule="close_below", noise_buffer=1.0
        ),
        payoff=PayoffPlan(
            targets=(
                TargetSpec(
                    target_id="t1",
                    anchor_id="ta",
                    band=PriceBand(low=109.0, high=111.0, reference=110.0),
                    exit_frac=1.0,
                ),
            ),
            runner_policy="none",
            max_holding_seconds=7200,
        ),
        allocation=AllocationPlan(
            leg_fractions={LegRole.LEG1: 0.5, LegRole.ADD: 0.5},
            add_reserve_frac=0.0,
            reason="ladder",
        ),
        thesis_plan=ThesisPlan(
            thesis_id="th-1",
            claim="pullback add",
            evidence_refs=("e",),
            disqualifiers=("none",),
            eligibility_conditions=("healthy",),
            geometry_refs=("leg-1",),
            expected_path="reclaim",
            invalidation_ref="close_below",
        ),
    )


def _bare_pipeline(scenario_store, effect_store) -> ManageExecutionPipeline:
    """A pipeline with the two stores + the add config wired — _execute_cancel_resting /
    _planned_add_leg need nothing else, so bypass __init__ (which requires the full port set) for a
    focused unit. ``_add_config`` carries the PYR-1 Turtle unit cap the permission branch reads."""
    pipeline = object.__new__(ManageExecutionPipeline)
    pipeline._scenario_store = scenario_store
    pipeline._effect_store = effect_store
    pipeline._add_config = AddConfig()
    return pipeline


def _directive() -> CancelRestingDirective:
    return CancelRestingDirective(
        scenario_id=_SCENARIO_ID,
        planned_add_leg_id=_ADD_LEG_ID,
        position_id="scn-cr-1:leg-1:BTCUSDT:long",
        decision_id="manage-cr-decision",
        idempotency_key="mng-cr-idem",
        reason="cancel_resting_assembled",
    )


def _stores(tmp_path):
    scenario_store = SqliteScenarioStore(tmp_path / "scenarios.db")
    effect_store = SqliteEffectStore(tmp_path / "effects.db")
    from auto_trade.storage.scenario_store import WRITE_INSERTED

    assert scenario_store.write_candidate(_candidate()) == WRITE_INSERTED
    return scenario_store, effect_store


def _stored(scenario_store):
    now = BASE + timedelta(minutes=1)
    stored = {s.candidate.scenario_id: s for s in scenario_store.active_scenarios(now)}
    return stored[_SCENARIO_ID]


def test_rung_available_before_retirement(tmp_path) -> None:
    scenario_store, effect_store = _stores(tmp_path)
    pipeline = _bare_pipeline(scenario_store, effect_store)
    rung = pipeline._planned_add_leg(_stored(scenario_store), _Position())
    assert rung is not None
    assert rung.leg_id == _ADD_LEG_ID
    assert rung.band == (95.0, 99.0)


def test_execute_cancel_resting_retires_the_rung_and_blocks_future_ladder(tmp_path) -> None:
    scenario_store, effect_store = _stores(tmp_path)
    pipeline = _bare_pipeline(scenario_store, effect_store)
    now = BASE + timedelta(minutes=2)

    landed = pipeline._execute_cancel_resting(_directive(), now)
    assert landed is True

    # The ADD leg is durably INVALIDATED (a scenario-store CAS, not a physical order cancel).
    leg = scenario_store.read_leg(_SCENARIO_ID, _ADD_LEG_ID)
    assert leg is not None
    assert leg.runtime.state is LegState.INVALIDATED
    assert leg.runtime.revision == 1  # +1 monotonic CAS

    # The rung is no longer available -> _planned_add_leg returns None -> LADDER can never re-arm it.
    assert pipeline._planned_add_leg(_stored(scenario_store), _Position()) is None


def test_execute_cancel_resting_is_idempotent(tmp_path) -> None:
    scenario_store, effect_store = _stores(tmp_path)
    pipeline = _bare_pipeline(scenario_store, effect_store)
    now = BASE + timedelta(minutes=2)

    assert pipeline._execute_cancel_resting(_directive(), now) is True
    # Second call: the leg is already INVALIDATED (out of the re-open states) -> a no-op, never a crash
    # or a double transition.
    assert (
        pipeline._execute_cancel_resting(_directive(), now + timedelta(seconds=1)) is False
    )
    leg = scenario_store.read_leg(_SCENARIO_ID, _ADD_LEG_ID)
    assert leg.runtime.state is LegState.INVALIDATED
    assert leg.runtime.revision == 1  # not advanced twice


def test_execute_cancel_resting_retires_a_cancelled_rung(tmp_path) -> None:
    # grok REFUTE batch-2 S2-1: a CANCELLED rung is re-openable (clean-cancel), so a thesis
    # invalidation must still permanently retire it. Simulate a CANCELLED add rung, then retire it.
    scenario_store, effect_store = _stores(tmp_path)
    pipeline = _bare_pipeline(scenario_store, effect_store)
    now = BASE + timedelta(minutes=2)

    # Drive the store's ADD leg to CANCELLED (a durable state the dormant 05 clean-cancel would reach).
    seeded = scenario_store.read_leg(_SCENARIO_ID, _ADD_LEG_ID)
    cancelled = LegRuntime(
        scenario_id=_SCENARIO_ID,
        leg_id=_ADD_LEG_ID,
        state=LegState.CANCELLED,
        revision=seeded.runtime.revision + 1,
        last_occurred_at=BASE + timedelta(minutes=1),
        seen_event_ids=frozenset(),
    )
    assert scenario_store.apply_leg_event(
        _SCENARIO_ID, _ADD_LEG_ID, cancelled, expected_revision=seeded.runtime.revision
    )
    # A CANCELLED rung is re-available (in the re-open states) — so it WOULD re-fire without retirement.
    assert pipeline._planned_add_leg(_stored(scenario_store), _Position()) is not None

    # Retire it: CANCELLED -> INVALIDATED succeeds (the S2-1 fix), and the rung is gone for good.
    assert pipeline._execute_cancel_resting(_directive(), now) is True
    assert scenario_store.read_leg(_SCENARIO_ID, _ADD_LEG_ID).runtime.state is LegState.INVALIDATED
    assert pipeline._planned_add_leg(_stored(scenario_store), _Position()) is None


def test_execute_cancel_resting_no_op_when_scenario_row_is_gone(tmp_path) -> None:
    scenario_store, effect_store = _stores(tmp_path)
    pipeline = _bare_pipeline(scenario_store, effect_store)
    now = BASE + timedelta(minutes=2)
    missing = CancelRestingDirective(
        scenario_id=_SCENARIO_ID,
        planned_add_leg_id="no-such-rung",
        position_id="p",
        decision_id="d",
        idempotency_key="i",
        reason="r",
    )
    assert pipeline._execute_cancel_resting(missing, now) is False
