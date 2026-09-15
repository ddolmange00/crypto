from dataclasses import replace
from datetime import timedelta
import sqlite3

import pytest

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.execution.models import build_reduce_order, CampaignDispatchRef, OrderAction
from auto_trade.storage.effect_store import SqliteEffectStore, position_identity, ReservationCapExceeded
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.setup.models import TradeCampaignSpec
from tests.auto_trade.execution.test_models_approval import NOW, _order, _context
from tests.auto_trade.storage.test_effect_store import _ready_authority
from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
from tests.auto_trade.app.test_manage_add_execution import (
    _ADD_NOW, _add_intent, _add_pipeline, _attach_target_charter, _publish_mark, _run_add,
    _reduce_approval, _lease,
)
from auto_trade.market_data.models import MarketRegime
from auto_trade.execution_costs import RoundTripCostRates
from tests.auto_trade.scan_fixtures import BASE
from auto_trade.storage.trade_campaign_ledger import CampaignManagementJournal
from tests.auto_trade.storage.test_campaign_management_root_receipt import (
    _closed_root, _complete_zero_cash_funding, _write_setup, _assert_old_root, _rows,
)
from tests.auto_trade.storage.test_campaign_management_journal import Clock, source as journal_source
from tests.auto_trade.app.test_manage_campaign_execution import campaign as ordinary_campaign


@pytest.fixture
def dispatch_source(ordinary_campaign, monkeypatch, request):
    """Capture a real elected/approved order at the existing prepare boundary."""
    from types import SimpleNamespace
    from auto_trade.position.models import Situation, SituationFact
    from auto_trade.risk.models import ExposureDemandValidity
    from tests.auto_trade.app.test_manage_campaign_execution import _ordinary_reduction, _pending
    harness = ordinary_campaign
    mode = getattr(request, "param", "ordinary")
    pending = (_ordinary_reduction(harness) if mode == "ordinary" else _pending(harness, with_add=False,
        facts=(SituationFact(Situation.LIQUIDATION_IMMINENT if mode == "p0" else Situation.THESIS_DISQUALIFIER_FIRED,
            _ADD_NOW, ("dispatch:urgent-control",)),)))
    effects = harness.assembled.effect_store
    saved = {}
    prepare = effects.prepare_management
    commit = harness.pipeline._campaign_journal.commit
    allocate = harness.pipeline._campaign_allocator
    with monkeypatch.context() as patch:
        def allocated(requests, portfolio, *, now, target_requests=()):
            adapted = tuple(replace(r, demand=replace(r.demand, validity_kind=ExposureDemandValidity.WINDOW,
                episode_id=None, expires_at=now+timedelta(seconds=1))) for r in target_requests)
            if adapted:
                saved["expiry"] = adapted[0].demand.expires_at
            return allocate(requests, portfolio, now=now, target_requests=adapted)
        def committed(snapshot, decisions, **kwargs):
            receipt = commit(snapshot, decisions, **kwargs)
            saved.update(snapshot=snapshot, decisions=decisions, receipt=receipt)
            return receipt
        def before_prepare(order, **kwargs):
            if order.action is OrderAction.REDUCE and order.source_decision_id in {
                    d.decision_id for d in saved.get("decisions", ())}:
                receipt = saved["receipt"]
                saved.update(order=order, ref=CampaignDispatchRef(receipt.trade_campaign_id, receipt.revision, order.source_decision_id))
                raise RuntimeError("dispatch fixture before prepare")
            return prepare(order, **kwargs)
        patch.setattr(harness.pipeline, "_campaign_allocator", allocated)
        patch.setattr(harness.pipeline._campaign_journal, "commit", committed)
        patch.setattr(effects, "prepare_management", before_prepare)
        errors = []
        harness.pipeline._execute_campaign_plans((pending,), _lease(harness.assembled), pending.frame.observed_at, errors)
        assert len(errors) == 1 and "dispatch fixture before prepare" in errors[0][1], errors
    return SimpleNamespace(harness=harness, effects=effects, path=effects.capture_source_path, **saved)


def _dispatch_now(state):
    return state.harness.assembled.ticks._exchange_clock.now()


def _dispatch_claim(state):
    return state.effects.claim(state.order, state.harness.pipeline._management_context(state.order, _dispatch_now(state)),
        _lease(state.harness.assembled))


def _dispatch_fill(state, *, observed_at=None):
    return state.effects.record_execution(ExecutionEvent(event_id="dispatch-test-fill", client_order_id=state.order.client_order_id,
        exchange_order_id="shadow-dispatch", status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=state.order.quantity, average_fill_price=state.order.reference_price,
        source_sequence=1, observed_at=observed_at or _dispatch_now(state), available_at=observed_at or _dispatch_now(state),
        liquidity_role="taker", fee_quote=0.0), _lease(state.harness.assembled))


def _dispatch_change(state, kind):
    from tests.auto_trade.app.test_manage_campaign_execution import _advance, _ordinary_reduction
    if kind == "expired":
        now = _advance(state.harness)
        assert now == state.expiry
        return
    # Real target/source publication; no journal/order/quantity rows are fabricated.
    now = _dispatch_now(state)
    if kind in ("superseded", "unknown"):
        newer = _ordinary_reduction(state.harness, fraction=.7, evidence="dispatch:new-source")
        portfolio = state.harness.assembled.portfolio_store.current(now)
        requests = state.harness.pipeline._campaign_target_requests((newer,), portfolio, now)
        if kind == "unknown":
            requests = tuple(replace(r, demand=replace(r.demand, desired_quantity=None)) for r in requests)
    else:
        portfolio = state.harness.assembled.portfolio_store.current(now)
        requests = ()
    state.harness.pipeline._campaign_allocator((), portfolio, now=now, target_requests=requests)


def _dispatch_economics(state):
    return {table: _rows(state.path, f"SELECT * FROM {table}") for table in (
        "shadow_account_positions", "shadow_account_fills", "campaign_cash_events_v1", "layer_fill_attributions_v1")}


def _dispatch_rebuild_order(state, *, leg_id=None, quantity=None, source_decision_id=None):
    from auto_trade.execution.models import ManagementApproval, PositionRef
    order = state.order
    parent = state.snapshot.view.parents[0]
    approval = ManagementApproval(management_approval_id=order.approval_id,
        position_ref=PositionRef(order.scenario_id, leg_id or order.leg_id, order.symbol, parent.side),
        action=order.action, quantity=order.quantity if quantity is None else quantity,
        close_position=order.close_position, stop_price=None, take_profit_price=None,
        issued_at=order.approved_at, expires_at=order.expires_at,
        source_decision_id=source_decision_id or order.source_decision_id)
    projection = state.effects.read_projection(order.parent_client_order_id)
    return build_reduce_order(approval, projection, client_order_id=order.client_order_id, close_reason=order.close_reason)


def test_dispatch_ref_preserves_order_payload_and_trace_cutoff_then_actual_fill(dispatch_source):
    from auto_trade.storage.effect_store import SqliteEffectStore
    state = dispatch_source
    order = state.order
    state.effects.prepare_management(order, campaign_dispatch_ref=state.ref)
    assert state.order == order and _dispatch_claim(state).acquired
    trace = next(t for t in state.effects.read_execution_traces(as_of=_dispatch_now(state)) if t.client_order_id == order.client_order_id)
    assert trace.campaign_dispatch_ref == state.ref and trace.source_decision_id == order.source_decision_id
    assert trace.source_intent_id == order.intent_id and trace.source_intent_digest == order.intent_payload_digest
    reopened = SqliteEffectStore(state.path, read_only=True, initialize=False)
    try:
        assert next(t for t in reopened.read_execution_traces(as_of=_dispatch_now(state))
            if t.client_order_id == order.client_order_id).campaign_dispatch_ref == state.ref
    finally:
        reopened.close()
    before = _dispatch_economics(state)
    _dispatch_fill(state)
    assert _dispatch_economics(state) != before


@pytest.mark.parametrize("stage", ["prepare", "claim", "fill"])
@pytest.mark.parametrize("change", ["expired", "superseded", "unknown", "target_drift"])
def test_dispatch_ordinary_races_never_change_economics(dispatch_source, stage, change):
    from auto_trade.storage.effect_store import EffectState
    state = dispatch_source
    if stage != "prepare":
        state.effects.prepare_management(state.order, campaign_dispatch_ref=state.ref)
    if stage == "fill":
        assert _dispatch_claim(state).acquired
    old_event_time = _dispatch_now(state)
    _dispatch_change(state, change)
    before = _dispatch_economics(state)
    if stage == "prepare":
        with pytest.raises(ApprovalConflict, match="campaign_dispatch"):
            state.effects.prepare_management(state.order, campaign_dispatch_ref=state.ref)
        assert state.effects.outbox_state(state.order.client_order_id) is None
    elif stage == "claim":
        result = _dispatch_claim(state)
        assert not result.acquired and result.state is EffectState.DENIED
        assert result.reason.startswith("campaign_dispatch")
    else:
        # A backdated event clock cannot revive current dispatch authority.
        with pytest.raises(ApprovalConflict, match="campaign_dispatch"):
            _dispatch_fill(state, observed_at=old_event_time)
        assert state.effects.read_projection(state.order.client_order_id).cumulative_filled_quantity == 0
    assert _dispatch_economics(state) == before


@pytest.mark.parametrize("dispatch_source", ["p0", "p1"], indirect=True)
def test_dispatch_durable_p0_p1_survive_new_ordinary_target(dispatch_source):
    state = dispatch_source
    _dispatch_change(state, "target_drift")
    state.effects.prepare_management(state.order, campaign_dispatch_ref=state.ref)
    assert _dispatch_claim(state).acquired
    _dispatch_fill(state)
    assert state.effects.read_shadow_account().open_positions == ()


def test_dispatch_new_campaign_cannot_omit_ref_and_replay_cannot_replace_it(dispatch_source):
    state = dispatch_source
    with pytest.raises(ApprovalConflict, match="ref_required"):
        state.effects.prepare_management(state.order)
    state.effects.prepare_management(state.order, campaign_dispatch_ref=state.ref)
    with pytest.raises(ApprovalConflict, match="ref_immutable"):
        state.effects.prepare_management(state.order, campaign_dispatch_ref=replace(state.ref, campaign_revision=state.ref.campaign_revision+1))
    assert not state.effects.prepare_management(state.order, campaign_dispatch_ref=state.ref).acquired


@pytest.mark.parametrize("changes", [dict(campaign_revision=True), dict(origin_revision=1),
    dict(origin_revision=3, origin_decision_id="future"), dict(decision_id=" ")])
def test_dispatch_ref_rejects_ambiguous_or_future_identity(changes):
    with pytest.raises(ValueError):
        CampaignDispatchRef(**(dict(campaign_id="campaign", campaign_revision=2, decision_id="decision") | changes))


def test_dispatch_source_commit_seal_failure_reopen_never_backdates_ref(dispatch_source, monkeypatch):
    state = dispatch_source
    before = _dispatch_now(state)
    def failed_seal(connection):
        raise RuntimeError("dispatch fixture seal unavailable")
    with monkeypatch.context() as patch:
        patch.setattr(state.effects, "_seal_effect_transition_visibility", failed_seal)
        state.effects.prepare_management(state.order, campaign_dispatch_ref=state.ref)
    original = _rows(state.path, "SELECT campaign_dispatch_ref_json FROM execution_order_facts WHERE client_order_id=?",
        (state.order.client_order_id,))
    reopened = SqliteEffectStore(state.path, read_only=True, initialize=False)
    try:
        with sqlite3.connect(state.path) as observer:
            version = observer.execute("PRAGMA data_version").fetchone()[0]
            hidden = next(t for t in reopened.read_execution_traces(as_of=before)
                if t.client_order_id == state.order.client_order_id)
            assert hidden.campaign_dispatch_ref is None
            assert observer.execute("PRAGMA data_version").fetchone()[0] == version
        recovery = before + timedelta(milliseconds=100)
        with monkeypatch.context() as patch:
            patch.setattr(state.effects, "_knowledge_clock", lambda: recovery)
            state.effects.read_effect_transitions(as_of=recovery)  # Existing writable recovery seam.
        for cutoff, expected in ((before, None), (recovery, state.ref)):
            trace = next(t for t in reopened.read_execution_traces(as_of=cutoff)
                if t.client_order_id == state.order.client_order_id)
            assert trace.campaign_dispatch_ref == expected
    finally:
        reopened.close()
    assert _rows(state.path, "SELECT campaign_dispatch_ref_json FROM execution_order_facts WHERE client_order_id=?",
        (state.order.client_order_id,)) == original


@pytest.mark.parametrize("fault", ["unsealed", "future", "hash", "parent", "cap", "root"])
def test_dispatch_exact_receipt_parent_and_cap_required_before_first_write(dispatch_source, fault):
    import json
    state = dispatch_source
    order, ref = state.order, state.ref
    # Corruption probes touch only this test's temporary database.
    if fault in ("unsealed", "future", "hash"):
        with sqlite3.connect(state.path) as connection:
            if fault == "hash":
                row = json.loads(connection.execute("SELECT snapshot_json FROM campaign_management_decisions_v1 "
                    "WHERE trade_campaign_id=? AND revision=?", (ref.campaign_id, ref.campaign_revision)).fetchone()[0])
                row["view"]["evidence_digest"] = "not-the-sealed-source"
                connection.execute("UPDATE campaign_management_decisions_v1 SET snapshot_json=? WHERE trade_campaign_id=? AND revision=?",
                    (json.dumps(row), ref.campaign_id, ref.campaign_revision))
            else:
                connection.execute("UPDATE campaign_management_decisions_v1 SET visible_at=? WHERE trade_campaign_id=? AND revision=?",
                    (None if fault == "unsealed" else (_dispatch_now(state)+timedelta(seconds=1)).timestamp(), ref.campaign_id, ref.campaign_revision))
    elif fault == "parent":
        order = _dispatch_rebuild_order(state, leg_id="another-physical-parent")
    elif fault == "cap":
        order = _dispatch_rebuild_order(state, quantity=order.quantity * 1.01)
    else:
        ref = replace(ref, campaign_id="another-root")
    before = _dispatch_economics(state)
    with pytest.raises(ApprovalConflict, match="campaign_"):
        state.effects.prepare_management(order, campaign_dispatch_ref=ref)
    assert state.effects.outbox_state(order.client_order_id) is None
    assert _dispatch_economics(state) == before


