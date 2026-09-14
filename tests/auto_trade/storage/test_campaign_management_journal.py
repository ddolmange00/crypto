"""Small temporary-database contracts for the durable DX06 campaign producer."""

from dataclasses import FrozenInstanceError, replace
from datetime import timedelta
import json
import sqlite3
from types import SimpleNamespace

import pytest

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution_costs import RoundTripCostRates
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.storage.exposure_targets import ExposureTargetsStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.storage.trade_campaign_ledger import CampaignManagementJournal, CampaignParentPlan
from auto_trade.position.adds import AddConfig, pyramid_permission
from auto_trade.position.lifecycle import LifecycleState, propose_campaign_actions
from auto_trade.position.intent import build_add_intent
from auto_trade.position.models import ManageAction, ProposedGeometry, Situation, SituationFact, TradeCampaignState
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import resolve_manage_action
from auto_trade.position.secondary import secondary_rung_id
from auto_trade.risk.joint_allocation import ExposureAllocationInput, build_exposure_targets
from auto_trade.risk.models import PositionRisk
from auto_trade.strategies.models import Side
from tests.auto_trade.storage.test_exposure_targets import NOW, own_fill, publish, runtime, working_target
from tests.auto_trade.risk.test_engine import _portfolio
from tests.auto_trade.risk.test_exposure_target import allocation
from tests.auto_trade.entry.test_models_idempotency import _cell_key, _scenario


class Clock:
    def __init__(self, *observations):
        self.observations = list(observations)
        self.calls = []

    def __call__(self):
        assert self.observations, "unexpected journal clock observation"
        value = self.observations.pop(0)
        self.calls.append(value)
        if isinstance(value, Exception):
            raise value
        return value


@pytest.fixture
def source(tmp_path):
    path, effect, portfolio, targets_store = runtime(tmp_path)
    targets, basis = publish(targets_store, portfolio)
    plan = CampaignParentPlan(position_id="parent-a", position_version=7,
        scenario_id="scenario-a", available_at=NOW, lifecycle=LifecycleState.PROOF)
    fixture = SimpleNamespace(path=path, effect=effect, portfolio=portfolio,
        targets_store=targets_store, targets=targets, basis=basis,
        target=next(row for row in targets.campaigns if row.campaign_id == "campaign-a"),
        plans=(plan,), rates=RoundTripCostRates(.0005, .0001))
    try:
        yield fixture
    finally:
        effect.close()


def _capture(journal, source, **changes):
    values = dict(target=source.target, portfolio=source.portfolio, plans=source.plans,
        rates=source.rates, as_of=NOW, evidence_digest="observed-source-a",
        invalidation=False, margin_available_cash=100.0)
    values.update(changes)
    return journal.capture(**values)


def _hard_plan(source):
    fact = SituationFact(Situation.KILL_EXIT_REQUIRED, NOW, ("fixture:manual-kill",))
    return replace(source.plans[0], facts=(fact,))


def test_capture_uses_exact_published_target_and_physical_parent_without_writes(source):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    with sqlite3.connect(source.path) as observer:
        before = observer.execute("PRAGMA data_version").fetchone()[0]
        snapshot = _capture(journal, source)
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before
    assert snapshot.target == source.target
    assert snapshot.thesis_root_id == "root-a"
    assert snapshot.view.trade_campaign_id == "campaign-a"
    assert snapshot.view.as_of == source.target.as_of
    assert snapshot.source_cutoff == NOW
    assert snapshot.view.portfolio_version == source.portfolio.version
    assert snapshot.view.reservation_version == source.basis.reservation_version
    assert snapshot.view.binding_digest == source.target.binding_digest
    parent, = snapshot.view.parents
    assert parent.position_id == "parent-a" and parent.position_version == 7
    assert parent.remaining_quantity == .4 and parent.pending_orders == ()
    assert parent.layer_ids == ("layer-a",)
    assert snapshot.view.current_long_notional_usdt == 40.0
    assert snapshot.view.target_long_notional_usdt == 50.0
    assert snapshot.unrepresented_pending_order_ids == ()
    assert snapshot.recorded_decisions is None
    assert snapshot.recorded_state_after is None


def test_unavailable_legacy_risk_is_not_zero_or_permission_for_add(source):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    snapshot = _capture(journal, source)
    # This fixture deliberately has no protective stop/candidate evidence.
    assert snapshot.view.remaining_budget_cash is None
    assert snapshot.view.remaining_cost_tail_cash is None
    assert all(item.action is not ManageAction.ADD_PARTIAL for item in propose_campaign_actions(snapshot.view, snapshot.target))


def test_planned_add_requires_actual_recorded_candidate(source):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    plan = replace(source.plans[0], planned_add_leg_id="unproven-rung", add_band=(95.0, 100.0))
    with pytest.raises(ApprovalConflict, match="normal planned ADD"):
        _capture(journal, source, plans=(plan,))


