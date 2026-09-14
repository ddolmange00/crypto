import json
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.execution.approval import ApprovalConflict
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.exposure_targets import (
    ExposureTargetsStore, read_only_exposure_connection, read_latest_targets,
    read_parent_target, validate_target_claim,
    bind_order_target, order_target_denial,
)
from auto_trade.risk.joint_allocation import ExposureAllocationInput, build_exposure_targets
from auto_trade.risk.models import PositionRisk
from auto_trade.strategies.models import Side
from tests.auto_trade.risk.test_engine import _portfolio
from tests.auto_trade.risk.test_exposure_target import allocation
from tests.auto_trade.execution.test_models_approval import NOW


def runtime(tmp_path, *, parents=True):
    path = tmp_path / "runtime.sqlite3"
    effect = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    authority = effect.authority_store()
    authority.initialize(kill_epoch=4, portfolio_version=3, bracket_version="brackets-v1", health_version="health-v1")
    authority.clear()
    positions = []
    if parents:
        with sqlite3.connect(path) as c:
            for suffix in ("a", "b"):
                c.execute("INSERT INTO shadow_account_positions(position_id,symbol,side,quantity,average_entry_price,position_version) "
                          "VALUES (?,'BTCUSDT','long',.4,100,7)", ("parent-" + suffix,))
                c.execute("INSERT INTO trade_campaigns_v1(trade_campaign_id,thesis_root_id,scenario_id,symbol,opened_at,"
                          "initial_risk_budget_cash,budget_policy_version,written_at,visible_at) VALUES (?,?,?,'BTCUSDT',?,10,'policy',?,?)",
                          ("campaign-"+suffix, "root-"+suffix, "scenario-"+suffix, NOW.timestamp(), NOW.timestamp(), NOW.timestamp()))
                c.execute("INSERT INTO inventory_layers_v1(layer_id,trade_campaign_id,planned_leg_id,parent_position_id,entry_role,"
                          "evidence_digest,written_at,visible_at) VALUES (?,?,?,?, 'scout','evidence',?,?)",
                          ("layer-"+suffix, "campaign-"+suffix, "leg-"+suffix, "parent-"+suffix, NOW.timestamp(), NOW.timestamp()))
                positions.append(PositionRisk("parent-"+suffix, "BTCUSDT", Side.LONG, .4, 100, 100, 90, 2, "btc-beta", 7))
    portfolio = _portfolio(positions=tuple(positions), as_of=NOW)
    return path, effect, portfolio, ExposureTargetsStore(path, clock=lambda: NOW)


def publish(store, portfolio, *, solved=True, evidence=None):
    basis = store.capture_book(portfolio, as_of=NOW)
    inputs = [ExposureAllocationInput(allocation_key=o["parent_position_id"], **(o | {"side": Side(o["side"])}),
        as_of=NOW, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
        valuation_price=100, risk_per_quantity_cash=10, requested_increase_quantity=.1)
        for o in json.loads(basis.owners_json)]
    result = allocation({i.allocation_key: .1 for i in inputs}) if solved else None
    targets = build_exposure_targets(result, inputs, as_of=NOW, portfolio_version=portfolio.version,
        reservation_version=basis.reservation_version, decision_revision=basis.decision_revision,
        equity_cash=portfolio.equity, risk_unit_cash=10, source_state_digests={"BTCUSDT": "actual-book"}, policy_version="policy")
    bindings = {"intent-order-a": ["position", "parent-a"], "intent-order-b": ["position", "parent-b"],
                "intent-second-order": ["position", "parent-a"]}
    store.publish(targets, basis=basis, allocation_version="allocation-v1", distribution_digest="distribution-v1",
                  intent_bindings=bindings, allocation_evidence=evidence)
    return targets, basis


def claim(c, target, order_id="order-a", amount=.1, **changes):
    args = dict(binding_digest=target.binding_digest, decision_revision=target.decision_revision,
        portfolio_version=target.portfolio_version, reservation_version=target.reservation_version,
        parent_kind=target.parent_key[0], parent_id=target.parent_key[1], campaign_id=target.campaign_id,
        symbol=target.symbol, side=target.side, client_order_id=order_id, intent_id="intent-"+order_id,
        quantity=amount, payload_digest="payload-"+order_id, decision_at=NOW)
    return validate_target_claim(c, **(args | changes))