def test_dispatch_legacy_null_cannot_acquire_new_ref_on_replay(dispatch_source):
    state = dispatch_source
    legacy = _dispatch_rebuild_order(state, source_decision_id="normal-legacy-decision")
    state.effects.prepare_management(legacy)
    with pytest.raises(ApprovalConflict, match="ref_immutable"):
        state.effects.prepare_management(legacy, campaign_dispatch_ref=state.ref)
    assert _rows(state.path, "SELECT campaign_dispatch_ref_json FROM execution_order_facts WHERE client_order_id=?",
        (legacy.client_order_id,)) == [(None,)]
    # Pre-migration read-only database: absence of the column is legacy unknown,
    # not a reason to migrate during reading or synthesize journal provenance.
    with sqlite3.connect(state.path) as connection:
        connection.execute("ALTER TABLE execution_order_facts DROP COLUMN campaign_dispatch_ref_json")
    reopened = SqliteEffectStore(state.path, read_only=True, initialize=False)
    try:
        trace = next(t for t in reopened.read_execution_traces(as_of=_dispatch_now(state))
            if t.client_order_id == legacy.client_order_id)
        assert trace.campaign_dispatch_ref is None and trace.source_decision_id == legacy.source_decision_id
        assert "campaign_dispatch_ref_json" not in {r[1] for r in _rows(state.path, "PRAGMA table_info(execution_order_facts)")}
    finally:
        reopened.close()


def test_dispatch_records_are_readonly_sealed_history_and_recovery_preserves_cutoff(journal_source):
    from tests.auto_trade.storage.test_campaign_management_journal import _capture, _hard_plan
    from auto_trade.position.lifecycle import propose_campaign_actions
    state = journal_source
    written, visible = NOW+timedelta(seconds=1), NOW+timedelta(seconds=2)
    journal = CampaignManagementJournal(state.path, clock=Clock(written, RuntimeError("dispatch journal seal failure")))
    snapshot = _capture(journal, state, plans=(_hard_plan(state),))
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    with pytest.raises(RuntimeError, match="dispatch journal seal failure"):
        journal.commit(snapshot, decisions, state_after=snapshot.view.state)
    assert journal.records(as_of=visible) == ()
    assert journal.records_with_inputs(as_of=visible) == ()
    recovered = CampaignManagementJournal(state.path, clock=Clock(visible)).recover(state.target.campaign_id)
    readonly_clock = Clock()
    reader = CampaignManagementJournal(state.path, clock=readonly_clock, read_only=True)
    with sqlite3.connect(state.path) as observer:
        version = observer.execute("PRAGMA data_version").fetchone()[0]
        assert reader.records(as_of=written) == ()
        assert reader.records_with_inputs(as_of=written) == ()
        assert reader.records(as_of=visible) == (recovered,)
        assert reader.records_with_inputs(as_of=visible) == ((snapshot, recovered),)
        assert reader.records(as_of=visible+timedelta(days=1)) == (recovered,)
        assert observer.execute("PRAGMA data_version").fetchone()[0] == version
    assert readonly_clock.calls == []
    with pytest.raises(PermissionError, match="read-only"):
        reader.recover(state.target.campaign_id)
    assert recovered.decisions == decisions and recovered.source_cutoff == NOW
    following = CampaignManagementJournal(state.path, clock=Clock(visible, visible))
    next_snapshot = _capture(following, state, plans=(_hard_plan(state),), as_of=visible,
        evidence_digest="next-real-input")
    next_decisions = propose_campaign_actions(next_snapshot.view, next_snapshot.target)
    second = following.commit(next_snapshot, next_decisions, state_after=next_snapshot.view.state)
    assert second.revision == recovered.revision + 1
    assert reader.records(as_of=visible) == (recovered, second)
    assert reader.records_with_inputs(as_of=visible) == ((snapshot, recovered), (next_snapshot, second))


def test_dispatch_records_reject_original_hash_corruption(journal_source):
    import json
    from tests.auto_trade.storage.test_campaign_management_journal import _capture
    state = journal_source
    journal = CampaignManagementJournal(state.path, clock=Clock(NOW, NOW))
    snapshot = _capture(journal, state)
    journal.commit(snapshot, (), state_after=snapshot.view.state)
    with sqlite3.connect(state.path) as connection:
        raw = json.loads(connection.execute("SELECT snapshot_json FROM campaign_management_decisions_v1").fetchone()[0])
        raw["view"]["evidence_digest"] = "corrupt-history"
        connection.execute("UPDATE campaign_management_decisions_v1 SET snapshot_json=?", (json.dumps(raw),))
    with pytest.raises(ApprovalConflict, match="record_hash_changed"):
        journal.records(as_of=NOW)
    with pytest.raises(ApprovalConflict, match="record_hash_changed"):
        journal.records_with_inputs(as_of=NOW)


@pytest.fixture
def add_origin_source(ordinary_campaign, monkeypatch):
    from types import SimpleNamespace
    from tests.auto_trade.app.test_manage_campaign_execution import _pending
    harness = ordinary_campaign
    saved = {}
    pending = _pending(harness)
    journal = harness.pipeline._campaign_journal
    commit = journal.commit
    allocate = harness.pipeline._campaign_allocator
    with monkeypatch.context() as patch:
        def allocated(*args, **kwargs):
            batch = allocate(*args, **kwargs)
            saved["batch"] = batch
            return batch
        def committed(snapshot, decisions, **kwargs):
            receipt = commit(snapshot, decisions, **kwargs)
            saved.update(snapshot=snapshot, decisions=decisions, receipt=receipt)
            return receipt
        def interrupted(*args, **kwargs):
            raise RuntimeError("original ADD selected before effect")
        patch.setattr(journal, "commit", committed)
        patch.setattr(harness.pipeline, "_campaign_allocator", allocated)
        patch.setattr(harness.pipeline, "_dispatch_campaign_decision", interrupted)
        errors = []
        harness.pipeline._execute_campaign_plans((pending,), _lease(harness.assembled), pending.frame.observed_at, errors)
        assert len(errors) == 1 and "original ADD selected before effect" in errors[0][1], errors
    decision, = saved["decisions"]
    ref = CampaignDispatchRef(saved["receipt"].trade_campaign_id, saved["receipt"].revision, decision.decision_id)
    state = SimpleNamespace(harness=harness, journal=journal, effects=harness.assembled.effect_store,
        path=journal.path, ref=ref, pending=pending, **saved)
    origin, = journal.pending_add_origins(ref.campaign_id, as_of=_dispatch_now(state))
    state.origin = origin
    return state


def _origin_capture(state, *, with_intent=False, **changes):
    import json
    from auto_trade.storage.trade_campaign_ledger import CampaignParentPlan
    intent = state.origin.intent
    parent = state.snapshot.view.parents[0]
    request = json.loads(state.snapshot.input_json)
    values = dict(target=state.snapshot.target,
        portfolio=state.harness.assembled.portfolio_store.current(_dispatch_now(state)),
        plans=(CampaignParentPlan(position_id=intent.position_id, position_version=intent.position_version,
            scenario_id=intent.scenario_id, available_at=state.snapshot.target.as_of,
            lifecycle=parent.lifecycle, add_intent=intent if with_intent else None),),
        rates=RoundTripCostRates(**request["rates"]), as_of=_dispatch_now(state),
        evidence_digest=state.snapshot.view.evidence_digest, invalidation=False,
        margin_available_cash=request["margin_available_cash"], rebalance_bracket=state.snapshot.view.rebalance_bracket,
        rebalance_floor_notional_usdt=state.snapshot.view.rebalance_floor_notional_usdt)
    values.update(changes)
    return state.journal.capture(**values)


def test_add_origin_head_hold_resume_original_ttl_cap_and_readonly_reopen(add_origin_source):
    import json
    from auto_trade.position.lifecycle import propose_campaign_actions
    from auto_trade.storage.trade_campaign_ledger import _management_json, _management_snapshot, _management_decisions
    state = add_origin_source
    snapshot = _origin_capture(state)
    assert snapshot.view.evidence_digest == snapshot.view.last_evidence_digest
    assert snapshot.view.parents[0].add_origin == state.origin.ref
    stored, receipt = state.journal.records_with_inputs(as_of=_dispatch_now(state))[-1]
    assert stored == state.snapshot and receipt == state.receipt
    assert json.loads(stored.input_json)["plans"][0]["add_intent"]["payload_digest"] == state.origin.intent.payload_digest
    assert _management_snapshot(_management_json(snapshot)) == snapshot
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    resumed, = decisions
    assert resumed.campaign_plan.add_origin == state.origin.ref
    assert resumed.campaign_plan.requested_quantity <= state.origin.ref.quantity_cap
    assert _management_decisions(_management_json(decisions)) == decisions
    # Persisted HOLD preserves unresolved references; no fabricated new origin.
    state.journal.commit(snapshot, (), state_after=snapshot.view.state)
    reader = CampaignManagementJournal(state.path, clock=Clock(), read_only=True)
    with sqlite3.connect(state.path) as observer:
        before = observer.execute("PRAGMA data_version").fetchone()[0]
        assert reader.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before
    assert json.loads(snapshot.input_json)["pending_add_origin_refs"] == [json.loads(_management_json(state.origin.ref))]
    second = _origin_capture(state, with_intent=True)
    next_decisions = propose_campaign_actions(second.view, second.target)
    state.journal.commit(second, next_decisions, state_after=second.view.state)
    assert reader.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)
    with sqlite3.connect(state.path) as observer:
        before = observer.execute("PRAGMA data_version").fetchone()[0]
        exact = _origin_capture(state, with_intent=True)
        clock = Clock()
        reopened = CampaignManagementJournal(state.path, clock=clock)
        reopened.commit(exact, next_decisions, state_after=second.view.state)
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before
        assert clock.calls == []


@pytest.mark.parametrize("offset", [timedelta(microseconds=-1), timedelta(), timedelta(microseconds=1)])
def test_add_origin_expiry_uses_original_full_intent(add_origin_source, offset):
    state = add_origin_source
    expected = (state.origin,) if offset < timedelta() else ()
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=state.origin.ref.expires_at+offset) == expected
    assert state.origin.intent == state.pending.plan.add_intent


@pytest.mark.parametrize("fault", ["unsealed", "future", "selection", "state"])
def test_add_origin_requires_sealed_exact_original_selection(add_origin_source, fault):
    import json
    state = add_origin_source
    with sqlite3.connect(state.path) as connection:
        if fault == "selection":
            rows = json.loads(connection.execute("SELECT decisions_json FROM campaign_management_decisions_v1").fetchone()[0])
            rows[0]["campaign_plan"]["requested_quantity"] *= 2
            connection.execute("UPDATE campaign_management_decisions_v1 SET decisions_json=?", (json.dumps(rows),))
        elif fault == "state":
            connection.execute("UPDATE campaign_management_decisions_v1 SET state_after='emergency_exit'")
        else:
            connection.execute("UPDATE campaign_management_decisions_v1 SET visible_at=?",
                (None if fault == "unsealed" else (_dispatch_now(state)+timedelta(seconds=1)).timestamp(),))
    with pytest.raises(ApprovalConflict):
        state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state))
    if fault in ("selection", "state"):
        with pytest.raises(ApprovalConflict, match="selection_digest_changed"):
            state.journal.records(as_of=_dispatch_now(state))


def test_add_origin_disposition_retains_origin_and_does_not_defer_later_selection(add_origin_source):
    from auto_trade.position.lifecycle import propose_campaign_actions
    state = add_origin_source
    result = state.journal.record_add_disposition(state.ref, reason="size_below_economic_floor")
    assert result.disposition == "deferred" and result.origin_ref == state.origin.ref
    assert result.binding_digest == state.snapshot.target.binding_digest
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)
    clock = Clock()
    restarted = CampaignManagementJournal(state.path, clock=clock)
    with sqlite3.connect(state.path) as observer:
        before = observer.execute("PRAGMA data_version").fetchone()[0]
        assert restarted.record_add_disposition(state.ref, reason=result.reason) == result
        assert restarted.recover_add_disposition(state.ref) == result
        assert observer.execute("PRAGMA data_version").fetchone()[0] == before and clock.calls == []
    with pytest.raises(ApprovalConflict, match="replay changed"):
        state.journal.record_add_disposition(state.ref, reason="different-reason")
    snapshot = _origin_capture(state, with_intent=True)
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    receipt = state.journal.commit(snapshot, decisions, state_after=snapshot.view.state)
    decision, = decisions
    later_ref = CampaignDispatchRef(receipt.trade_campaign_id, receipt.revision, decision.decision_id,
        state.origin.ref.revision, state.origin.ref.decision_id)
    assert state.journal.add_disposition(later_ref, as_of=_dispatch_now(state)) is None
    later = state.journal.record_add_disposition(later_ref, reason="size_below_economic_floor")
    assert later.dispatch_ref == later_ref and later.origin_ref == result.origin_ref