def test_commit_seals_at_actual_clock_and_roundtrips_nonempty_decision_after_reopen(source):
    written, visible = NOW + timedelta(seconds=2), NOW + timedelta(seconds=3)
    clock = Clock(written, visible)
    journal = CampaignManagementJournal(source.path, clock=clock)
    snapshot = _capture(journal, source, plans=(_hard_plan(source),))
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    assert len(decisions) == 1 and decisions[0].action is ManageAction.FULL_EXIT
    assert decisions[0].campaign_plan.requested_quantity == .4
    receipt = journal.commit(snapshot, decisions, state_after=TradeCampaignState.REDUCING)
    assert receipt.trade_campaign_id == "campaign-a" and receipt.thesis_root_id == "root-a"
    assert receipt.revision == snapshot.previous_revision + 1
    assert receipt.input_digest == snapshot.input_digest and receipt.source_cutoff == snapshot.source_cutoff
    assert receipt.written_at == written and receipt.visible_at == visible
    assert receipt.state_after is TradeCampaignState.REDUCING and receipt.decisions == decisions
    assert clock.calls == [written, visible]
    reopened = CampaignManagementJournal(source.path, clock=Clock())
    assert reopened.latest("campaign-a", as_of=visible - timedelta(microseconds=1)) is None
    assert reopened.latest("campaign-a", as_of=visible) == receipt
    assert reopened.latest("campaign-b", as_of=visible) is None
    assert source.effect.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}


def test_same_capture_semantics_and_sealed_retry_preserve_old_revision_without_clock_or_writes(source):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    arguments = dict(plans=(_hard_plan(source),))
    snapshot = _capture(journal, source, **arguments)
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    receipt = journal.commit(snapshot, decisions, state_after=TradeCampaignState.REDUCING)
    no_clock = Clock()
    reopened = CampaignManagementJournal(source.path, clock=no_clock)
    with sqlite3.connect(source.path) as observer:
        before = observer.execute("PRAGMA data_version").fetchone()[0]
        before_rows = tuple(observer.iterdump())
        repeated = _capture(reopened, source, as_of=NOW + timedelta(seconds=30), **arguments)
        assert repeated.input_digest == snapshot.input_digest
        assert repeated.view == snapshot.view
        assert repeated.recorded_decisions == decisions
        assert repeated.view.state is TradeCampaignState.SCOUT
        assert repeated.recorded_state_after is receipt.state_after is TradeCampaignState.REDUCING
        assert reopened.commit(repeated, repeated.recorded_decisions,
                               state_after=repeated.recorded_state_after) == receipt
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before
        assert tuple(observer.iterdump()) == before_rows
    assert no_clock.calls == []


def test_sealed_retry_cannot_replace_recorded_state(source):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    snapshot = _capture(journal, source)
    receipt = journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    with pytest.raises((ApprovalConflict, ValueError)):
        journal.commit(snapshot, (), state_after=TradeCampaignState.HARVESTING)
    assert journal.latest("campaign-a", as_of=NOW) == receipt


def test_failed_seal_and_clock_regression_keep_raw_write_hwm_across_reopen(source):
    high = NOW + timedelta(seconds=10)
    journal = CampaignManagementJournal(source.path, clock=Clock(high, high - timedelta(seconds=1)))
    snapshot = _capture(journal, source)
    with pytest.raises(ValueError, match="clock"):
        journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    assert journal.latest("campaign-a", as_of=high) is None
    with pytest.raises(ApprovalConflict):
        _capture(journal, source, as_of=high - timedelta(microseconds=1))
    recovery = _capture(journal, source, as_of=high)
    assert recovery.publication_pending and recovery.recorded_decisions is None
    assert recovery.recorded_state_after is None
    assert recovery.view == snapshot.view
    reopened = CampaignManagementJournal(source.path, clock=Clock(high - timedelta(seconds=1)))
    with pytest.raises(ValueError, match="clock"):
        reopened.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    assert reopened.latest("campaign-a", as_of=high) is None
    recovered_at = high + timedelta(seconds=1)
    recovered = CampaignManagementJournal(source.path, clock=Clock(recovered_at))
    receipt = recovered.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    assert receipt.written_at == high and receipt.visible_at == recovered_at
    assert receipt.input_digest == snapshot.input_digest
    assert recovered.latest("campaign-a", as_of=high) is None
    assert recovered.latest("campaign-a", as_of=recovered_at) == receipt


def test_capture_rejects_same_binding_with_forged_target_amount(source):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    forged = replace(source.target, target_notional_usdt=source.target.target_notional_usdt + 1)
    with pytest.raises((ApprovalConflict, ValueError)):
        _capture(journal, source, target=forged)


@pytest.mark.parametrize("changes", [
    {"portfolio_version": 4}, {"reservation_version": 999}, {"decision_revision": 999},
    {"binding_digest": "unpublished"}, {"campaign_id": "other-campaign"},
])
def test_capture_rejects_unpublished_target_coordinates(source, changes):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    with pytest.raises((ApprovalConflict, ValueError)):
        _capture(journal, source, target=replace(source.target, **changes))


@pytest.mark.parametrize("coordinate", ["written_at", "visible_at"])
def test_unsealed_or_future_successor_prevents_old_target_fallback(source, coordinate):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    newer, _ = publish(source.targets_store, source.portfolio)
    with sqlite3.connect(source.path) as connection:
        connection.execute(f"UPDATE exposure_targets_v1 SET {coordinate}=? WHERE decision_revision=?",
            (None if coordinate == "visible_at" else (NOW + timedelta(seconds=1)).timestamp(),
             newer.campaigns[0].decision_revision))
    with pytest.raises((ApprovalConflict, ValueError)):
        _capture(journal, source)


