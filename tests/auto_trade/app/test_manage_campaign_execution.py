"""Bounded campaign dispatch integration using real SQLite, gate, 06 and effects.

The existing runtime fixture opens and protects a real shadow entry. Synthetic
market/calibration/normal-plan inputs are explicit; no position quantity or cash
is inserted through SQL. These are behavior oracles, not performance evidence.
"""

from dataclasses import replace
from datetime import timedelta
import math
import json
import hashlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_trade.app.manage_execution import _PendingCampaignPlan
from auto_trade.app.entry_service import _client_order_id
from auto_trade.execution_costs import PassiveFillStatistics
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import OrderAction, OrderKind, build_reduce_order
from auto_trade.execution.queue_model import PassiveTapeState
from auto_trade.storage.exposure_targets import ExposureTargetsStore
from auto_trade.storage.trade_campaign_ledger import CampaignManagementJournal
from auto_trade.storage.effect_store import EffectState
from auto_trade.position.intent import build_reduce_directive, build_tighten_directive
from auto_trade.position.models import ManageAction, ProposedGeometry, Situation, SituationFact
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import Priority, resolve_manage_action
from auto_trade.position.service import ManageJournalEntry, ManageTickPlan
from auto_trade.setup.models import EntryExecutionPreference
from tests.auto_trade.app.test_manage_add_execution import (
    _ADD_MARK, _ADD_NOW, _ADD_LIMITS, _add_intent, _add_pipeline, _lease,
    _open_bracketed_position, _publish_mark, _reduce_approval,
)
from tests.auto_trade.app.test_shadow_e2e_smoke import _build, _config, _boot, _run_pinned_scan, _walk_leg_to_intent
from tests.auto_trade.scan_fixtures import BASE_PRICE, SatisfiableAnchorBlueprint

_STOP = BASE_PRICE * 0.997
_ENTRY_HIGH = BASE_PRICE
_TARGET = BASE_PRICE * 1.011
_LOSS_SIDE_TIGHTEN = _STOP + 0.50 * (_ADD_MARK - _STOP)


def _rows(harness, sql, parameters=()):
    with sqlite3.connect(Path(harness.assembled.effect_store.capture_source_path).resolve().as_uri()
                         + "?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        return tuple(dict(row) for row in connection.execute(sql, parameters))


def _position(harness):
    position, = harness.assembled.effect_store.read_open_protective_positions()
    return position


def _assert_rebalance_residual(harness, *, before, desired):
    """Original D stays exact; physical reduction is the legal downward grid delta."""
    current = _position(harness)
    bracket = harness.pipeline._bracket_source.current(current.symbol,
        harness.assembled.ticks._exchange_clock.now())
    expected = before - bracket.quantize_quantity(before - desired)
    assert current.open_quantity == pytest.approx(expected, rel=0, abs=4 * math.ulp(before))
    assert desired - 4 * math.ulp(before) <= current.open_quantity < desired + bracket.step_size
    return current


class _CurrentBookReceipt:
    """Each synthetic public GET is physically delivered at this fixture clock."""
    def __init__(self, assembled):
        self.source = assembled.source
        self.clock = assembled.ticks._exchange_clock

    def depth(self, *args):
        return replace(self.source.depth(*args), received_at=self.clock.now())

    def book_ticker(self, *args):
        return replace(self.source.book_ticker(*args), event_time=self.clock.now())


def _pipeline(assembled):
    pipeline = _add_pipeline(assembled)
    runtime = assembled.ticks._manage_pipeline
    # Reuse bootstrap's actual plural allocator closure and SQLite journal.
    pipeline._campaign_allocator = runtime._campaign_allocator
    pipeline._campaign_source_recovery = runtime._campaign_source_recovery
    pipeline._campaign_journal = CampaignManagementJournal(
        assembled.effect_store.capture_source_path, clock=assembled.ticks._exchange_clock.now
    )
    pipeline._knowledge_clock = assembled.ticks._exchange_clock.now
    pipeline._book_source = _CurrentBookReceipt(assembled)
    return pipeline


@pytest.fixture
def campaign(tmp_path):
    assembled, entry, client_order_id, projection = _open_bracketed_position(tmp_path)
    try:
        _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
        yield SimpleNamespace(assembled=assembled, pipeline=_pipeline(assembled),
                              entry=entry, entry_id=client_order_id, initial=projection)
    finally:
        assembled.close()


def _pending(harness, *, with_add=True, facts=None, evidence=None):
    position = _position(harness)
    intent = _add_intent(position)
    now = harness.assembled.ticks._exchange_clock.now()
    snapshot = harness.assembled.snapshot_registry.latest()[position.symbol]
    stop = min(leg.stop_price for leg in position.protective_legs
               if leg.order_kind is OrderKind.STOP_MARKET and not leg.projection.terminal)
    frame = ManageFrame(
        frame_id=f"normal-plan:{now.isoformat()}", observed_at=now, mark_price=_ADD_MARK,
        kill_exit_required=False, protected_quantity=position.protected_quantity,
        position=PositionSnapshot(position_id=intent.position_id,
            position_version=position.position_version, symbol=position.symbol,
            side=position.position_side, entry_price=position.average_entry_price,
            open_quantity=position.open_quantity, scenario_id=position.scenario_id,
            leg_id=position.leg_id, current_stop=stop, invalidation_price=_STOP),
    )
    facts = facts if facts is not None else (SituationFact(
        Situation.PLANNED_LADDER_READY if with_add else Situation.NO_MATERIAL_CHANGE,
        now, ("fixture:normal-market-plan",)),)
    decision = resolve_manage_action(intent.position_id, frame.frame_id,
        position.position_version, facts,
        proposed_geometry=ProposedGeometry(add_band=intent.add_band) if with_add else None)
    plan = ManageTickPlan(position_id=intent.position_id, decision=decision,
        directive=None, reason="fixture-normal-plan", add_lane_deferred=False,
        add_intent=intent if with_add else None, firing_facts=facts,
        journal_entries=(ManageJournalEntry(intent.position_id, decision.decision_id,
            decision.situation.value, decision.action.value,
            decision.required_downstream_route.value, "fixture-normal-plan"),))
    if evidence is None:
        flow = SimpleNamespace(oi_delta_z=None, price_change_frac=None, taker_ratio_z=None,
                               taker_ratio_run_signed=None, funding_pct_rank=None)
        evidence = harness.pipeline._campaign_evidence_digest(snapshot, flow, None)
    return _PendingCampaignPlan(position, plan, frame, _ADD_MARK, snapshot, evidence)


def _joint(harness, pending):
    errors = []
    totals = harness.pipeline._execute_campaign_plans(
        (pending,), _lease(harness.assembled), harness.assembled.ticks._exchange_clock.now(), errors
    )
    assert errors == [], errors
    return totals


def _receipts(harness):
    return _rows(harness, "SELECT * FROM campaign_management_decisions_v1 ORDER BY revision")


def _economics(harness):
    # The real portfolio reducer refreshes last_equity/last_reduced_at on reads.
    # Cash, fills, inventory and risk reservations must remain exactly unchanged.
    values = {table: _rows(harness, f"SELECT * FROM {table} ORDER BY rowid") for table in (
        "shadow_account_positions", "shadow_account_fills",
        "campaign_cash_events_v1", "risk_reservations",
    )}
    values["cash"] = _rows(harness, "SELECT seed_equity,cash_balance,realized_pnl,fees_paid,funding_pnl "
                            "FROM shadow_account_state")
    return values


def _add_traces(harness):
    return tuple(trace for trace in harness.assembled.effect_store.read_execution_traces(
        as_of=harness.assembled.ticks._exchange_clock.now()) if trace.action is OrderAction.ADD)


def _advance(harness, *, mark=_ADD_MARK):
    now = harness.assembled.ticks._exchange_clock.now() + timedelta(seconds=1)
    _publish_mark(harness.assembled, mark, now)
    return now


def _ordinary_reduction(harness, *, fraction=0.4, evidence=None):
    pending = _pending(harness, with_add=False, evidence=evidence)
    fact = SituationFact(
        Situation.ADVERSE_LIQUIDITY_SHIFT,
        pending.frame.observed_at,
        ("fixture:elected-normal-reduction",),
    )
    decision = resolve_manage_action(pending.plan.position_id, pending.frame.frame_id,
        pending.position.position_version, (fact,),
        proposed_geometry=ProposedGeometry(
            exit_fraction=fraction, stop_price=_LOSS_SIDE_TIGHTEN
        ))
    directive = build_reduce_directive(decision, pending.frame,
        issued_at=pending.frame.observed_at, ttl_sec=30)
    # Use the same existing pure cap as the normal producer, with the actual
    # durable floor read by its real frame assembler.
    from auto_trade.position.service import _cap_partial_directive_to_runner_floor
    frame = replace(pending.frame, position=replace(pending.frame.position,
        partial_residual_floor=pending.position.tp1_residual_floor))
    directive, _reason = _cap_partial_directive_to_runner_floor(directive, frame)
    return replace(pending, frame=frame, plan=replace(pending.plan, decision=decision,
        directive=directive, firing_facts=(fact,)), deferred_reduction=directive is not None)


def test_original_normal_reduction_drives_real_target_fill_and_restart(campaign):
    before = _position(campaign)
    pending = _ordinary_reduction(campaign)
    assert pending.plan.decision.priority is Priority.P2_FORCED_REDUCE
    effects = campaign.assembled.effect_store
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", pending.frame.observed_at)
    totals = _joint(campaign, pending)
    assert totals["reduced"] == totals["rearmed"] == 1
    remaining = before.open_quantity * 0.6
    current = _assert_rebalance_residual(campaign, before=before.open_quantity, desired=remaining)
    assert current.tp1_residual_floor == pytest.approx(remaining)
    assert current.protected_quantity == pytest.approx(current.open_quantity)
    target = _rows(campaign, "SELECT payload_json FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1")[0]
    source = json.loads(target["payload_json"])["desired_sources"][pending.plan.position_id]["source"]
    assert source["demand"]["desired_quantity"] == pytest.approx(remaining)
    assert source["decision"]["decision_id"] == pending.plan.decision.decision_id
    decision, = json.loads(_receipts(campaign)[-1]["decisions_json"])
    assert decision["situation"] == Situation.ADVERSE_LIQUIDITY_SHIFT.value
    assert decision["priority"] == pending.plan.decision.priority.value
    assert decision["proposed_geometry"]["stop_price"] == _LOSS_SIDE_TIGHTEN
    trace, = tuple(t for t in effects.read_execution_traces(as_of=pending.frame.observed_at)
        if t.action is OrderAction.REDUCE)
    ref = trace.campaign_dispatch_ref
    assert ref is not None and ref.decision_id == decision["decision_id"]
    assert (ref.campaign_id, ref.campaign_revision) == (
        decision["campaign_plan"]["trade_campaign_id"], decision["campaign_plan"]["campaign_revision"])
    assert trace.source_decision_id == decision["decision_id"]
    assert ref.origin_revision is ref.origin_decision_id is None
    campaign.pipeline = _pipeline(campaign.assembled)
    _advance(campaign)
    repeat = _ordinary_reduction(campaign, evidence="fixture:new-market-after-own-fill")
    # The original floor D is exact; any remaining directive is below one lot.
    assert repeat.plan.directive is None or repeat.plan.directive.approval.quantity < (
        campaign.pipeline._bracket_source.current(current.symbol, repeat.frame.observed_at).step_size)
    economics = _economics(campaign)
    assert _joint(campaign, repeat)["reduced"] == 0
    assert _economics(campaign) == economics


def test_pre_target_signal_decay_builds_a_tighten_not_a_reduction(campaign):
    pending = _pending(campaign, with_add=False)
    fact = SituationFact(
        Situation.SIGNAL_DECAY,
        pending.frame.observed_at,
        ("fixture:pre-target-signal-decay",),
    )
    decision = resolve_manage_action(
        pending.plan.position_id,
        pending.frame.frame_id,
        pending.position.position_version,
        (fact,),
        proposed_geometry=ProposedGeometry(
            exit_fraction=0.4,
            stop_price=_LOSS_SIDE_TIGHTEN,
        ),
    )

    assert decision.action is ManageAction.TIGHTEN_STOP
    with pytest.raises(ValueError, match="PARTIAL_EXIT"):
        build_reduce_directive(
            decision,
            pending.frame,
            issued_at=pending.frame.observed_at,
            ttl_sec=30,
        )
    assert build_tighten_directive(
        decision,
        pending.frame,
        issued_at=pending.frame.observed_at,
        ttl_sec=30,
    ).directive is not None


def test_source_target_commit_before_journal_crash_is_carried_on_hold(campaign, monkeypatch):
    pending = _ordinary_reduction(campaign)
    effects = campaign.assembled.effect_store
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", pending.frame.observed_at)
    initial = _economics(campaign)
    with monkeypatch.context() as patch:
        def failed_capture(**_kwargs):
            raise RuntimeError("fixture crash after desired target commit")
        patch.setattr(campaign.pipeline._campaign_journal, "capture", failed_capture)
        errors = []
        campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled),
            pending.frame.observed_at, errors)
        assert len(errors) == 1 and "after desired target commit" in errors[0][1]
    assert _economics(campaign) == initial
    _owners, original = effects.read_management_exposure_basis(as_of=pending.frame.observed_at)
    assert pending.plan.position_id in original
    newer = _ordinary_reduction(
        campaign,
        fraction=0.7,
        evidence="fixture:stronger-successor-before-fill",
    )
    portfolio = campaign.assembled.portfolio_store.current(pending.frame.observed_at)
    successor, = campaign.pipeline._campaign_target_requests(
        (newer,), portfolio, pending.frame.observed_at
    )
    assert successor.demand.supersedes_request_id == (
        original[pending.plan.position_id].demand.request_id
    )
    campaign.pipeline = _pipeline(campaign.assembled)
    now = _advance(campaign)
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", now)
    assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 1
    _owners, restored = effects.read_management_exposure_basis(as_of=now)
    assert restored[pending.plan.position_id] == original[pending.plan.position_id]