def test_add_origin_disposition_seal_restart_and_clock_regression(add_origin_source):
    state = add_origin_source
    now = _dispatch_now(state)
    clock = Clock(now, RuntimeError("origin disposition seal failure"))
    writer = CampaignManagementJournal(state.path, clock=clock)
    with pytest.raises(RuntimeError, match="origin disposition seal failure"):
        writer.record_add_disposition(state.ref, reason="final_risk_denied")
    with pytest.raises(ApprovalConflict, match="unsealed"):
        state.journal.add_disposition(state.ref, as_of=now)
    with pytest.raises((ApprovalConflict, ValueError)):
        CampaignManagementJournal(state.path, clock=Clock(now-timedelta(microseconds=1))).recover_add_disposition(state.ref)
    later = now+timedelta(milliseconds=100)
    result = CampaignManagementJournal(state.path, clock=Clock(later)).recover_add_disposition(state.ref)
    assert result.written_at == now and result.visible_at == later
    with pytest.raises(ApprovalConflict, match="future"):
        state.journal.add_disposition(state.ref, as_of=now)
    assert state.journal.add_disposition(state.ref, as_of=later) == result
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=later) == (state.origin,)


def _origin_prepare_claim(state, monkeypatch, *, resume=False):
    from auto_trade.position.lifecycle import propose_campaign_actions
    from auto_trade.storage.effect_store import EffectState
    from tests.auto_trade.app.test_manage_add_execution import _ADD_MARK
    ref = state.ref
    if resume:
        snapshot = _origin_capture(state, with_intent=True)
        decisions = propose_campaign_actions(snapshot.view, snapshot.target)
        receipt = state.journal.commit(snapshot, decisions, state_after=snapshot.view.state)
        decision, = decisions
        ref = CampaignDispatchRef(receipt.trade_campaign_id, receipt.revision, decision.decision_id,
            state.origin.ref.revision, state.origin.ref.decision_id)
    with monkeypatch.context() as patch:
        patch.setattr(state.harness.pipeline, "_fill_add", lambda *args, **kwargs: False)
        assert not state.harness.pipeline._execute_add(state.origin.intent, _ADD_MARK,
            _lease(state.harness.assembled), _dispatch_now(state),
            allocation_binding=state.batch.bindings[state.origin.intent.manage_intent_id],
            requested_quantity_cap=state.origin.ref.quantity_cap, campaign_dispatch_ref=ref)
    coid = "mng-add:"+state.origin.intent.manage_intent_id
    assert state.effects.outbox_state(coid) is EffectState.CLAIMED
    assert state.effects.read_projection(coid).cumulative_filled_quantity == 0
    return coid, ref


@pytest.mark.parametrize("fraction", [.5, 1.0])
def test_add_origin_resumed_partial_or_full_actual_fill_consumes_without_topup(add_origin_source, monkeypatch, fraction):
    from tests.auto_trade.app.test_manage_add_execution import _ADD_MARK
    state = add_origin_source
    coid, ref = _origin_prepare_claim(state, monkeypatch, resume=True)
    projection = state.effects.read_projection(coid)
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)
    event = ExecutionEvent(event_id="origin-positive-fill", client_order_id=coid,
        exchange_order_id="shadow-origin", status=ExecutionStatus.FILLED if fraction == 1 else ExecutionStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=projection.requested_quantity*fraction, average_fill_price=_ADD_MARK,
        source_sequence=1, observed_at=_dispatch_now(state), available_at=_dispatch_now(state), liquidity_role="taker", fee_quote=0.0)
    state.effects.record_execution(event, _lease(state.harness.assembled))
    state.effects.record_execution(event, _lease(state.harness.assembled))
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == ()
    trace = next(t for t in state.effects.read_execution_traces(as_of=_dispatch_now(state)) if t.client_order_id == coid)
    assert trace.campaign_dispatch_ref == ref
    assert trace.source_decision_id == state.origin.intent.decision_id
    before = _rows(state.path, "SELECT * FROM shadow_account_fills")
    assert not state.harness.pipeline._execute_add(state.origin.intent, _ADD_MARK,
        _lease(state.harness.assembled), _dispatch_now(state), campaign_dispatch_ref=ref)
    assert _rows(state.path, "SELECT * FROM shadow_account_fills") == before
    position, = state.effects.read_open_protective_positions()
    assert position.protected_quantity == pytest.approx(position.open_quantity)


def test_add_origin_zero_fill_terminal_retains_original_permission(add_origin_source, monkeypatch):
    from auto_trade.storage.effect_store import EffectState
    state = add_origin_source
    coid, _ = _origin_prepare_claim(state, monkeypatch)
    assert state.effects.resume_entry_or_abandon(coid, _dispatch_now(state), _lease(state.harness.assembled),
        forced_reason="bounded-fixture-refusal") == "bounded-fixture-refusal"
    assert state.effects.outbox_state(coid) is EffectState.DENIED
    assert state.effects.read_projection(coid).cumulative_filled_quantity == 0
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)


def test_add_origin_pre_effect_disposition_blocks_that_exact_prepare(add_origin_source, monkeypatch):
    state = add_origin_source
    state.journal.record_add_disposition(state.ref, reason="final-risk-refusal")
    with pytest.raises(ApprovalConflict, match="selected_attempt_deferred"):
        _origin_prepare_claim(state, monkeypatch)
    assert state.effects.outbox_state("mng-add:"+state.origin.intent.manage_intent_id) is None
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)


def test_add_origin_full_intent_ttl_cannot_be_renewed_by_same_id(add_origin_source):
    from auto_trade.storage.trade_campaign_ledger import CampaignParentPlan
    state = add_origin_source
    intent = replace(state.origin.intent, expires_at=state.origin.intent.expires_at+timedelta(seconds=1))
    with pytest.raises(ApprovalConflict, match="cannot be renewed"):
        _origin_capture(state, plans=(CampaignParentPlan(position_id=intent.position_id,
            position_version=intent.position_version, scenario_id=intent.scenario_id,
            available_at=state.snapshot.target.as_of, add_intent=intent),))


@pytest.mark.parametrize("hard", [False, True])
def test_add_origin_terminal_selection_retires_but_protection_repair_only_pauses(add_origin_source, hard):
    from auto_trade.storage.trade_campaign_ledger import CampaignParentPlan
    from auto_trade.position.models import Situation, SituationFact, ManageAction
    from auto_trade.position.lifecycle import propose_campaign_actions
    state = add_origin_source
    intent = state.origin.intent
    fact = SituationFact(Situation.THESIS_DISQUALIFIER_FIRED if hard else Situation.PROTECTION_DEBT,
        state.snapshot.target.as_of, ("actual-normal-plan-evidence",))
    snapshot = _origin_capture(state, plans=(CampaignParentPlan(position_id=intent.position_id,
        position_version=intent.position_version, scenario_id=intent.scenario_id,
        available_at=state.snapshot.target.as_of, facts=(fact,)),))
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    decision, = decisions
    assert decision.action is (ManageAction.FULL_EXIT if hard else ManageAction.REARM_PROTECTION)
    state.journal.commit(snapshot, decisions, state_after=snapshot.view.state)
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (() if hard else (state.origin,))


def test_add_origin_actual_competing_fill_retires_parent_version_and_capture_cas(add_origin_source):
    from auto_trade.position.lifecycle import propose_campaign_actions
    from tests.auto_trade.app.test_manage_campaign_execution import _competing_reduce
    state = add_origin_source
    snapshot = _origin_capture(state)
    decisions = propose_campaign_actions(snapshot.view, snapshot.target)
    assert _competing_reduce(state.harness) > 0
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == ()
    before = _rows(state.path, "SELECT revision,input_digest FROM campaign_management_decisions_v1")
    with pytest.raises(ApprovalConflict):
        state.journal.commit(snapshot, decisions, state_after=snapshot.view.state)
    assert _rows(state.path, "SELECT revision,input_digest FROM campaign_management_decisions_v1") == before


@pytest.mark.parametrize("event_kind", ["invalidated", "expired"])
def test_add_origin_rung_cas_veto_does_not_invent_historical_retirement(tmp_path, event_kind):
    from types import SimpleNamespace
    from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
    from auto_trade.storage.trade_campaign_ledger import _assert_add_origin_rung_available
    from auto_trade.setup.models import LegRole
    from tests.auto_trade.storage.test_scenario_store import _candidate, _store, NOW as source_now
    store = _store(tmp_path)
    original = _candidate()
    candidate = replace(original, legs=(original.legs[0], replace(original.legs[1], role=LegRole.ADD)),
        allocation=replace(original.allocation, leg_fractions={LegRole.LEG1: 0.6, LegRole.ADD: 0.4}))
    store.write_candidate(candidate)
    intent = SimpleNamespace(scenario_id=candidate.scenario_id, planned_add_leg_id=candidate.legs[1].leg_id)
    with store._connect() as connection:
        _assert_add_origin_rung_available(connection, intent, as_of=source_now)
    leg = store.read_leg(intent.scenario_id, intent.planned_add_leg_id)
    runtime = reduce_leg(leg.runtime, EntryEvent(event_id="actual-rung-retirement",
        scenario_id=intent.scenario_id, leg_id=intent.planned_add_leg_id,
        kind=EntryEventType(event_kind), revision=leg.revision+1,
        occurred_at=source_now+timedelta(seconds=1)))
    assert store.apply_leg_event(intent.scenario_id, intent.planned_add_leg_id, runtime,
                                expected_revision=leg.revision)
    with store._connect() as connection:
        before = tuple(connection.iterdump())
        for cutoff in (source_now, source_now+timedelta(seconds=2)):
            with pytest.raises(ApprovalConflict, match="rung state is unavailable"):
                _assert_add_origin_rung_available(connection, intent, as_of=cutoff)
        assert tuple(connection.iterdump()) == before
    assert store.read_leg(intent.scenario_id, intent.planned_add_leg_id).runtime == runtime


def test_add_origin_history_read_is_only_latest_head_and_exact_origin_pk(add_origin_source, monkeypatch):
    from contextlib import contextmanager
    state = add_origin_source
    for iteration in range(3):
        snapshot = _origin_capture(state, evidence_digest=f"bounded-hold-{iteration}")
        state.journal.commit(snapshot, (), state_after=snapshot.view.state)
    queries = []
    connection_method = state.journal._connection
    @contextmanager
    def traced(**kwargs):
        with connection_method(**kwargs) as connection:
            connection.set_trace_callback(queries.append)
            yield connection
    monkeypatch.setattr(state.journal, "_connection", traced)
    assert state.journal.pending_add_origins(state.ref.campaign_id, as_of=_dispatch_now(state)) == (state.origin,)
    journal_reads = [q.lower() for q in queries if "select" in q.lower() and "from campaign_management_decisions_v1" in q.lower()]
    assert len(journal_reads) == 2
    assert "order by revision desc limit 1" in journal_reads[0]
    assert "and revision=" in journal_reads[1]


@pytest.mark.parametrize("strip_parent", [False, True])
def test_add_origin_cannot_be_reclassified_fresh_with_a_larger_cap(add_origin_source, strip_parent):
    from auto_trade.position.lifecycle import propose_campaign_actions
    from auto_trade.storage.trade_campaign_ledger import _digest, _management_json
    state = add_origin_source
    snapshot = _origin_capture(state, with_intent=True)
    decision, = propose_campaign_actions(snapshot.view, snapshot.target)
    forged = replace(decision, campaign_plan=replace(decision.campaign_plan,
        add_origin=None, requested_quantity=state.origin.ref.quantity_cap*2))
    if strip_parent:
        view = replace(snapshot.view, parents=(replace(snapshot.view.parents[0], add_origin=None),))
        snapshot = replace(snapshot, view=view, input_digest=_digest(snapshot.input_json, _management_json(view)))
    before = _rows(state.path, "SELECT revision,input_digest FROM campaign_management_decisions_v1")
    with pytest.raises(ApprovalConflict, match="origin"):
        state.journal.commit(snapshot, (forged,), state_after=snapshot.view.state)
    assert _rows(state.path, "SELECT revision,input_digest FROM campaign_management_decisions_v1") == before


def test_dispatch_recovery_rejects_corrupt_selection_before_seal_clock(journal_source):
    import json
    from tests.auto_trade.storage.test_campaign_management_journal import _capture, _hard_plan
    from auto_trade.position.lifecycle import propose_campaign_actions
    state = journal_source
    journal = CampaignManagementJournal(state.path, clock=Clock(NOW, RuntimeError("selection seal failure")))
    snapshot = _capture(journal, state, plans=(_hard_plan(state),))
    with pytest.raises(RuntimeError, match="selection seal failure"):
        journal.commit(snapshot, propose_campaign_actions(snapshot.view, snapshot.target), state_after=snapshot.view.state)
    with sqlite3.connect(state.path) as connection:
        rows = json.loads(connection.execute("SELECT decisions_json FROM campaign_management_decisions_v1").fetchone()[0])
        rows[0]["position_version"] += 1
        connection.execute("UPDATE campaign_management_decisions_v1 SET decisions_json=?", (json.dumps(rows),))
    clock = Clock()
    with pytest.raises(ApprovalConflict, match="selection_digest_changed"):
        CampaignManagementJournal(state.path, clock=clock).recover(state.target.campaign_id)
    assert clock.calls == []
    assert _rows(state.path, "SELECT visible_at FROM campaign_management_decisions_v1") == [(None,)]