@pytest.mark.parametrize("changes", [
    {"available_at": NOW + timedelta(microseconds=1)}, {"position_version": 8},
    {"scenario_id": "unrelated-scenario"}, {"position_id": "parent-b"},
])
def test_plan_must_bind_visible_parent_version_and_declared_scenario(source, changes):
    journal = CampaignManagementJournal(source.path, clock=Clock())
    with pytest.raises((ApprovalConflict, ValueError)):
        _capture(journal, source, plans=(replace(source.plans[0], **changes),))


@pytest.mark.parametrize("sql", [
    "UPDATE shadow_account_positions SET quantity=.41,position_version=8 WHERE position_id='parent-a'",
    "UPDATE authority_versions SET portfolio_version=4",
    "UPDATE exposure_book_versions_v1 SET revision=revision+1",
    "UPDATE trade_campaigns_v1 SET initial_risk_budget_cash=9 WHERE trade_campaign_id='campaign-a'",
])
def test_commit_cas_rejects_changed_physical_book_versions_or_cash_source(source, sql):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    snapshot = _capture(journal, source)
    with sqlite3.connect(source.path) as connection:
        connection.execute(sql)
    with pytest.raises((ApprovalConflict, ValueError)):
        journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    assert journal.latest("campaign-a", as_of=NOW) is None


def test_two_captures_of_same_root_cannot_commit_different_next_revision(source):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW, NOW))
    first = _capture(journal, source, evidence_digest="first-evidence")
    competing = _capture(journal, source, evidence_digest="competing-evidence")
    assert first.previous_revision == competing.previous_revision
    assert first.input_digest != competing.input_digest
    receipt = journal.commit(first, (), state_after=TradeCampaignState.SCOUT)
    with pytest.raises((ApprovalConflict, ValueError)):
        journal.commit(competing, (), state_after=TradeCampaignState.SCOUT)
    assert journal.latest("campaign-a", as_of=NOW) == receipt