def test_last_closed_parent_records_flat_during_empty_manage_tick(campaign):
    now = campaign.assembled.ticks._exchange_clock.now()
    pending = _pending(campaign, with_add=False, facts=(SituationFact(
        Situation.KILL_EXIT_REQUIRED, now, ("fixture:kill-exit",)),))
    assert _joint(campaign, pending)["flattened"] == 1
    assert campaign.assembled.effect_store.read_open_protective_positions() == ()
    economics = _economics(campaign)
    orders = _rows(campaign, "SELECT * FROM effect_outbox ORDER BY effect_id")
    targets = _rows(campaign, "SELECT * FROM exposure_targets_v1 ORDER BY decision_revision")
    report = campaign.pipeline.run_once(now)
    assert report.open_positions == 0 and report.position_errors == ()
    rows = _rows(campaign, "SELECT * FROM campaign_lifecycle_observations_v1")
    assert len(rows) == 1 and rows[0]["visible_at"] is not None
    observation = json.loads(rows[0]["observation_json"])
    assert json.loads(observation["source_json"])["target"] is None
    campaign.pipeline = _pipeline(campaign.assembled)
    report = campaign.pipeline.run_once(_advance(campaign))
    assert report.open_positions == 0 and report.position_errors == ()
    assert _rows(campaign, "SELECT * FROM campaign_lifecycle_observations_v1") == rows
    assert _economics(campaign) == economics
    assert _rows(campaign, "SELECT * FROM effect_outbox ORDER BY effect_id") == orders
    assert _rows(campaign, "SELECT * FROM exposure_targets_v1 ORDER BY decision_revision") == targets


def test_settled_physical_lifecycle_pass_is_latched_until_durable_inputs_change(campaign, monkeypatch):
    """A sealed root is not rescanned/recommitted every tick, and the clock cannot release it.

    The candidate scan matches a physically closed root forever and its keyset cursor
    restarts at None on a partial page, so the pass used to re-read and re-commit sealed
    history on every 45s manage tick. The latch is keyed on durable evidence only.
    """
    now = campaign.assembled.ticks._exchange_clock.now()
    journal = campaign.pipeline._campaign_journal
    before_close = journal.flat_observation_key(as_of=now)
    pending = _pending(campaign, with_add=False, facts=(SituationFact(
        Situation.KILL_EXIT_REQUIRED, now, ("fixture:kill-exit",)),))
    assert _joint(campaign, pending)["flattened"] == 1
    after_close = journal.flat_observation_key(as_of=campaign.assembled.ticks._exchange_clock.now())
    # The physical close is the durable input change the key must see.
    assert after_close is not None and after_close != before_close

    calls: dict[str, int] = {}
    for name in ("flat_candidates", "recover_flat", "capture_flat", "commit_flat"):
        def counted(*args, _name=name, _original=getattr(journal, name), **kwargs):
            calls[_name] = calls.get(_name, 0) + 1
            return _original(*args, **kwargs)
        monkeypatch.setattr(journal, name, counted)

    report = campaign.pipeline.run_once(now)
    assert report.open_positions == 0 and report.position_errors == ()
    assert calls == {"flat_candidates": 1, "recover_flat": 1, "capture_flat": 1, "commit_flat": 1}
    rows = _rows(campaign, "SELECT * FROM campaign_lifecycle_observations_v1")
    assert len(rows) == 1 and rows[0]["visible_at"] is not None
    assert campaign.pipeline._campaign_flat_key is not None

    # Same durable inputs, same pipeline, a later clock: no scan, no capture, no write.
    calls.clear()
    report = campaign.pipeline.run_once(_advance(campaign))
    assert report.open_positions == 0 and report.position_errors == ()
    assert calls == {}
    assert _rows(campaign, "SELECT * FROM campaign_lifecycle_observations_v1") == rows


def test_runtime_defers_normal_reduction_until_joint_source_is_published(campaign, monkeypatch):
    import auto_trade.app.manage_execution as module
    initial = _position(campaign)
    now = _advance(campaign)
    parent_id = campaign.pipeline._position_id(initial)
    campaign.assembled.effect_store.advance_protective_eval_watermark(parent_id, "3m", now)
    normal_tick = module.run_manage_tick

    def declared_normal(frame, **kwargs):
        # Only the ordinary election is synthetic. The real frame, allocation,
        # journal, execution and stop reconciliation are the runtime assembly.
        original = normal_tick(frame, **kwargs)
        facts = (SituationFact(Situation.ADVERSE_LIQUIDITY_SHIFT, frame.observed_at,
                               ("fixture:normal-election",)),)
        decision = resolve_manage_action(parent_id, frame.frame_id, frame.position.position_version, facts,
            proposed_geometry=ProposedGeometry(
                exit_fraction=0.4, stop_price=_LOSS_SIDE_TIGHTEN
            ),
            lifecycle_before=original.decision.lifecycle_before, lifecycle_after=original.decision.lifecycle_after)
        directive = build_reduce_directive(decision, frame, issued_at=kwargs["now"], ttl_sec=30)
        entry = ManageJournalEntry(parent_id, decision.decision_id, decision.situation.value,
            decision.action.value, decision.required_downstream_route.value, "fixture-normal-election")
        return replace(original, decision=decision, directive=directive, add_intent=None,
            cancel_resting=None, suppressed_action=None, firing_facts=facts, journal_entries=(entry,))

    allocate = campaign.pipeline._campaign_allocator
    observed = []
    def before_normal_fill(requests, portfolio, *, now, target_requests=()):
        assert _position(campaign).open_quantity == initial.open_quantity
        assert len(target_requests) == 1 and requests == ()
        result = allocate(requests, portfolio, now=now, target_requests=target_requests)
        observed.append(result)
        return result
    monkeypatch.setattr(module, "run_manage_tick", declared_normal)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", before_normal_fill)
    report = campaign.pipeline.run_once(now)
    assert report.position_errors == ()
    assert report.reduced == report.rearmed == 1 and report.held == 0
    assert len(observed) == 1
    _assert_rebalance_residual(campaign, before=initial.open_quantity, desired=initial.open_quantity * 0.6)


def test_original_source_pending_reduce_is_resized_after_competing_actual_fill(campaign, monkeypatch):
    pending = _ordinary_reduction(campaign)
    captured = []
    with monkeypatch.context() as patch:
        def before_fill(reduce_coid, *args, **kwargs):
            captured.append(reduce_coid)
            raise RuntimeError("fixture ordinary source before fill")
        patch.setattr(campaign.pipeline, "_fill_reduce", before_fill)
        errors = []
        campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled),
            pending.frame.observed_at, errors)
        assert len(errors) == 1 and "ordinary source before fill" in errors[0][1]
    coid, = captured
    effects = campaign.assembled.effect_store
    assert effects.outbox_state(coid) is EffectState.CLAIMED
    assert effects.read_projection(coid).cumulative_filled_quantity == 0
    _competing_reduce(campaign)
    economics = _economics(campaign)
    now = _advance(campaign)
    assert not any(_joint(campaign, _pending(campaign, with_add=False)).values())
    assert effects.outbox_state(coid) is EffectState.DENIED
    assert _economics(campaign) == economics
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", now)
    before_retry = _position(campaign).open_quantity
    assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 1
    _assert_rebalance_residual(campaign, before=before_retry,
                              desired=pending.plan.directive.supersede.residual_quantity)
    assert _position(campaign).protected_quantity == pytest.approx(_position(campaign).open_quantity)


def _competing_reduce(harness):
    """Actual competing fill changes the parent version; never edit a quantity row."""
    position = _position(harness)
    now = harness.assembled.ticks._exchange_clock.now()
    order = build_reduce_order(replace(_reduce_approval(position),
        quantity=position.open_quantity / 4, close_position=False, issued_at=now),
        position.entry_projection, client_order_id="competing-reduce", close_reason="manage:fixture")
    effects = harness.assembled.effect_store
    effects.prepare_management(order)
    effects.record_execution(ExecutionEvent(event_id="competing-reduce-fill",
        client_order_id=order.client_order_id, exchange_order_id="shadow-competing-reduce",
        status=ExecutionStatus.FILLED, cumulative_filled_quantity=order.quantity,
        average_fill_price=_ADD_MARK, source_sequence=1, observed_at=now,
        fee_quote=0.0, liquidity_role="taker"), _lease(harness.assembled))
    return order.quantity


def test_joint_campaign_add_consumes_exact_published_binding_and_protects(campaign, monkeypatch):
    before = _position(campaign)
    pending = _pending(campaign)
    batches = []
    allocate = campaign.pipeline._campaign_allocator
    def allocated(requests, portfolio, *, now):
        assert len(requests) == 1
        batch = allocate(requests, portfolio, now=now)
        batches.append(batch)
        return batch
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", allocated)
    def no_second_solve(**kwargs):
        pytest.fail("dispatch must consume the exact batch binding, not allocate again")
    monkeypatch.setattr(campaign.pipeline, "_add_admission", no_second_solve)
    totals = _joint(campaign, pending)
    receipts = _receipts(campaign)
    assert receipts, "nonempty actual journal path is required"
    decisions = [decision for row in receipts for decision in json.loads(row["decisions_json"])]
    assert any(decision["action"] == ManageAction.ADD_PARTIAL.value for decision in decisions), receipts
    assert totals["added"] == 1
    after = _position(campaign)
    assert after.open_quantity > before.open_quantity
    assert after.position_version > before.position_version
    assert after.protected_quantity == pytest.approx(after.open_quantity)
    add, = (trace for trace in campaign.assembled.effect_store.read_execution_traces(
        as_of=campaign.assembled.ticks._exchange_clock.now()) if trace.action is OrderAction.ADD)
    projection = campaign.assembled.effect_store.read_projection(add.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.protected_quantity == pytest.approx(projection.cumulative_filled_quantity)
    batch, = batches
    binding = batch.bindings[pending.plan.add_intent.manage_intent_id]
    fact, = _rows(campaign, "SELECT allocation_version,distribution_digest,order_quantity "
                  "FROM execution_order_facts WHERE client_order_id=?", (add.client_order_id,))
    assert (fact["allocation_version"], fact["distribution_digest"]) == (
        binding.allocation_version, binding.distribution_digest)
    bound, = _rows(campaign, "SELECT * FROM exposure_order_bindings_v1 WHERE client_order_id=?",
                   (add.client_order_id,))
    decision, = decisions
    target = decision["campaign_plan"]
    assert bound["binding_digest"] == target["target_binding_digest"]
    assert bound["parent_id"] == pending.plan.position_id
    assert bound["intent_id"] == pending.plan.add_intent.manage_intent_id
    assert bound["quantity"] == fact["order_quantity"] == projection.requested_quantity
    assert 0 < bound["quantity"] <= target["requested_quantity"]
    assert all(row["visible_at"] is not None for row in receipts)


def test_filled_campaign_add_duplicate_and_reopened_dispatcher_do_not_repeat_cash(campaign):
    assert _joint(campaign, _pending(campaign))["added"] == 1
    economics = _economics(campaign)
    for reopen in (False, True):
        if reopen:
            # Reopen SQLite handles and rebuild consumer/journal state on the same DB.
            campaign.assembled.effect_store.close()
            campaign.assembled.scenario_store.close()
            campaign.pipeline = _pipeline(campaign.assembled)
        assert _joint(campaign, _pending(campaign))["added"] == 0
        assert _economics(campaign) == economics
    assert len(_add_traces(campaign)) == 1


def _commit_unexecuted_add(campaign, monkeypatch, pending):
    with monkeypatch.context() as patch:
        def crash_after_commit(*args, **kwargs):
            raise RuntimeError("fixture crash after campaign commit before dispatch")
        patch.setattr(campaign.pipeline, "_dispatch_campaign_decision", crash_after_commit)
        errors = []
        totals = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled), _ADD_NOW, errors)
        assert totals["added"] == 0 and len(errors) == 1
        assert "fixture crash after campaign commit" in errors[0][1]
    first, = _receipts(campaign)
    assert json.loads(first["decisions_json"])[0]["action"] == ManageAction.ADD_PARTIAL.value
    return first