def _spec(order, reservation):
    return TradeCampaignSpec("campaign-fixture", order.symbol, "root-fixture", order.approved_at,
                             reservation.group_risk_cap_cash, order.policy_version, "state-fixture")


# These direct accounting fixtures deliberately isolate cash ownership from modeled
# future costs. Production tests below use the assembled runtime's actual policy.
_ACCOUNTING_COST = dict(campaign_cost_rates=RoundTripCostRates(0.0, 0.0),
                        campaign_unpaid_entry_book_quote=0.0)


@pytest.fixture
def flat_source(tmp_path):
    with _closed_root(tmp_path) as state:
        yield state


def test_flat_observation_actual_last_close_without_target_or_action_authority(flat_source):
    from auto_trade.position.models import TradeCampaignState
    state = flat_source
    clock = Clock(NOW + timedelta(seconds=3), NOW + timedelta(seconds=4))
    journal = CampaignManagementJournal(state.effects._path, clock=clock)
    root = state.original.campaign_id
    page = journal.flat_candidates(as_of=state.clock[0], limit=1)
    assert page.trade_campaign_ids == (root,) and page.next_after is None
    observation = journal.capture_flat(root, as_of=state.clock[0])
    assert observation.target is None and observation.state_after is TradeCampaignState.FLAT
    assert observation.physical_closed_at == NOW + timedelta(seconds=2)
    assert observation.initial_risk_budget_cash == state.original_capacity.initial_risk_budget_cash
    assert observation.loss_high_water_cash > 0 and observation.cumulative_net_cash < 0
    assert clock.calls == []
    receipt = journal.commit_flat(observation)
    assert receipt.revision == 1 and receipt.visible_at == NOW + timedelta(seconds=4)
    assert journal.latest_flat(root, as_of=NOW + timedelta(seconds=3)) is None
    assert journal.latest_flat(root, as_of=receipt.visible_at, require_current=True) == receipt
    assert _rows(state.effects._path, "SELECT COUNT(*) FROM campaign_management_decisions_v1") == [(0,)]
    assert _rows(state.effects._path, "SELECT name FROM sqlite_master WHERE name='exposure_targets_v1'") == []
    assert len(_rows(state.effects._path, "SELECT * FROM effect_outbox")) == 2


def test_flat_funding_pending_is_physical_zero_without_root_budget_reset(flat_source):
    state = flat_source
    journal = CampaignManagementJournal(state.effects._path, clock=lambda: state.clock[0])
    observation = journal.capture_flat(state.original.campaign_id, as_of=state.clock[0])
    receipt = journal.commit_flat(observation)
    revised = _write_setup(state, 3)
    _assert_old_root(state, revised)
    _complete_zero_cash_funding(state)
    _assert_old_root(state, revised)  # setup preceded actual funding-completion receipt
    assert journal.capture_flat(state.original.campaign_id, as_of=state.clock[0]) == observation
    assert journal.latest_flat(state.original.campaign_id, as_of=state.clock[0], require_current=True) == receipt
    assert _rows(state.effects._path, "SELECT COUNT(*) FROM campaign_lifecycle_observations_v1") == [(1,)]


def test_campaign_projection_zero_funding_completion_is_receipt_not_cash(flat_source):
    state = flat_source
    before_at = state.clock[0]
    before, = state.effects.read_trade_campaigns(as_of=before_at)
    assert before["signed_funding_cash"] == 0.0 and before["funding_complete"] is False
    assert before["order_coverage_complete"] is True and before["pending_order_ids"] == ()
    allocations = before["layers"][0]["fill_allocations"]
    assert allocations == [dict(event_id="root-receipt-entry", share=1.0, signed_quantity=state.entry.quantity),
        dict(event_id="root-receipt-close-fill", share=1.0, signed_quantity=-state.entry.quantity)]
    completed_at = _complete_zero_cash_funding(state)
    after, = state.effects.read_trade_campaigns(as_of=completed_at)
    assert after["funding_complete"] is True and after["signed_funding_cash"] == 0.0
    assert after["cumulative_net_cash"] == before["cumulative_net_cash"]
    assert after["layers"] == before["layers"]
    assert state.effects.read_trade_campaigns(as_of=before_at) == (before,)
    reader = SqliteEffectStore(state.effects._path, read_only=True, initialize=False, knowledge_clock=Clock())
    with sqlite3.connect(state.effects._path) as connection:
        version = connection.execute("PRAGMA data_version").fetchone()[0]
        assert reader.read_trade_campaigns(as_of=completed_at) == (after,)
        assert reader.read_trade_campaigns(as_of=before_at) == (before,)
        from auto_trade.research.learn.attribution import aggregate_trade_campaign_economics, attribute_position
        fills = reader.read_shadow_fills(as_of=completed_at)
        parent = after["layers"][0]["parent_position_id"]
        position = attribute_position(position_id=parent, records=(), fills=fills)
        economics = aggregate_trade_campaign_economics((position,), after["layers"], campaign=after,
                                                      fills=fills, as_of=completed_at)
        assert economics.sample_count == 1 and economics.coverage == "complete"
        assert economics.signed_funding_cash == 0 and economics.net_cash == after["cumulative_net_cash"]
        assert connection.execute("PRAGMA data_version").fetchone()[0] == version
    reader.close()


def test_campaign_projection_base_funding_completion_has_actual_closing_witness(tmp_path):
    with _closed_root(tmp_path, base_complete=True) as state:
        initial, = state.effects.read_trade_campaigns(as_of=NOW)
        assert initial["funding_complete"] is False  # prepared-only is not vacuous completion
        assert initial["signed_funding_cash"] == 0.0
        assert initial["layers"][0]["fill_allocations"] == []
        assert initial["order_coverage_complete"] is True
        assert initial["pending_order_ids"] == (state.entry.client_order_id,)
        complete, = state.effects.read_trade_campaigns(as_of=state.clock[0])
        assert complete["funding_complete"] is True
        assert _rows(state.effects._path, "SELECT COUNT(*) FROM shadow_fill_economics_revisions_v1") == [(0,)]


@pytest.mark.parametrize("fault", ["missing_clock", "naive_clock", "missing_binding", "legacy_transitions"])
def test_campaign_projection_missing_order_evidence_preserves_known_cash_and_unknown(flat_source, fault):
    state = flat_source
    before, = state.effects.read_trade_campaigns(as_of=state.clock[0])
    with sqlite3.connect(state.effects._path) as connection:
        if fault == "legacy_transitions":
            connection.execute("DROP TABLE effect_transitions_v1")
        elif fault == "missing_binding":
            connection.execute("DELETE FROM campaign_order_bindings_v1 WHERE client_order_id=?", (state.entry.client_order_id,))
        else:
            connection.execute("UPDATE execution_order_facts SET prepared_at=? WHERE client_order_id=?",
                (None if fault == "missing_clock" else NOW.replace(tzinfo=None).isoformat(), state.entry.client_order_id))
    reader = SqliteEffectStore(state.effects._path, read_only=True, initialize=False)
    after, = reader.read_trade_campaigns(as_of=state.clock[0])
    assert after["order_coverage_complete"] is False and after["pending_order_ids"] is None
    assert after["cumulative_net_cash"] == before["cumulative_net_cash"]
    assert after["signed_funding_cash"] == before["signed_funding_cash"]
    assert after["layers"] == before["layers"]
    reader.close()


def test_campaign_projection_unsealed_funding_completion_recovery_never_backdates(flat_source, monkeypatch):
    from tests.auto_trade.storage.test_campaign_management_root_receipt import _schedule
    state = flat_source
    written = NOW+timedelta(seconds=6)
    state.clock[0] = written
    with monkeypatch.context() as patch:
        patch.setattr(state.effects, "_seal_after_commit", lambda *args, **kwargs: None)
        assert state.effects.reconcile_exact_funding_for_symbol(state.entry.symbol, settlements=(),
            schedule=_schedule(written), now=written) == 1
    before, = state.effects.read_trade_campaigns(as_of=written)
    assert before["funding_complete"] is False
    assert _rows(state.effects._path, "SELECT visible_at FROM shadow_fill_economics_revisions_v1") == [(None,)]
    state.clock[0] = written+timedelta(seconds=2)
    state.effects.read_shadow_fills(as_of=state.clock[0])  # existing explicit writable recovery
    after, = state.effects.read_trade_campaigns(as_of=state.clock[0])
    assert after["funding_complete"] is True
    assert state.effects.read_trade_campaigns(as_of=written) == (before,)


@pytest.fixture
def projection_open_source(tmp_path):
    from types import SimpleNamespace
    from tests.auto_trade.storage.test_campaign_root_lifecycle import prepared
    from tests.auto_trade.storage.test_shadow_account_ledger import _fill
    clock, scenarios, effects, candidate, entry, approval = prepared(tmp_path)
    try:
        lease = SqliteOwnershipStore(effects._path).acquire("effect-outbox", "projection-test", NOW, timedelta(days=1))
        assert effects.claim(entry, _context(approval), lease).acquired
        clock[0] = NOW+timedelta(seconds=1)
        projection = effects.record_execution(_fill(entry, event_id="projection-entry", price=entry.reference_price,
            observed_at=clock[0], available_at=clock[0]), lease)
        yield SimpleNamespace(clock=clock, effects=effects, candidate=candidate, entry=entry,
                              projection=projection, lease=lease)
    finally:
        scenarios.close()
        effects.close()


def test_campaign_projection_actual_late_funding_and_reversal_are_not_allocated_cash(projection_open_source):
    from auto_trade.market_data.models import FundingSettlementFact
    from tests.auto_trade.storage.test_funding_accrual import _full_reduce
    from tests.auto_trade.storage.test_shadow_account_ledger import _fill
    state = projection_open_source
    parent = state.effects.read_shadow_account().open_positions[0]
    settled = NOW+timedelta(seconds=28800-int(NOW.timestamp()) % 28800)
    state.clock[0] = settled+timedelta(seconds=1)
    fact = FundingSettlementFact(settlement_at=settled, available_at=state.clock[0],
        funding_rate=3.0/(parent.quantity*parent.average_entry_price), mark_price=parent.average_entry_price)
    assert state.effects.accrue_exact_position_funding(parent.position_id, settlements=(fact,), now=state.clock[0]) == pytest.approx(-3)
    charged_at = state.clock[0]
    charged, = state.effects.read_trade_campaigns(as_of=charged_at)
    assert charged["signed_funding_cash"] == pytest.approx(-3)
    assert charged["allocated_funding_cash"] == 0 and charged["funding_complete"] is False
    state.clock[0] += timedelta(seconds=1)
    close = _full_reduce(state.entry, state.projection, quantity=state.entry.quantity, client_order_id="projection-backdated-close")
    state.effects.prepare_management(close)
    event = _fill(close, event_id="projection-backdated-close-fill", price=state.entry.reference_price,
                  observed_at=NOW+timedelta(seconds=2), available_at=state.clock[0])
    state.effects.record_execution(event, state.lease)
    state.effects.record_execution(event, state.lease)
    final, = state.effects.read_trade_campaigns(as_of=state.clock[0])
    assert final["signed_funding_cash"] == pytest.approx(0)
    assert final["allocated_funding_cash"] == 0
    assert state.effects.read_trade_campaigns(as_of=charged_at) == (charged,)
    assert _rows(state.effects._path, "SELECT signed_funding_cash FROM campaign_cash_events_v1 "
        "WHERE event_key LIKE 'funding%' ORDER BY sequence") == [(-3.0,), (3.0,)]
    account = state.effects.read_shadow_account()
    assert final["cumulative_net_cash"] == pytest.approx(account.realized_pnl-account.fees_paid+account.funding_pnl)
    assert len(final["layers"][0]["fill_allocations"]) == 2


def test_campaign_projection_closed_late_settlement_uses_actual_receipt_and_retry(projection_open_source):
    from auto_trade.market_data.models import FundingSettlementFact, FundingScheduleFact
    from tests.auto_trade.storage.test_funding_accrual import _full_reduce
    from tests.auto_trade.storage.test_shadow_account_ledger import _fill
    state = projection_open_source
    grid = NOW+timedelta(seconds=28800-int(NOW.timestamp()) % 28800)
    state.clock[0] = grid+timedelta(seconds=1)
    close = _full_reduce(state.entry, state.projection, quantity=state.entry.quantity, client_order_id="projection-late-funding-close")
    state.effects.prepare_management(close)
    state.effects.record_execution(_fill(close, event_id="projection-late-funding-close-fill", price=state.entry.reference_price,
        observed_at=state.clock[0], available_at=state.clock[0]), state.lease)
    closed_at = state.clock[0]
    before, = state.effects.read_trade_campaigns(as_of=closed_at)
    assert before["funding_complete"] is False and before["signed_funding_cash"] == 0
    state.clock[0] = grid+timedelta(seconds=10)
    fact = FundingSettlementFact(settlement_at=grid, available_at=state.clock[0],
        funding_rate=2.5/(state.entry.quantity*state.entry.reference_price), mark_price=state.entry.reference_price)
    schedule = FundingScheduleFact(interval_hours=8, anchor_settlement_at=grid, available_at=state.clock[0])
    assert state.effects.reconcile_exact_funding_for_symbol(state.entry.symbol, settlements=(fact,), schedule=schedule,
                                                          now=state.clock[0]) == 1
    after, = state.effects.read_trade_campaigns(as_of=state.clock[0])
    assert after["funding_complete"] is True and after["signed_funding_cash"] == pytest.approx(-2.5)
    assert after["allocated_funding_cash"] == pytest.approx(-2.5)
    assert after["cumulative_net_cash"] == pytest.approx(before["cumulative_net_cash"]-2.5)
    assert state.effects.reconcile_exact_funding_for_symbol(state.entry.symbol, settlements=(fact,), schedule=schedule,
                                                          now=state.clock[0]) == 0
    assert state.effects.read_trade_campaigns(as_of=state.clock[0]) == (after,)
    assert state.effects.read_trade_campaigns(as_of=closed_at) == (before,)