def test_parent_plan_is_frozen_and_rejects_future_naive_coordinates(source):
    plan = source.plans[0]
    with pytest.raises(FrozenInstanceError):
        plan.position_version = 8
    with pytest.raises(ValueError):
        replace(plan, available_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        replace(plan, position_version=True)


@pytest.fixture
def physical(tmp_path, monkeypatch):
    path, effect, order, lease, _ = working_target(tmp_path / "physical")
    observed = [NOW]
    monkeypatch.setattr(effect, "_knowledge_clock", lambda: observed[0])
    try:
        yield SimpleNamespace(path=path, effect=effect, order=order, lease=lease, observed=observed)
    finally:
        effect.close()


def _publish_physical(fixture):
    """Republish the real tiny effect book, retaining its exact physical versions."""
    at, effect, order = fixture.observed[0], fixture.effect, fixture.order
    with sqlite3.connect(fixture.path) as connection:
        connection.row_factory = sqlite3.Row
        authority = connection.execute("SELECT * FROM authority_versions").fetchone()
        positions = tuple(PositionRisk(position_id=row["position_id"], symbol=row["symbol"],
            side=Side(row["side"]), quantity=row["quantity"], entry_price=row["average_entry_price"],
            mark_price=order.reference_price, stop_price=None, leverage=2,
            correlation_cluster="btc-beta", position_version=row["position_version"])
            for row in connection.execute("SELECT * FROM shadow_account_positions WHERE quantity>0"))
    portfolio = replace(_portfolio(positions=positions, as_of=at),
        version=authority["portfolio_version"], kill_epoch=authority["kill_epoch"],
        kill_entries=bool(authority["kill_entries"]), bracket_version=authority["bracket_version"],
        health_version=authority["health_version"], reservations=effect.read_active_reservations())
    store = ExposureTargetsStore(fixture.path, clock=lambda: at)
    basis = store.capture_book(portfolio, as_of=at)
    inputs = tuple(ExposureAllocationInput(allocation_key=None, **(owner | {"side": Side(owner["side"])}),
        as_of=at, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
        valuation_price=order.reference_price, risk_per_quantity_cash=1.0, requested_increase_quantity=0)
        for owner in json.loads(basis.owners_json))
    targets = build_exposure_targets(allocation({}), inputs, as_of=at, portfolio_version=portfolio.version,
        reservation_version=basis.reservation_version, decision_revision=basis.decision_revision,
        equity_cash=portfolio.equity, risk_unit_cash=1.0,
        source_state_digests={order.symbol: "physical-fixture"}, policy_version="fixture")
    store.publish(targets, basis=basis, allocation_version="allocation-v1", distribution_digest="distribution-v1",
        intent_bindings={})
    plans = tuple(CampaignParentPlan(position_id=p.position_id, position_version=p.position_version,
        scenario_id=order.scenario_id, available_at=at, lifecycle=LifecycleState.PROOF) for p in positions)
    return SimpleNamespace(path=fixture.path, effect=effect, portfolio=portfolio, plans=plans,
        target=targets.campaigns[0], rates=RoundTripCostRates(0, 0))


def _latch_cancel(fixture):
    fixture.observed[0] = NOW + timedelta(seconds=2)
    passive = fixture.effect.read_passive_order(fixture.order.client_order_id)
    assert not fixture.effect.cancel_passive_order(fixture.order.client_order_id, reason="target-reduced",
        expected_version=passive.version, requested_at=NOW + timedelta(seconds=1))
    pending = fixture.effect.read_passive_order(fixture.order.client_order_id)
    assert pending.working and pending.cancel_requested_at == NOW + timedelta(seconds=1)


def test_real_cancel_pending_retains_executable_residual_and_late_fill_changes_next_view(physical):
    own_fill(physical.effect, physical.order, physical.lease)
    before_source = _publish_physical(physical)
    journal = CampaignManagementJournal(physical.path, clock=lambda: physical.observed[0])
    before = _capture(journal, before_source)
    assert not before.view.parents[0].pending_orders[0].cancel_pending
    _latch_cancel(physical)
    # The cancel latch is outside _book; source metadata must still invalidate CAS.
    with pytest.raises(ApprovalConflict):
        journal.commit(before, (), state_after=TradeCampaignState.SCOUT)
    source = _publish_physical(physical)
    snapshot = _capture(journal, source, as_of=physical.observed[0])
    parent, = snapshot.view.parents
    pending, = parent.pending_orders
    q, price = physical.order.quantity, physical.order.reference_price
    assert parent.remaining_quantity == pytest.approx(q / 2)
    assert pending.order_id == physical.order.client_order_id
    assert pending.kind == "increase" and pending.cancel_pending
    assert pending.remaining_notional_usdt == pytest.approx(q / 2 * price)
    assert snapshot.view.current_long_notional_usdt == pytest.approx(q / 2 * price)
    assert snapshot.view.current_long_notional_usdt + pending.remaining_notional_usdt == pytest.approx(q * price)
    assert all(d.action not in (ManageAction.ADD_PARTIAL, ManageAction.CANCEL_RESTING)
               for d in propose_campaign_actions(snapshot.view, snapshot.target))
    physical.observed[0] = NOW + timedelta(seconds=3)
    own_fill(physical.effect, physical.order, physical.lease, fraction=.75, sequence=2)
    with pytest.raises(ApprovalConflict):
        journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    after_source = _publish_physical(physical)
    after = _capture(journal, after_source, as_of=physical.observed[0])
    after_parent, = after.view.parents
    assert after_parent.position_id == parent.position_id
    assert after_parent.position_version == parent.position_version + 1
    assert after_parent.remaining_quantity == pytest.approx(q * .75)
    assert after_parent.pending_orders[0].remaining_notional_usdt == pytest.approx(q * .25 * price)
    assert after_parent.pending_orders[0].cancel_pending
    assert after.view.current_long_notional_usdt == pytest.approx(q * .75 * price)
    assert (after.view.current_long_notional_usdt + after_parent.pending_orders[0].remaining_notional_usdt
            == pytest.approx(q * price))
    assert physical.order.leg_id in after_parent.consumed_add_leg_ids
    assert after.input_digest != snapshot.input_digest
    physical.observed[0] = NOW + timedelta(seconds=4)
    own_fill(physical.effect, physical.order, physical.lease, fraction=.75, sequence=3, status=ExecutionStatus.CANCELED)
    terminal_source = _publish_physical(physical)
    terminal = _capture(journal, terminal_source, as_of=physical.observed[0])
    assert terminal.view.parents[0].remaining_quantity == pytest.approx(q * .75)
    assert terminal.view.parents[0].pending_orders == ()
    assert terminal.view.current_long_notional_usdt == pytest.approx(q * .75 * price)


@pytest.mark.parametrize("fault", ["absent", "unsealed", "future_seal", "wrong_request"])
def test_cancel_requested_at_without_exact_visible_physical_attestation_is_rejected(physical, fault):
    own_fill(physical.effect, physical.order, physical.lease)
    _latch_cancel(physical)
    source = _publish_physical(physical)
    journal = CampaignManagementJournal(physical.path, clock=Clock())
    # Establish that the unmodified fixture is a valid capture first.
    snapshot = _capture(journal, source, as_of=physical.observed[0])
    assert snapshot.view.parents[0].pending_orders[0].cancel_pending
    with sqlite3.connect(physical.path) as connection:
        where = " WHERE entity_kind='passive_cancel' AND to_state='requested'"
        assert connection.execute("SELECT COUNT(*) FROM effect_transitions_v1" + where).fetchone()[0] == 1
        if fault == "absent":
            connection.execute("DELETE FROM effect_transitions_v1" + where)
        elif fault == "wrong_request":
            connection.execute("UPDATE effect_transitions_v1 SET available_at=?" + where, (NOW.timestamp(),))
        else:
            connection.execute("UPDATE effect_transitions_v1 SET visible_at=?" + where,
                (None if fault == "unsealed" else (physical.observed[0] + timedelta(seconds=1)).timestamp(),))
    with pytest.raises(ApprovalConflict):
        _capture(journal, source, as_of=physical.observed[0] + timedelta(seconds=10))


def test_unfilled_physical_order_is_explicitly_unrepresented_and_never_zero_inventory(physical):
    source = _publish_physical(physical)
    snapshot = _capture(CampaignManagementJournal(physical.path, clock=Clock()), source)
    assert snapshot.view.parents == () and not snapshot.view.parents_complete
    assert snapshot.unrepresented_pending_order_ids == (physical.order.client_order_id,)
    assert snapshot.view.current_long_notional_usdt is None
    assert snapshot.view.target_long_notional_usdt == pytest.approx(physical.order.quantity * physical.order.reference_price)
    assert snapshot.view.state is TradeCampaignState.FLAT
    assert propose_campaign_actions(snapshot.view, snapshot.target) == ()


def test_later_publication_cutoff_keeps_original_target_event_time(source):
    publication_at = NOW + timedelta(seconds=5)
    source.targets_store.clock = lambda: publication_at
    targets, _ = publish(source.targets_store, source.portfolio)
    target = next(t for t in targets.campaigns if t.campaign_id == "campaign-a")
    journal = CampaignManagementJournal(source.path, clock=Clock())
    with pytest.raises(ApprovalConflict):
        _capture(journal, source, target=target)
    captured = _capture(journal, source, target=target, as_of=publication_at)
    assert captured.source_cutoff == publication_at
    assert captured.view.as_of == captured.target.as_of == NOW


def test_invalidated_state_is_durable_and_fresh_evidence_cannot_reactivate_it(source):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW, NOW, NOW))
    snapshot = _capture(journal, source, invalidation=True)
    assert snapshot.view.state is TradeCampaignState.INVALIDATED
    first = journal.commit(snapshot, (), state_after=TradeCampaignState.INVALIDATED)
    fresh = _capture(journal, source, invalidation=False, evidence_digest="fresh-evidence")
    assert fresh.previous_revision == first.revision
    assert fresh.view.revision == first.revision + 1
    assert fresh.view.state is TradeCampaignState.INVALIDATED
    assert fresh.view.last_evidence_digest == snapshot.view.evidence_digest
    assert fresh.view.last_target_digest == snapshot.target.binding_digest
    second = journal.commit(fresh, (), state_after=TradeCampaignState.INVALIDATED)
    assert second.revision == first.revision + 1
    assert journal.latest("campaign-a", as_of=NOW) == second