@pytest.mark.parametrize("with_add", [False, True])
def test_same_evidence_restores_original_unexecuted_add_after_journal_crash(campaign, monkeypatch, with_add):
    pending = _pending(campaign)
    economics = _economics(campaign)
    first = _commit_unexecuted_add(campaign, monkeypatch, pending)
    assert _economics(campaign) == economics
    _advance(campaign)
    campaign.pipeline = _pipeline(campaign.assembled)
    repeated = _pending(campaign, with_add=with_add)
    assert repeated.frame.frame_id != pending.frame.frame_id
    assert repeated.snapshot.captured_at > pending.snapshot.captured_at
    assert repeated.evidence_digest == pending.evidence_digest
    assert _joint(campaign, repeated)["added"] == 1
    latest = _receipts(campaign)[-1]
    assert latest["revision"] > first["revision"]
    assert latest["last_evidence_digest"] == first["last_evidence_digest"]
    original_decision, = json.loads(first["decisions_json"])
    selected, = json.loads(latest["decisions_json"])
    origin = selected["campaign_plan"]["add_origin"]
    assert origin["revision"] == first["revision"] and origin["decision_id"] == original_decision["decision_id"]
    original_input = json.loads(json.loads(first["snapshot_json"])["input_json"])["plans"][0]["add_intent"]
    current_input = json.loads(json.loads(latest["snapshot_json"])["input_json"])["plans"][0]["add_intent"]
    assert current_input == original_input  # full original intent, including its clocks
    add, = _add_traces(campaign)
    assert add.source_decision_id == pending.plan.add_intent.decision_id
    assert add.source_intent_id == pending.plan.add_intent.manage_intent_id
    assert add.campaign_dispatch_ref.origin_revision == first["revision"]
    assert add.campaign_dispatch_ref.origin_decision_id == original_decision["decision_id"]
    assert 0 < add.cumulative_filled_quantity <= origin["quantity_cap"]
    assert not campaign.pipeline._campaign_journal.pending_add_origins(first["trade_campaign_id"],
        as_of=campaign.assembled.ticks._exchange_clock.now())
    cash = _economics(campaign)
    _advance(campaign, mark=_ADD_MARK + 1)
    assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 0
    assert _economics(campaign) == cash


def test_expired_original_add_does_not_become_fresh_permission_on_same_evidence(campaign, monkeypatch):
    pending = _pending(campaign)
    short = replace(pending.plan.add_intent, expires_at=_ADD_NOW + timedelta(seconds=1))
    pending = replace(pending, plan=replace(pending.plan, add_intent=short))
    first = _commit_unexecuted_add(campaign, monkeypatch, pending)
    economics = _economics(campaign)
    assert _advance(campaign) == short.expires_at
    campaign.pipeline = _pipeline(campaign.assembled)
    repeated = _pending(campaign)
    assert repeated.plan.add_intent.expires_at > short.expires_at
    assert repeated.evidence_digest == pending.evidence_digest
    assert _joint(campaign, repeated)["added"] == 0
    assert _economics(campaign) == economics
    assert not campaign.pipeline._campaign_journal.pending_add_origins(first["trade_campaign_id"], as_of=short.expires_at)
    _advance(campaign, mark=_ADD_MARK + 1)
    changed = _pending(campaign)
    assert changed.evidence_digest != repeated.evidence_digest
    assert _joint(campaign, changed)["added"] == 1
    assert _add_traces(campaign)[0].campaign_dispatch_ref.origin_revision is None


def test_same_evidence_without_original_election_cannot_create_add_permission(campaign):
    held = _pending(campaign, with_add=False)
    assert _joint(campaign, held)["added"] == 0
    economics = _economics(campaign)
    _advance(campaign)
    repeated = _pending(campaign)
    assert held.evidence_digest == repeated.evidence_digest
    assert _joint(campaign, repeated)["added"] == 0
    assert _economics(campaign) == economics
    _advance(campaign, mark=_ADD_MARK + 1)
    assert _joint(campaign, _pending(campaign))["added"] == 1


def _claimed_unfilled_add(campaign, monkeypatch):
    pending = _pending(campaign)
    with monkeypatch.context() as patch:
        patch.setattr(campaign.pipeline, "_fill_add", lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError("fixture original ADD interrupted after claim")))
        errors = []
        totals = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled), _ADD_NOW, errors)
        assert totals["added"] == 0 and len(errors) == 1 and "interrupted after claim" in errors[0][1], errors
    add, = _add_traces(campaign)
    assert add.effect_state == EffectState.CLAIMED.value and add.cumulative_filled_quantity == 0
    return pending, add


def test_claimed_original_add_resumes_same_attempt_before_new_allocation(campaign, monkeypatch):
    pending, add = _claimed_unfilled_add(campaign, monkeypatch)
    targets = _rows(campaign, "SELECT * FROM exposure_targets_v1 ORDER BY decision_revision")
    _advance(campaign)
    campaign.pipeline = _pipeline(campaign.assembled)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", lambda *a, **kw: pytest.fail("existing valid attempt reallocated"))
    monkeypatch.setattr(campaign.pipeline, "_evaluate_add", lambda *a, **kw: pytest.fail("existing attempt minted fresh approval"))
    assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 1
    actual, = _add_traces(campaign)
    assert actual.client_order_id == add.client_order_id and actual.campaign_dispatch_ref == add.campaign_dispatch_ref
    assert actual.source_intent_id == pending.plan.add_intent.manage_intent_id
    assert actual.cumulative_filled_quantity == add.requested_quantity
    assert _rows(campaign, "SELECT * FROM exposure_targets_v1 ORDER BY decision_revision") == targets


def test_stale_claimed_origin_releases_then_uses_next_attempt_with_fresh_joint_approval(campaign, monkeypatch):
    pending, add = _claimed_unfilled_add(campaign, monkeypatch)
    now = _advance(campaign)
    campaign.assembled.ticks._manage_pipeline._campaign_allocator((),
        campaign.assembled.portfolio_store.current(now), now=now)
    campaign.pipeline = _pipeline(campaign.assembled)
    economics = _economics(campaign)
    assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 0
    effects = campaign.assembled.effect_store
    assert effects.outbox_state(add.client_order_id) is EffectState.DENIED
    after = _economics(campaign)
    assert {k: v for k, v in after.items() if k != "risk_reservations"} == {
        k: v for k, v in economics.items() if k != "risk_reservations"}
    row, = _rows(campaign, "SELECT state FROM risk_reservations WHERE reservation_id=?", (add.actual_reservation_id,))
    assert row["state"] == "released"
    _advance(campaign)
    assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 1
    attempts = _add_traces(campaign)
    assert len(attempts) == 2
    fresh = next(t for t in attempts if t.client_order_id != add.client_order_id)
    assert fresh.client_order_id == add.client_order_id + ":attempt-1"
    assert fresh.source_intent_id == pending.plan.add_intent.manage_intent_id
    assert fresh.campaign_dispatch_ref.origin_revision == add.campaign_dispatch_ref.campaign_revision
    assert fresh.cumulative_filled_quantity > 0


def test_ready_original_waits_through_reservation_expiry_then_retries_same_intent(campaign, monkeypatch):
    from datetime import datetime
    pending = _pending(campaign)
    effects = campaign.assembled.effect_store
    claim = effects.claim
    with monkeypatch.context() as patch:
        def before_claim(order, *args, **kwargs):
            if order.action is OrderAction.ADD:
                raise RuntimeError("fixture ADD interrupted before claim")
            return claim(order, *args, **kwargs)
        patch.setattr(effects, "claim", before_claim)
        errors = []
        campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled), _ADD_NOW, errors)
        assert len(errors) == 1 and "interrupted before claim" in errors[0][1], errors
    original, = _add_traces(campaign)
    assert effects.outbox_state(original.client_order_id) is EffectState.READY
    reservation, = _rows(campaign, "SELECT expires_at,state FROM risk_reservations WHERE reservation_id=?",
        (original.actual_reservation_id,))
    expires = datetime.fromisoformat(reservation["expires_at"])
    assert expires < pending.plan.add_intent.expires_at
    campaign.pipeline = _pipeline(campaign.assembled)
    for at in (_ADD_NOW + timedelta(seconds=1), expires):
        _publish_mark(campaign.assembled, _ADD_MARK, at)
        before = _economics(campaign)
        assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 0
        assert effects.outbox_state(original.client_order_id) is EffectState.READY
        assert _economics(campaign) == before
    _publish_mark(campaign.assembled, _ADD_MARK, expires + timedelta(microseconds=1))
    assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 1
    attempts = _add_traces(campaign)
    assert len(attempts) == 2
    # The existing resolver retires an expired READY reservation, preserving the
    # unclaimed outbox history. It does not fabricate a dispatch denial.
    assert effects.outbox_state(original.client_order_id) is EffectState.READY
    released, = _rows(campaign, "SELECT state FROM risk_reservations WHERE reservation_id=?",
        (original.actual_reservation_id,))
    assert released["state"] == "released"
    new = next(t for t in attempts if t.client_order_id != original.client_order_id)
    assert new.client_order_id == original.client_order_id + ":attempt-1"
    assert new.source_intent_id == pending.plan.add_intent.manage_intent_id
    assert new.campaign_dispatch_ref.origin_revision == original.campaign_dispatch_ref.campaign_revision
    assert new.cumulative_filled_quantity > 0


def test_resume_only_call_cannot_mint_fresh_approval_if_attempt_identity_changes(campaign, monkeypatch):
    pending = _pending(campaign)
    before = _economics(campaign)
    monkeypatch.setattr(campaign.pipeline, "_evaluate_add", lambda *a, **kw: pytest.fail("resume entered fresh risk admission"))
    assert not campaign.pipeline._execute_add(pending.plan.add_intent, pending.base_mark,
        _lease(campaign.assembled), _ADD_NOW, existing_attempt_only="earlier-physical-attempt")
    assert not _add_traces(campaign) and _economics(campaign) == before


@pytest.mark.parametrize("seal_failure", [False, True])
def test_final_risk_deferral_preserves_origin_and_recovers_its_actual_receipt(campaign, monkeypatch, seal_failure):
    from auto_trade.risk.models import RiskDecision
    pending = _pending(campaign)
    before = _economics(campaign)
    evaluate = campaign.pipeline._evaluate_add
    with monkeypatch.context() as patch:
        def refuse(*args, **kwargs):
            actual = evaluate(*args, **kwargs)
            assert actual is not None and actual.allowed  # reach the real final 06 evaluation first
            return RiskDecision(False, ("fixture_final_risk_refused",))
        patch.setattr(campaign.pipeline, "_evaluate_add", refuse)
        if seal_failure:
            patch.setattr(campaign.pipeline._campaign_journal, "recover_add_disposition",
                lambda *a, **kw: (_ for _ in ()).throw(OSError("fixture disposition seal interrupted")))
        errors = []
        totals = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled), _ADD_NOW, errors)
        assert totals["added"] == 0
        assert bool(errors) is seal_failure, errors
    receipt, = _rows(campaign, "SELECT * FROM campaign_add_dispositions_v1")
    assert receipt["reason"] == "risk_refused:fixture_final_risk_refused"
    assert (receipt["visible_at"] is None) is seal_failure
    assert _economics(campaign) == before and not _add_traces(campaign)
    now = _advance(campaign)
    campaign.pipeline = _pipeline(campaign.assembled)
    assert _joint(campaign, _pending(campaign, with_add=False))["added"] == 1
    recovered, = _rows(campaign, "SELECT * FROM campaign_add_dispositions_v1")
    assert recovered["written_at"] == receipt["written_at"]
    assert recovered["visible_at"] == (now.timestamp() if seal_failure else receipt["visible_at"])
    trace, = _add_traces(campaign)
    assert trace.source_intent_id == pending.plan.add_intent.manage_intent_id
    assert trace.campaign_dispatch_ref.origin_revision == receipt["campaign_revision"]