@pytest.mark.parametrize("terminal_fault", [None, "unsealed", "missing", "future"])
def test_campaign_projection_unknown_pending_requires_terminal_receipt(projection_open_source, terminal_fault):
    from tests.auto_trade.storage.test_funding_accrual import _full_reduce
    state = projection_open_source
    state.clock[0] = NOW+timedelta(seconds=2)
    close = _full_reduce(state.entry, state.projection, quantity=state.entry.quantity, client_order_id="projection-unknown-close")
    state.effects.prepare_management(close)
    prepared_at = state.clock[0]
    prepared, = state.effects.read_trade_campaigns(as_of=prepared_at)
    assert prepared["order_coverage_complete"] is True and prepared["pending_order_ids"] == (close.client_order_id,)
    state.clock[0] += timedelta(seconds=1)
    unknown = ExecutionEvent(event_id="projection-unknown", client_order_id=close.client_order_id,
        exchange_order_id=None, status=ExecutionStatus.UNKNOWN, cumulative_filled_quantity=0,
        average_fill_price=None, source_sequence=1, observed_at=state.clock[0], available_at=state.clock[0])
    state.effects.record_execution(unknown, state.lease)
    unknown_at = state.clock[0]
    uncertain, = state.effects.read_trade_campaigns(as_of=unknown_at)
    assert uncertain["order_coverage_complete"] is False and uncertain["pending_order_ids"] is None
    state.clock[0] += timedelta(seconds=1)
    canceled = replace(unknown, event_id="projection-known-cancel", status=ExecutionStatus.CANCELED,
        source_sequence=2, observed_at=state.clock[0], available_at=state.clock[0])
    state.effects.record_execution(canceled, state.lease)
    final, = state.effects.read_trade_campaigns(as_of=state.clock[0])
    assert final["order_coverage_complete"] is True and final["pending_order_ids"] == ()
    assert final["cumulative_net_cash"] == prepared["cumulative_net_cash"]
    assert state.effects.read_trade_campaigns(as_of=prepared_at) == (prepared,)
    assert state.effects.read_trade_campaigns(as_of=unknown_at) == (uncertain,)
    if terminal_fault is not None:
        with sqlite3.connect(state.effects._path) as connection:
            clause = "WHERE client_order_id=? AND source_event_id=?"
            if terminal_fault == "missing":
                connection.execute("DELETE FROM effect_transitions_v1 " + clause, (close.client_order_id, canceled.event_id))
            else:
                connection.execute("UPDATE effect_transitions_v1 SET visible_at=? " + clause,
                    (None if terminal_fault == "unsealed" else (state.clock[0]+timedelta(seconds=1)).timestamp(),
                     close.client_order_id, canceled.event_id))
        denied, = state.effects.read_trade_campaigns(as_of=state.clock[0])
        assert denied["order_coverage_complete"] is False and denied["pending_order_ids"] is None


def test_flat_restart_duplicate_capture_commit_recovery_no_write_no_clock(flat_source):
    state = flat_source
    root = state.original.campaign_id
    journal = CampaignManagementJournal(state.effects._path, clock=lambda: state.clock[0])
    observation = journal.capture_flat(root, as_of=state.clock[0])
    receipt = journal.commit_flat(observation)
    reopened = CampaignManagementJournal(state.effects._path, clock=Clock())
    with sqlite3.connect(state.effects._path) as connection:
        before = tuple(connection.iterdump())
    assert reopened.capture_flat(root, as_of=NOW + timedelta(seconds=8)) == observation
    assert reopened.commit_flat(observation) == receipt
    assert reopened.recover_flat(root) == receipt
    assert reopened.recover_flat("unknown-root") is None
    with sqlite3.connect(state.effects._path) as connection:
        assert tuple(connection.iterdump()) == before


def test_flat_source_commit_seal_failure_reopen_cannot_backdate(flat_source):
    state = flat_source
    root = state.original.campaign_id
    write = NOW + timedelta(seconds=3)
    journal = CampaignManagementJournal(state.effects._path, clock=Clock(write, RuntimeError("seal failed")))
    observation = journal.capture_flat(root, as_of=state.clock[0])
    with pytest.raises(RuntimeError, match="seal failed"):
        journal.commit_flat(observation)
    assert _rows(state.effects._path, "SELECT written_at,visible_at FROM campaign_lifecycle_observations_v1") == [(write.timestamp(), None)]
    assert journal.latest_flat(root, as_of=NOW + timedelta(days=1)) is None
    regressed = CampaignManagementJournal(state.effects._path, clock=Clock(NOW + timedelta(seconds=2)))
    with pytest.raises((ValueError, ApprovalConflict), match="regress|precedes"):
        regressed.recover_flat(root)
    assert _rows(state.effects._path, "SELECT visible_at FROM campaign_lifecycle_observations_v1") == [(None,)]
    visible = NOW + timedelta(seconds=6)
    recovered = CampaignManagementJournal(state.effects._path, clock=Clock(visible)).recover_flat(root)
    assert recovered.observation == observation and recovered.revision == 1
    assert recovered.written_at == write and recovered.visible_at == visible
    assert journal.latest_flat(root, as_of=visible - timedelta(microseconds=1)) is None
    assert journal.latest_flat(root, as_of=visible, require_current=True) == recovered


@pytest.mark.parametrize("fault", ["unsealed_fill", "future_fill", "missing_transition", "missing_attribution"])
def test_flat_rejects_unknown_or_unsealed_close_evidence(flat_source, fault):
    state = flat_source
    statements = {
        "unsealed_fill": "UPDATE shadow_account_fills SET visible_at=NULL WHERE event_id='root-receipt-close-fill'",
        "future_fill": "UPDATE shadow_account_fills SET visible_at=visible_at+10 WHERE event_id='root-receipt-close-fill'",
        "missing_transition": "DELETE FROM effect_transitions_v1 WHERE source_event_id='root-receipt-close-fill'",
        "missing_attribution": "DELETE FROM layer_fill_attributions_v1 WHERE event_id='root-receipt-close-fill'",
    }
    with sqlite3.connect(state.effects._path) as connection:
        connection.execute(statements[fault])
    journal = CampaignManagementJournal(state.effects._path, clock=Clock())
    with pytest.raises(ApprovalConflict):
        journal.capture_flat(state.original.campaign_id, as_of=state.clock[0])
    assert _rows(state.effects._path, "SELECT COUNT(*) FROM campaign_lifecycle_observations_v1") == [(0,)]


def test_flat_source_and_revision_cas_reject_mutation_and_competing_capture(flat_source):
    state = flat_source
    journal = CampaignManagementJournal(state.effects._path, clock=lambda: NOW + timedelta(seconds=5))
    observation = journal.capture_flat(state.original.campaign_id, as_of=state.clock[0])
    competitor = journal.capture_flat(state.original.campaign_id, as_of=NOW + timedelta(seconds=3))
    with pytest.raises(ApprovalConflict, match="payload differs"):
        journal.commit_flat(replace(observation, initial_risk_budget_cash=observation.initial_risk_budget_cash * 2))
    receipt = journal.commit_flat(observation)
    with pytest.raises(ApprovalConflict, match="retry context changed"):
        journal.commit_flat(competitor)
    assert journal.latest_flat(state.original.campaign_id, as_of=receipt.visible_at) == receipt


@pytest.mark.parametrize("limit", [0, 257, True])
def test_flat_candidate_page_rejects_invalid_limit(flat_source, limit):
    journal = CampaignManagementJournal(flat_source.effects._path, clock=Clock())
    with pytest.raises(ValueError, match="limit"):
        journal.flat_candidates(as_of=flat_source.clock[0], limit=limit)


def _reopen_flat_root(state, *, maker=False, fill=True, separate_root=False):
    """A real new candidate/approval on the unsettled original root, no SQL state fabrication."""
    from auto_trade.entry.idempotency import build_entry_intent
    from auto_trade.entry.execution_policy import EntryExecutionRoute
    from auto_trade.execution.models import build_approved_order, OrderAction, OrderKind
    from auto_trade.execution.queue_model import PassiveTapeState
    from auto_trade.storage.kill import AuthorityVersionStore
    from auto_trade.risk.engine import evaluate_entry_intent
    from auto_trade.risk.models import RiskLimits
    from tests.auto_trade.entry.test_models_idempotency import _evidence, _cell_key
    from tests.auto_trade.storage.test_campaign_root_lifecycle import _public_capacity, refreshed
    from tests.auto_trade.storage.test_shadow_account_ledger import _fill
    from tests.auto_trade.risk import test_engine as risk
    if separate_root:
        state.clock[0] = NOW + timedelta(seconds=8)
        candidate = refreshed(state.candidate, at=state.clock[0], strategy_id="independent-flat-root")
        state.scenarios.write_candidate(candidate)
    else:
        candidate = _write_setup(state, 8)
    capacity = _public_capacity(state.effects, candidate, state.clock[0])
    if separate_root:
        assert capacity.availability == "new" and capacity.initial_risk_budget_cash is None
    else:
        assert capacity.availability == "known" and capacity.thesis_root_id == state.original.thesis_root_id
    intent = build_entry_intent(candidate, candidate.legs[0], replace(_evidence(), observed_at=state.clock[0]),
        decision_id="flat-reopen-entry", cell_key=replace(_cell_key(), strategy_id=candidate.strategy_id))
    authority = AuthorityVersionStore(state.effects._path).read()
    portfolio = replace(risk._portfolio(as_of=state.clock[0]), version=authority.portfolio_version,
        kill_epoch=authority.kill_epoch, health_version="health-v2")
    decision = evaluate_entry_intent(intent, risk._edge(scenario_id=candidate.scenario_id, strategy_id=candidate.strategy_id),
        risk._feasibility(scenario_id=candidate.scenario_id, as_of=state.clock[0], expires_at=NOW+timedelta(minutes=1)),
        portfolio, risk._bracket(), RiskLimits(), state.clock[0], campaign_capacity=capacity)
    assert decision.allowed, decision.reasons
    kwargs = dict(limit_price=100.0, post_only=True, execution_route=EntryExecutionRoute.PASSIVE_THEN_TAKER) if maker else {}
    order = build_approved_order(intent=intent, approval=decision.approval, action=OrderAction.ENTRY,
        order_kind=OrderKind.LIMIT if maker else OrderKind.MARKET, client_order_id="flat-reopen-entry",
        quantity=decision.approval.quantity, **kwargs)
    state.effects.prepare(order, decision.reservation, **_ACCOUNTING_COST)
    lease = SqliteOwnershipStore(state.effects._path).acquire("effect-outbox", "root-receipt-test", NOW,
        timedelta(minutes=5))
    assert state.effects.claim(order, _context(decision, now=state.clock[0], portfolio_version=authority.portfolio_version), lease).acquired
    if maker:
        state.effects.accept_passive_order(client_order_id=order.client_order_id, symbol=order.symbol,
            side=order.side, requested_quantity=order.quantity, limit_price=100.0, accepted_at=state.clock[0],
            deadline=NOW + timedelta(seconds=30), book_frame_id="flat-reopen-book",
            state=PassiveTapeState(0.0, 0.0, None, None, None))
    projection = None
    if fill:
        state.clock[0] = NOW + timedelta(seconds=9)
        event = _fill(order, event_id="flat-reopen-fill", price=100.0, observed_at=state.clock[0], available_at=state.clock[0])
        if maker:
            event = replace(event, status=ExecutionStatus.PARTIALLY_FILLED,
                cumulative_filled_quantity=order.quantity / 2, liquidity_role="maker", fee_quote=0.01)
        projection = state.effects.record_execution(event, lease)
    return order, projection, lease


def _reclose_flat_root(state, order, projection, lease, *, declared_fraction=1):
    from tests.auto_trade.storage.test_funding_accrual import _full_reduce
    from tests.auto_trade.storage.test_shadow_account_ledger import _fill
    state.clock[0] = NOW + timedelta(seconds=10)
    close = _full_reduce(order, projection, quantity=projection.cumulative_filled_quantity * declared_fraction,
        client_order_id="flat-reclose")
    state.effects.prepare_management(close)
    event = _fill(close, event_id="flat-reclose-fill", price=100.0,
        observed_at=state.clock[0], available_at=state.clock[0])
    state.effects.record_execution(replace(event, cumulative_filled_quantity=projection.cumulative_filled_quantity), lease)
    assert state.effects.read_shadow_account().open_positions == ()


@pytest.mark.parametrize("reclose", [False, True])
def test_flat_late_fill_and_flat_again_aba_reject_original_source_cas(flat_source, reclose):
    state = flat_source
    journal = CampaignManagementJournal(state.effects._path, clock=lambda: state.clock[0])
    root = state.original.campaign_id
    observation = journal.capture_flat(root, as_of=state.clock[0])
    order, projection, lease = _reopen_flat_root(state)
    if reclose:
        _reclose_flat_root(state, order, projection, lease)
    with pytest.raises(ApprovalConflict):
        journal.commit_flat(observation)
    assert _rows(state.effects._path, "SELECT COUNT(*) FROM campaign_lifecycle_observations_v1") == [(0,)]
    fresh = journal.capture_flat(root, as_of=state.clock[0])
    if reclose:
        assert fresh.physical_digest != observation.physical_digest
        assert fresh.physical_closed_at == state.clock[0]
        assert journal.commit_flat(fresh).revision == 1
    else:
        assert fresh is None