@pytest.mark.parametrize("field", ["quantity", "budget", "state", "target", "root", "input", "digest"])
def test_commit_rejects_forged_snapshot_view_or_input_without_journal_write(source, field):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    snapshot = _capture(journal, source)
    if field == "quantity":
        parent = replace(snapshot.view.parents[0], remaining_quantity=.8)
        forged = replace(snapshot, view=replace(snapshot.view, parents=(parent,)))
    elif field == "budget":
        forged = replace(snapshot, view=replace(snapshot.view, remaining_budget_cash=999))
    elif field == "state":
        forged = replace(snapshot, view=replace(snapshot.view, state=TradeCampaignState.BUILDING))
    elif field == "target":
        forged = replace(snapshot, target=replace(snapshot.target, target_notional_usdt=999))
    elif field == "root":
        forged = replace(snapshot, thesis_root_id="root-b")
    elif field == "input":
        payload = json.loads(snapshot.input_json)
        payload["evidence_digest"] = "forged"
        forged = replace(snapshot, input_json=json.dumps(payload))
    else:
        forged = replace(snapshot, input_digest="0" * 64)
    with sqlite3.connect(source.path) as observer:
        before = observer.execute("PRAGMA data_version").fetchone()[0]
        with pytest.raises((ApprovalConflict, ValueError)):
            journal.commit(forged, (), state_after=TradeCampaignState.SCOUT)
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before
    assert journal.latest("campaign-a", as_of=NOW) is None


def _actual_add_intent(source, order, situation=Situation.PYRAMID_PROOF_READY):
    physical, = source.portfolio.positions
    position = PositionSnapshot(position_id=physical.position_id, position_version=physical.position_version,
        symbol=physical.symbol, side=physical.side, entry_price=physical.entry_price,
        open_quantity=physical.quantity, scenario_id=order.scenario_id, leg_id=order.leg_id)
    frame = ManageFrame(frame_id="derived-add-frame", observed_at=NOW, mark_price=order.reference_price,
        kill_exit_required=False, protected_quantity=0, position=position)
    decision = resolve_manage_action(position.position_id, frame.frame_id, position.position_version,
        (SituationFact(situation, NOW, ("derived-add-evidence",)),),
        degree_permits_alternate=situation is Situation.SECONDARY_SIGNAL_SUPPORTS,
        risk_increase_conviction_permits=situation is Situation.SECONDARY_SIGNAL_SUPPORTS,
        proposed_geometry=ProposedGeometry(add_band=(100.0, 101.0)))
    assert decision.action is ManageAction.ADD_PARTIAL
    if situation is Situation.PYRAMID_PROOF_READY:
        permission = pyramid_permission(order.scenario_id, frozenset(), AddConfig())
        assert permission is not None
        rung_id = permission.leg_id
    else:
        rung_id = secondary_rung_id(order.scenario_id)
    return build_add_intent(decision, frame, cell_key=_cell_key(),
        planned_add_leg_id=rung_id, created_at=NOW, ttl_sec=60)