@pytest.mark.parametrize("corruption", ["missing", "zero", "foreign"])
def test_batch_binding_cannot_fall_back_to_another_allocation(campaign, monkeypatch, corruption):
    pending = _pending(campaign)
    allocate = campaign.pipeline._campaign_allocator
    def corrupted(requests, portfolio, *, now):
        batch = allocate(requests, portfolio, now=now)
        key = pending.plan.add_intent.manage_intent_id
        binding = batch.bindings[key]
        bindings = ({} if corruption == "missing" else {key: replace(binding,
            **({"allocated_r": 0.0} if corruption == "zero" else {"allocation_version": "foreign-solve"}))})
        return replace(batch, bindings=bindings)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", corrupted)
    before = _economics(campaign)
    errors = []
    totals = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled), _ADD_NOW, errors)
    assert totals["added"] == 0
    if corruption == "foreign":
        assert len(errors) == 1 and "allocation/distribution" in errors[0][1], errors
    else:
        assert errors == []
    receipt, = _receipts(campaign)
    assert json.loads(receipt["decisions_json"])[0]["action"] == ManageAction.ADD_PARTIAL.value
    assert _economics(campaign) == before
    assert _add_traces(campaign) == ()


def _declared_target_allocator(harness, quantity):
    """Real gate/basis/publication, with an explicit desired target fixture.

    The current free-R gate retains incumbent commitments. This input exercises
    downstream absolute reduction/cancel targets; it does not claim that the
    gate autonomously elected a reduction. Physical inventory is never replaced.
    """
    allocate = harness.assembled.ticks._manage_pipeline._campaign_allocator
    store = harness.assembled.ticks._opportunity_gate._exposure_targets_store
    def publish(requests, portfolio, *, now):
        batch = allocate(requests, portfolio, now=now)
        parent, = batch.targets.parents
        campaign_target, = batch.targets.campaigns
        symbol, = batch.targets.symbols
        basis = store.capture_book(portfolio, as_of=now)
        digest = hashlib.sha256(json.dumps((parent.parent_position_id,
            basis.decision_revision, quantity), sort_keys=True).encode()).hexdigest()
        coordinates = dict(as_of=basis.as_of, portfolio_version=basis.portfolio_version,
            reservation_version=basis.reservation_version, decision_revision=basis.decision_revision,
            binding_digest=digest)
        notional = quantity * parent.valuation_price
        targets = replace(batch.targets,
            parents=(replace(parent, **coordinates, target_notional_usdt=notional),),
            campaigns=(replace(campaign_target, **coordinates, target_notional_usdt=notional),),
            symbols=(replace(symbol, **coordinates, target_long_notional_usdt=notional),))
        store.publish(targets, basis=basis, allocation_version=f"fixture-target-{basis.decision_revision}",
            distribution_digest=digest, intent_bindings={},
            allocation_evidence={"fixture": "declared desired quantity; physical book from capture_book"})
        return replace(batch, targets=targets)
    return publish


@pytest.mark.parametrize("evidence_failure,advance_during_protection", [(False, False), (True, False), (False, True)])
def test_actual_protection_repair_precedes_campaign_allocation_even_if_evidence_fails(
    campaign, monkeypatch, evidence_failure, advance_during_protection,
):
    with monkeypatch.context() as patch:
        def fail_arm(*args, **kwargs):
            raise RuntimeError("fixture crash after real ADD fill before protection")
        patch.setattr(campaign.pipeline, "_arm_add_protection", fail_arm)
        errors = []
        campaign.pipeline._execute_campaign_plans((_pending(campaign),), _lease(campaign.assembled), _ADD_NOW, errors)
        assert len(errors) == 1 and "fixture crash after real ADD fill" in errors[0][1]
    effects = campaign.assembled.effect_store
    assert effects.total_protection_debt_quantity() > 0
    position = _position(campaign)
    pending = _pending(campaign)
    now = _advance(campaign)
    # Explicit fixture coverage through this instant, using the real watermark API.
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", now)
    observed = []
    if advance_during_protection:
        rearm = campaign.pipeline._rearm
        def later_physical_protection(*args, **kwargs):
            _advance(campaign)
            return rearm(*args, **kwargs)
        monkeypatch.setattr(campaign.pipeline, "_rearm", later_physical_protection)
    allocate = campaign.pipeline._campaign_allocator
    allocation_times = []
    def after_protection(requests, portfolio, *, now):
        observed.append(effects.total_protection_debt_quantity())
        assert observed[-1] == pytest.approx(0)
        assert portfolio.as_of == now
        allocation_times.append(now)
        return allocate(requests, portfolio, now=now)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", after_protection)
    if evidence_failure:
        def fail_evidence(*args):
            raise RuntimeError("fixture market evidence unavailable")
        monkeypatch.setattr(campaign.pipeline, "_campaign_evidence_digest", fail_evidence)
    report = campaign.pipeline.run_once(now)
    assert observed == [0.0]
    assert report.rearmed == 1 and report.added == 0
    assert _position(campaign).open_quantity == position.open_quantity
    assert effects.total_protection_debt_quantity() == pytest.approx(0)
    if evidence_failure:
        assert len(report.position_errors) == 1
        assert "normal campaign source evidence unavailable" in report.position_errors[0][1]
    else:
        assert report.position_errors == ()
    if advance_during_protection:
        assert allocation_times == [now + timedelta(seconds=1)]
        receipt = _receipts(campaign)[-1]
        assert receipt["source_cutoff"] == allocation_times[0].timestamp()
        assert receipt["written_at"] == receipt["visible_at"] == receipt["source_cutoff"]


def test_campaign_absolute_reduce_then_smaller_target_preserves_stop_continuity(campaign, monkeypatch):
    initial = _position(campaign).open_quantity
    effects = campaign.assembled.effect_store
    for fraction in (0.6, 0.3):
        now = _advance(campaign)
        before_quantity = _position(campaign).open_quantity
        pending = _pending(campaign, with_add=False)
        effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", now)
        monkeypatch.setattr(campaign.pipeline, "_campaign_allocator",
                            _declared_target_allocator(campaign, initial * fraction))
        observations = []
        supersede = campaign.pipeline._supersede
        with monkeypatch.context() as patch:
            def after_rearm(*args, **kwargs):
                current = _position(campaign)
                assert current.protected_quantity >= current.open_quantity
                observations.append(current.open_quantity)
                return supersede(*args, **kwargs)
            patch.setattr(campaign.pipeline, "_supersede", after_rearm)
            outcome = _joint(campaign, pending)
        assert outcome["reduced"] == outcome["rearmed"] == 1
        assert observations
        current = _position(campaign)
        _assert_rebalance_residual(campaign, before=before_quantity, desired=initial * fraction)
        assert current.protected_quantity == pytest.approx(current.open_quantity)
        stops = [leg for leg in current.protective_legs
                 if leg.order_kind is OrderKind.STOP_MARKET and not leg.projection.terminal]
        assert stops and all(leg.stop_price >= _STOP for leg in stops)
        receipt = _receipts(campaign)[-1]
        decision, = json.loads(receipt["decisions_json"])
        assert decision["action"] == ManageAction.PARTIAL_EXIT.value
        # Same absolute target is now satisfied, rather than another fraction-of-residual exit.
        before = _economics(campaign)
        assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 0
        assert _economics(campaign) == before
    assert _add_traces(campaign) == ()


@pytest.mark.parametrize("seam", ["capture", "commit"])
def test_actual_competing_fill_version_drift_never_executes_stale_add(campaign, monkeypatch, seam):
    pending = _pending(campaign)
    before = _position(campaign)
    journal = campaign.pipeline._campaign_journal
    original = getattr(journal, seam)
    quantities = []
    def raced(*args, **kwargs):
        result = original(*args, **kwargs)
        quantities.append(_competing_reduce(campaign))
        return result
    monkeypatch.setattr(journal, seam, raced)
    errors = []
    totals = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled), _ADD_NOW, errors)
    assert len(quantities) == 1
    assert totals["added"] == 0
    after = _position(campaign)
    assert after.open_quantity == pytest.approx(before.open_quantity - quantities[0])
    assert after.position_version > before.position_version
    assert _add_traces(campaign) == ()
    if seam == "capture":
        assert len(errors) == 1 and "changed" in errors[0][1], errors
        assert _receipts(campaign) == ()
    else:
        assert errors == []
        assert len(_receipts(campaign)) == 1


def test_unsealed_campaign_decision_cannot_dispatch_and_recovery_keeps_original_write(campaign, monkeypatch):
    journal = campaign.pipeline._campaign_journal
    before = _economics(campaign)
    with monkeypatch.context() as patch:
        def fail_seal(*args):
            raise RuntimeError("fixture campaign seal failure")
        patch.setattr(journal, "_seal_row", fail_seal)
        errors = []
        totals = campaign.pipeline._execute_campaign_plans((_pending(campaign),), _lease(campaign.assembled), _ADD_NOW, errors)
        assert totals["added"] == 0 and len(errors) == 1
        assert "fixture campaign seal failure" in errors[0][1]
    row, = _receipts(campaign)
    assert row["visible_at"] is None
    assert journal.latest(row["trade_campaign_id"], as_of=_ADD_NOW) is None
    assert _economics(campaign) == before
    recovered_at = _advance(campaign)
    reopened = CampaignManagementJournal(journal.path, clock=lambda: recovered_at)
    receipt = reopened.recover(row["trade_campaign_id"])
    assert receipt.written_at.timestamp() == row["written_at"]
    assert receipt.visible_at == recovered_at
    assert reopened.latest(row["trade_campaign_id"], as_of=_ADD_NOW) is None
    assert reopened.latest(row["trade_campaign_id"], as_of=recovered_at) == receipt
    assert _economics(campaign) == before


def _pending_reduce(harness, monkeypatch, *, kind="campaign"):
    initial = _position(harness).open_quantity
    harness.pipeline._campaign_allocator = _declared_target_allocator(harness, initial * 0.6)
    captured = []
    with monkeypatch.context() as patch:
        def before_fill(coid, *args, **kwargs):
            captured.append(coid)
            raise RuntimeError("fixture reduce interrupted before first fill")
        patch.setattr(harness.pipeline, "_fill_reduce", before_fill)
        if kind == "normal":
            pending = _pending(harness, with_add=False, facts=(SituationFact(
                Situation.ADVERSE_LIQUIDITY_SHIFT,
                _ADD_NOW,
                ("fixture:ordinary-normal-exit",),
            ),))
            decision = replace(pending.plan.decision, proposed_geometry=ProposedGeometry(exit_fraction=0.4))
            directive = build_reduce_directive(decision, pending.frame, issued_at=_ADD_NOW,
                                               ttl_sec=300.0)
            plan = replace(pending.plan, decision=decision, directive=directive)
            with pytest.raises(RuntimeError, match="fixture reduce interrupted"):
                harness.pipeline._execute_plan(plan, pending.position, _ADD_MARK,
                    _lease(harness.assembled), _ADD_NOW, snapshot=pending.snapshot)
        else:
            pending = _pending(harness, with_add=False, facts=(SituationFact(
                Situation.LIQUIDATION_IMMINENT, _ADD_NOW, ("fixture:P0-source",)),) if kind == "p0" else None)
            errors = []
            harness.pipeline._execute_campaign_plans((pending,), _lease(harness.assembled), _ADD_NOW, errors)
            assert len(errors) == 1 and "fixture reduce interrupted" in errors[0][1], errors
    coid, = captured
    effects = harness.assembled.effect_store
    assert effects.outbox_state(coid) is EffectState.CLAIMED
    projection = effects.read_projection(coid)
    assert projection.status is ExecutionStatus.PREPARED and projection.cumulative_filled_quantity == 0
    assert _position(harness).open_quantity == initial
    return coid