def test_flat_unsealed_history_is_recovery_candidate_after_actual_reopen(flat_source):
    state = flat_source
    root = state.original.campaign_id
    journal = CampaignManagementJournal(state.effects._path,
        clock=Clock(NOW + timedelta(seconds=3), RuntimeError("seal crashed")))
    observation = journal.capture_flat(root, as_of=state.clock[0])
    with pytest.raises(RuntimeError, match="seal crashed"):
        journal.commit_flat(observation)
    _reopen_flat_root(state)
    recovered_journal = CampaignManagementJournal(state.effects._path, clock=Clock(NOW + timedelta(seconds=11)))
    assert root in recovered_journal.flat_candidates(as_of=state.clock[0]).trade_campaign_ids
    receipt = recovered_journal.recover_flat(root)
    assert receipt.observation == observation and receipt.visible_at == NOW + timedelta(seconds=11)
    assert recovered_journal.latest_flat(root, as_of=NOW + timedelta(seconds=10)) is None
    assert recovered_journal.capture_flat(root, as_of=receipt.visible_at) is None
    assert recovered_journal.latest_flat(root, as_of=receipt.visible_at) == receipt
    assert recovered_journal.latest_flat(root, as_of=receipt.visible_at, require_current=True) is None
    assert root not in recovered_journal.flat_candidates(as_of=receipt.visible_at).trade_campaign_ids


@pytest.mark.parametrize("pending_kind", ["prepared", "maker", "maker_cancel", "unknown"])
def test_flat_never_confuses_pending_maker_or_unknown_with_zero(flat_source, pending_kind):
    state = flat_source
    order, projection, lease = _reopen_flat_root(state, maker=pending_kind in ("maker", "maker_cancel"),
        fill=pending_kind in ("maker", "maker_cancel"))
    if projection is not None:
        _reclose_flat_root(state, order, projection, lease)
    if pending_kind == "maker_cancel":
        row = state.effects.read_passive_order(order.client_order_id)
        assert not state.effects.cancel_passive_order(order.client_order_id, reason="campaign-residual",
            expected_version=row.version, requested_at=state.clock[0])
    elif pending_kind == "unknown":
        state.clock[0] = NOW + timedelta(seconds=9)
        state.effects.record_execution(ExecutionEvent(event_id="flat-unknown", client_order_id=order.client_order_id,
            exchange_order_id="unknown", status=ExecutionStatus.UNKNOWN, cumulative_filled_quantity=0.0,
            average_fill_price=None, source_sequence=1, observed_at=state.clock[0], available_at=state.clock[0]), lease)
    journal = CampaignManagementJournal(state.effects._path, clock=Clock())
    if pending_kind == "unknown":
        with pytest.raises(ApprovalConflict, match="unknown"):
            journal.capture_flat(state.original.campaign_id, as_of=state.clock[0])
    else:
        assert journal.capture_flat(state.original.campaign_id, as_of=state.clock[0]) is None


@pytest.mark.parametrize("fault", ["facts", "outbox", "projection", "false_terminal"])
def test_flat_bound_pending_order_cannot_disappear_or_borrow_another_receipt(flat_source, fault):
    state = flat_source
    order, _, _ = _reopen_flat_root(state, fill=False)
    with sqlite3.connect(state.effects._path) as connection:
        if fault == "false_terminal":
            connection.execute("UPDATE execution_projections SET status='filled' WHERE client_order_id=?", (order.client_order_id,))
        else:
            table = {"facts": "execution_order_facts", "outbox": "effect_outbox", "projection": "execution_projections"}[fault]
            connection.execute(f"DELETE FROM {table} WHERE client_order_id=?", (order.client_order_id,))
    journal = CampaignManagementJournal(state.effects._path, clock=Clock())
    with pytest.raises(ApprovalConflict, match="source.*missing|source receipt"):
        journal.capture_flat(state.original.campaign_id, as_of=state.clock[0])


def test_flat_close_position_uses_actual_fill_beyond_original_requested_quantity(flat_source):
    state = flat_source
    order, projection, lease = _reopen_flat_root(state)
    _reclose_flat_root(state, order, projection, lease, declared_fraction=.5)
    journal = CampaignManagementJournal(state.effects._path, clock=lambda: state.clock[0])
    observation = journal.capture_flat(state.original.campaign_id, as_of=state.clock[0])
    assert observation.physical_closed_at == state.clock[0]
    assert journal.commit_flat(observation).revision == 1


def test_flat_candidates_keyset_pages_do_not_silently_drop_closed_roots(flat_source):
    state = flat_source
    order, projection, lease = _reopen_flat_root(state, separate_root=True)
    _reclose_flat_root(state, order, projection, lease)
    journal = CampaignManagementJournal(state.effects._path, clock=Clock())
    first = journal.flat_candidates(as_of=state.clock[0], limit=1)
    assert len(first.trade_campaign_ids) == 1 and first.next_after == first.trade_campaign_ids[-1]
    second = journal.flat_candidates(as_of=state.clock[0], limit=1, after_campaign_id=first.next_after)
    assert len(second.trade_campaign_ids) == 1 and second.next_after is None
    roots = first.trade_campaign_ids + second.trade_campaign_ids
    assert len(set(roots)) == 2 and state.original.campaign_id in roots
    assert all(journal.capture_flat(root, as_of=state.clock[0]) is not None for root in roots)


def test_flat_sealed_close_reopen_reclose_appends_once_and_keeps_original_history(flat_source):
    state = flat_source
    root = state.original.campaign_id
    journal = CampaignManagementJournal(state.effects._path, clock=lambda: state.clock[0])
    original = journal.commit_flat(journal.capture_flat(root, as_of=state.clock[0]))
    order, projection, lease = _reopen_flat_root(state)
    assert journal.latest_flat(root, as_of=state.clock[0], require_current=True) is None
    _reclose_flat_root(state, order, projection, lease)
    second = journal.commit_flat(journal.capture_flat(root, as_of=state.clock[0]))
    assert second.revision == 2 and second.observation.physical_digest != original.observation.physical_digest
    assert second.observation.initial_risk_budget_cash == original.observation.initial_risk_budget_cash
    assert journal.latest_flat(root, as_of=original.visible_at) == original
    assert journal.latest_flat(root, as_of=state.clock[0], require_current=True) == second
    restarted = CampaignManagementJournal(state.effects._path, clock=Clock())
    assert restarted.commit_flat(restarted.capture_flat(root, as_of=state.clock[0])) == second
    assert _rows(state.effects._path, "SELECT revision FROM campaign_lifecycle_observations_v1 ORDER BY revision") == [(1,), (2,)]


def test_desired_source_journal_capture_seal_decode_retains_original_election(journal_source):
    from auto_trade.storage.trade_campaign_ledger import _management_json, _management_snapshot
    from auto_trade.position.lifecycle import propose_campaign_actions
    from auto_trade.position.models import Situation, SituationFact
    from tests.auto_trade.storage.test_exposure_targets import desired_source, publish_demands
    from tests.auto_trade.risk.test_engine import _bracket
    state = journal_source
    source = desired_source()
    publication = NOW + timedelta(seconds=2)
    state.targets_store.clock = lambda: publication
    targets, _ = publish_demands(state.targets_store, state.portfolio, sources=(source,))
    target = next(t for t in targets.campaigns if t.campaign_id == "campaign-a")
    plan = replace(state.plans[0], facts=(SituationFact(Situation.SIGNAL_DECAY, NOW, source.decision.evidence_refs),))
    journal = CampaignManagementJournal(state.path, clock=lambda: publication)
    snapshot = journal.capture(target=target, portfolio=state.portfolio, plans=(plan,), rates=state.rates,
        as_of=publication, evidence_digest="source-observation",
        rebalance_bracket=_bracket(symbol=target.symbol, as_of=NOW, expires_at=publication+timedelta(minutes=1)))
    parent, = snapshot.view.parents
    assert parent.desired_demand == source.demand and parent.desired_decision == source.decision
    assert parent.facts == plan.facts
    assert _management_snapshot(_management_json(snapshot)) == snapshot
    decision, = propose_campaign_actions(snapshot.view, target)
    assert (decision.situation, decision.priority, decision.policy_version) == (
        source.decision.situation, source.decision.priority, source.decision.policy_version)
    receipt = journal.commit(snapshot, (decision,), state_after=snapshot.view.state)
    assert CampaignManagementJournal(state.path, clock=Clock()).recover(target.campaign_id) == receipt
    assert journal.records_with_inputs(as_of=publication) == ((snapshot, receipt),)


def test_old_journal_snapshot_missing_desired_fields_recovers_without_digest_rewrite(journal_source):
    import json
    from auto_trade.storage.trade_campaign_ledger import _digest, _management_json, _management_snapshot
    from tests.auto_trade.storage.test_campaign_management_journal import _capture
    state = journal_source
    journal = CampaignManagementJournal(state.path, clock=Clock(NOW, RuntimeError("old seal failure")))
    snapshot = _capture(journal, state)
    with pytest.raises(RuntimeError, match="old seal failure"):
        journal.commit(snapshot, (), state_after=snapshot.view.state)
    # An authentic previous-schema encoding: optional fields did not exist,
    # and its digest was calculated from that original view, not today's defaults.
    with sqlite3.connect(state.path) as connection:
        raw = json.loads(connection.execute("SELECT snapshot_json FROM campaign_management_decisions_v1").fetchone()[0])
        for parent in raw["view"]["parents"]:
            del parent["desired_demand"], parent["desired_decision"]
        raw["input_digest"] = _digest(raw["input_json"], _management_json(raw["view"]))
        encoded = _management_json(raw)
        connection.execute("UPDATE campaign_management_decisions_v1 SET input_digest=?,snapshot_json=?,selection_digest=NULL", (raw["input_digest"], encoded))
    typed = _management_snapshot(encoded)
    assert typed.view.parents[0].desired_demand is None and typed.view.parents[0].desired_decision is None
    restarted = CampaignManagementJournal(state.path, clock=Clock(NOW + timedelta(seconds=1)))
    receipt = restarted.recover(state.target.campaign_id)
    assert receipt.input_digest == raw["input_digest"]
    assert restarted.commit(typed, (), state_after=typed.view.state) == receipt
    assert restarted.records(as_of=NOW+timedelta(seconds=1)) == (receipt,)
    assert restarted.records_with_inputs(as_of=NOW+timedelta(seconds=1)) == ((typed, receipt),)
    assert _rows(state.path, "SELECT snapshot_json FROM campaign_management_decisions_v1") == [(encoded,)]


@pytest.fixture
def ordinary_cancel_source(ordinary_campaign, monkeypatch):
    from types import SimpleNamespace
    from tests.auto_trade.app.test_manage_campaign_execution import (
        _ordinary_reduction, _competing_reduce, _advance, _pending,
    )
    harness = ordinary_campaign
    pending = _ordinary_reduction(harness)
    with monkeypatch.context() as patch:
        def crash_before_fill(*args, **kwargs):
            raise RuntimeError("ordinary cancel fixture before fill")
        patch.setattr(harness.pipeline, "_fill_reduce", crash_before_fill)
        errors = []
        harness.pipeline._execute_campaign_plans((pending,), _lease(harness.assembled), pending.frame.observed_at, errors)
        assert len(errors) == 1 and "ordinary cancel fixture" in errors[0][1]
    _competing_reduce(harness)
    _advance(harness)
    captured = []
    with monkeypatch.context() as patch:
        def capture_cancel(client_order_id, now, lease, *, reason, campaign_cancel_decision_id):
            captured.append(dict(client_order_id=client_order_id, now=now,
                request_id=reason, decision_id=campaign_cancel_decision_id))
            return False  # journal is real and sealed; inspect proof before effect mutation
        patch.setattr(harness.assembled.effect_store, "abandon_stale_management_exit", capture_cancel)
        fresh = _pending(harness, with_add=False)
        errors = []
        harness.pipeline._execute_campaign_plans((fresh,), _lease(harness.assembled), fresh.frame.observed_at, errors)
        assert len(errors) == 1 and "requires reconciliation" in errors[0][1], errors
    request, = captured
    return SimpleNamespace(harness=harness, path=harness.assembled.effect_store.capture_source_path,
        request=request, original=pending.plan.decision)