@pytest.mark.parametrize("situation", [Situation.PYRAMID_PROOF_READY, Situation.SECONDARY_SIGNAL_SUPPORTS])
def test_actual_derived_add_intent_binds_recorded_origin_without_inventing_candidate_rung(physical, situation):
    own_fill(physical.effect, physical.order, physical.lease)
    candidate = _scenario()
    assert candidate.scenario_id == physical.order.scenario_id
    store = SqliteScenarioStore(physical.path, knowledge_clock=lambda: NOW)
    try:
        store.write_candidate(candidate)
    finally:
        store.close()
    source = _publish_physical(physical)
    intent = _actual_add_intent(source, physical.order, situation)
    assert intent.leg_id in {leg.leg_id for leg in candidate.legs}
    assert intent.planned_add_leg_id not in {leg.leg_id for leg in candidate.legs}
    plan = replace(source.plans[0], add_intent=intent)
    assert plan.planned_add_leg_id == intent.planned_add_leg_id
    assert plan.add_band == intent.add_band
    journal = CampaignManagementJournal(physical.path, clock=Clock())
    snapshot = _capture(journal, source, plans=(plan,))
    parent, = snapshot.view.parents
    assert parent.planned_add_leg_id == intent.planned_add_leg_id
    assert parent.add_band == intent.add_band
    assert parent.position_id == intent.position_id and parent.position_version == intent.position_version
    # Recording a typed proposal does not manufacture protective-stop/risk permission.
    assert all(d.action is not ManageAction.ADD_PARTIAL for d in propose_campaign_actions(snapshot.view, snapshot.target))
    with pytest.raises(ApprovalConflict):
        _capture(journal, source, plans=(replace(plan, add_intent=None),))
    with pytest.raises(ValueError, match="payload digest"):
        replace(plan, add_intent=replace(intent, payload_digest="forged"))
    with pytest.raises(ValueError, match="parent/source/version"):
        replace(plan, position_version=plan.position_version + 1)
    with pytest.raises(ValueError, match="hint differs"):
        replace(plan, add_band=(102.0, 103.0))


@pytest.mark.parametrize("state_after", [TradeCampaignState.SCOUT, TradeCampaignState.BUILDING, TradeCampaignState.FLAT])
def test_invalidated_proposal_cannot_reset_terminal_state_without_clock(source, state_after):
    clock = Clock()
    journal = CampaignManagementJournal(source.path, clock=clock)
    snapshot = _capture(journal, source, invalidation=True)
    with pytest.raises(ApprovalConflict):
        journal.commit(snapshot, (), state_after=state_after)
    assert clock.calls == []
    assert journal.latest("campaign-a", as_of=NOW) is None


def test_flat_proposal_requires_actual_empty_inventory_and_pending(source, physical):
    for fixture in (source, _publish_physical(physical)):
        clock = Clock()
        journal = CampaignManagementJournal(fixture.path, clock=clock)
        snapshot = _capture(journal, fixture)
        with pytest.raises(ApprovalConflict, match="FLAT"):
            journal.commit(snapshot, (), state_after=TradeCampaignState.FLAT)
        assert clock.calls == []
        assert journal.latest(fixture.target.campaign_id, as_of=NOW) is None


def test_seal_transaction_failure_preserves_unpublished_source_and_recovers_without_new_revision(source):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    snapshot = _capture(journal, source)
    with sqlite3.connect(source.path) as connection:
        connection.execute("CREATE TRIGGER fail_management_seal BEFORE UPDATE OF visible_at ON "
            "campaign_management_decisions_v1 BEGIN SELECT RAISE(ABORT,'fixture seal failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="fixture seal failure"):
        journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    assert journal.latest("campaign-a", as_of=NOW) is None
    with sqlite3.connect(source.path) as connection:
        rows = connection.execute("SELECT revision,written_at,visible_at FROM campaign_management_decisions_v1").fetchall()
        assert rows == [(snapshot.view.revision, NOW.timestamp(), None)]
        connection.execute("DROP TRIGGER fail_management_seal")
    clock = Clock(NOW + timedelta(seconds=1))
    reopened = CampaignManagementJournal(source.path, clock=clock)
    repeated = _capture(reopened, source)
    assert repeated.publication_pending and repeated.recorded_decisions is None
    assert repeated.recorded_state_after is None
    assert repeated.view == snapshot.view and repeated.input_digest == snapshot.input_digest
    receipt = reopened.commit(repeated, (), state_after=TradeCampaignState.SCOUT)
    assert receipt.revision == snapshot.view.revision
    assert receipt.written_at == NOW and receipt.visible_at == NOW + timedelta(seconds=1)
    assert clock.calls == [receipt.visible_at]


@pytest.mark.parametrize("existing_receipt", [False, True])
def test_insert_failure_rolls_back_whole_database_and_clock_hwm(source, existing_receipt):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    previous = None
    if existing_receipt:
        first = _capture(journal, source, evidence_digest="previous-input")
        previous = journal.commit(first, (), state_after=TradeCampaignState.SCOUT)
    snapshot = _capture(journal, source, evidence_digest="next-input")
    failed_at = NOW + timedelta(seconds=10)
    clock = Clock(failed_at)
    journal.clock = clock
    with sqlite3.connect(source.path) as connection:
        connection.execute("CREATE TRIGGER fail_management_insert BEFORE INSERT ON "
            "campaign_management_decisions_v1 BEGIN SELECT RAISE(ABORT,'fixture insert failure'); END")
    with sqlite3.connect(source.path) as observer:
        hwm_before = observer.execute("SELECT last_observed FROM visibility_clocks_v1 "
            "WHERE scope='campaign_management'").fetchone()
        assert hwm_before == ((NOW.timestamp(),) if existing_receipt else None)
        before_rows = tuple(observer.iterdump())
        before_version = observer.execute("PRAGMA data_version").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError, match="fixture insert failure"):
            journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
        assert tuple(observer.iterdump()) == before_rows
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before_version
        assert observer.execute("SELECT last_observed FROM visibility_clocks_v1 "
            "WHERE scope='campaign_management'").fetchone() == hwm_before
    assert clock.calls == [failed_at]  # The failed INSERT never reaches a seal clock.
    assert journal.latest("campaign-a", as_of=failed_at) == previous
    with sqlite3.connect(source.path) as connection:
        connection.execute("DROP TRIGGER fail_management_insert")
    # A clock below the rolled-back observation is valid after reopening.
    recovered_at = NOW + timedelta(seconds=1)
    recovered_clock = Clock(recovered_at, recovered_at)
    reopened = CampaignManagementJournal(source.path, clock=recovered_clock)
    repeated = _capture(reopened, source, evidence_digest="next-input")
    assert repeated.input_digest == snapshot.input_digest
    assert repeated.previous_revision == snapshot.previous_revision
    assert repeated.recorded_decisions is None and repeated.recorded_state_after is None
    receipt = reopened.commit(repeated, (), state_after=TradeCampaignState.SCOUT)
    assert receipt.revision == snapshot.previous_revision + 1
    assert receipt.written_at == receipt.visible_at == recovered_at
    assert recovered_clock.calls == [recovered_at, recovered_at]