def test_new_target_cancels_only_actual_unfilled_ordinary_campaign_reduce(campaign, monkeypatch):
    coid = _pending_reduce(campaign, monkeypatch)
    economics = _economics(campaign)
    now = _advance(campaign)
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, _position(campaign).open_quantity)
    effects = campaign.assembled.effect_store
    identities = []
    identity_reader = effects.read_execution_order_identity
    with monkeypatch.context() as patch:
        def identity(order_id, *, as_of):
            result = identity_reader(order_id, as_of=as_of)
            identities.append((order_id, as_of, result))
            return result
        patch.setattr(effects, "read_execution_order_identity", identity)
        patch.setattr(effects, "read_execution_traces", lambda **kwargs: pytest.fail("cancel scanned execution history"))
        pending = _pending(campaign, with_add=False)
        assert not any(_joint(campaign, pending).values())
    assert identities == [(coid, now, (pending.plan.position_id, OrderAction.REDUCE))]
    assert effects.outbox_state(coid) is EffectState.DENIED
    assert effects.read_projection(coid).cumulative_filled_quantity == 0
    assert _economics(campaign) == economics
    receipt = _receipts(campaign)[-1]
    decision, = json.loads(receipt["decisions_json"])
    assert decision["action"] == ManageAction.CANCEL_RESTING.value
    request, = decision["campaign_plan"]["cancel_requests"]
    assert request[0] == coid
    assert _position(campaign).protected_quantity == pytest.approx(_position(campaign).open_quantity)
    # A restart cannot resume-fill an exit whose newer exact target cancelled it.
    campaign.pipeline = _pipeline(campaign.assembled)
    assert not any(_joint(campaign, _pending(campaign, with_add=False)).values())
    assert _economics(campaign) == economics


@pytest.mark.parametrize("fault", ["normal", "p0", "filled", "target_drift"])
def test_campaign_cancel_cannot_take_ownership_of_other_or_changed_reductions(campaign, monkeypatch, fault):
    coid = _pending_reduce(campaign, monkeypatch, kind=fault if fault in {"normal", "p0"} else "campaign")
    effects = campaign.assembled.effect_store
    lease = _lease(campaign.assembled)
    def actual_fill():
        projection = effects.read_projection(coid)
        effects.record_execution(ExecutionEvent(event_id="partial-before-cancel", client_order_id=coid,
            exchange_order_id="shadow-partial-before-cancel", status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=projection.requested_quantity / 2,
            average_fill_price=_ADD_MARK, source_sequence=1, observed_at=_ADD_NOW,
            fee_quote=0.0, liquidity_role="taker"), lease)
    if fault == "filled":
        actual_fill()
    before_projection = effects.read_projection(coid)
    before_state = effects.outbox_state(coid)
    economics = _economics(campaign)
    now = _advance(campaign)
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, _position(campaign).open_quantity)
    if fault == "target_drift":
        commit = campaign.pipeline._campaign_journal.commit
        def supersede_after_commit(*args, **kwargs):
            receipt = commit(*args, **kwargs)
            campaign.assembled.ticks._manage_pipeline._campaign_allocator((),
                campaign.assembled.portfolio_store.current(now), now=now)
            return receipt
        monkeypatch.setattr(campaign.pipeline._campaign_journal, "commit", supersede_after_commit)
    errors = []
    totals = campaign.pipeline._execute_campaign_plans((_pending(campaign, with_add=False),),
        lease, now, errors)
    assert not any(totals.values())
    if fault == "filled":
        # The existing synchronous taker partial contract has no executable R
        # despite CLAIMED + PARTIALLY_FILLED. The book must not propose its cancel.
        assert before_state is EffectState.CLAIMED
        assert before_projection.status is ExecutionStatus.PARTIALLY_FILLED
        assert errors == []
        receipt = _receipts(campaign)[-1]
        assert json.loads(receipt["decisions_json"]) == []
        assert json.loads(receipt["snapshot_json"])["view"]["parents"][0]["pending_orders"] == []
    else:
        assert len(errors) == 1, errors
        expected = {"normal": "not a recorded campaign action", "p0": "protective or current exit",
                    "target_drift": "target changed"}
        assert expected[fault] in errors[0][1], errors
    assert effects.outbox_state(coid) is before_state
    assert effects.read_projection(coid) == before_projection
    assert _economics(campaign) == economics


@pytest.mark.parametrize("situation", [Situation.LIQUIDATION_IMMINENT, Situation.THESIS_DISQUALIFIER_FIRED])
def test_urgent_full_close_uses_actual_inventory_despite_unfilled_ordinary_reduction(campaign, monkeypatch, situation):
    coid = _pending_reduce(campaign, monkeypatch)
    effects = campaign.assembled.effect_store
    before = _position(campaign)
    old = effects.read_projection(coid)
    assert 0 < old.requested_quantity < before.open_quantity
    now = _advance(campaign)
    pending = _pending(campaign, with_add=False, facts=(SituationFact(situation, now, ("fixture:urgent-actual-close",)),))
    totals = _joint(campaign, pending)
    assert totals["flattened"] == 1
    assert not effects.read_open_protective_positions()
    decision, = json.loads(_receipts(campaign)[-1]["decisions_json"])
    assert decision["action"] == ManageAction.FULL_EXIT.value
    assert decision["campaign_plan"]["requested_quantity"] == before.open_quantity
    reductions = tuple(t for t in effects.read_execution_traces(as_of=now) if t.action is OrderAction.REDUCE)
    assert len(reductions) == 2
    assert sum(t.cumulative_filled_quantity for t in reductions) == before.open_quantity
    assert effects.read_projection(coid) == old  # pending intent was not counted as a fill
    economics = _economics(campaign)
    with pytest.raises(ApprovalConflict, match="campaign_dispatch_decision_superseded"):
        effects.record_execution(ExecutionEvent(event_id="stale-reduce-after-urgent-close", client_order_id=coid,
            exchange_order_id="shadow-stale-reduce-after-urgent-close", status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=old.requested_quantity, average_fill_price=_ADD_MARK,
            source_sequence=1, observed_at=now, fee_quote=0.0, liquidity_role="taker"), _lease(campaign.assembled))
    assert _economics(campaign) == economics


def test_absolute_positive_target_retains_small_legal_residual_and_protection(campaign, monkeypatch):
    # Explicit desired-target fixture, not a claim that today's normal fraction
    # producer elects this ratio. Every subsequent gate/journal/effect is real.
    before = _position(campaign)
    desired = .0000005
    source = campaign.pipeline._bracket_source
    current = source.current
    monkeypatch.setattr(source, "current", lambda symbol, at: replace(current(symbol, at), step_size=.0000001))
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, desired)
    pending = _pending(campaign, with_add=False)
    campaign.assembled.effect_store.advance_protective_eval_watermark(pending.plan.position_id, "3m", pending.frame.observed_at)
    totals = _joint(campaign, pending)
    assert totals["reduced"] == totals["rearmed"] == 1 and totals["flattened"] == 0
    remaining = _assert_rebalance_residual(campaign, before=before.open_quantity, desired=desired)
    assert remaining.open_quantity > 0
    assert remaining.protected_quantity == pytest.approx(remaining.open_quantity, rel=0, abs=1e-14)
    assert remaining.open_quantity / before.open_quantity < .0001
    decision, = json.loads(_receipts(campaign)[-1]["decisions_json"])
    assert decision["action"] == ManageAction.PARTIAL_EXIT.value
    cash = _economics(campaign)
    campaign.pipeline = _pipeline(campaign.assembled)
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, desired)
    _advance(campaign)
    assert not any(_joint(campaign, _pending(campaign, with_add=False)).values())
    assert _economics(campaign) == cash


def test_unexecuted_campaign_reduce_cannot_fill_after_new_journal_commit(campaign, monkeypatch):
    coid = _pending_reduce(campaign, monkeypatch)
    effects = campaign.assembled.effect_store
    projection = effects.read_projection(coid)
    economics = _economics(campaign)
    now = _advance(campaign)
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, _position(campaign).open_quantity)
    commit = campaign.pipeline._campaign_journal.commit
    lease = _lease(campaign.assembled)
    denied = []
    def race(*args, **kwargs):
        receipt = commit(*args, **kwargs)
        with pytest.raises(ApprovalConflict, match="campaign_dispatch_decision_superseded"):
            effects.record_execution(ExecutionEvent(event_id="unexecuted-stale-taker",
                client_order_id=coid, exchange_order_id="shadow-unexecuted-stale-taker",
                status=ExecutionStatus.PARTIALLY_FILLED,
                cumulative_filled_quantity=projection.requested_quantity / 2,
                average_fill_price=_ADD_MARK, source_sequence=1, observed_at=now,
                fee_quote=0.0, liquidity_role="taker"), lease)
        assert effects.read_projection(coid) == projection
        assert _economics(campaign) == economics
        denied.append(coid)
        return receipt
    monkeypatch.setattr(campaign.pipeline._campaign_journal, "commit", race)
    errors = []
    totals = campaign.pipeline._execute_campaign_plans((_pending(campaign, with_add=False),), lease, now, errors)
    assert not any(totals.values()) and not errors, errors
    assert denied == [coid]
    assert effects.outbox_state(coid) is EffectState.DENIED  # newer cancellation still executes
    assert effects.read_projection(coid).cumulative_filled_quantity == 0
    assert _economics(campaign) == economics


@pytest.mark.parametrize("boundary", ["commit", "prepare", "fill"])
@pytest.mark.parametrize("fault", ["successor", "expiry"])
def test_original_reduction_authority_is_rechecked_at_actual_effect_boundary(
    campaign, monkeypatch, boundary, fault,
):
    from auto_trade.risk.models import ExposureDemandValidity
    pending = _ordinary_reduction(campaign)
    before = _position(campaign)
    economics = _economics(campaign)
    effects = campaign.assembled.effect_store
    allocate = campaign.pipeline._campaign_allocator
    changed = []
    if fault == "expiry":
        def window(requests, portfolio, *, now, target_requests=()):
            adapted = tuple(replace(request, demand=replace(request.demand,
                validity_kind=ExposureDemandValidity.WINDOW, episode_id=None,
                expires_at=now + timedelta(seconds=1))) for request in target_requests)
            return allocate(requests, portfolio, now=now, target_requests=adapted)
        monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", window)
    def mutate():
        assert not changed  # race fires once at the actual effect boundary
        now = campaign.assembled.ticks._exchange_clock.now()
        if fault == "successor":
            newer = _ordinary_reduction(campaign, fraction=.7, evidence="fixture:stronger-after-election")
            portfolio = campaign.assembled.portfolio_store.current(now)
            requests = campaign.pipeline._campaign_target_requests((newer,), portfolio, now)
            assert len(requests) == 1
            batch = allocate((), portfolio, now=now, target_requests=requests)
            assert batch.targets.parents[0].target_notional_usdt == pytest.approx(
                before.open_quantity * .3 * batch.targets.parents[0].valuation_price)
        else:
            now = _advance(campaign)
            _, sources = effects.read_management_exposure_basis(as_of=now)
            demand = sources[pending.plan.position_id].demand
            assert demand.expires_at == now and demand.status_at(now) == "expired"
        assert _position(campaign).position_version == before.position_version
        changed.append(fault)
    if boundary == "commit":
        commit = campaign.pipeline._campaign_journal.commit
        def before_prepare(*args, **kwargs):
            receipt = commit(*args, **kwargs)
            mutate()
            return receipt
        monkeypatch.setattr(campaign.pipeline._campaign_journal, "commit", before_prepare)
    elif boundary == "prepare":
        prepare = effects.prepare_management
        def before_claim(order, **kwargs):
            result = prepare(order, **kwargs)
            if order.action is OrderAction.REDUCE:
                mutate()
            return result
        monkeypatch.setattr(effects, "prepare_management", before_claim)
    else:
        record = campaign.pipeline._record_execution_batch
        def before_fill(events, *args, **kwargs):
            if any(event.client_order_id.startswith("mng-reduce:") for event in events):
                mutate()
            return record(events, *args, **kwargs)
        monkeypatch.setattr(campaign.pipeline, "_record_execution_batch", before_fill)
    errors = []
    totals = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled),
        pending.frame.observed_at, errors)
    assert changed == [fault]
    assert not any(totals.values())
    assert _position(campaign).open_quantity == before.open_quantity
    assert _economics(campaign) == economics
    assert all("campaign_dispatch_" in error for _, error in errors), errors
    reductions = tuple(t for t in effects.read_execution_traces(
        as_of=campaign.assembled.ticks._exchange_clock.now()) if t.action is OrderAction.REDUCE)
    if boundary == "commit":
        assert not reductions
    else:
        assert len(reductions) == 1 and reductions[0].campaign_dispatch_ref is not None
        assert not reductions[0].fill_event_ids