def test_original_partial_source_cancel_validates_same_transaction_and_seals_only_pending(ordinary_cancel_source):
    from auto_trade.storage.trade_campaign_ledger import validate_campaign_reduce_cancellation
    from auto_trade.storage.effect_store import EffectState
    state = ordinary_cancel_source
    with sqlite3.connect(state.path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")
        validate_campaign_reduce_cancellation(connection, **state.request)
        assert connection.total_changes == 0
    effects = state.harness.assembled.effect_store
    request = state.request
    before = _rows(state.path, "SELECT * FROM shadow_account_fills")
    assert effects.abandon_stale_management_exit(request["client_order_id"], request["now"], _lease(state.harness.assembled),
        reason=request["request_id"], campaign_cancel_decision_id=request["decision_id"])
    assert effects.outbox_state(request["client_order_id"]) is EffectState.DENIED
    assert effects.read_projection(request["client_order_id"]).cumulative_filled_quantity == 0
    assert _rows(state.path, "SELECT * FROM shadow_account_fills") == before


def test_flat_observation_preserves_actual_prior_campaign_evidence_and_budget(ordinary_cancel_source):
    from auto_trade.position.models import TradeCampaignState
    from tests.auto_trade.app.test_manage_campaign_execution import _position
    state = ordinary_cancel_source
    effects = state.harness.assembled.effect_store
    request = state.request
    lease = _lease(state.harness.assembled)
    assert effects.abandon_stale_management_exit(request["client_order_id"], request["now"], lease,
        reason=request["request_id"], campaign_cancel_decision_id=request["decision_id"])
    position = _position(state.harness)
    now = state.harness.assembled.ticks._exchange_clock.now()
    close = build_reduce_order(replace(_reduce_approval(position), quantity=position.open_quantity,
        close_position=True, issued_at=now, management_approval_id="ordinary-flat-final-approval"),
        position.entry_projection, client_order_id="ordinary-flat-final",
        close_reason="manage:fixture-final-close")
    effects.prepare_management(close)
    effects.record_execution(ExecutionEvent(event_id="ordinary-flat-final-fill", client_order_id=close.client_order_id,
        exchange_order_id="shadow-flat-final", status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=position.open_quantity, average_fill_price=position.average_entry_price,
        source_sequence=1, observed_at=now, available_at=now, liquidity_role="taker", fee_quote=0.0), lease)
    root, budget = _rows(state.path, "SELECT trade_campaign_id,initial_risk_budget_cash FROM trade_campaigns_v1")[0]
    revision, evidence, target = _rows(state.path, "SELECT revision,last_evidence_digest,last_target_digest "
        "FROM campaign_management_decisions_v1 WHERE trade_campaign_id=? ORDER BY revision DESC LIMIT 1", (root,))[0]
    journal = CampaignManagementJournal(state.path, clock=lambda: now)
    captured = journal.capture_flat(root, as_of=now)
    assert captured.previous_decision_revision == revision
    assert captured.last_evidence_digest == evidence and captured.last_target_digest == target
    assert captured.initial_risk_budget_cash == budget and captured.target is None
    assert journal.commit_flat(captured).state_after is TradeCampaignState.FLAT
    assert _rows(state.path, "SELECT MAX(revision) FROM campaign_management_decisions_v1 WHERE trade_campaign_id=?", (root,)) == [(revision,)]


@pytest.mark.parametrize("fault", ["expired", "unknown", "different_root", "unrelated_request", "source_full", "source_geometry"])
def test_original_partial_cancel_rejects_inactive_terminal_or_forged_source(ordinary_cancel_source, fault):
    import json
    from auto_trade.storage.trade_campaign_ledger import validate_campaign_reduce_cancellation, _management_json
    from auto_trade.storage.exposure_targets import exposure_decision_digest
    from auto_trade.position.models import ManageAction
    state = ordinary_cancel_source
    request = dict(state.request)
    with sqlite3.connect(state.path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")
        latest = connection.execute("SELECT decision_revision,payload_json FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
        payload = json.loads(latest["payload_json"])
        record = payload["desired_sources"][state.original.position_id]
        if fault == "expired":
            demand = record["source"]["demand"]
            demand["validity_kind"], demand["episode_id"] = "window", None
            request["now"] += timedelta(seconds=1)
            demand["expires_at"] = request["now"].isoformat()
        elif fault == "unknown":
            record["source"]["demand"]["desired_quantity"] = None
        elif fault == "different_root":
            record["campaign_id"] = "unrelated-root"
        elif fault == "unrelated_request":
            record["source"]["demand"]["request_id"] = "unrelated-source"
            record["superseded_request_ids"] = []
        elif fault == "source_full":
            # A valid typed FULL demand remains terminal, even when a prior
            # campaign action happened to be expressed as a partial Q-R.
            decision = replace(state.original, action=ManageAction.FULL_EXIT)
            record["source"]["decision"] = json.loads(_management_json(decision))
            record["source"]["demand"]["source_decision_digest"] = exposure_decision_digest(decision)
            record["source"]["demand"]["desired_quantity"] = 0
        else:
            decision = replace(state.original, proposed_geometry=replace(state.original.proposed_geometry, stop_price=62000.0))
            record["source"]["decision"] = json.loads(_management_json(decision))
            record["source"]["demand"]["source_decision_digest"] = exposure_decision_digest(decision)
        connection.execute("UPDATE exposure_targets_v1 SET payload_json=? WHERE decision_revision=?",
            (_management_json(payload), latest["decision_revision"]))
        with pytest.raises(ApprovalConflict, match="ordinary partial|root differs|ancestry|payload changed"):
            validate_campaign_reduce_cancellation(connection, **request)
        connection.rollback()


@pytest.mark.parametrize("cost,reason", [
    ({}, "campaign_cost_unavailable"),
    (dict(campaign_cost_rates=RoundTripCostRates(.02, .02),
          campaign_unpaid_entry_book_quote=0.0), "campaign_budget_exceeded"),
])
def test_first_campaign_approval_requires_cost_and_budget_atomically(tmp_path, cost, reason):
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: NOW)
    with pytest.raises(ReservationCapExceeded, match=reason):
        store.prepare(order, decision.reservation,
            campaign_spec=_spec(order, decision.reservation), **cost)
    assert store.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}
    assert store.read_trade_campaigns(as_of=NOW) == ()
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM campaign_order_costs_v1").fetchone() == (0,)
    store.close()


def test_campaign_cost_cannot_be_changed_on_replay(tmp_path):
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: NOW)
    store.prepare(order, decision.reservation, campaign_spec=_spec(order, decision.reservation), **_ACCOUNTING_COST)
    with sqlite3.connect(store._path) as connection:
        before = connection.execute("SELECT * FROM campaign_order_costs_v1").fetchall()
    with pytest.raises(ApprovalConflict, match="cost contract changed"):
        store.prepare(order, decision.reservation,
            campaign_cost_rates=RoundTripCostRates(.001, .001), campaign_unpaid_entry_book_quote=0)
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT * FROM campaign_order_costs_v1").fetchall() == before
    store.close()


def test_prepare_rollback_retry_and_root_budget_are_atomic(tmp_path):
    path = tmp_path / "runtime.sqlite3"
    order, decision = _order()
    store = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    spec = _spec(order, decision.reservation)
    with pytest.raises(RuntimeError):
        store.prepare(order, decision.reservation, campaign_spec=spec, fail_after_statement=2, **_ACCOUNTING_COST)
    assert store.read_trade_campaigns(as_of=NOW) == ()
    assert store.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}
    store.prepare(order, decision.reservation, campaign_spec=spec, **_ACCOUNTING_COST)
    store.prepare(order, decision.reservation, campaign_spec=spec, **_ACCOUNTING_COST)
    campaign, = store.read_trade_campaigns(as_of=NOW)
    assert len(campaign["layers"]) == 1
    assert campaign["layers"][0]["open_qty"] == 0
    assert campaign["initial_risk_budget_cash"] == spec.initial_risk_budget_cash
    with pytest.raises(ApprovalConflict, match="immutable specification"):
        store.prepare(order, decision.reservation,
                      campaign_spec=replace(spec, initial_risk_budget_cash=spec.initial_risk_budget_cash * .9))
    store.close()
    reopened = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    assert reopened.read_trade_campaigns(as_of=NOW) == (campaign,)
    assert reopened.read_trade_campaigns(as_of=NOW - timedelta(microseconds=1)) == ()
    reopened.close()


def test_real_partial_fill_retry_moves_quantity_once_and_seals_after_commit(tmp_path):
    from auto_trade.entry.execution_policy import EntryExecutionRoute
    from auto_trade.execution.models import build_approved_order, OrderAction, OrderKind
    from auto_trade.execution.queue_model import PassiveTapeState
    from tests.auto_trade.execution.test_models_approval import _decision_and_intent

    path = tmp_path / "runtime.sqlite3"
    decision, intent = _decision_and_intent()
    order = build_approved_order(intent=intent, approval=decision.approval,
        action=OrderAction.ENTRY, order_kind=OrderKind.LIMIT, client_order_id="campaign-maker",
        quantity=decision.approval.quantity, limit_price=100.0, post_only=True,
        execution_route=EntryExecutionRoute.PASSIVE_THEN_TAKER)
    clock = [NOW]
    store = SqliteEffectStore(path, knowledge_clock=lambda: clock[0])
    store.prepare(order, decision.reservation, campaign_spec=_spec(order, decision.reservation), **_ACCOUNTING_COST)
    _ready_authority(store, order)
    lease = SqliteOwnershipStore(path).acquire("effect-outbox", "campaign-fixture", NOW, timedelta(minutes=1))
    store.claim(order, _context(decision), lease)
    store.accept_passive_order(client_order_id=order.client_order_id, symbol=order.symbol,
        side=order.side, requested_quantity=order.quantity, limit_price=order.limit_price,
        accepted_at=NOW + timedelta(seconds=1), deadline=NOW + timedelta(seconds=5),
        book_frame_id="campaign-book", state=PassiveTapeState(0.0, 0.0, None, None, None))
    half = ExecutionEvent(event_id="first-half", client_order_id=order.client_order_id,
        exchange_order_id="shadow-1", status=ExecutionStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=order.quantity / 2, average_fill_price=order.limit_price,
        source_sequence=1, observed_at=NOW + timedelta(seconds=2), available_at=NOW + timedelta(seconds=3),
        liquidity_role="maker", fee_quote=0.01)
    clock[0] = NOW + timedelta(seconds=5)
    store.record_execution(half, lease)
    store.record_execution(half, lease)
    before, = store.read_trade_campaigns(as_of=NOW + timedelta(seconds=4))
    assert before["layers"][0]["open_qty"] == 0
    assert before["layers"][0]["fill_allocations"] == []
    assert before["order_coverage_complete"] is True and before["pending_order_ids"] == (order.client_order_id,)
    middle, = store.read_trade_campaigns(as_of=clock[0])
    assert middle["layers"][0]["open_qty"] == pytest.approx(order.quantity / 2)
    assert middle["order_coverage_complete"] is True and middle["pending_order_ids"] == (order.client_order_id,)
    assert middle["layers"][0]["fill_allocations"] == [dict(event_id=half.event_id, share=1.0, signed_quantity=order.quantity/2)]
    rest = replace(half, event_id="second-half", status=ExecutionStatus.FILLED,
                   cumulative_filled_quantity=order.quantity, source_sequence=2,
                   observed_at=NOW + timedelta(seconds=4), available_at=NOW + timedelta(seconds=6))
    clock[0] = NOW + timedelta(seconds=7)
    store.record_execution(rest, lease)
    final, = store.read_trade_campaigns(as_of=clock[0])
    fills = store.read_shadow_fills(as_of=clock[0])
    assert final["layers"][0]["open_qty"] == pytest.approx(order.quantity)
    assert len(final["layers"][0]["fill_ids"]) == 2
    assert final["order_coverage_complete"] is True and final["pending_order_ids"] == ()
    assert final["layers"][0]["fill_allocations"] == [dict(event_id=event_id, share=1.0, signed_quantity=order.quantity/2)
                                                       for event_id in (half.event_id, rest.event_id)]
    assert store.read_trade_campaigns(as_of=NOW+timedelta(seconds=5)) == (middle,)
    assert final["fee_cash"] == pytest.approx(sum(fill.fee_quote for fill in fills))
    assert final["layers"][0]["funded_initial_risk_cash"] == pytest.approx(sum(fill.initial_risk_cash for fill in fills))


def test_scan_entry_add_partial_close_reconciles_one_parent_and_actual_cash(tmp_path):
    # FIRST root and the later ADD share the actual configured admission policy.
    from tests.auto_trade.app.test_manage_add_execution import _open_bracketed_position as open_add_parent
    assembled, intent, entry_id, _ = open_add_parent(tmp_path)
    _attach_target_charter(assembled, intent)
    store = assembled.effect_store
    initial, = store.read_trade_campaigns(as_of=BASE + timedelta(days=1))
    assert initial["scenario_id"] == intent.scenario_id
    before = store.read_open_protective_positions()[0]
    pipeline = _add_pipeline(assembled)
    assert _run_add(assembled, pipeline, _add_intent(before))
    parent_id = position_identity(before.scenario_id, before.leg_id, before.symbol, before.position_side.value)
    store.advance_protective_eval_watermark(parent_id, "3m", _ADD_NOW)
    _publish_mark(assembled, 66700., _ADD_NOW + timedelta(seconds=1), regime=MarketRegime.RANGE)
    report = pipeline.run_once(_ADD_NOW + timedelta(seconds=1))
    assert report.position_errors == () and report.reduced == 1
    current, = store.read_trade_campaigns(as_of=BASE + timedelta(days=1))
    assert current["trade_campaign_id"] == initial["trade_campaign_id"]
    assert current["initial_risk_budget_cash"] == initial["initial_risk_budget_cash"]
    assert len(current["layers"]) == 2
    assert {item["parent_position_id"] for item in current["layers"]} == {parent_id}
    account = store.read_shadow_account()
    assert len(account.open_positions) == 1
    assert sum(item["open_qty"] for item in current["layers"]) == pytest.approx(account.open_positions[0].quantity)
    fills = store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    assert current["realized_pnl"] == pytest.approx(sum(fill.realized_pnl for fill in fills))
    assert current["fee_cash"] == pytest.approx(sum(fill.fee_quote for fill in fills))
    assert current["cumulative_net_cash"] == pytest.approx(
        account.realized_pnl - account.fees_paid + account.funding_pnl)
    for item in current["layers"]:
        assert item["remaining_initial_risk_cash"] >= 0
    with sqlite3.connect(store._path) as connection:
        rows = connection.execute("SELECT event_id, SUM(share) FROM layer_fill_attributions_v1 GROUP BY event_id").fetchall()
        assert len(rows) == len(fills)
        assert all(share == pytest.approx(1.) for _, share in rows)
    # The same durable root/layer IDs and cash survive restart without replaying cash.
    reader = SqliteEffectStore(store._path, initialize=False, read_only=True)
    assert reader.read_trade_campaigns(as_of=BASE + timedelta(days=1)) == (current,)
    reader.close()