def connect(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    c.execute("BEGIN IMMEDIATE")
    return c


def desired_source(*, parent="parent-a", symbol="BTCUSDT", version=7, quantity=.4, pending=0., desired=.16,
                   request_id="desired-a", evidence="normal-evidence", now=NOW, predecessor=None, episode=False):
    from auto_trade.storage.exposure_targets import ExposureDemandSource, exposure_decision_digest
    from auto_trade.risk.models import ParentExposureDemand, ExposureDemandValidity
    from auto_trade.position.models import ManageDecision, ManageAction, Priority, Situation, ProposedGeometry, DownstreamRoute
    decision = ManageDecision(decision_id="decision-"+request_id, position_id=parent, frame_id="frame-"+evidence,
        position_version=version, situation=Situation.SIGNAL_DECAY, action=ManageAction.PARTIAL_EXIT,
        priority=Priority.P3_PROFIT_PROTECT, evidence_refs=(evidence,), suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_REDUCE,
        proposed_geometry=ProposedGeometry(exit_fraction=.6), policy_version="normal-policy")
    demand = ParentExposureDemand(request_id=request_id, parent_position_id=parent, symbol=symbol, side=Side.LONG,
        source_position_version=version, source_quantity=quantity, source_pending_increase_quantity=pending,
        desired_quantity=desired, source_decision_id=decision.decision_id, source_decision_digest=exposure_decision_digest(decision),
        source_evidence_digest=evidence, source_policy_version=decision.policy_version, available_at=now,
        validity_kind=ExposureDemandValidity.EPISODE if episode else ExposureDemandValidity.WINDOW,
        expires_at=None if episode else now+timedelta(minutes=1), episode_id="entry:signal-ratchet" if episode else None,
        supersedes_request_id=predecessor)
    return ExposureDemandSource(demand, decision)


def publish_demands(store, portfolio, *, sources=(), now=NOW, capture_only=False):
    basis = store.capture_book(portfolio, as_of=now, demand_sources=sources)
    inputs = []
    for owner in json.loads(basis.owners_json):
        source = basis.demand_source_for(owner["parent_position_id"])
        inputs.append(ExposureAllocationInput(allocation_key=None, **(owner | {"side":Side(owner["side"])}),
            as_of=now, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
            valuation_price=100, risk_per_quantity_cash=None, requested_increase_quantity=0,
            desired_exposure=None if source is None else source.demand))
    targets = build_exposure_targets(allocation({}), inputs, as_of=now, portfolio_version=portfolio.version,
        reservation_version=basis.reservation_version, decision_revision=basis.decision_revision,
        equity_cash=portfolio.equity, risk_unit_cash=10, source_state_digests={"BTCUSDT":"book"}, policy_version="demand-policy")
    if not capture_only:
        store.publish(targets, basis=basis, allocation_version="allocation-v1", distribution_digest="distribution-v1", intent_bindings={})
    return targets, basis


def test_desired_source_carry_reopen_partial_fulfilled_and_expiry(tmp_path):
    from auto_trade.storage.exposure_targets import read_exposure_demand_sources
    path, _, portfolio, store = runtime(tmp_path)
    source = desired_source()
    first, _ = publish_demands(store, portfolio, sources=(source,))
    assert first.parents[0].target_notional_usdt == 16
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET quantity=.32,position_version=8 WHERE position_id='parent-a'")
    current = replace(portfolio, positions=(replace(portfolio.positions[0], quantity=.32, position_version=8), portfolio.positions[1]))
    reopened = ExposureTargetsStore(path, clock=lambda:NOW)
    second, basis = publish_demands(reopened, current)
    assert second.parents[0].target_notional_usdt == 16
    assert basis.demand_source_for("parent-a") == source
    assert second.parents[0].position_version == 8
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET quantity=.16,position_version=9 WHERE position_id='parent-a'")
    fulfilled = replace(current, positions=(replace(current.positions[0], quantity=.16, position_version=9), current.positions[1]))
    done, _ = publish_demands(reopened, fulfilled)
    assert done.parents[0].target_notional_usdt == 16
    later = source.demand.expires_at
    reopened.clock = lambda:later
    expired, basis = publish_demands(reopened, fulfilled, now=later)
    assert expired.parents[0].target_notional_usdt is None
    assert expired.parents[0].requested_notional_usdt == 16
    assert expired.campaigns[0].target_notional_usdt is None
    with read_only_exposure_connection(path) as c:
        read = read_exposure_demand_sources(c, decision_at=later)
        assert read["parent-a"] == source and read["parent-a"].demand.status_at(later) == "expired"
        assert c.total_changes == 0
        with pytest.raises(TypeError):
            read["parent-a"] = None


def test_desired_source_commit_without_seal_requires_recovery_and_never_backdates(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    source = desired_source(episode=True)
    clocks = iter((NOW, OSError("crash after source commit")))
    def clock():
        value = next(clocks)
        if isinstance(value, Exception):
            raise value
        return value
    store.clock = clock
    with pytest.raises(OSError):
        publish_demands(store, portfolio, sources=(source,))
    assert store.latest(decision_at=NOW) is None
    with pytest.raises(ApprovalConflict, match="unsealed"):
        store.capture_book(portfolio, as_of=NOW)
    reopened = ExposureTargetsStore(path, clock=lambda:NOW+timedelta(seconds=2))
    reopened.recover_latest()
    assert reopened.latest(decision_at=NOW) is None
    with pytest.raises(ApprovalConflict, match="future"):
        reopened.capture_book(portfolio, as_of=NOW)
    after, basis = publish_demands(reopened, portfolio, now=NOW+timedelta(seconds=2))
    assert after.parents[0].target_notional_usdt == 16
    assert basis.demand_source_for("parent-a") == source


@pytest.mark.parametrize("change", ["Q", "I", "version", "decision", "future", "expired", "duplicate"])
def test_new_desired_source_requires_exact_physical_basis_and_original_decision(tmp_path, change):
    _, _, portfolio, store = runtime(tmp_path)
    source = desired_source()
    if change == "Q": source = replace(source, demand=replace(source.demand, source_quantity=.3))
    if change == "I": source = replace(source, demand=replace(source.demand, source_pending_increase_quantity=.1))
    if change == "version": source = desired_source(version=6)
    if change == "future": source = desired_source(now=NOW+timedelta(seconds=1))
    if change == "expired": source = desired_source(now=NOW-timedelta(minutes=1))
    if change == "decision":
        with pytest.raises(ValueError, match="decision digest"):
            replace(source, decision=replace(source.decision, evidence_refs=("changed",)))
        return
    with pytest.raises(ApprovalConflict):
        store.capture_book(portfolio, as_of=NOW, demand_sources=(source, source) if change == "duplicate" else (source,))


def test_desired_supersession_needs_new_evidence_exact_predecessor_and_cas(tmp_path):
    _, _, portfolio, store = runtime(tmp_path)
    original = desired_source()
    publish_demands(store, portfolio, sources=(original,))
    stale_target, stale_basis = publish_demands(store, portfolio, capture_only=True)
    for request in (desired_source(request_id="new", desired=.2),
                    desired_source(request_id="new", desired=.2, predecessor="desired-a")):
        with pytest.raises(ApprovalConflict):
            store.capture_book(portfolio, as_of=NOW, demand_sources=(request,))
    new = desired_source(request_id="new", evidence="new-event", desired=.2, predecessor="desired-a")
    targets, _ = publish_demands(store, portfolio, sources=(new,))
    assert targets.parents[0].target_notional_usdt == 20
    with pytest.raises(ApprovalConflict, match="CAS"):
        store.publish(stale_target, basis=stale_basis, allocation_version="allocation-v1", distribution_digest="distribution-v1", intent_bindings={})
    with pytest.raises(ApprovalConflict, match="revive"):
        store.capture_book(portfolio, as_of=NOW, demand_sources=(original,))
    with pytest.raises(ApprovalConflict, match="payload conflict"):
        store.capture_book(portfolio, as_of=NOW, demand_sources=(replace(new, demand=replace(new.demand, desired_quantity=.21)),))


def test_publish_cannot_drop_carried_demand_or_reset_goal_to_inventory(tmp_path):
    _, _, portfolio, store = runtime(tmp_path)
    publish_demands(store, portfolio, sources=(desired_source(),))
    targets, basis = publish_demands(store, portfolio, capture_only=True)
    with pytest.raises(ApprovalConflict, match="omitted"):
        store.publish(targets, basis=replace(basis, desired_sources_json="{}"), allocation_version="allocation-v1",
                      distribution_digest="distribution-v1", intent_bindings={})
    with pytest.raises(ApprovalConflict, match="preserve"):
        publish(store, portfolio)


@pytest.mark.parametrize("priority", [0, 1, 4, 5])
def test_source_cannot_relabel_urgent_or_hold_decision_as_normal_goal(priority):
    from auto_trade.position.models import Priority
    from auto_trade.storage.exposure_targets import ExposureDemandSource, exposure_decision_digest
    source = desired_source()
    decision = replace(source.decision, priority=Priority(priority))
    with pytest.raises(ValueError, match="owner"):
        ExposureDemandSource(replace(source.demand, source_decision_digest=exposure_decision_digest(decision)), decision)


@pytest.mark.parametrize("action", ["full_exit", "exit_only"])
def test_elected_terminal_episode_publishes_explicit_zero_and_carries(tmp_path, action):
    from auto_trade.position.models import ManageAction, Priority
    from auto_trade.storage.exposure_targets import ExposureDemandSource, exposure_decision_digest
    _, _, portfolio, store = runtime(tmp_path)
    source = desired_source(episode=True)
    decision = replace(source.decision, action=ManageAction(action), priority=Priority.P2_FORCED_REDUCE,
                       proposed_geometry=None)
    terminal = ExposureDemandSource(replace(source.demand, desired_quantity=0,
        episode_id="entry:terminal-exit", source_decision_digest=exposure_decision_digest(decision)), decision)
    targets, _ = publish_demands(store, portfolio, sources=(terminal,))
    hold, basis = publish_demands(store, portfolio)
    assert targets.parents[0].target_notional_usdt == hold.parents[0].target_notional_usdt == 0
    assert basis.demand_source_for("parent-a") == terminal


def seeded_management_pair(tmp_path):
    """Both starting parents/root accounting come from real paper ENTRY fills."""
    from types import SimpleNamespace
    from auto_trade.app.opportunity_gate import ArbiterOpportunityGate, ManagementAllocationRequest
    from auto_trade.execution.models import (build_approved_order, OrderAction, OrderKind,
        build_protective_order, ManagementApproval, PositionRef)
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.storage.effect_store import position_identity
    from auto_trade.storage.ownership import SqliteOwnershipStore
    from auto_trade.risk.models import RiskLimits, OpenPositionContext
    from auto_trade.setup.models import TradeCampaignSpec
    from auto_trade.execution_costs import RoundTripCostRates
    from tests.auto_trade.execution.test_models_approval import _decision_and_intent, _context
    from tests.auto_trade.storage.test_effect_store import _ready_authority, _active_stop
    from tests.auto_trade.risk.test_management_intent import _intent, _edge, _feasibility
    path = tmp_path / "runtime.sqlite3"
    effect = SqliteEffectStore(path, knowledge_clock=lambda:NOW)
    lease = SqliteOwnershipStore(path).acquire("effect-outbox", "two-add-test", NOW, timedelta(minutes=1))
    positions, requests = [], []
    for index, symbol in enumerate(("BTCUSDT", "ETHUSDT")):
        decision, entry_intent = _decision_and_intent(symbol=symbol)
        entry = build_approved_order(intent=entry_intent, approval=decision.approval, action=OrderAction.ENTRY,
            order_kind=OrderKind.MARKET, client_order_id="seed-"+symbol, quantity=decision.approval.quantity*.1)
        _ready_authority(effect, entry)
        effect.prepare(entry, decision.reservation, campaign_spec=TradeCampaignSpec("campaign-"+symbol, symbol,
            "root-"+symbol, NOW, decision.reservation.group_risk_cap_cash, entry.policy_version, "seed-source"),
            campaign_cost_rates=RoundTripCostRates(0.,0.), campaign_unpaid_entry_book_quote=0.)
        effect.claim(entry, _context(decision, now=NOW), lease)
        effect.record_execution(ExecutionEvent(event_id="seed-fill-"+symbol, client_order_id=entry.client_order_id,
            exchange_order_id="paper-"+symbol, status=ExecutionStatus.FILLED, cumulative_filled_quantity=entry.quantity,
            average_fill_price=entry.reference_price, source_sequence=1, observed_at=NOW, liquidity_role="taker", fee_quote=0.), lease)
        stop = build_protective_order(ManagementApproval(management_approval_id="protect-"+symbol,
            position_ref=PositionRef(entry.scenario_id, entry.leg_id, symbol, entry.side), action=OrderAction.PROTECT,
            quantity=None, close_position=True, stop_price=entry.stop_price, take_profit_price=None,
            issued_at=NOW, expires_at=NOW+timedelta(minutes=5)), effect.read_projection(entry.client_order_id),
            client_order_id="stop-"+symbol)
        effect.prepare_management(stop)
        effect.record_execution(ExecutionEvent(event_id="active-stop-"+symbol, client_order_id=stop.client_order_id,
            exchange_order_id="paper-stop-"+symbol, status=ExecutionStatus.NEW, cumulative_filled_quantity=0,
            average_fill_price=None, source_sequence=1, observed_at=NOW), lease)
        parent = position_identity(entry.scenario_id, entry.leg_id, symbol, entry.side.value)
        position = OpenPositionContext(position_id=parent, position_version=1, symbol=symbol, side=entry.side,
            open_quantity=entry.quantity, entry_price=entry.reference_price, current_stop=entry.stop_price, leverage=entry.leverage)
        positions.append(PositionRisk(parent, symbol, entry.side, entry.quantity, entry.reference_price,
                                      entry.reference_price, entry.stop_price, entry.leverage, "btc-beta", 1))
        intent = _intent(manage_intent_id=f"add-{index}", decision_id=f"add-decision-{index}", idempotency_key=f"add-key-{index}",
            position_id=parent, position_version=1, scenario_id=entry.scenario_id, leg_id=entry.leg_id, symbol=symbol,
            add_band=(entry.reference_price*.999, entry.reference_price*1.001),
            created_at=NOW, expires_at=NOW+timedelta(seconds=30))
        edge = _edge(scenario_id=intent.scenario_id, calibrated_at=NOW-timedelta(days=1), expires_at=NOW+timedelta(minutes=1))
        feasibility = _feasibility(scenario_id=intent.scenario_id, as_of=NOW, expires_at=NOW+timedelta(seconds=30),
                                  r_denominator_quote=intent.add_band[1]-entry.stop_price)
        requests.append(ManagementAllocationRequest(intent, position, edge, feasibility))
    portfolio = replace(_portfolio(positions=tuple(positions), as_of=NOW), version=entry.portfolio_version,
        kill_epoch=entry.kill_epoch, health_version=entry.health_version, allowed_symbols=frozenset({"BTCUSDT","ETHUSDT"}),
        correlation_clusters={"BTCUSDT":"btc-beta", "ETHUSDT":"btc-beta"})
    store = ExposureTargetsStore(path, clock=lambda:NOW)
    prices = {p.symbol:p.mark_price for p in positions}
    gate = ArbiterOpportunityGate(book_source=SimpleNamespace(book_ticker=lambda symbol:SimpleNamespace(
        bid_price=prices[symbol]*.9999, ask_price=prices[symbol]*1.0001, event_time=NOW)), portfolio_port=None,
        calibration_store=None, limits=RiskLimits(), depth_limit=100, feasibility_ttl=timedelta(seconds=30),
        ready_intent_reader=lambda:(), market_view_reader=None, exposure_targets_store=store, exposure_policy_version="actual-two-parent")
    return path, effect, portfolio, store, gate, tuple(requests), lease


@pytest.mark.parametrize("tamper", [None, "authority", "unrelated_quantity", "campaign", "new_target"])
def test_actual_two_parent_add_prepare_after_first_fill_reuses_same_batch_proof(tmp_path, tamper):
    from tests.auto_trade.risk.test_management_intent import _bracket
    from auto_trade.risk.management import evaluate_management_intent
    from auto_trade.execution.models import build_add_approved_order
    from auto_trade.execution.approval import ApprovalContext
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.storage.ownership import SqliteOwnershipStore
    from auto_trade.execution_costs import RoundTripCostRates
    path, effect, portfolio, _, gate, requests, lease = seeded_management_pair(tmp_path)
    batch = gate.allocate_management_intents(requests, portfolio, now=NOW)
    assert len([b for b in batch.bindings.values() if b.allocated_r > 0]) == 2
    orders, decisions = [], []
    for i, request in enumerate(requests):
        bracket = replace(_bracket(), symbol=request.intent.symbol)
        decision = evaluate_management_intent(request.intent, request.position, request.edge, request.feasibility,
            portfolio, bracket, gate._limits, NOW, allocation_binding=batch.bindings[request.intent.manage_intent_id])
        assert decision.allowed, decision.reasons
        order = build_add_approved_order(approval=decision.approval, decision_id=request.intent.decision_id,
            scenario_id=request.intent.scenario_id, cell_key=request.intent.cell_key, client_order_id=f"batch-add-{i}",
            quantity=decision.approval.quantity)
        decisions.append(decision)
        orders.append(order)
    first, second = orders
    effect.prepare(first, decisions[0].reservation, planned_add_leg_id=requests[0].intent.planned_add_leg_id,
                   campaign_cost_rates=RoundTripCostRates(0.,0.), campaign_unpaid_entry_book_quote=0.)
    context = ApprovalContext(now=NOW, portfolio_version=portfolio.version, reservation_version=decisions[0].reservation.version,
        bracket_version=portfolio.bracket_version, health_version=portfolio.health_version, kill_epoch=portfolio.kill_epoch,
        kill_entries=False)
    effect.claim(first, context, lease)
    effect.record_execution(ExecutionEvent(event_id="first-actual-add", client_order_id=first.client_order_id,
        exchange_order_id="paper-first-add", status=ExecutionStatus.FILLED, cumulative_filled_quantity=first.quantity,
        average_fill_price=first.reference_price, source_sequence=1, observed_at=NOW, liquidity_role="taker", fee_quote=0.), lease)
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT quantity FROM shadow_account_positions WHERE position_id=?",
                         (requests[0].position.position_id,)).fetchone()[0] == pytest.approx(requests[0].position.open_quantity+first.quantity)
    if tamper is not None:
        with sqlite3.connect(path) as c:
            if tamper == "authority": c.execute("UPDATE authority_versions SET portfolio_version=portfolio_version+1")
            if tamper == "unrelated_quantity": c.execute("UPDATE shadow_account_positions SET quantity=quantity+.01,position_version=position_version+1")
            if tamper == "campaign": c.execute("UPDATE inventory_layers_v1 SET trade_campaign_id='foreign' WHERE parent_position_id=?", (requests[0].position.position_id,))
            if tamper == "new_target":
                row = list(c.execute("SELECT * FROM exposure_targets_v1").fetchone())
                row[0] += 1
                row[1] = "newer-unsealed-source"
                row[-1] = None
                c.execute("INSERT INTO exposure_targets_v1 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", row)
        with pytest.raises(ApprovalConflict):
            effect.prepare(second, decisions[1].reservation, planned_add_leg_id=requests[1].intent.planned_add_leg_id,
                           campaign_cost_rates=RoundTripCostRates(0.,0.), campaign_unpaid_entry_book_quote=0.)
        return
    effect.prepare(second, decisions[1].reservation, planned_add_leg_id=requests[1].intent.planned_add_leg_id,
        campaign_cost_rates=RoundTripCostRates(0.,0.), campaign_unpaid_entry_book_quote=0.)
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT COUNT(*) FROM exposure_order_bindings_v1").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM exposure_targets_v1").fetchone()[0] == 1
        assert order_target_denial(c, client_order_id=second.client_order_id, decision_at=NOW) is None