@pytest.fixture
def resting_campaign(tmp_path, monkeypatch):
    materialize = SatisfiableAnchorBlueprint.materialize
    def passive_candidate(*args, **kwargs):
        candidate = materialize(*args, **kwargs)
        return replace(candidate, legs=tuple(replace(leg,
            execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED) for leg in candidate.legs))
    monkeypatch.setattr(SatisfiableAnchorBlueprint, "materialize", passive_candidate)
    config = _config()
    fields = ("max_trade_risk_fraction", "max_portfolio_heat_fraction", "max_cluster_heat_fraction",
              "max_total_margin_fraction")
    tuning = {f"risk.{name}": getattr(_ADD_LIMITS, name) for name in fields}
    tuning.update({f"risk.style_base_r_{style}": value for style, value in _ADD_LIMITS.style_base_r.items()})
    config = replace(config, numeric_tuning={**config.numeric_tuning, **tuning,
                                           "risk.max_symbol_notional_fraction": 0.5})
    assembled, weapons, _ = _build(tmp_path, config=config)
    try:
        _boot(assembled)
        _run_pinned_scan(assembled, weapons, config)
        intent, = _walk_leg_to_intent(assembled, weapons, assembled.snapshot_registry.latest())
        _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
        entry = assembled.ticks._entry_pipeline
        # Explicit measured route-cost fixture; election, risk, prepare, accept,
        # tape settlement and interim protection are all actual consumers.
        entry._passive_measurement_store = None
        entry._passive_statistics_source = lambda *args: PassiveFillStatistics(0.9, 0.0, 0.0, 12)
        entry._book_source = _CurrentBookReceipt(assembled)
        report = entry.run_once(_ADD_NOW)
        assert report.resting == 1 and report.filled == 0, report
        coid = _client_order_id(intent)
        row = assembled.effect_store.read_passive_order(coid)
        filled = assembled.effect_store.read_projection(coid).requested_quantity * 0.4
        later = _ADD_NOW + timedelta(seconds=1)
        assembled.ticks._exchange_clock.advance_to(later)
        assert assembled.effect_store.advance_passive_order(coid,
            state=PassiveTapeState(0.0, filled, -1.0, 1, later),
            coverage_as_of=later, expected_version=row.version)
        assert entry.run_once(later).resting == 1
        projection = assembled.effect_store.read_projection(coid)
        assert projection.status is ExecutionStatus.PARTIALLY_FILLED
        assert projection.cumulative_filled_quantity == filled
        assert projection.protected_quantity == pytest.approx(filled)
        yield SimpleNamespace(assembled=assembled, pipeline=_pipeline(assembled), entry=intent,
                              entry_id=coid, initial=projection)
    finally:
        assembled.close()


def test_cancel_request_keeps_actual_pending_increase_and_reserved_risk(resting_campaign):
    campaign = resting_campaign
    position = _position(campaign)
    effects = campaign.assembled.effect_store
    coid = campaign.entry_id
    projection = effects.read_projection(coid)
    remaining = projection.requested_quantity - projection.cumulative_filled_quantity
    assert remaining > 0
    economics = _economics(campaign)
    reservation, = _rows(campaign, "SELECT r.* FROM risk_reservations r JOIN effect_approvals a "
                                  "USING(reservation_id) WHERE a.client_order_id=?", (coid,))
    assert reservation["residual_risk_cash"] > 0 and reservation["residual_notional"] > 0
    now = _advance(campaign)
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, position.open_quantity)
    assert not any(_joint(campaign, _pending(campaign, with_add=False)).values())
    requested = effects.read_passive_order(coid)
    assert requested.working and requested.cancel_requested_at == now
    assert requested.coverage_as_of < requested.cancel_requested_at
    assert effects.read_projection(coid) == projection
    first = json.loads(_receipts(campaign)[-1]["snapshot_json"])["view"]
    assert first["pending_risk_cash"] > 0
    assert _economics(campaign) == economics
    _advance(campaign)
    campaign.pipeline = _pipeline(campaign.assembled)
    campaign.pipeline._campaign_allocator = _declared_target_allocator(campaign, position.open_quantity)
    assert not any(_joint(campaign, _pending(campaign)).values())
    second = json.loads(_receipts(campaign)[-1]["snapshot_json"])["view"]
    assert second["pending_risk_cash"] == first["pending_risk_cash"]
    pending_order, = second["parents"][0]["pending_orders"]
    assert pending_order["order_id"] == coid
    assert pending_order["cancel_pending"] is True and pending_order["kind"] == "increase"
    # Pending entry notional remains anchored to the entry order's reference, not the ADD rung mark.
    assert pending_order["remaining_notional_usdt"] == remaining * _ENTRY_HIGH
    assert effects.read_passive_order(coid) == requested
    assert _economics(campaign) == economics
    assert _position(campaign).open_quantity == position.open_quantity


def test_actual_tighten_directive_does_not_suppress_subsequent_campaign_p1_full_exit(campaign):
    now = _advance(campaign)
    pending = _pending(campaign, with_add=False, facts=(SituationFact(
        Situation.TREND_ALIVE, now, ("fixture:normal-tighten",)),))
    decision = replace(
        pending.plan.decision,
        proposed_geometry=ProposedGeometry(stop_price=_LOSS_SIDE_TIGHTEN),
    )
    directive = build_tighten_directive(decision, pending.frame, issued_at=now, ttl_sec=300).directive
    assert directive is not None
    plan = replace(pending.plan, decision=decision, directive=directive)
    effects = campaign.assembled.effect_store
    effects.advance_protective_eval_watermark(plan.position_id, "3m", now)
    outcome = campaign.pipeline._execute_plan(plan, pending.position, _ADD_MARK,
        _lease(campaign.assembled), now, snapshot=pending.snapshot)
    assert outcome.rearmed and not outcome.flattened and not outcome.reduced
    tightened = _position(campaign)
    assert tightened.open_quantity == pending.position.open_quantity
    assert tightened.position_version == pending.position.position_version
    assert tightened.protected_quantity == pytest.approx(tightened.open_quantity)
    assert min(leg.stop_price for leg in tightened.protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET and not leg.projection.terminal
    ) == _LOSS_SIDE_TIGHTEN
    # A later P1 source is supplied to the real campaign election while the
    # normal plan still carries its successfully executed protection directive.
    facts = (SituationFact(Situation.THESIS_DISQUALIFIER_FIRED, now, ("fixture:hard-invalidation",)),)
    pending = replace(pending, position=tightened, plan=replace(plan, firing_facts=facts))
    assert pending.plan.directive is directive
    totals = _joint(campaign, pending)
    assert totals["flattened"] == 1 and totals["added"] == 0
    assert effects.read_open_protective_positions() == ()
    receipt = _receipts(campaign)[-1]
    recorded, = json.loads(receipt["decisions_json"])
    assert recorded["action"] == ManageAction.FULL_EXIT.value
    assert recorded["situation"] == Situation.THESIS_DISQUALIFIER_FIRED.value
    reduce_trace, = tuple(t for t in effects.read_execution_traces(as_of=now) if t.action is OrderAction.REDUCE)
    projection = effects.read_projection(reduce_trace.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == tightened.open_quantity


@pytest.mark.parametrize("delta,quantity", [(.0005, 0.0), (.001, .001), (.0025, .002), (.005, .005)])
def test_actual_campaign_lot_grid_preserves_order_quantity_and_repeat_economics(campaign, monkeypatch, delta, quantity):
    from auto_trade.position.models import campaign_rebalance_bracket_digest

    effects = campaign.assembled.effect_store
    now = _advance(campaign)
    pending = _pending(campaign, with_add=False)
    before = _position(campaign)
    desired = before.open_quantity - delta
    bracket = campaign.pipeline._bracket_source.current(before.symbol, now)
    assert bracket.step_size == .001
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", now)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", _declared_target_allocator(campaign, desired))
    economics = _economics(campaign)
    totals = _joint(campaign, pending)
    receipt = _receipts(campaign)[-1]
    snapshot = json.loads(receipt["snapshot_json"])
    saved = snapshot["view"]["rebalance_bracket"]
    assert saved["as_of"] == bracket.as_of.isoformat()
    assert saved["expires_at"] == bracket.expires_at.isoformat()
    assert saved == json.loads(snapshot["input_json"])["rebalance_bracket"]
    target = json.loads(snapshot["input_json"])["target"]
    assert target["target_notional_usdt"] == desired * target["valuation_price"]
    if quantity == 0:
        assert totals["reduced"] == 0 and json.loads(receipt["decisions_json"]) == []
        assert _economics(campaign) == economics
    else:
        assert totals["reduced"] == totals["rearmed"] == 1
        decision, = json.loads(receipt["decisions_json"])
        action = decision["campaign_plan"]
        assert action["rebalance_bracket_digest"] == campaign_rebalance_bracket_digest(bracket)
        assert action["rebalance_bracket_version"] == bracket.version
        assert action["requested_quantity"] == quantity
        trace, = (t for t in effects.read_execution_traces(as_of=now) if t.action is OrderAction.REDUCE)
        projection = effects.read_projection(trace.client_order_id)
        fact, = _rows(campaign, "SELECT order_quantity FROM execution_order_facts WHERE client_order_id=?",
                      (trace.client_order_id,))
        fill, = _rows(campaign, "SELECT quantity FROM shadow_account_fills WHERE client_order_id=?",
                      (trace.client_order_id,))
        assert projection.requested_quantity == fact["order_quantity"] == fill["quantity"] == quantity
        assert projection.cumulative_filled_quantity == quantity
        after = _assert_rebalance_residual(campaign, before=before.open_quantity, desired=desired)
        assert after.protected_quantity == pytest.approx(after.open_quantity)
        assert all(leg.stop_price >= _STOP for leg in after.protective_legs
                   if leg.order_kind is OrderKind.STOP_MARKET and not leg.projection.terminal)
    for reopen in (False, True):
        if reopen:
            campaign.pipeline = _pipeline(campaign.assembled)
            monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", _declared_target_allocator(campaign, desired))
            _advance(campaign)
        economic_after = _economics(campaign)
        assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 0
        assert _economics(campaign) == economic_after


@pytest.mark.parametrize("fault", ["missing", "future", "expired", "symbol", "version"])
def test_actual_missing_or_unusable_bracket_does_not_issue_optional_partial(campaign, monkeypatch, fault):
    now = _advance(campaign)
    position = _position(campaign)
    original = campaign.pipeline._bracket_source.current(position.symbol, now)
    bracket = {
        "missing": None,
        "future": replace(original, as_of=now + timedelta(microseconds=1)),
        "expired": replace(original, as_of=now - timedelta(seconds=2), expires_at=now - timedelta(microseconds=1)),
        "symbol": replace(original, symbol="ETHUSDT"),
        "version": replace(original, version="fixture-other-version"),
    }[fault]
    monkeypatch.setattr(campaign.pipeline._bracket_source, "current", lambda *_: bracket)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator",
                        _declared_target_allocator(campaign, position.open_quantity - .005))
    before = _economics(campaign)
    assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 0
    assert _economics(campaign) == before
    snapshot = json.loads(_receipts(campaign)[-1]["snapshot_json"])
    assert snapshot["view"]["rebalance_bracket"] is None