def test_recover_preserves_old_decision_after_late_fill_and_new_target_then_allows_fresh_capture(physical):
    own_fill(physical.effect, physical.order, physical.lease)
    original_source = _publish_physical(physical)
    written_at = NOW + timedelta(seconds=2)
    journal = CampaignManagementJournal(physical.path,
        clock=Clock(written_at, RuntimeError("fixture seal unavailable")))
    original = _capture(journal, original_source, plans=(_hard_plan(original_source),))
    decisions = propose_campaign_actions(original.view, original.target)
    assert len(decisions) == 2
    assert {d.action for d in decisions} == {ManageAction.FULL_EXIT, ManageAction.CANCEL_RESTING}
    exit_decision, = (d for d in decisions if d.action is ManageAction.FULL_EXIT)
    cancel_decision, = (d for d in decisions if d.action is ManageAction.CANCEL_RESTING)
    assert exit_decision.campaign_plan.requested_quantity == pytest.approx(physical.order.quantity / 2)
    assert len(cancel_decision.campaign_plan.cancel_requests) == 1
    assert cancel_decision.campaign_plan.cancel_requests[0][0] == physical.order.client_order_id
    with pytest.raises(RuntimeError, match="fixture seal unavailable"):
        journal.commit(original, decisions, state_after=TradeCampaignState.REDUCING)
    assert journal.latest(original.target.campaign_id, as_of=written_at) is None
    # Accepted maker fills remain facts while the management receipt is unsealed.
    physical.observed[0] = NOW + timedelta(seconds=3)
    own_fill(physical.effect, physical.order, physical.lease, fraction=.75, sequence=2)
    current_source = _publish_physical(physical)
    assert current_source.target.decision_revision > original.target.decision_revision
    assert current_source.target.reservation_version > original.target.reservation_version
    recovered_at, next_at = NOW + timedelta(seconds=5), NOW + timedelta(seconds=6)
    clock = Clock(recovered_at, next_at, next_at)
    reopened = CampaignManagementJournal(physical.path, clock=clock)
    with pytest.raises(ApprovalConflict, match="previous campaign management revision"):
        _capture(reopened, current_source, as_of=recovered_at, evidence_digest="new-source")
    assert clock.calls == []
    payload_query = ("SELECT trade_campaign_id,revision,thesis_root_id,input_digest,source_cutoff,"
        "snapshot_json,decisions_json,state_after,written_at FROM campaign_management_decisions_v1")
    with sqlite3.connect(physical.path) as connection:
        stored_payload = connection.execute(payload_query).fetchall()
    recovered = reopened.recover(original.target.campaign_id)
    assert recovered.revision == original.view.revision
    assert recovered.input_digest == original.input_digest
    assert recovered.source_cutoff == original.source_cutoff == NOW
    assert recovered.written_at == written_at and recovered.visible_at == recovered_at
    assert recovered.state_after is TradeCampaignState.REDUCING
    assert recovered.decisions == decisions
    assert clock.calls == [recovered_at]
    with sqlite3.connect(physical.path) as connection:
        assert connection.execute(payload_query).fetchall() == stored_payload
    assert reopened.latest(original.target.campaign_id, as_of=recovered_at - timedelta(microseconds=1)) is None
    assert reopened.latest(original.target.campaign_id, as_of=recovered_at) == recovered
    fresh = _capture(reopened, current_source, as_of=recovered_at, evidence_digest="new-source")
    assert fresh.previous_revision == recovered.revision
    assert fresh.view.revision == recovered.revision + 1
    assert fresh.view.as_of == current_source.target.as_of
    assert fresh.view.state is TradeCampaignState.REDUCING
    assert fresh.view.last_evidence_digest == original.view.evidence_digest
    assert fresh.view.last_target_digest == original.target.binding_digest
    assert fresh.view.parents[0].remaining_quantity == pytest.approx(physical.order.quantity * .75)
    assert fresh.input_digest != original.input_digest and fresh.target == current_source.target
    assert fresh.recorded_decisions is None and fresh.recorded_state_after is None
    # Recovery publishes history; its old physical decision cannot bind the new capture.
    with sqlite3.connect(physical.path) as observer:
        before = tuple(observer.iterdump())
        with pytest.raises(ApprovalConflict, match="coordinates differ"):
            reopened.commit(fresh, recovered.decisions, state_after=TradeCampaignState.REDUCING)
        assert tuple(observer.iterdump()) == before
    assert clock.calls == [recovered_at]
    current_decisions = propose_campaign_actions(fresh.view, fresh.target)
    next_receipt = reopened.commit(fresh, current_decisions, state_after=TradeCampaignState.REDUCING)
    assert next_receipt.revision == recovered.revision + 1
    assert next_receipt.input_digest == fresh.input_digest
    assert next_receipt.source_cutoff == recovered_at
    assert reopened.latest(fresh.target.campaign_id, as_of=next_at) == next_receipt
    assert clock.calls == [recovered_at, next_at, next_at]