@pytest.mark.parametrize("outcome", ["positive", "zero_terminal", "expired", "unknown"])
def test_release_actual_order_outcome_reopen_and_original_D_status(tmp_path, outcome):
    from tests.auto_trade.app.test_management_allocation_batch import target_request, release_request
    from tests.auto_trade.risk.test_management_intent import _bracket
    from auto_trade.risk.management import evaluate_management_intent
    from auto_trade.execution.models import build_add_approved_order
    from auto_trade.execution.approval import ApprovalContext
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.execution_costs import RoundTripCostRates
    from auto_trade.storage.exposure_targets import read_exposure_source_states, exposure_release_denial
    from auto_trade.risk.models import ExposureReleaseDisposition
    path, effect, portfolio, store, gate, requests, lease = seeded_management_pair(tmp_path)
    normal = target_request(requests[0], desired=requests[0].position.open_quantity*.4)
    gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    release = release_request(requests[0], normal.demand.request_id)
    batch = gate.allocate_management_intents(requests, portfolio, now=NOW, release_requests=(release,))
    request = requests[0]
    decision = evaluate_management_intent(request.intent, request.position, request.edge, request.feasibility,
        portfolio, replace(_bracket(), symbol=request.intent.symbol), gate._limits, NOW,
        allocation_binding=batch.bindings[request.intent.manage_intent_id])
    assert decision.allowed, decision.reasons
    order = build_add_approved_order(approval=decision.approval, decision_id=request.intent.decision_id,
        scenario_id=request.intent.scenario_id, cell_key=request.intent.cell_key, client_order_id="release-add",
        quantity=decision.approval.quantity)
    if outcome != "expired":
        effect.prepare(order, decision.reservation, planned_add_leg_id=request.intent.planned_add_leg_id,
            campaign_cost_rates=RoundTripCostRates(0.,0.), campaign_unpaid_entry_book_quote=0.)
        context = ApprovalContext(now=NOW, portfolio_version=portfolio.version, reservation_version=decision.reservation.version,
            bracket_version=portfolio.bracket_version, health_version=portfolio.health_version, kill_epoch=portfolio.kill_epoch, kill_entries=False)
        effect.claim(order, context, lease)
        status = {"positive": ExecutionStatus.FILLED, "zero_terminal":ExecutionStatus.CANCELED, "unknown":ExecutionStatus.UNKNOWN}[outcome]
        effect.record_execution(ExecutionEvent(event_id="release-actual-outcome", client_order_id=order.client_order_id,
            exchange_order_id="paper-release", status=status, cumulative_filled_quantity=order.quantity if outcome == "positive" else 0.,
            average_fill_price=order.reference_price if outcome == "positive" else None, source_sequence=1, observed_at=NOW,
            liquidity_role="taker", fee_quote=0.), lease)
    now = request.intent.expires_at if outcome in ("positive", "expired") else NOW
    # Reopen proves no process-local release bit or renewed source clock.
    reopened = ExposureTargetsStore(path, clock=lambda:now)
    with read_only_exposure_connection(path) as c:
        state = read_exposure_source_states(c, decision_at=now)[normal.position.position_id]
        assert state.retained_source.demand == normal.demand
        assert state.head_request_id == release.release.request_id
        assert state.disposition is ExposureReleaseDisposition({"positive":"consumed", "zero_terminal":"restored",
            "expired":"restored", "unknown":"unknown"}[outcome])
        if outcome == "expired":
            assert exposure_release_denial(c, binding_digest=batch.targets.parents[0].binding_digest,
                intent_id=request.intent.manage_intent_id, decision_at=now) is not None
        actual = {r["position_id"]:dict(r) for r in c.execute("SELECT * FROM shadow_account_positions WHERE quantity>0")}
        version = c.execute("SELECT portfolio_version FROM authority_versions").fetchone()[0]
    if outcome in ("positive", "expired", "zero_terminal"):
        current = replace(portfolio, version=version, reservations=effect.read_active_reservations(), positions=tuple(replace(p,
            entry_price=actual[p.position_id]["average_entry_price"], quantity=actual[p.position_id]["quantity"],
            position_version=actual[p.position_id]["position_version"]) for p in portfolio.positions))
        gate._exposure_targets_store = reopened
        hold = gate.allocate_management_intents((), current, now=now)
        target = next(p for p in hold.targets.parents if p.parent_position_id == normal.position.position_id)
        expected = actual[normal.position.position_id]["quantity"] if outcome == "positive" else normal.demand.desired_quantity
        assert target.target_notional_usdt == pytest.approx(expected*target.valuation_price)
        assert hold.source_states[normal.position.position_id].retained_source.demand == normal.demand
    effect.close()