@pytest.mark.parametrize("mode", ["p0", "p1", "terminal"])
def test_actual_missing_bracket_and_large_floor_never_block_full_close(campaign, monkeypatch, mode):
    now = _advance(campaign)
    initial = _position(campaign)
    pending = _pending(campaign, with_add=False, facts=None if mode == "terminal" else (SituationFact(
        Situation.LIQUIDATION_IMMINENT if mode == "p0" else Situation.THESIS_DISQUALIFIER_FIRED,
        now, ("fixture:urgent-no-bracket",)),))
    def unavailable(*_):
        raise RuntimeError("fixture bracket source unavailable")
    monkeypatch.setattr(campaign.pipeline._bracket_source, "current", unavailable)
    if mode == "terminal":
        monkeypatch.setattr(campaign.pipeline, "_campaign_allocator", _declared_target_allocator(campaign, 0.0))
    capture = campaign.pipeline._campaign_journal.capture
    def high_floor(**kwargs):
        return capture(**dict(kwargs, rebalance_floor_notional_usdt=1e12))
    monkeypatch.setattr(campaign.pipeline._campaign_journal, "capture", high_floor)
    assert _joint(campaign, pending)["flattened"] == 1
    effects = campaign.assembled.effect_store
    assert effects.read_open_protective_positions() == ()
    trace, = (t for t in effects.read_execution_traces(as_of=now) if t.action is OrderAction.REDUCE)
    projection = effects.read_projection(trace.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == initial.open_quantity
    recorded, = json.loads(_receipts(campaign)[-1]["decisions_json"])
    assert recorded["campaign_plan"]["rebalance_bracket_digest"] is None


@pytest.mark.parametrize("fault", ["version", "step", "expired_origin"])
def test_actual_partial_rechecks_current_bracket_without_renewing_original_source(campaign, monkeypatch, fault):
    now = _advance(campaign)
    position = _position(campaign)
    source = campaign.pipeline._bracket_source
    current = source.current
    if fault == "expired_origin":
        monkeypatch.setattr(source, "current", lambda symbol, at: replace(current(symbol, at),
            expires_at=at + timedelta(milliseconds=500)))
    original = source.current(position.symbol, now)
    monkeypatch.setattr(campaign.pipeline, "_campaign_allocator",
                        _declared_target_allocator(campaign, position.open_quantity - .005))
    commit = campaign.pipeline._campaign_journal.commit
    def drift(*args, **kwargs):
        receipt = commit(*args, **kwargs)
        if fault == "expired_origin":
            _advance(campaign)
        else:
            monkeypatch.setattr(source, "current", lambda symbol, at: replace(current(symbol, at),
                **({"version": "fixture-drifted"} if fault == "version" else {"step_size": .002})))
        return receipt
    monkeypatch.setattr(campaign.pipeline._campaign_journal, "commit", drift)
    economics = _economics(campaign)
    assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 0
    assert _economics(campaign) == economics
    row = _receipts(campaign)[-1]
    decision, = json.loads(row["decisions_json"])
    assert decision["campaign_plan"]["requested_quantity"] == .005  # actual elected path reached
    saved = json.loads(row["snapshot_json"])["view"]["rebalance_bracket"]
    assert saved["version"] == original.version
    assert saved["as_of"] == original.as_of.isoformat()
    assert saved["expires_at"] == original.expires_at.isoformat()
    assert row["visible_at"] is not None


def test_committed_unsealed_target_recovers_before_hold_source_read(campaign, monkeypatch):
    pending = _ordinary_reduction(campaign)
    effects = campaign.assembled.effect_store
    store = campaign.assembled.ticks._opportunity_gate._exposure_targets_store
    economics = _economics(campaign)
    with monkeypatch.context() as patch:
        seal = store._seal
        def seal_failed(digest):
            row, = _rows(campaign, "SELECT visible_at FROM exposure_targets_v1 WHERE binding_digest=?", (digest,))
            if row["visible_at"] is None:
                raise RuntimeError("fixture target committed but seal failed")
            return seal(digest)  # startup recovery of the already sealed entry target
        patch.setattr(store, "_seal", seal_failed)
        errors = []
        campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled),
            pending.frame.observed_at, errors)
        assert len(errors) == 1 and "target committed but seal failed" in errors[0][1]
    assert _economics(campaign) == economics
    source_row, = _rows(campaign, "SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1")
    assert source_row["visible_at"] is None
    payload = json.loads(source_row["payload_json"])
    origin = payload["desired_sources"][pending.plan.position_id]["source"]
    campaign.pipeline = _pipeline(campaign.assembled)
    now = _advance(campaign)
    effects.advance_protective_eval_watermark(pending.plan.position_id, "3m", now)
    before_quantity = _position(campaign).open_quantity
    assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 1
    _owners, restored = effects.read_management_exposure_basis(as_of=now)
    assert restored[pending.plan.position_id].demand.desired_quantity == origin["demand"]["desired_quantity"]
    assert restored[pending.plan.position_id].demand.available_at.isoformat() == origin["demand"]["available_at"]
    assert restored[pending.plan.position_id].decision.decision_id == origin["decision"]["decision_id"]
    sealed, = _rows(campaign, "SELECT * FROM exposure_targets_v1 WHERE binding_digest=?", (source_row["binding_digest"],))
    assert sealed["written_at"] == source_row["written_at"]
    assert sealed["payload_json"] == source_row["payload_json"]
    assert sealed["visible_at"] == now.timestamp()
    current = _assert_rebalance_residual(campaign, before=before_quantity,
        desired=origin["demand"]["desired_quantity"])
    assert current.protected_quantity == pytest.approx(current.open_quantity)
    economics = _economics(campaign)
    assert _joint(campaign, _pending(campaign, with_add=False))["reduced"] == 0
    assert _economics(campaign) == economics


@pytest.mark.parametrize("missing", [False, True])
def test_paired_recovery_failure_stops_before_ordinary_source_reads(campaign, monkeypatch, missing):
    pending = _pending(campaign, with_add=False)
    def recovery_failed():
        raise RuntimeError("fixture recovery failed")
    monkeypatch.setattr(campaign.pipeline, "_campaign_source_recovery", None if missing else recovery_failed)
    def must_not_read(*_args, **_kwargs):
        pytest.fail("ordinary source/portfolio read occurred before recovery")
    monkeypatch.setattr(campaign.pipeline._portfolio_port, "current", must_not_read)
    monkeypatch.setattr(campaign.pipeline, "_campaign_target_requests", must_not_read)
    monkeypatch.setattr(campaign.pipeline, "_fresh_position", must_not_read)
    errors = []
    before = _economics(campaign)
    result = campaign.pipeline._execute_campaign_plans((pending,), _lease(campaign.assembled),
        pending.frame.observed_at, errors)
    assert not any(result.values())
    assert len(errors) == 1
    assert ("campaign source recovery unavailable" if missing else "fixture recovery failed") in errors[0][1]
    assert _economics(campaign) == before


def test_recovery_advances_knowledge_before_portfolio_and_preserves_repaired_protection(campaign, monkeypatch):
    with monkeypatch.context() as patch:
        def fail_arm(*_args, **_kwargs):
            raise RuntimeError("fixture ADD fill before protection")
        patch.setattr(campaign.pipeline, "_arm_add_protection", fail_arm)
        errors = []
        campaign.pipeline._execute_campaign_plans((_pending(campaign),), _lease(campaign.assembled), _ADD_NOW, errors)
        assert len(errors) == 1 and "fixture ADD fill before protection" in errors[0][1]
    effects = campaign.assembled.effect_store
    assert effects.total_protection_debt_quantity() > 0
    now = _advance(campaign)
    effects.advance_protective_eval_watermark(campaign.pipeline._position_id(_position(campaign)), "3m", now)
    recover = campaign.pipeline._campaign_source_recovery
    seen = []
    def after_protection():
        assert effects.total_protection_debt_quantity() == pytest.approx(0)
        recover()
        seen.append(_advance(campaign))
    monkeypatch.setattr(campaign.pipeline, "_campaign_source_recovery", after_protection)
    report = campaign.pipeline.run_once(now)
    assert report.position_errors == ()
    assert report.rearmed == 1 and report.added == 0
    assert seen == [now + timedelta(seconds=1)]
    row = _receipts(campaign)[-1]
    assert row["source_cutoff"] == seen[0].timestamp()
    assert effects.total_protection_debt_quantity() == pytest.approx(0)


def test_recovery_failure_retains_actual_protection_outcome(campaign, monkeypatch):
    with monkeypatch.context() as patch:
        def fail_arm(*_args, **_kwargs):
            raise RuntimeError("fixture ADD fill before protection")
        patch.setattr(campaign.pipeline, "_arm_add_protection", fail_arm)
        errors = []
        campaign.pipeline._execute_campaign_plans((_pending(campaign),), _lease(campaign.assembled), _ADD_NOW, errors)
        assert len(errors) == 1 and "fixture ADD fill before protection" in errors[0][1]
    effects = campaign.assembled.effect_store
    assert effects.total_protection_debt_quantity() > 0
    now = _advance(campaign)
    position = _position(campaign)
    effects.advance_protective_eval_watermark(campaign.pipeline._position_id(position), "3m", now)
    def failed():
        assert effects.total_protection_debt_quantity() == pytest.approx(0)
        raise RuntimeError("fixture recovery remains unavailable")
    monkeypatch.setattr(campaign.pipeline, "_campaign_source_recovery", failed)
    report = campaign.pipeline.run_once(now)
    assert report.rearmed == 1 and report.added == 0
    assert len(report.position_errors) == 1 and "fixture recovery remains unavailable" in report.position_errors[0][1]
    assert effects.total_protection_debt_quantity() == pytest.approx(0)
    assert _position(campaign).open_quantity == position.open_quantity


def test_recovery_failure_cannot_precede_or_erase_actual_urgent_full_close(campaign, monkeypatch):
    effects = campaign.assembled.effect_store
    before = _position(campaign)
    monkeypatch.setattr(campaign.pipeline, "_kill_exit_source",
                        SimpleNamespace(exit_required=lambda *_: True))
    calls = []
    def failed():
        assert effects.read_open_protective_positions() == ()
        calls.append("after actual full close")
        raise RuntimeError("fixture post-exit recovery failed")
    monkeypatch.setattr(campaign.pipeline, "_campaign_source_recovery", failed)
    now = _advance(campaign)
    report = campaign.pipeline.run_once(now)
    assert calls == ["after actual full close"]
    assert report.flattened == 1 and report.added == 0
    assert any("fixture post-exit recovery failed" in error for _owner, error in report.position_errors)
    trace, = (t for t in effects.read_execution_traces(as_of=now) if t.action is OrderAction.REDUCE)
    projection = effects.read_projection(trace.client_order_id)
    assert projection.status is ExecutionStatus.FILLED
    assert projection.cumulative_filled_quantity == before.open_quantity


def test_a_legacy_parent_without_a_campaign_row_manages_without_per_tick_errors(campaign):
    """포지션은 살아 있는데 캠페인 귀속만 없는 부모(캠페인 원장 이전 생성) — 틱마다 터지지 않는다.

    실사고(2026-09-12 라이브): 09-11/12 에 열린 두 포지션은 캠페인 원장이 생기기 전에 태어나
    ``trade_campaigns_v1``/``inventory_layers_v1`` 에 행이 없다. ``_owners`` 가 그 부모를
    "missing or ambiguous" 로 즉시 거절해 **5초마다** `('campaign_batch', 'ApprovalConflict:
    exposure parent campaign is missing or ambiguous')` 가 찍혔고(하루 ~17k 줄), 그 배치에 든
    **다른 모든 포지션의 캠페인 레인까지** 함께 막혔다.

    설계 판정(`01_flow_V3/04_scenario/plan.md` DX04): "미이관 legacy 행은
    ``trade_campaign_id=None, provenance=legacy_unattributed`` 로 표시한다. 소급 grouping 은
    원래 관계를 증명할 때만 별도 migration receipt 로 남긴다" + "기존 position identity 불변".
    따라서 합성 루트를 만들어 붙이지 않는다(thesis_root_id·초기 리스크 예산을 지어내는 것이다) —
    캠페인 레인이 소유하지 않는 부모로 두고, 그 사실을 **한 번만** durable 하게 적는다.
    """
    harness = campaign
    path = harness.assembled.effect_store.capture_source_path
    with sqlite3.connect(path) as connection:
        parents = [row[0] for row in connection.execute(
            "SELECT DISTINCT parent_position_id FROM inventory_layers_v1")]
        assert parents, "fixture must start campaign-attributed"
        connection.execute("DELETE FROM inventory_layers_v1")
        connection.execute("DELETE FROM trade_campaigns_v1")
        # 체결은 그대로 남는다: 사라진 것은 귀속뿐이다.
        assert connection.execute("SELECT COUNT(*) FROM shadow_account_fills").fetchone()[0] > 0

    report = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())

    assert report.open_positions == 1
    assert report.position_errors == (), report.position_errors

    store = ExposureTargetsStore(path, clock=harness.assembled.ticks._exchange_clock.now)
    recorded = store.legacy_parents()
    assert [row["parent_position_id"] for row in recorded] == parents
    assert recorded[0]["provenance"] == "legacy_unattributed"

    # 멱등: 다음 틱들은 같은 부모를 다시 관측해도 행을 늘리지 않는다.
    for _ in range(2):
        again = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())
        assert again.position_errors == (), again.position_errors
    assert store.legacy_parents() == recorded