@pytest.mark.parametrize("sealed", [False, True])
def test_recover_empty_or_already_sealed_is_full_database_noop_without_clock(source, sealed):
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW, NOW))
    expected = None
    if sealed:
        snapshot = _capture(journal, source)
        expected = journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    clock = Clock()
    reopened = CampaignManagementJournal(source.path, clock=clock)
    with sqlite3.connect(source.path) as observer:
        before = tuple(observer.iterdump())
        version = observer.execute("PRAGMA data_version").fetchone()[0]
        assert reopened.recover("campaign-a") == expected
        assert reopened.recover("campaign-a") == expected
        assert reopened.recover("missing-campaign") is None
        assert tuple(observer.iterdump()) == before
        assert observer.execute("PRAGMA data_version").fetchone()[0] == version
    assert clock.calls == []


def test_recover_clock_regression_keeps_unsealed_payload_and_hwm_unchanged(source):
    high = NOW + timedelta(seconds=10)
    journal = CampaignManagementJournal(source.path,
        clock=Clock(high, RuntimeError("fixture seal unavailable")))
    snapshot = _capture(journal, source)
    with pytest.raises(RuntimeError, match="fixture seal unavailable"):
        journal.commit(snapshot, (), state_after=TradeCampaignState.SCOUT)
    clock = Clock(high - timedelta(seconds=1))
    reopened = CampaignManagementJournal(source.path, clock=clock)
    with sqlite3.connect(source.path) as observer:
        before = tuple(observer.iterdump())
        version = observer.execute("PRAGMA data_version").fetchone()[0]
        with pytest.raises(ValueError, match="clock regressed"):
            reopened.recover("campaign-a")
        assert tuple(observer.iterdump()) == before
        assert observer.execute("PRAGMA data_version").fetchone()[0] == version
        assert observer.execute("SELECT last_observed FROM visibility_clocks_v1 "
            "WHERE scope='campaign_management'").fetchone() == (high.timestamp(),)
    assert clock.calls == [high - timedelta(seconds=1)]
    assert reopened.latest("campaign-a", as_of=high) is None
    recovered_at = high + timedelta(seconds=1)
    recovered_clock = Clock(recovered_at)
    recovered = CampaignManagementJournal(source.path, clock=recovered_clock).recover("campaign-a")
    assert recovered.revision == snapshot.view.revision and recovered.input_digest == snapshot.input_digest
    assert recovered.written_at == high and recovered.visible_at == recovered_at
    assert recovered_clock.calls == [recovered_at]


# ---------------------------------------------------------------------------------------------
# Sub-tick decision-vs-store clock ties on the campaign journal (DX06 floor design).
#
# ``app/ticks.RuntimeTicks._monotonic_now`` bumps the tick clock by 1us when the injected or host
# clock has not advanced, so a snapshot's ``source_cutoff`` legitimately leads the store clock
# sampled a moment later. The journal must FLOOR its row at that cutoff — fence the raw
# observation, stamp the row at the later of the two — instead of refusing the write; a lead past
# the tie-break tolerance is a real clock fault and must stay fail-closed.
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("lead_us", [1, 2])
def test_commit_floors_a_microsecond_source_clock_tie_and_still_fences_the_raw_observation(source, lead_us):
    decision_at = NOW + timedelta(microseconds=lead_us)
    clock = Clock(NOW, NOW)  # the physical store clock has NOT advanced with the tick
    journal = CampaignManagementJournal(source.path, clock=clock)
    snapshot = _capture(journal, source, plans=(_hard_plan(source),), as_of=decision_at)
    assert snapshot.source_cutoff == decision_at

    receipt = journal.commit(snapshot, propose_campaign_actions(snapshot.view, snapshot.target),
                             state_after=TradeCampaignState.REDUCING)

    # The row floors at the source receipt it records; it never predates its own evidence.
    assert receipt.written_at == decision_at
    assert receipt.visible_at >= receipt.written_at
    # The fence keeps the RAW physical observations, not the floored event times.
    assert clock.calls == [NOW, NOW]
    with sqlite3.connect(source.path) as c:
        fence = c.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='campaign_management'").fetchone()
    assert fence[0] == NOW.timestamp()
    # And the floored revision is readable at the coordinate that produced it.
    reopened = CampaignManagementJournal(source.path, clock=Clock())
    assert reopened.latest("campaign-a", as_of=decision_at) == receipt


def test_commit_still_fails_closed_when_the_source_clock_skew_exceeds_the_tiebreak(source):
    decision_at = NOW + timedelta(milliseconds=5)
    journal = CampaignManagementJournal(source.path, clock=Clock(NOW))
    snapshot = _capture(journal, source, plans=(_hard_plan(source),), as_of=decision_at)
    with pytest.raises(ApprovalConflict, match="campaign journal write precedes its source receipt"):
        journal.commit(snapshot, propose_campaign_actions(snapshot.view, snapshot.target),
                       state_after=TradeCampaignState.REDUCING)