@pytest.mark.parametrize("fault", ["predecessor", "duplicate", "renew_intent", "source_digest", "terminal", "future", "unknown_D"])
def test_release_source_capture_rejects_spliced_or_conflicting_authority(tmp_path, fault):
    from tests.auto_trade.app.test_management_allocation_batch import target_request, release_request
    from auto_trade.storage.exposure_targets import ExposureReleaseRequest
    path, effect, portfolio, store, gate, requests, _ = seeded_management_pair(tmp_path)
    normal = target_request(requests[0], desired=requests[0].position.open_quantity*.4)
    if fault in ("terminal", "unknown_D"):
        from auto_trade.position.models import ManageAction
        from auto_trade.storage.exposure_targets import exposure_decision_digest
        decision = replace(normal.decision, action=ManageAction.FULL_EXIT, proposed_geometry=None)
        normal = replace(normal, decision=decision, demand=replace(normal.demand, desired_quantity=0 if fault == "terminal" else None,
            source_decision_digest=exposure_decision_digest(decision)))
    original = gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    with pytest.raises((ApprovalConflict, ValueError)):
        release = release_request(requests[0], "foreign" if fault == "predecessor" else normal.demand.request_id,
            **({"available_at":NOW+timedelta(seconds=1)} if fault == "future" else {}))
        if fault == "renew_intent":
            release = replace(release, increase_intent=replace(release.increase_intent, expires_at=release.increase_intent.expires_at+timedelta(seconds=1)))
        if fault == "source_digest":
            release = replace(release, release=replace(release.release, source_digest="forged"))
        gate.allocate_management_intents(requests, portfolio, now=NOW, release_requests=(release, release) if fault == "duplicate" else (release,))
    assert store.latest(decision_at=NOW) == original.targets
    effect.close()