def test_a_legacy_parents_ordinary_reduction_is_executed_not_deferred(campaign, monkeypatch):
    """A5 / U0-c 7: 캠페인 관계 없는 부모의 일반 축소는 **영구 스킵**이었다 — 실행으로 바꾼다.

    Root cause: the deferral assumed every parent reaches the campaign lane, and
    ``_execute_joint_campaign_plans`` drops every parent with no inventory layer BEFORE any
    allocation work. For a pre-ledger parent (which never acquires one) the deferral therefore
    meant "never executed", not "executed later" — the live BTCUSDT legacy short sat there.
    """
    from auto_trade.app.manage_execution import defers_ordinary_reduction

    harness = campaign
    pending = _ordinary_reduction(harness)
    directive, priority = pending.plan.directive, pending.plan.decision.priority
    assert directive is not None and priority > Priority.P1_HARD_INVALIDATION

    # The routing predicate still defers a CAMPAIGNED parent's ordinary reduction ...
    assert defers_ordinary_reduction(
        campaign_lane=True, directive=directive, priority=priority
    )
    # ... and the pipeline gates that verdict on the parent actually having a campaign layer.
    effects = harness.assembled.effect_store
    parent_id = harness.pipeline._position_id(pending.position)
    assert effects.parent_has_campaign_layers(parent_id) is True

    path = effects.capture_source_path
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM inventory_layers_v1")
        connection.execute("DELETE FROM trade_campaigns_v1")
    assert effects.parent_has_campaign_layers(parent_id) is False

    # The campaign lane would skip it entirely — that is what makes a deferral permanent.
    errors = []
    legacy_pending = replace(pending, legacy_uncampaigned=True)
    totals = harness.pipeline._execute_joint_campaign_plans(
        (legacy_pending,), _lease(harness.assembled),
        harness.assembled.ticks._exchange_clock.now(), errors,
    )
    assert errors == [], errors
    assert totals == {name: 0 for name in totals}

    # Non-reducing and urgent directives are untouched by the whole question.
    assert not defers_ordinary_reduction(
        campaign_lane=True, directive=None, priority=priority
    )
    assert not defers_ordinary_reduction(
        campaign_lane=True, directive=directive,
        priority=Priority.P1_HARD_INVALIDATION,
    )
    assert not defers_ordinary_reduction(
        campaign_lane=False, directive=directive, priority=priority
    )


def test_a_legacy_parent_reduction_actually_runs_through_the_real_manage_tick(campaign, monkeypatch):
    """REFUTE(safety S2-9 / quant F-11): 예측 함수가 아니라 **실제 manage tick** 이 실행하는가.

    Mutation proof: hard-code ``legacy_uncampaigned = False`` back in ``_manage_position`` and
    this test fails — the elected reduction is deferred into a lane that then drops the parent,
    so ``_execute_plan`` is never called for it.
    """
    from auto_trade.app import manage_execution as me

    harness = campaign
    before = _position(harness)
    path = harness.assembled.effect_store.capture_source_path
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM inventory_layers_v1")
        connection.execute("DELETE FROM trade_campaigns_v1")

    real_tick = me.run_manage_tick

    def elect_ordinary_reduction(frame, **kwargs):
        plan = real_tick(frame, **kwargs)
        fact = SituationFact(Situation.ADVERSE_LIQUIDITY_SHIFT, frame.observed_at,
                             ("fixture:forced-ordinary-reduction",))
        decision = resolve_manage_action(plan.position_id, frame.frame_id,
            before.position_version, (fact,),
            proposed_geometry=ProposedGeometry(exit_fraction=0.4))
        directive = build_reduce_directive(decision, frame,
            issued_at=frame.observed_at, ttl_sec=30)
        return replace(plan, decision=decision, directive=directive,
                       firing_facts=(fact,), add_intent=None, cancel_resting=None)

    monkeypatch.setattr(me, "run_manage_tick", elect_ordinary_reduction)
    assert defers_ordinary_reduction_would_have_deferred(harness, before)

    executed = []
    original_execute = harness.pipeline._execute_plan

    def recording_execute(plan, position, *args, **kwargs):
        executed.append(plan.position_id)
        return original_execute(plan, position, *args, **kwargs)

    monkeypatch.setattr(harness.pipeline, "_execute_plan", recording_execute)

    report = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())

    assert report.position_errors == (), report.position_errors
    assert executed == [harness.pipeline._position_id(before)]


def test_an_unreadable_campaign_probe_still_executes_the_reduction(campaign, monkeypatch):
    """REFUTE(safety S1-2): 프로브 실패의 폴백 방향이 위험-감소 쪽이어야 한다.

    Store-lock contention is a measured live mode here. If an unreadable probe is read as
    "campaigned" the tick DEFERS, the batch re-probes, finds a legacy parent and drops the plan —
    the permanent skip re-entered through the error path, repeating every tick the fault lasts.
    """
    from auto_trade.app import manage_execution as me

    harness = campaign
    before = _position(harness)
    path = harness.assembled.effect_store.capture_source_path
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM inventory_layers_v1")
        connection.execute("DELETE FROM trade_campaigns_v1")

    real_tick = me.run_manage_tick

    def elect_ordinary_reduction(frame, **kwargs):
        plan = real_tick(frame, **kwargs)
        fact = SituationFact(Situation.ADVERSE_LIQUIDITY_SHIFT, frame.observed_at,
                             ("fixture:forced-ordinary-reduction",))
        decision = resolve_manage_action(plan.position_id, frame.frame_id,
            before.position_version, (fact,),
            proposed_geometry=ProposedGeometry(exit_fraction=0.4))
        return replace(plan, decision=decision,
                       directive=build_reduce_directive(decision, frame,
                                                        issued_at=frame.observed_at, ttl_sec=30),
                       firing_facts=(fact,), add_intent=None, cancel_resting=None)

    monkeypatch.setattr(me, "run_manage_tick", elect_ordinary_reduction)

    probe_calls = 0

    def unreadable(position_id):
        nonlocal probe_calls
        probe_calls += 1
        if probe_calls == 1:
            raise sqlite3.OperationalError("database is locked")
        return False

    monkeypatch.setattr(harness.assembled.effect_store, "parent_has_campaign_layers", unreadable)

    executed = []
    original_execute = harness.pipeline._execute_plan
    monkeypatch.setattr(
        harness.pipeline, "_execute_plan",
        lambda plan, position, *a, **k: (executed.append(plan.position_id),
                                         original_execute(plan, position, *a, **k))[1],
    )

    report = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())

    assert report.position_errors == (), report.position_errors
    assert executed == [harness.pipeline._position_id(before)]


def test_a_transient_probe_failure_never_writes_a_legacy_attribution(campaign, monkeypatch):
    """A7d S2: 조회 실패는 축소를 **지금 실행할 이유**이지, 귀속을 적을 근거가 아니다.

    U3d 는 ``OperationalError`` 한 번을 ``legacy_uncampaigned=True`` 로 바꿔 캠페인 배치에
    넘겼고, 배치는 **진짜 campaigned 부모**에 대해 영구 legacy 영수증을 썼다. 그 영수증은
    이후 조회가 정상이 돼도 남는다. 실행 판단(=지금 축소)은 그대로 두고, 그 durable 주장만
    보류한다 — 다음 틱이 다시 조회한다.
    """
    from auto_trade.app import manage_execution as me
    from auto_trade.storage import exposure_targets as exposure_module

    harness = campaign
    before = _position(harness)
    # 이 부모는 **실제로 campaigned** 다(원장 행을 지우지 않는다 — 그것이 반례의 핵심이다).
    assert harness.assembled.effect_store.parent_has_campaign_layers(
        harness.pipeline._position_id(before)
    ) is True

    real_tick = me.run_manage_tick

    def elect_ordinary_reduction(frame, **kwargs):
        plan = real_tick(frame, **kwargs)
        fact = SituationFact(Situation.ADVERSE_LIQUIDITY_SHIFT, frame.observed_at,
                             ("fixture:forced-ordinary-reduction",))
        decision = resolve_manage_action(plan.position_id, frame.frame_id,
            before.position_version, (fact,),
            proposed_geometry=ProposedGeometry(exit_fraction=0.4))
        return replace(plan, decision=decision,
                       directive=build_reduce_directive(decision, frame,
                                                        issued_at=frame.observed_at, ttl_sec=30),
                       firing_facts=(fact,), add_intent=None, cancel_resting=None)

    monkeypatch.setattr(me, "run_manage_tick", elect_ordinary_reduction)

    probes = {"n": 0}
    real_probe = harness.assembled.effect_store.parent_has_campaign_layers

    def flaky(position_id):
        probes["n"] += 1
        if probes["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return real_probe(position_id)

    monkeypatch.setattr(
        harness.assembled.effect_store, "parent_has_campaign_layers", flaky
    )
    receipts = []
    monkeypatch.setattr(
        exposure_module, "record_legacy_parent",
        lambda *a, **k: receipts.append(k.get("position_id")),
    )

    report = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())

    # 이 구성은 **campaigned 부모에 일반 축소를 강제**하므로, 축소가 실행되면 같은 틱의 캠페인
    # 계획이 부모 버전 변경으로 충돌한다 — 이 슬라이스와 무관한 기존 귀결이라 그대로 둔다.
    # 이 테스트가 재는 것은 그 충돌이 아니라 **귀속을 적었는가**다.
    assert all(
        "legacy" not in message for _, message in report.position_errors
    ), report.position_errors
    # 실행 방향은 불변: 알 수 없는 상태에서 위험-감소 작업은 지금 실행한다.
    assert probes["n"] >= 2, "the batch must RE-PROBE rather than inherit the failed verdict"
    assert receipts == [], (
        "a failed read is not an attribution — no permanent legacy receipt may be written"
    )


def defers_ordinary_reduction_would_have_deferred(harness, position):
    """The routing question this test turns on: without the legacy carve-out, it defers."""
    from auto_trade.app.manage_execution import defers_ordinary_reduction
    from auto_trade.position.intent import ReduceDirective

    assert harness.pipeline._campaign_allocator is not None
    assert harness.assembled.effect_store.parent_has_campaign_layers(
        harness.pipeline._position_id(position)
    ) is False
    return defers_ordinary_reduction(
        campaign_lane=True,
        directive=ReduceDirective.__new__(ReduceDirective),
        priority=Priority.P3_PROFIT_PROTECT,
    )


def test_a_failed_legacy_receipt_is_retried_on_the_next_tick(campaign, monkeypatch):
    """A5 #7: registering the position before the write succeeds loses the receipt until restart.

    The WARNING is deduped by ``_legacy_uncampaigned_logged``; the durable receipt must not be.
    A first-write failure has to be retried — the table's PK + ON CONFLICT DO NOTHING already make
    a repeat a no-op once it lands.
    """
    from auto_trade.storage import exposure_targets as exposure_module
    harness = campaign
    path = harness.assembled.effect_store.capture_source_path
    with sqlite3.connect(path) as connection:
        parents = [row[0] for row in connection.execute(
            "SELECT DISTINCT parent_position_id FROM inventory_layers_v1")]
        connection.execute("DELETE FROM inventory_layers_v1")
        connection.execute("DELETE FROM trade_campaigns_v1")

    actual = exposure_module.record_legacy_parent  # captured BEFORE patching
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return actual(*args, **kwargs)

    monkeypatch.setattr(exposure_module, "record_legacy_parent", flaky)

    first = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())
    assert first.position_errors == (), first.position_errors
    store = ExposureTargetsStore(path, clock=harness.assembled.ticks._exchange_clock.now)
    assert store.legacy_parents() == ()  # the write failed

    second = harness.pipeline.run_once(harness.assembled.ticks._exchange_clock.now())
    assert second.position_errors == (), second.position_errors
    assert [row["parent_position_id"] for row in store.legacy_parents()] == parents
    assert calls["n"] >= 2, "the receipt was never retried"