def test_funding_cash_loss_high_water_survives_profit_retry_and_restart(tmp_path):
    from auto_trade.market_data.models import FundingSettlementFact

    assembled, _, _, _ = _open_bracketed_position(tmp_path)
    store = assembled.effect_store
    parent = store.read_shadow_account().open_positions[0]
    before, = store.read_trade_campaigns(as_of=BASE + timedelta(days=1))
    at = BASE + timedelta(hours=8)
    store._knowledge_clock = lambda: at
    charge = FundingSettlementFact(settlement_at=at, available_at=at,
        funding_rate=3.0 / (parent.quantity * parent.average_entry_price),
        mark_price=parent.average_entry_price)
    assert store.accrue_exact_position_funding(parent.position_id,
        settlements=(charge,), now=at) == pytest.approx(-3.0)
    charged, = store.read_trade_campaigns(as_of=at)
    assert charged["cumulative_net_cash"] == pytest.approx(before["cumulative_net_cash"] - 3.0)
    assert charged["signed_funding_cash"] == pytest.approx(-3.0)
    assert charged["funding_complete"] is False
    assert charged["loss_high_water_cash"] == pytest.approx(-charged["cumulative_net_cash"])
    at += timedelta(hours=8)
    income = replace(charge, settlement_at=at, available_at=at,
                     funding_rate=-5.0 / (parent.quantity * parent.average_entry_price))
    assert store.accrue_exact_position_funding(parent.position_id,
        settlements=(income,), now=at) == pytest.approx(5.0)
    assert store.accrue_exact_position_funding(parent.position_id,
        settlements=(charge, income), now=at) == 0
    recovered, = store.read_trade_campaigns(as_of=at)
    assert recovered["cumulative_net_cash"] == pytest.approx(before["cumulative_net_cash"] + 2.0)
    assert recovered["signed_funding_cash"] == pytest.approx(2.0)
    assert recovered["loss_high_water_cash"] == charged["loss_high_water_cash"]
    assert store.read_trade_campaigns(as_of=at - timedelta(hours=8)) == (charged,)
    account = store.read_shadow_account()
    assert recovered["cumulative_net_cash"] == pytest.approx(
        account.realized_pnl - account.fees_paid + account.funding_pnl)
    with sqlite3.connect(store._path) as connection:
        count, = connection.execute("SELECT COUNT(*) FROM campaign_cash_events_v1").fetchone()
        assert count == 3  # one physical entry, two settlements; no allocated-fee copies
    path = store._path
    store.close()
    reopened = SqliteEffectStore(path, knowledge_clock=lambda: at + timedelta(seconds=1))
    assert reopened.read_trade_campaigns(as_of=at) == (recovered,)
    reopened.close()


def test_capacity_reads_physical_parent_entry_stop_and_exit_only_cost(tmp_path):
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    store = assembled.effect_store
    parent = store.read_open_protective_positions()[0]
    from auto_trade.risk.joint_allocation import campaign_unpaid_cost_per_unit
    rates = RoundTripCostRates(.0005, .0001)
    version = store.authority_store().read().portfolio_version
    capacity = store.read_campaign_risk_capacity(scenario_id=intent.scenario_id,
        symbol=parent.symbol, side=parent.position_side, as_of=_ADD_NOW,
        portfolio_version=version, rates=rates)
    stop = _add_pipeline(assembled)._stop_price(parent)
    assert capacity.availability == 'known'
    assert capacity.active_stop_risk_cash == pytest.approx(
        parent.open_quantity * max(0, parent.average_entry_price - stop))
    assert capacity.pending_risk_cash == 0
    assert capacity.remaining_cost_tail_cash == pytest.approx(parent.open_quantity *
        campaign_unpaid_cost_per_unit(side=parent.position_side, rates=rates, stop_price=stop,
                                     entry_price=None, unpaid_entry_book_quote=0))
    cash = store.read_shadow_account()
    assert capacity.loss_high_water_cash == pytest.approx(cash.fees_paid)
    readonly = SqliteEffectStore(store._path, initialize=False, read_only=True)
    assert readonly.read_campaign_risk_capacity(scenario_id=intent.scenario_id,
        symbol=parent.symbol, side=parent.position_side, as_of=_ADD_NOW,
        portfolio_version=version, rates=rates) == capacity
    stale = readonly.read_campaign_risk_capacity(scenario_id=intent.scenario_id,
        symbol=parent.symbol, side=parent.position_side, as_of=_ADD_NOW,
        portfolio_version=version+1, rates=rates)
    assert stale.availability == "unavailable" and stale.loss_high_water_cash is None
    readonly.close()


def test_legacy_order_is_not_relabelled_by_retry(tmp_path):
    order, decision = _order()
    store = SqliteEffectStore(tmp_path / "runtime.sqlite3")
    store.prepare(order, decision.reservation)
    with pytest.raises(ApprovalConflict, match="migration evidence"):
        store.prepare(order, decision.reservation, campaign_spec=_spec(order, decision.reservation))
    assert store.read_trade_campaigns(as_of=NOW + timedelta(days=100)) == ()


def test_selected_origin_layer_keeps_parent_average_cost_and_recovers_selection(tmp_path):
    from tests.auto_trade.app.test_manage_add_execution import _open_bracketed_position as open_add_parent
    assembled, _, _, _ = open_add_parent(tmp_path)
    store = assembled.effect_store
    initial = store.read_open_protective_positions()[0]
    assert _run_add(assembled, _add_pipeline(assembled), _add_intent(initial))
    parent = store.read_open_protective_positions()[0]
    campaign, = store.read_trade_campaigns(as_of=BASE + timedelta(days=1))
    selected = next(item for item in campaign["layers"] if item["entry_role"] == "scout")
    other = next(item for item in campaign["layers"] if item["entry_role"] == "conviction")
    quantity = initial.open_quantity / 4
    close = build_reduce_order(replace(_reduce_approval(parent), quantity=quantity, close_position=False),
        parent.entry_projection, client_order_id="selected-reduce", close_reason="manage:campaign_layer")
    with pytest.raises(ApprovalConflict, match="another parent or is unknown"):
        store.prepare_management(close, selected_layer_id="unknown-layer")
    store.prepare_management(close, selected_layer_id=selected["layer_id"])
    # Recovery does not require re-inventing the selected relation from today's position.
    store.prepare_management(close)
    with pytest.raises(ApprovalConflict, match="selection conflict"):
        store.prepare_management(close, selected_layer_id=other["layer_id"])
    price = parent.average_entry_price + 1000.
    fill = ExecutionEvent(event_id="selected-reduce-fill", client_order_id=close.client_order_id,
        exchange_order_id="shadow-selected", status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=quantity, average_fill_price=price, source_sequence=1,
        observed_at=_ADD_NOW + timedelta(seconds=1))
    store.record_execution(fill, _lease(assembled))
    after, = store.read_trade_campaigns(as_of=BASE + timedelta(days=1))
    result = {item["layer_id"]: item for item in after["layers"]}
    assert result[selected["layer_id"]]["realized_pnl"] == pytest.approx(quantity * 1000.)
    assert result[selected["layer_id"]]["realized_pnl"] != pytest.approx(quantity * (price - initial.average_entry_price))
    assert result[selected["layer_id"]]["open_qty"] == pytest.approx(selected["open_qty"] - quantity)
    assert result[other["layer_id"]]["open_qty"] == pytest.approx(other["open_qty"])
    assert all(item["remaining_accounting_basis_price"] == pytest.approx(parent.average_entry_price)
               for item in after["layers"])
    funded_risk = sum(item["funded_initial_risk_cash"] for item in after["layers"])
    allocated_risk = sum(item["allocated_initial_risk_cash"] for item in after["layers"])
    assert sum(item["remaining_initial_risk_cash"] for item in after["layers"]) == pytest.approx(funded_risk - allocated_risk)


def test_add_origin_disposition_still_refuses_a_store_clock_skew_past_the_tiebreak(add_origin_source):
    """A store clock 5ms behind its own decision coordinate is a clock fault — fail closed.

    ``record_add_disposition`` samples the store clock as its own read cutoff while every row it
    validates (the journal revision, the published exposure target) is stamped at the decision
    coordinate the tick produced, so the two can differ. Within the tick clock's monotonic
    tie-break that difference is bookkeeping and ``_dispatch_selection`` accepts it (covered where
    the tie can actually be built: the journal commit/seal ties in
    ``test_campaign_management_journal.py`` and the end-to-end replay, whose manage tick carries a
    +2us decision lead). Past the tolerance it must still refuse — that is this test.

    A larger trail cannot be built by rewinding this store's clock instead: the durable visibility
    FENCE (``infra/visibility_clock.attest_visibility_clock``) rejects any observation below its
    recorded high-water mark, which is the separate guard against an actually regressing clock.
    """
    state = add_origin_source
    skewed = _dispatch_now(state) - timedelta(milliseconds=5)
    journal = CampaignManagementJournal(state.path, clock=Clock(skewed))
    with pytest.raises(ApprovalConflict, match="campaign_dispatch_decision_unavailable"):
        journal.record_add_disposition(state.ref, reason="final_risk_denied")


# ── astra A5 findings 1 & 3: what the sub-tick tolerance may and may not cover ─────────────────


def test_read_tolerance_never_admits_evidence_recorded_after_the_decision(tmp_path):
    """A5 #1 (S0): the tie-break covers PHYSICAL stamps only — never a source/evidence time.

    The +1µs bump lives in ``app/ticks._monotonic_now`` and reaches only the clock a row is
    WRITTEN and SEALED at. A ``source_cutoff`` genuinely later than the decision means the row
    summarises evidence that did not exist when the decision was taken — reading it is lookahead,
    however small the gap. Reviewer's executed counter-example, verbatim.
    """
    from auto_trade.storage.trade_campaign_ledger import _available_at
    decision_at = 1000.0
    row = dict(source_cutoff=1000.0005, written_at=1000.0006, visible_at=1000.0007)

    assert _available_at(row, decision_at, evidence=("source_cutoff",),
                         physical=("written_at", "visible_at")) is False

    # The same row with its evidence at/behind the decision is readable: only the PHYSICAL stamps
    # carry the tie-break, and they may lead by up to the tolerance.
    assert _available_at(dict(row, source_cutoff=decision_at), decision_at,
                         evidence=("source_cutoff",), physical=("written_at", "visible_at")) is True
    # ...but not beyond it.
    assert _available_at(dict(row, source_cutoff=decision_at, written_at=decision_at + 0.005),
                         decision_at, evidence=("source_cutoff",),
                         physical=("written_at", "visible_at")) is False
    # An unsealed row is never available, whatever the clocks say.
    assert _available_at(dict(row, source_cutoff=decision_at, visible_at=None), decision_at,
                         evidence=("source_cutoff",), physical=("written_at",)) is False


def test_dispatch_validation_never_advances_its_cutoff_past_the_callers_decision(tmp_path):
    """A5 #1 (S0): the amplification vector — a future row must not move the read cutoff.

    Even a tolerated lead must not become the coordinate that the desired-source, bracket and
    intent checks below are then evaluated at; otherwise one sub-tick row widens every downstream
    freshness window behind it.
    """
    import inspect
    from auto_trade.storage import trade_campaign_ledger as ledger
    source = inspect.getsource(ledger.validate_campaign_dispatch_ref)
    assert "max(as_of, snapshot.source_cutoff)" not in source, (
        "the read cutoff must never be advanced to the row being authorised")


def test_add_disposition_fence_records_the_raw_observation_not_the_floored_stamp(add_origin_source):
    """A5 #3 (S1): the fence gets the RAW clock, the row gets the floored stamp.

    Reviewer's sequence: ``raw=T``, binding floor ``T+1us`` -> write -> seal -> reopen. Attesting
    the FLOORED value raised the durable high-water mark above the physical clock, so the very next
    seal — reading that same unmoved clock — was refused as a regression that never happened.

    The floor is forced here through the binding's PHYSICAL stamps (``written_at``/``visible_at``),
    which are the only ones the tie-breaker can reach; its ``as_of`` evidence stays at/behind the
    read clock, because evidence is compared strictly (finding 1).
    """
    state = add_origin_source
    now = _dispatch_now(state)
    ahead = now.timestamp() + 1e-6
    with sqlite3.connect(state.path) as c:  # the published binding was SEALED a tie-break later
        c.execute("UPDATE exposure_targets_v1 SET written_at=?, visible_at=?", (ahead, ahead))
    journal = CampaignManagementJournal(state.path, clock=Clock(now, now))

    result = journal.record_add_disposition(state.ref, reason="final_risk_denied")

    assert result.visible_at is not None  # the seal ran: no phantom regression
    assert result.written_at.timestamp() == pytest.approx(ahead)  # the ROW carries the floor
    with sqlite3.connect(state.path) as c:
        fence = c.execute("SELECT last_observed FROM visibility_clocks_v1 "
                          "WHERE scope='campaign_add_disposition'").fetchone()
    assert fence[0] == pytest.approx(now.timestamp())  # the FENCE carries the raw observation

    # Reopening at the raw clock still seals/reads without a manufactured regression.
    reopened = CampaignManagementJournal(state.path, clock=Clock(now))
    assert reopened.recover_add_disposition(state.ref) == result