def test_release_seal_crash_recovery_exact_retry_and_current_source_CAS(tmp_path, monkeypatch):
    from tests.auto_trade.app.test_management_allocation_batch import target_request, release_request, trace
    from auto_trade.storage.exposure_targets import read_exposure_source_states
    path, effect, portfolio, store, gate, requests, _ = seeded_management_pair(tmp_path)
    normal = target_request(requests[0], desired=requests[0].position.open_quantity*.4)
    gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    release = release_request(requests[0], normal.demand.request_id)
    sealer = store._seal

    def crash_the_new_seal(digest):
        """Crash the seal that follows THIS publication's source COMMIT — nothing else.

        The gate recovers any committed-but-unsealed prior source before it allocates, so a
        blanket raise here would abort in that recovery and never reach the publish under
        test. An already-sealed digest is exactly that recovery pass: let the real (no-op)
        seal run, and crash only once a freshly committed row is actually pending.
        """
        with read_only_exposure_connection(path) as connection:
            pending = connection.execute(
                "SELECT 1 FROM exposure_targets_v1 WHERE binding_digest=? AND visible_at IS NULL",
                (digest,)).fetchone()
        if pending is None:
            return sealer(digest)
        raise OSError("seal crash")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_seal", crash_the_new_seal)
        with pytest.raises(OSError, match="seal crash"):
            gate.allocate_management_intents(requests, portfolio, now=NOW, release_requests=(release,))
    with read_only_exposure_connection(path) as c:
        raw = dict(c.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone())
        with pytest.raises(ApprovalConflict, match="unsealed"):
            read_exposure_source_states(c, decision_at=NOW)
    now = NOW+timedelta(seconds=1)
    store.clock = lambda:now
    store.recover_latest()
    with read_only_exposure_connection(path) as c:
        recovered = dict(c.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone())
        state = read_exposure_source_states(c, decision_at=now)[normal.position.position_id]
    assert recovered == raw | {"visible_at":now.timestamp()}
    assert state.latest_release_request == release
    calls = trace(monkeypatch, store, "publish")
    batch = gate.allocate_management_intents(requests, portfolio, now=now, release_requests=(state.latest_release_request,))
    with read_only_exposure_connection(path) as c:
        before = dict(c.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone())
    # Exact sealed repeat observes no new clock and keeps both original TTLs.
    store.clock = lambda: (_ for _ in ()).throw(AssertionError("idempotent publish read clock"))
    store.publish(*calls[-1][0], **calls[-1][1])
    with read_only_exposure_connection(path) as c:
        assert dict(c.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()) == before
    store.clock = lambda:now
    # A new normal reduction must name the release head, retaining all old full sources.
    successor = target_request(requests[0], desired=requests[0].position.open_quantity*.5,
        request_id="normal-successor", evidence="new-reduction-market", predecessor=release.release.request_id)
    gate.allocate_management_intents((), portfolio, now=now, target_requests=(successor,))
    with pytest.raises(ApprovalConflict):
        store.publish(*calls[0][0], **calls[0][1])
    with read_only_exposure_connection(path) as c:
        record = json.loads(c.execute("SELECT payload_json FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()[0])["desired_sources"][normal.position.position_id]
        assert record["source_history"][-1]["source"]["demand"]["request_id"] == normal.demand.request_id
        assert record["source_history"][-1]["releases"][-1]["request"]["release"]["request_id"] == release.release.request_id
        assert record["head_request_id"] == successor.demand.request_id
    effect.close()


@pytest.mark.parametrize("table", ["campaign_scenario_aliases_v1", "campaign_root_successions_v1"])
@pytest.mark.parametrize("state", ["unsealed", "future_write", "future_seal"])
def test_current_snapshot_rejects_unsealed_or_future_campaign_metadata(tmp_path, table, state):
    path, _, portfolio, store = runtime(tmp_path)
    written = NOW.timestamp() + (1 if state == "future_write" else 0)
    visible = None if state == "unsealed" else NOW.timestamp() + (1 if state == "future_seal" else 0)
    with sqlite3.connect(path) as c:
        if table == "campaign_scenario_aliases_v1":
            c.execute("INSERT INTO campaign_scenario_aliases_v1(scenario_id,trade_campaign_id,owner_digest,declared_thesis_id,"
                "candidate_json,written_at,visible_at) VALUES ('alias','campaign-a','owner','root-a','{}',?,?)", (written, visible))
        else:
            c.execute("INSERT INTO campaign_root_successions_v1 VALUES ('previous','campaign-a','{}','proof',?,?)", (written, visible))
    with pytest.raises(ApprovalConflict, match="campaign identity is"):
        store.capture_book(portfolio, as_of=NOW)
    assert store.latest(decision_at=NOW) is None


def test_runtime_visibility_retains_legacy_schema_without_alias_tables(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    with sqlite3.connect(path) as c:
        c.execute("DROP TABLE campaign_scenario_aliases_v1")
        c.execute("DROP TABLE campaign_root_successions_v1")
    assert store.capture_book(portfolio, as_of=NOW).portfolio_version == portfolio.version


def test_same_runtime_database_roundtrip_and_read_only_connections(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    targets, _ = publish(store, portfolio)
    reopened = ExposureTargetsStore(path, clock=lambda: NOW)
    assert reopened.latest(decision_at=NOW) == targets
    assert reopened.latest(decision_at=NOW - timedelta(microseconds=1)) is None
    with read_only_exposure_connection(path) as c:
        assert read_latest_targets(c, decision_at=NOW) == targets
        assert read_parent_target(c, decision_at=NOW, parent_position_id="parent-a") == targets.parents[0]
        with pytest.raises(sqlite3.OperationalError):
            c.execute("DELETE FROM exposure_targets_v1")
    assert targets.symbols[0].target_long_notional_usdt == pytest.approx(100)
    assert sum(p.target_notional_usdt for p in targets.parents) == pytest.approx(100)


def test_two_parents_share_twenty_headroom_not_sixty_each_and_retry_is_idempotent(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    targets, _ = publish(store, portfolio)
    with connect(path) as c:
        claim(c, targets.parents[0])
        claim(c, targets.parents[0])
        claim(c, targets.parents[1], "order-b")
        with pytest.raises(ApprovalConflict, match="exhausted"):
            claim(c, targets.parents[0], "second-order", amount=.01)
        assert c.execute("SELECT SUM(quantity) FROM exposure_order_bindings_v1").fetchone()[0] == pytest.approx(.2)
    with connect(path) as c:
        claim(c, targets.parents[0])
        assert c.execute("SELECT COUNT(*) FROM exposure_order_bindings_v1").fetchone()[0] == 2


@pytest.mark.parametrize("changes", [{"parent_id": "missing"}, {"side": Side.SHORT},
    {"campaign_id": "campaign-b"}, {"portfolio_version": 4}, {"reservation_version": 0},
    {"decision_revision": 999}, {"binding_digest": "other"}, {"intent_id": "unpublished-intent"}])
def test_claim_exact_coordinates_cannot_be_substituted(tmp_path, changes):
    path, _, portfolio, store = runtime(tmp_path)
    targets, _ = publish(store, portfolio)
    with connect(path) as c, pytest.raises(ApprovalConflict):
        claim(c, targets.parents[0], **changes)


def test_publication_cas_stale_parent_and_new_revision_reject_old_claim(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    first, old_basis = publish(store, portfolio)
    second, _ = publish(store, portfolio)
    with connect(path) as c, pytest.raises(ApprovalConflict, match="revision/version"):
        claim(c, first.parents[0])
    with pytest.raises(ApprovalConflict, match="obsolete"):
        store.publish(first, basis=old_basis, allocation_version="allocation-v1", distribution_digest="distribution-v1",
                      intent_bindings={"intent-order-a": ["position", "parent-a"], "intent-order-b": ["position", "parent-b"],
                                       "intent-second-order": ["position", "parent-a"]})
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET quantity=.5,position_version=8 WHERE position_id='parent-a'")
    with pytest.raises(ApprovalConflict, match="quantities/version"):
        store.capture_book(portfolio, as_of=NOW)
    with connect(path) as c, pytest.raises(ApprovalConflict, match="source book changed"):
        claim(c, second.parents[0])


def test_unsealed_commit_is_unreadable_and_retry_uses_new_actual_clock(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    calls = []
    def clock():
        calls.append(1)
        if len(calls) == 2:
            raise OSError("seal clock failed")
        return NOW
    store.clock = clock
    with pytest.raises(OSError, match="clock failed"):
        publish(store, portfolio)
    with read_only_exposure_connection(path) as c:
        assert read_latest_targets(c, decision_at=NOW) is None
        raw = c.execute("SELECT * FROM exposure_targets_v1").fetchone()
    from auto_trade.storage.exposure_targets import _decode
    targets = _decode(raw["payload_json"])
    basis = store.capture_book(portfolio, as_of=NOW)
    basis = replace(basis, decision_revision=raw["decision_revision"])
    store.clock = lambda: NOW + timedelta(seconds=1)
    store.publish(targets, basis=basis, allocation_version="allocation-v1", distribution_digest="distribution-v1",
                  intent_bindings=json.loads(raw["intent_bindings_json"]))
    assert store.latest(decision_at=NOW) is None
    assert store.latest(decision_at=NOW + timedelta(seconds=1)) == targets


def test_unknown_target_is_not_flat_and_cannot_authorize_increase(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    targets, _ = publish(store, portfolio, solved=False)
    assert targets.symbols[0].target_long_notional_usdt is None
    with connect(path) as c, pytest.raises(ApprovalConflict, match="unknown"):
        claim(c, targets.parents[0])


def test_competing_publication_cannot_reuse_the_same_revision(tmp_path):
    from auto_trade.risk.models import ExposureTargetSet
    _, _, portfolio, store = runtime(tmp_path)
    targets, basis = publish(store, portfolio)
    other = ExposureTargetSet(*(tuple(replace(r, binding_digest="competing") for r in rows)
        for rows in (targets.symbols, targets.campaigns, targets.parents)))
    with pytest.raises(ApprovalConflict, match="CAS failed"):
        store.publish(other, basis=basis, allocation_version="allocation-v1", distribution_digest="distribution-v1", intent_bindings={})


def test_publication_book_cas_and_clock_regression_survive_reopen(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    publish(store, portfolio)
    reopened = ExposureTargetsStore(path, clock=lambda: NOW - timedelta(microseconds=1))
    with pytest.raises(ValueError, match="clock regressed"):
        publish(reopened, portfolio)
    old = store.capture_book(portfolio, as_of=NOW)
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET quantity=.41,position_version=8 WHERE position_id='parent-a'")
    newer = replace(portfolio, positions=(replace(portfolio.positions[0], quantity=.41, position_version=8), portfolio.positions[1]))
    current = store.capture_book(newer, as_of=NOW)
    assert current.reservation_version > old.reservation_version


def test_c1_write_hwm_survives_failed_seal_and_blocks_lower_clock_successor(tmp_path):
    path, _, portfolio, store = runtime(tmp_path)
    first, _ = publish(store, portfolio)
    physical_high = NOW + timedelta(seconds=100)
    clocks = iter((physical_high, NOW + timedelta(seconds=50)))
    store.clock = lambda: next(clocks)
    with pytest.raises(ValueError, match="clock regressed"):
        publish(store, portfolio)
    # latest is a cutoff view, not the source of the writer's clock fence.
    assert store.latest(decision_at=physical_high) == first
    with read_only_exposure_connection(path) as c:
        hwm = c.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='exposure_targets'").fetchone()[0]
        assert hwm == physical_high.timestamp()
        rows = c.execute("SELECT decision_revision,written_at,visible_at FROM exposure_targets_v1 ORDER BY decision_revision").fetchall()
        assert len(rows) == 2
        assert rows[1][1:] == (physical_high.timestamp(), None)
    reopened = ExposureTargetsStore(path, clock=lambda: NOW + timedelta(seconds=60))
    with pytest.raises(ValueError, match="clock regressed"):
        publish(reopened, portfolio)
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT COUNT(*) FROM exposure_targets_v1").fetchone()[0] == 2
    assert reopened.latest(decision_at=physical_high) == first
    # Once the physical clock catches up, a fresh successor is visible only then.
    recovered_at = physical_high + timedelta(seconds=1)
    reopened.clock = lambda: recovered_at
    recovered, _ = publish(reopened, portfolio)
    assert recovered.symbols[0].decision_revision == 3
    assert reopened.latest(decision_at=physical_high) == first
    assert reopened.latest(decision_at=recovered_at) == recovered


def test_exact_sealed_retry_is_database_noop_and_does_not_sample_clock(tmp_path, monkeypatch):
    from contextlib import contextmanager
    path, _, portfolio, store = runtime(tmp_path)
    targets, basis = publish(store, portfolio)
    with read_only_exposure_connection(path) as c:
        row = c.execute("SELECT * FROM exposure_targets_v1").fetchone()
        before = tuple(c.execute("SELECT * FROM visibility_clocks_v1 WHERE scope='exposure_targets'").fetchone())
    connections = store._connection
    changes = []
    @contextmanager
    def watched():
        with connections() as c:
            start = c.total_changes
            yield c
            changes.append(c.total_changes - start)
    monkeypatch.setattr(store, "_connection", watched)
    store.clock = lambda: pytest.fail("sealed retry must not observe or write a clock")
    assert store.publish(targets, basis=basis, allocation_version=row["allocation_version"],
        distribution_digest=row["distribution_digest"], intent_bindings=json.loads(row["intent_bindings_json"])) == targets
    assert changes == [0]
    with read_only_exposure_connection(path) as c:
        assert tuple(c.execute("SELECT * FROM visibility_clocks_v1 WHERE scope='exposure_targets'").fetchone()) == before
        assert tuple(c.execute("SELECT * FROM exposure_targets_v1").fetchone()) == tuple(row)


def test_current_runtime_rows_require_actual_visibility_before_target_capture(tmp_path):
    from tests.auto_trade.execution.test_models_approval import _order
    path, effect, portfolio, store = runtime(tmp_path, parents=False)
    order, decision = _order()
    effect.prepare(order, decision.reservation)
    with sqlite3.connect(path) as c:
        c.execute("UPDATE effect_transitions_v1 SET visible_at=NULL")
    with pytest.raises(ApprovalConflict, match="unsealed"):
        store.capture_book(portfolio, as_of=NOW)
    with sqlite3.connect(path) as c:
        c.execute("UPDATE effect_transitions_v1 SET visible_at=?, available_at=?", (NOW.timestamp(), NOW.timestamp()+1))
    with pytest.raises(ApprovalConflict, match="future"):
        store.capture_book(portfolio, as_of=NOW)


def test_actual_partial_fill_cancel_projection_conserves_filled_plus_pending(tmp_path):
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.storage.ownership import SqliteOwnershipStore
    from auto_trade.setup.models import TradeCampaignSpec
    from auto_trade.execution_costs import RoundTripCostRates
    from tests.auto_trade.execution.test_models_approval import _order, _context
    from tests.auto_trade.storage.test_effect_store import _ready_authority
    path = tmp_path / "runtime.sqlite3"
    effect = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    order, decision = _order()
    effect.prepare(order, decision.reservation, campaign_spec=TradeCampaignSpec(
        "campaign-actual", order.symbol, "root-actual", order.approved_at,
        decision.reservation.group_risk_cap_cash, order.policy_version, "source"),
        campaign_cost_rates=RoundTripCostRates(0.0, 0.0), campaign_unpaid_entry_book_quote=0.0)
    _ready_authority(effect, order)
    lease = SqliteOwnershipStore(path).acquire("effect-outbox", "fixture", NOW, timedelta(minutes=1))
    effect.claim(order, _context(decision, now=NOW), lease)
    from auto_trade.storage.exposure_targets import _book, _owners
    def quantities():
        with read_only_exposure_connection(path) as c:
            return _owners(c, _book(c))[0]
    before = quantities()
    assert before["filled_quantity"] == 0
    assert before["pending_increase_quantity"] == pytest.approx(order.quantity)
    event = ExecutionEvent(event_id="half", client_order_id=order.client_order_id, exchange_order_id="shadow",
        status=ExecutionStatus.PARTIALLY_FILLED, cumulative_filled_quantity=order.quantity / 2,
        average_fill_price=order.reference_price, source_sequence=1, observed_at=NOW)
    effect.record_execution(event, lease)
    effect.record_execution(event, lease)
    middle = quantities()
    assert middle["filled_quantity"] + middle["pending_increase_quantity"] == pytest.approx(order.quantity)
    # Asking to cancel changes the reservation state, not executable residual.
    with sqlite3.connect(path) as c:
        c.execute("UPDATE risk_reservations SET state='release_pending' WHERE reservation_id=?", (order.reservation_id,))
    assert quantities()["pending_increase_quantity"] == pytest.approx(order.quantity / 2)
    effect.record_execution(replace(event, event_id="cancel", status=ExecutionStatus.CANCELED, source_sequence=2), lease)
    after = quantities()
    assert after["filled_quantity"] == pytest.approx(order.quantity / 2)
    assert after["pending_increase_quantity"] == 0


def working_target(tmp_path):
    """Real approved maker + effect prepare/claim/accept; no reconstructed order."""
    from auto_trade.execution.models import build_approved_order, OrderAction, OrderKind
    from auto_trade.execution_costs import RoundTripCostRates
    from auto_trade.storage.effect_store import position_identity
    from auto_trade.storage.ownership import SqliteOwnershipStore
    from auto_trade.setup.models import TradeCampaignSpec
    from tests.auto_trade.execution.test_models_approval import _decision_and_intent, _context
    from tests.auto_trade.storage.test_effect_store import _ready_authority
    from tests.auto_trade.storage.test_passive_order_projection import _fresh_state
    tmp_path.mkdir(parents=True, exist_ok=True)
    decision, intent = _decision_and_intent()
    approval = replace(decision.approval, allocation_version="allocation-v1", distribution_digest="distribution-v1")
    order = build_approved_order(intent=intent, approval=approval, action=OrderAction.ENTRY,
        order_kind=OrderKind.LIMIT, client_order_id="working-target", quantity=approval.quantity,
        limit_price=approval.approved_entry_price, post_only=True)
    path = tmp_path / "runtime.sqlite3"
    effect = SqliteEffectStore(path, knowledge_clock=lambda: NOW)
    _ready_authority(effect, order)
    portfolio = replace(_portfolio(positions=(), as_of=NOW), version=order.portfolio_version,
                        kill_epoch=order.kill_epoch, health_version=order.health_version)
    store = ExposureTargetsStore(path, clock=lambda: NOW)
    basis = store.capture_book(portfolio, as_of=NOW)
    parent = position_identity(order.scenario_id, order.leg_id, order.symbol, order.side.value)
    inputs = [ExposureAllocationInput(allocation_key=order.intent_id, campaign_id="campaign-working",
        symbol=order.symbol, side=order.side, planned_leg_id=parent, as_of=NOW,
        portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
        valuation_price=order.reference_price, risk_per_quantity_cash=1.0,
        requested_increase_quantity=order.quantity, filled_quantity=0, pending_increase_quantity=0)]
    targets = build_exposure_targets(allocation({order.intent_id: 1.0}), inputs, as_of=NOW,
        portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
        decision_revision=basis.decision_revision, equity_cash=portfolio.equity, risk_unit_cash=order.quantity,
        source_state_digests={order.symbol: "fixture-source"}, policy_version="fixture")
    store.publish(targets, basis=basis, allocation_version=order.allocation_version,
        distribution_digest=order.distribution_digest, intent_bindings={order.intent_id: ["planned_leg", parent]},
        allocation_evidence={"source_inputs": {order.symbol: [[order.intent_id, order.intent_payload_digest]]}})
    with connect(path) as c:
        bind_order_target(c, order, decision_at=NOW)
    effect.prepare(order, decision.reservation, campaign_spec=TradeCampaignSpec(
        "campaign-working", order.symbol, "root-working", NOW, decision.reservation.group_risk_cap_cash,
        order.policy_version, "fixture-source"), campaign_cost_rates=RoundTripCostRates(0.0, 0.0),
        campaign_unpaid_entry_book_quote=0.0)
    lease = SqliteOwnershipStore(path).acquire("effect-outbox", "fixture", NOW, timedelta(minutes=1))
    with connect(path) as c:
        bind_order_target(c, order, decision_at=NOW)
    effect.claim(order, _context(decision, now=NOW), lease)
    effect.accept_passive_order(client_order_id=order.client_order_id, symbol=order.symbol, side=order.side,
        requested_quantity=order.quantity, limit_price=order.limit_price, accepted_at=NOW,
        deadline=NOW + timedelta(seconds=20), book_frame_id="fixture-book", state=_fresh_state())
    return path, effect, order, lease, targets


def own_fill(effect, order, lease, *, fraction=.5, sequence=1, status=None):
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    event = ExecutionEvent(event_id="own-fill-" + str(sequence), client_order_id=order.client_order_id,
        exchange_order_id="shadow-working", status=status or ExecutionStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=order.quantity * fraction, average_fill_price=order.reference_price,
        source_sequence=sequence, observed_at=NOW, liquidity_role="maker", fee_quote=0.0)
    effect.record_execution(event, lease)
    return event


def test_read_exposure_owners_keeps_accepted_maker_partial_i_readonly(tmp_path):
    from auto_trade.storage.exposure_targets import read_exposure_owners
    path, effect, order, lease, _ = working_target(tmp_path)
    own_fill(effect, order, lease)
    with read_only_exposure_connection(path) as c:
        owner, = read_exposure_owners(c, decision_at=NOW)
        assert owner["filled_quantity"] == pytest.approx(order.quantity*.5)
        assert owner["pending_increase_quantity"] == pytest.approx(order.quantity*.5)
        assert owner["position_version"] == 1 and c.total_changes == 0
        with pytest.raises(TypeError): owner["pending_increase_quantity"] = 0


@pytest.mark.parametrize("unknown", [False, True])
def test_settled_taker_partial_has_r_zero_but_unknown_keeps_residual(tmp_path, unknown):
    from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
    from auto_trade.execution.models import ManagementApproval, PositionRef, OrderAction, build_reduce_order
    from auto_trade.storage.exposure_targets import _book
    from auto_trade.risk.joint_allocation import reconcile_exposure_target
    from auto_trade.risk.models import ParentExposureTarget, PendingExposureOrder
    from auto_trade.storage.effect_store import position_identity
    path, effect, order, lease, _ = working_target(tmp_path)
    own_fill(effect, order, lease, fraction=1., status=ExecutionStatus.FILLED)
    close = build_reduce_order(ManagementApproval(management_approval_id="normal-partial", action=OrderAction.REDUCE,
        position_ref=PositionRef(order.scenario_id, order.leg_id, order.symbol, order.side), quantity=order.quantity*.8,
        close_position=False, stop_price=None, take_profit_price=None, issued_at=NOW, expires_at=NOW+timedelta(minutes=1)),
        effect.read_projection(order.client_order_id), client_order_id="taker-reduce", close_reason="normal-partial")
    effect.prepare_management(close)
    partial = ExecutionEvent(event_id="taker-reduced-half", client_order_id=close.client_order_id,
        exchange_order_id="paper-reduce", status=ExecutionStatus.PARTIALLY_FILLED,
        cumulative_filled_quantity=close.quantity*.5, average_fill_price=order.reference_price,
        source_sequence=1, observed_at=NOW, liquidity_role="taker", fee_quote=0.)
    effect.record_execution(partial, lease)
    if unknown:
        # The declared legacy recovery cell has no native synchronous-shadow
        # producer. Seed only that state; keep the real partial fill/projection.
        with sqlite3.connect(path) as c:
            c.execute("UPDATE effect_outbox SET state='unknown_reconcile' WHERE client_order_id=?", (close.client_order_id,))
    with read_only_exposure_connection(path) as c:
        book = _book(c)
        reductions = [r for r in book["orders"] if r["action"] == "reduce"]
        assert len(reductions) == int(unknown)
        parent = position_identity(order.scenario_id, order.leg_id, order.symbol, order.side.value)
        physical, = book["positions"]
        target = ParentExposureTarget(symbol=order.symbol, side=order.side, as_of=NOW,
            portfolio_version=book["portfolio_version"], reservation_version=1, decision_revision=1,
            binding_digest="actual-partial", policy_version="fixture", valuation_price=order.reference_price,
            campaign_id="campaign-working", parent_position_id=parent, position_version=physical["position_version"],
            target_notional_usdt=order.quantity*.2*order.reference_price)
        pending = tuple(PendingExposureOrder(r["client_order_id"], "reduce",
            (r["requested_quantity"]-r["cumulative_filled_quantity"])*order.reference_price) for r in reductions)
        proposal = reconcile_exposure_target(target, observed=target, parent_position_id=parent, planned_leg_id=None,
            position_version=target.position_version, side=target.side, filled_notional_usdt=physical["quantity"]*order.reference_price,
            pending_orders=pending)
        assert proposal.cancel_requests == ()
        assert proposal.reduce_notional_usdt == pytest.approx(0 if unknown else order.quantity*.4*order.reference_price)


def test_readonly_recheck_resume_partial_duplicate_and_reopen(tmp_path):
    path, effect, order, lease, _ = working_target(tmp_path)
    with read_only_exposure_connection(path) as c:
        assert order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW) is None
        assert c.total_changes == 0
    event = own_fill(effect, order, lease)
    effect.record_execution(event, lease)
    # A fresh read-only connection needs neither a writer nor ApprovedOrder.
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT quantity FROM shadow_account_positions").fetchone()[0] == pytest.approx(order.quantity / 2)
        assert order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW) is None
        assert c.total_changes == 0
    own_fill(effect, order, lease, fraction=.75, sequence=2)
    with read_only_exposure_connection(path) as c:
        assert order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW) is None
        assert c.execute("SELECT position_version FROM shadow_account_positions").fetchone()[0] == 2


@pytest.mark.parametrize("sql,reason", [
    ("UPDATE shadow_account_positions SET position_version=position_version+1", "version"),
    ("UPDATE shadow_account_positions SET quantity=quantity+.01", "quantity"),
    ("UPDATE shadow_account_positions SET average_entry_price=average_entry_price+1", "cost"),
    ("UPDATE authority_versions SET portfolio_version=portfolio_version+1", "shared version"),
    ("UPDATE shadow_account_fills SET visible_at=NULL", "not yet visible"),
    ("UPDATE execution_order_facts SET source_intent_digest='forged'", "intent evidence"),
    ("UPDATE execution_projections SET requested_quantity=requested_quantity+1", "binding mismatch"),
    ("DELETE FROM exposure_order_bindings_v1", "binding missing"),
    ("UPDATE inventory_layers_v1 SET trade_campaign_id='foreign'", "campaign"),
    ("UPDATE risk_reservations SET state='released'", "live reservation"),
    ("UPDATE risk_reservations SET intent_id='foreign'", "reservation identity"),
])
def test_recheck_refutes_unproved_version_quantity_identity_and_unsealed_fill(tmp_path, sql, reason):
    path, effect, order, lease, _ = working_target(tmp_path)
    own_fill(effect, order, lease)
    with sqlite3.connect(path) as c:
        c.execute(sql)
    with read_only_exposure_connection(path) as c:
        assert reason in order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW)
        assert c.total_changes == 0


def test_recheck_denies_target_change_but_does_not_censor_accepted_maker_late_fill(tmp_path):
    path, effect, order, lease, _ = working_target(tmp_path)
    own_fill(effect, order, lease)
    with sqlite3.connect(path) as c:
        c.execute("UPDATE exposure_targets_v1 SET binding_digest='superseding'")
    with read_only_exposure_connection(path) as c:
        assert "revision changed" in order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW)
    # Caller can propose cancel, but a later accepted maker fill is still a fact.
    own_fill(effect, order, lease, fraction=.75, sequence=2)
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT quantity FROM shadow_account_positions").fetchone()[0] == pytest.approx(order.quantity * .75)
        assert c.execute("SELECT COUNT(*) FROM shadow_account_fills").fetchone()[0] == 2


def test_recheck_legacy_missing_and_future_target_are_readonly(tmp_path):
    path, _, _, _ = runtime(tmp_path, parents=False)
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        assert not c.in_transaction
        assert order_target_denial(c, client_order_id="legacy", decision_at=NOW) is None
        assert not c.in_transaction and c.total_changes == 0
    path, _, order, _, _ = working_target(tmp_path / "enabled")
    with sqlite3.connect(path) as c:
        c.execute("UPDATE exposure_targets_v1 SET visible_at=?", ((NOW + timedelta(seconds=1)).timestamp(),))
    with read_only_exposure_connection(path) as c:
        assert "not yet eligible" in order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW)


def test_recheck_cancel_pending_still_charges_residual_and_terminal_releases_only_residual(tmp_path):
    from auto_trade.execution.lifecycle import ExecutionStatus
    path, effect, order, lease, _ = working_target(tmp_path)
    own_fill(effect, order, lease)
    with sqlite3.connect(path) as c:
        c.execute("UPDATE risk_reservations SET state='release_pending'")
        payload = json.loads(c.execute("SELECT payload_json FROM exposure_targets_v1").fetchone()[0])
        # Conserving reader fixture: T=.75q, Q=.5q, I=.5q => cancel residual.
        payload["symbols"][0]["target_long_notional_usdt"] *= .75
        payload["campaigns"][0]["target_notional_usdt"] *= .75
        payload["parents"][0]["target_notional_usdt"] *= .75
        c.execute("UPDATE exposure_targets_v1 SET payload_json=?", (json.dumps(payload),))
    with read_only_exposure_connection(path) as c:
        assert "target exhausted" in order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW)
    own_fill(effect, order, lease, fraction=.5, sequence=2, status=ExecutionStatus.CANCELED)
    with read_only_exposure_connection(path) as c:
        assert order_target_denial(c, client_order_id=order.client_order_id, decision_at=NOW) is None
        assert c.execute("SELECT quantity FROM shadow_account_positions").fetchone()[0] == pytest.approx(order.quantity * .5)
        assert c.total_changes == 0


def test_add_dispatcher_requires_physical_parent_side_version_and_optional_parent_reference(tmp_path):
    from types import SimpleNamespace
    from auto_trade.execution.models import OrderAction
    from auto_trade.storage.effect_store import position_identity
    path, _, portfolio, store = runtime(tmp_path)
    canonical = position_identity("scenario-a", "leg-a", "BTCUSDT", "long")
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET position_id=? WHERE position_id='parent-a'", (canonical,))
        c.execute("UPDATE inventory_layers_v1 SET parent_position_id=? WHERE parent_position_id='parent-a'", (canonical,))
    portfolio = replace(portfolio, positions=(replace(portfolio.positions[0], position_id=canonical), portfolio.positions[1]))
    # The ordinary fixture's published intent mapping is changed to the canonical
    # physical reference before dispatch; its geometry/evidence remain explicit.
    targets, _ = publish(store, portfolio, evidence={"source_inputs": {"BTCUSDT": [["intent-order-a", "intent-proof"]]}})
    with sqlite3.connect(path) as c:
        bindings = json.loads(c.execute("SELECT intent_bindings_json FROM exposure_targets_v1").fetchone()[0])
        bindings["intent-order-a"] = ["position", canonical]
        c.execute("UPDATE exposure_targets_v1 SET intent_bindings_json=?", (json.dumps(bindings),))
    order = SimpleNamespace(action=OrderAction.ADD, scenario_id="scenario-a", leg_id="leg-a", symbol="BTCUSDT",
        side=Side.LONG, parent_client_order_id=None, intent_id="intent-order-a", intent_payload_digest="intent-proof",
        allocation_version="allocation-v1", distribution_digest="distribution-v1", portfolio_version=portfolio.version,
        client_order_id="order-a", quantity=.1, payload_digest="payload-order-a")
    with connect(path) as c:
        assert bind_order_target(c, order, decision_at=NOW).parent_position_id == canonical
        with pytest.raises(ApprovalConflict, match="geometry/parent"):
            bind_order_target(c, SimpleNamespace(**(vars(order) | {"side": Side.SHORT})), decision_at=NOW)
        with pytest.raises(ApprovalConflict, match="parent order reference"):
            bind_order_target(c, SimpleNamespace(**(vars(order) | {"parent_client_order_id": "foreign"})), decision_at=NOW)
        c.execute("UPDATE shadow_account_positions SET side='short' WHERE position_id=?", (canonical,))
        with pytest.raises(ApprovalConflict, match="actual parent/side/version"):
            bind_order_target(c, order, decision_at=NOW)
        c.execute("UPDATE shadow_account_positions SET side='long',position_version=8 WHERE position_id=?", (canonical,))
        with pytest.raises(ApprovalConflict, match="actual parent/side/version"):
            bind_order_target(c, order, decision_at=NOW)


def test_actual_full_close_book_preserves_dynamic_r_and_does_not_subtract_inventory(tmp_path):
    from auto_trade.execution.lifecycle import ExecutionStatus
    from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef, build_reduce_order
    from auto_trade.storage.exposure_targets import _book, _owners
    from auto_trade.risk.joint_allocation import reconcile_exposure_target
    from auto_trade.risk.models import ParentExposureTarget, PendingExposureOrder
    path, effect, order, lease, _ = working_target(tmp_path)
    own_fill(effect, order, lease, fraction=1.0, status=ExecutionStatus.FILLED)
    close = build_reduce_order(ManagementApproval(management_approval_id="full-close-fixture",
        position_ref=PositionRef(order.scenario_id, order.leg_id, order.symbol, order.side),
        action=OrderAction.REDUCE, quantity=order.quantity, close_position=True,
        stop_price=None, take_profit_price=None, issued_at=NOW, expires_at=NOW + timedelta(minutes=1)),
        effect.read_projection(order.client_order_id), client_order_id="full-close", close_reason="manage:flatten")
    effect.prepare_management(close)
    with read_only_exposure_connection(path) as c:
        book = _book(c)
        pending, = book["orders"]
        assert pending["action"] == "reduce" and pending["close_position"] == 1
        # The current real producer stores a numeric requested q even for full
        # close; consumers must retain the dynamic close_position instruction.
        assert pending["requested_quantity"] == order.quantity
        owner, = _owners(c, book)
        assert owner["filled_quantity"] == order.quantity
        assert owner["pending_increase_quantity"] == 0
        # Nullable read-model representation of that SAME full-close instruction:
        # requested=None does not mean R=0 and must not alter target Q+I owners.
        nullable = {**book, "orders": [{**pending, "requested_quantity": None}]}
        assert _owners(c, nullable) == (owner,)
        position, = book["positions"]
        remaining_reduce_q = position["quantity"]  # full-close R follows current Q
        target = ParentExposureTarget(symbol=order.symbol, side=order.side, as_of=NOW,
            portfolio_version=book["portfolio_version"], reservation_version=1, decision_revision=1,
            binding_digest="full-close-fixture", policy_version="fixture", valuation_price=order.reference_price,
            campaign_id=owner["campaign_id"], parent_position_id=position["position_id"],
            position_version=position["position_version"], target_notional_usdt=0)
        delta = reconcile_exposure_target(target, observed=target, parent_position_id=target.parent_position_id,
            planned_leg_id=None, position_version=target.position_version, side=order.side,
            filled_notional_usdt=position["quantity"] * target.valuation_price,
            pending_orders=(PendingExposureOrder(close.client_order_id, "reduce", remaining_reduce_q * target.valuation_price),))
        assert delta.reduce_notional_usdt == 0 and delta.increase_notional_usdt == 0
        assert delta.cancel_requests == ()
        assert c.total_changes == 0


# ── 2026-09-13 live incident: pre-ledger ("legacy") parents must not refuse the whole book ─────────

def test_legacy_uncampaigned_parent_stays_an_owner_without_campaign(tmp_path):
    from auto_trade.storage.exposure_targets import _book, _owners
    path, effect, portfolio, store = runtime(tmp_path)
    with sqlite3.connect(path) as c:
        c.execute("DELETE FROM inventory_layers_v1 WHERE parent_position_id='parent-b'")
    with read_only_exposure_connection(path) as c:
        owners = {o["parent_position_id"]: o for o in _owners(c, _book(c))}
    assert owners["parent-a"]["campaign_id"] == "campaign-a"
    assert owners["parent-b"]["campaign_id"] is None  # the legacy marker (owner dicts are splatted into ExposureAllocationInput)
    assert owners["parent-b"]["filled_quantity"] == pytest.approx(.4)  # its inventory is still real exposure
    basis = store.capture_book(portfolio, as_of=NOW)  # the publication capture no longer refuses the book
    assert {o["parent_position_id"] for o in json.loads(basis.owners_json)} == {"parent-a", "parent-b"}


def test_ambiguous_parent_campaign_still_refuses_the_book(tmp_path):
    path, effect, portfolio, store = runtime(tmp_path)
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO inventory_layers_v1(layer_id,trade_campaign_id,planned_leg_id,parent_position_id,entry_role,"
                  "evidence_digest,written_at,visible_at) VALUES ('layer-x','campaign-x','leg-x','parent-a','scout','evidence',?,?)",
                  (NOW.timestamp(), NOW.timestamp()))
    with pytest.raises(ApprovalConflict, match="ambiguous"):
        store.capture_book(portfolio, as_of=NOW)


def test_runtime_clock_microsecond_tiebreak_is_tolerated_but_real_skew_is_not(tmp_path):
    from auto_trade.storage.exposure_targets import _assert_runtime_visible
    path, effect, portfolio, store = runtime(tmp_path)
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE IF NOT EXISTS visibility_clocks_v1 (scope TEXT PRIMARY KEY, last_observed REAL NOT NULL)")
        c.execute("INSERT OR REPLACE INTO visibility_clocks_v1 VALUES ('effect_store', ?)", (NOW.timestamp() + 2e-6,))
    with read_only_exposure_connection(path) as c:
        _assert_runtime_visible(c, NOW)  # +2 µs = the tick clock's monotonic tie-breaker, not future evidence
    with sqlite3.connect(path) as c:
        c.execute("INSERT OR REPLACE INTO visibility_clocks_v1 VALUES ('effect_store', ?)", (NOW.timestamp() + 0.005,))
    with read_only_exposure_connection(path) as c:
        with pytest.raises(ApprovalConflict, match="newer than exposure decision"):
            _assert_runtime_visible(c, NOW)


def test_legacy_parent_working_add_residual_is_kept_on_the_parent(tmp_path):
    """Review finding 9: a pre-ledger ADD working order's unfilled residual must not vanish."""
    from auto_trade.storage.exposure_targets import _legacy_parent_of
    owners = {"scn:leg:BTCUSDT:long": dict(campaign_id=None, symbol="BTCUSDT", side="long",
                                           parent_position_id="scn:leg:BTCUSDT:long", planned_leg_id=None,
                                           position_version=1, filled_quantity=1.0, pending_increase_quantity=0.0)}
    order = dict(scenario_id="scn", leg_id="leg", symbol="BTCUSDT", position_side="long", action="add",
                 requested_quantity=.5, cumulative_filled_quantity=.1, reservation_id="r1", client_order_id="o1")
    assert _legacy_parent_of(owners, order) is owners["scn:leg:BTCUSDT:long"]
    assert _legacy_parent_of({}, order) is None


def test_future_sealed_effect_row_is_refused_even_within_clock_tolerance(tmp_path):
    """Review finding 4: the 1 ms physical-clock tolerance must never admit a row sealed after the cutoff."""
    from auto_trade.storage.exposure_targets import _assert_runtime_visible
    path, effect, portfolio, store = runtime(tmp_path)
    with sqlite3.connect(path) as c:
        info = list(c.execute("PRAGMA table_info(effect_transitions_v1)"))  # (cid, name, type, notnull, dflt, pk)
        row = dict(transition_id="t-future", entity_kind="order", entity_id="e", client_order_id="o", to_state="x",
                   available_at=NOW.timestamp() - 1.0, written_at=NOW.timestamp() + 0.0005, visible_at=NOW.timestamp() + 0.0005)
        for _cid, name, ctype, notnull, _dflt, _pk in info:  # satisfy every NOT NULL column generically
            if name not in row and notnull:
                row[name] = 0 if any(t in (ctype or "").upper() for t in ("INT", "REAL", "NUM")) else "x"
        keys = list(row)
        c.execute(f"INSERT INTO effect_transitions_v1({','.join(keys)}) VALUES ({','.join('?' for _ in keys)})",
                  [row[k] for k in keys])
    with read_only_exposure_connection(path) as c:
        with pytest.raises(ApprovalConflict, match="sealed in the future"):
            _assert_runtime_visible(c, NOW)


def test_parent_has_campaign_layers_probe_distinguishes_legacy_parents(tmp_path):
    """Manage-lane guard (2026-09-13 manage-worker death): a pre-ledger parent has no layer rows."""
    path, effect, portfolio, store = runtime(tmp_path)
    assert effect.parent_has_campaign_layers("parent-a") is True
    with sqlite3.connect(path) as c:
        c.execute("DELETE FROM inventory_layers_v1 WHERE parent_position_id='parent-b'")
    assert effect.parent_has_campaign_layers("parent-b") is False
    assert effect.parent_has_campaign_layers("never-seen") is False


# ---------------------------------------------------------------------------------------------
# Sub-tick decision-vs-store clock ties (DX05/DX06 floor design).
#
# ``app/ticks.RuntimeTicks._monotonic_now`` bumps the tick clock by 1us whenever the injected or
# host clock has not advanced, so a decision coordinate legitimately leads the store clock it was
# captured against by microseconds. The publisher must FLOOR at that coordinate (fence the raw
# observation, stamp the row at the later of the two) instead of refusing — while a lead larger
# than the tie-break is still a real clock fault and must stay fail-closed.
# ---------------------------------------------------------------------------------------------


def publish_at(store, portfolio, as_of):
    """The same publication as ``publish``, at an explicit decision coordinate."""
    basis = store.capture_book(portfolio, as_of=as_of)
    inputs = [ExposureAllocationInput(allocation_key=o["parent_position_id"], **(o | {"side": Side(o["side"])}),
        as_of=as_of, portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
        valuation_price=100, risk_per_quantity_cash=10, requested_increase_quantity=.1)
        for o in json.loads(basis.owners_json)]
    targets = build_exposure_targets(allocation({i.allocation_key: .1 for i in inputs}), inputs, as_of=as_of,
        portfolio_version=portfolio.version, reservation_version=basis.reservation_version,
        decision_revision=basis.decision_revision, equity_cash=portfolio.equity, risk_unit_cash=10,
        source_state_digests={"BTCUSDT": "actual-book"}, policy_version="policy")
    return store.publish(targets, basis=basis, allocation_version="allocation-v1",
        distribution_digest="distribution-v1",
        intent_bindings={"intent-order-a": ["position", "parent-a"], "intent-order-b": ["position", "parent-b"]})


@pytest.mark.parametrize("lead_us", [1, 2])
def test_publication_floors_at_a_microsecond_decision_clock_tie_instead_of_refusing(tmp_path, lead_us):
    """+1us / +2us decision lead: no raise, and every durable stamp is >= the decision clock."""
    _, _, portfolio, store = runtime(tmp_path)
    decision_at = NOW + timedelta(microseconds=lead_us)
    store.clock = lambda: NOW  # the store's physical clock has NOT advanced with the tick

    assert publish_at(store, portfolio, decision_at) is not None

    with read_only_exposure_connection(store.path) as c:
        row = c.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    # The ROW floors at the decision it records; it never predates its own evidence...
    assert row["written_at"] >= decision_at.timestamp()
    assert row["visible_at"] >= row["written_at"]
    # ...while the FENCE keeps the raw physical observation (not the floored event time).
    with read_only_exposure_connection(store.path) as c:
        fence = c.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='exposure_targets'").fetchone()
    assert fence[0] == NOW.timestamp()
    # The floored revision is readable at the decision coordinate that produced it.
    assert store.latest(decision_at=decision_at) is not None


def test_publication_still_fails_closed_when_the_clock_skew_exceeds_the_tiebreak(tmp_path):
    """A decision clock 5ms ahead of the store is a real clock fault, not a tie-breaker."""
    _, _, portfolio, store = runtime(tmp_path)
    store.clock = lambda: NOW
    with pytest.raises(ApprovalConflict, match="exposure publication clock precedes its evidence"):
        publish_at(store, portfolio, NOW + timedelta(milliseconds=5))


def test_a_legacy_parent_is_recorded_once_as_a_durable_disposition(tmp_path):
    """The pre-ledger parent leaves ONE durable ``legacy_unattributed`` row (U0-b item D).

    The hot-fixes keep a layer-less parent in the book (inventory-only) and skip its campaign plans
    before the joint allocation. This records WHY it carries no campaign, once, so "outside the
    campaign lane" is durable evidence the desk/ledger can read rather than a WARNING in a log that
    rotates. A receipt, not a migration: no root, budget, quantity or position identity is created
    or rewritten (04_scenario/plan.md DX04 — "미이관 legacy 행은 ``trade_campaign_id=None,
    provenance=legacy_unattributed``", retroactive grouping only against a proven relationship).
    The end-to-end wiring through a real manage tick is locked in
    ``tests/auto_trade/app/test_manage_campaign_execution.py``.
    """
    from auto_trade.storage.exposure_targets import record_legacy_parent
    path, _, portfolio, store = runtime(tmp_path)
    legacy = portfolio.positions[1]

    assert record_legacy_parent(path, position_id=legacy.position_id, symbol=legacy.symbol,
                                side=legacy.side.value, position_version=legacy.position_version,
                                as_of=NOW) is True

    recorded = store.legacy_parents()
    assert [row["parent_position_id"] for row in recorded] == [legacy.position_id]
    assert recorded[0]["provenance"] == "legacy_unattributed"
    assert recorded[0]["symbol"] == legacy.symbol
    assert recorded[0]["position_version"] == legacy.position_version

    # Idempotent: a later observation of the same parent adds no row and rewrites nothing.
    assert record_legacy_parent(path, position_id=legacy.position_id, symbol=legacy.symbol,
                                side=legacy.side.value, position_version=legacy.position_version,
                                as_of=NOW + timedelta(minutes=5)) is False
    assert store.legacy_parents() == recorded


def test_a_legacy_parents_working_order_still_counts_as_pending_exposure(tmp_path):
    """The residual is ACCUMULATED, not merely resolvable (astra REFUTE S1).

    ``test_legacy_parent_working_add_residual_is_kept_on_the_parent`` above proves
    ``_legacy_parent_of`` finds the owner; this one drives the real ``_owners`` and asserts the
    quantity actually lands on that owner's I — the behaviour whose absence understated exposure.
    """
    from auto_trade.storage.effect_store import position_identity
    from auto_trade.storage.exposure_targets import _owners
    path, _, portfolio, store = runtime(tmp_path)
    parent = position_identity("scenario-legacy", "leg1", "BTCUSDT", "long")
    book = {
        "portfolio_version": portfolio.version, "kill_epoch": 4, "kill_entries": (),
        "positions": [dict(position_id=parent, symbol="BTCUSDT", side="long",
                           quantity=.4, position_version=7)],
        "reservations": [],
        "orders": [dict(client_order_id="legacy-working", action="entry", symbol="BTCUSDT",
                        position_side="long", scenario_id="scenario-legacy", leg_id="leg1",
                        requested_quantity=.5, cumulative_filled_quantity=.1,
                        reservation_id="res-legacy")],
    }
    with connect(path) as c:
        owners = {o["parent_position_id"]: o for o in _owners(c, book)}

    assert owners[parent]["campaign_id"] is None  # pre-ledger: no campaign row exists for it
    assert owners[parent]["filled_quantity"] == pytest.approx(.4)
    assert owners[parent]["pending_increase_quantity"] == pytest.approx(.4)  # .5 requested - .1 filled
