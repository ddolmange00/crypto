"""Actual joint solve, physical owners and durable publication; temporary runtime only."""

import json
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.app.opportunity_gate import ManagementAllocationRequest, ManagementExposureBatch
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.storage.effect_store import position_identity
from auto_trade.storage.exposure_targets import ExposureTargetsStore, read_only_exposure_connection
from auto_trade.risk.engine import _source_digest
from auto_trade.risk.management import expected_manage_intent_payload_digest
from tests.auto_trade.app.test_opportunity_gate_exposure import management_fixture, gate_fixture
from tests.auto_trade.execution.test_models_approval import NOW


def pair_fixture(tmp_path, *, same_scenario=False, same_symbol=False):
    path, effect, portfolio, store, gate, intent, position, edge, feasibility = management_fixture(tmp_path)
    symbol = intent.symbol if same_scenario or same_symbol else "ETHUSDT"
    scenario = intent.scenario_id if same_scenario else "scenario-b"
    physical = position_identity(scenario, "leg-b", symbol, "long")
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET position_id=?,symbol=? WHERE position_id='parent-b'", (physical, symbol))
        c.execute("UPDATE inventory_layers_v1 SET parent_position_id=? WHERE parent_position_id='parent-b'", (physical,))
        c.execute("UPDATE trade_campaigns_v1 SET symbol=? WHERE trade_campaign_id='campaign-b'", (symbol,))
        if same_scenario:
            c.execute("UPDATE inventory_layers_v1 SET trade_campaign_id='campaign-a' WHERE layer_id='layer-b'")
    portfolio = replace(portfolio, positions=(portfolio.positions[0], replace(portfolio.positions[1],
        position_id=physical, symbol=symbol)), correlation_clusters={**portfolio.correlation_clusters, symbol: "btc-beta"},
        allowed_symbols=portfolio.allowed_symbols | {symbol})
    second = replace(intent, manage_intent_id="mngi-second", position_id=physical, scenario_id=scenario,
        symbol=symbol, leg_id="leg-b", decision_id="decision-second", idempotency_key="idem-second")
    second = replace(second, payload_digest=expected_manage_intent_payload_digest(second))
    requests = (ManagementAllocationRequest(intent, position, edge, feasibility),
        ManagementAllocationRequest(second, replace(position, position_id=physical, symbol=symbol),
            replace(edge, scenario_id=scenario), replace(feasibility, scenario_id=scenario)))
    return path, effect, portfolio, store, gate, requests


def trace(monkeypatch, owner, name):
    calls, original = [], getattr(owner, name)
    def traced(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append((args, kwargs, result))
        return result
    monkeypatch.setattr(owner, name, traced)
    return calls


def target_request(request, **changes):
    from auto_trade.app.opportunity_gate import ManagementTargetRequest
    from tests.auto_trade.storage.test_exposure_targets import desired_source
    source = desired_source(parent=request.position.position_id, symbol=request.position.symbol,
        version=request.position.position_version, quantity=request.position.open_quantity, episode=True, **changes)
    return ManagementTargetRequest(request.position, source.demand, source.decision)


def release_request(request, predecessor, **changes):
    from auto_trade.storage.exposure_targets import (ExposureReleaseRequest, exposure_decision_digest,
                                                   exposure_release_evidence_digest)
    from auto_trade.risk.models import ParentExposureRelease, ExposureDemandValidity
    from auto_trade.position.models import ManageDecision, Situation, ManageAction, Priority, ProposedGeometry, DownstreamRoute
    intent = request.intent
    source = ManageDecision(decision_id=intent.decision_id, position_id=intent.position_id,
        frame_id="new-market-frame", position_version=intent.position_version,
        situation=Situation.PLANNED_LADDER_READY, action=ManageAction.ADD_PARTIAL, priority=Priority.P5_PLANNED_ADD,
        evidence_refs=("market:new-actual-evidence", "declared-rung:"+intent.planned_add_leg_id), suppressed_situations=(),
        required_downstream_route=DownstreamRoute.RISK_INCREASE, proposed_geometry=ProposedGeometry(add_band=intent.add_band),
        policy_version="normal-policy")
    values = dict(request_id="release-"+intent.manage_intent_id, parent_position_id=intent.position_id,
        supersedes_request_id=predecessor, increase_intent_id=intent.manage_intent_id,
        increase_intent_payload_digest=intent.payload_digest, increase_parent_key=("position", intent.position_id),
        planned_leg_id=intent.planned_add_leg_id, source_kind="manage_decision", source_ref_id=intent.decision_id,
        source_digest=exposure_decision_digest(source), source_evidence_digest=exposure_release_evidence_digest(source),
        available_at=NOW, validity_kind=ExposureDemandValidity.EPISODE, episode_id="original-entry:new-rung")
    return ExposureReleaseRequest(release=ParentExposureRelease(**(values | changes)), increase_intent=intent, source=source)


@pytest.mark.parametrize("mode", ["selected", "withheld", "zero", "fulfilled", "expired"])
def test_conditional_release_preserves_full_D_and_same_solve_peer_conservation(tmp_path, monkeypatch, mode):
    from tests.auto_trade.storage.test_exposure_targets import seeded_management_pair
    from auto_trade.risk.models import ExposureDemandValidity, ExposureReleaseDisposition
    path, effect, portfolio, store, gate, requests, _ = seeded_management_pair(tmp_path)
    normal = target_request(requests[0], desired=requests[0].position.open_quantity * (.4 if mode != "fulfilled" else 1))
    if mode == "expired":
        normal = replace(normal, demand=replace(normal.demand, validity_kind=ExposureDemandValidity.WINDOW,
            episode_id=None, expires_at=NOW+timedelta(microseconds=1)))
    gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    now = NOW+timedelta(microseconds=1) if mode == "expired" else NOW
    store.clock = lambda: now
    release = release_request(requests[0], normal.demand.request_id)
    key = requests[0].intent.manage_intent_id
    if mode == "withheld":
        original = gate._arbiter.decide
        monkeypatch.setattr(gate._arbiter, "decide", lambda candidates, **kw:
            original(tuple(c for c in candidates if c.selection_key != key), **kw))
    if mode == "zero":
        original = gate._allocate
        def zero(*a, **kw):
            result = original(*a, **kw)
            weights = dict(result.weights) | {key:0.}
            return replace(result, weights=weights, allocated_r=sum(weights.values()))
        monkeypatch.setattr(gate, "_allocate", zero)
    solves = trace(monkeypatch, gate, "_allocate")
    initial_incumbents = gate._incumbent_opportunities(portfolio, ())
    result = gate.allocate_management_intents(requests, portfolio, now=now, release_requests=(release,))
    assert len(solves) == 1 and solves[0][1]["incumbents"] == initial_incumbents
    assert result.bindings[requests[1].intent.manage_intent_id].allocated_r > 0
    target = next(p for p in result.targets.parents if p.parent_position_id == normal.position.position_id)
    state = result.source_states[normal.position.position_id]
    assert state.retained_source.demand == normal.demand
    assert target.requested_notional_usdt == normal.demand.desired_quantity * target.valuation_price
    if mode in ("withheld", "zero"):
        assert state.head_request_id == normal.demand.request_id and state.release is None
        assert target.target_notional_usdt == normal.demand.desired_quantity * target.valuation_price
    else:
        assert state.head_request_id == release.release.request_id
        assert state.disposition is ExposureReleaseDisposition.UNKNOWN
        assert target.target_notional_usdt > requests[0].position.open_quantity * target.valuation_price
        assert gate.allocate_management_intents((), portfolio, now=now).source_states[normal.position.position_id].retained_source == state.retained_source
        hold = store.parent(decision_at=now, parent_position_id=normal.position.position_id)
        assert hold.target_notional_usdt is None  # missing outcome is not fresh HOLD permission
    for symbol in result.targets.symbols:
        assert symbol.target_long_notional_usdt == pytest.approx(sum(p.target_notional_usdt for p in result.targets.parents if p.symbol == symbol.symbol))
    effect.close()


def test_actual_gate_normal_target_and_other_parent_add_use_one_solve_and_keep_fixed_r(tmp_path, monkeypatch):
    path, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    normal = target_request(requests[0])
    solves, captures, publications = trace(monkeypatch, gate, "_allocate"), trace(monkeypatch, store, "capture_book"), trace(monkeypatch, store, "publish")
    original_incumbents = gate._incumbent_opportunities(portfolio, ())
    result = gate.allocate_management_intents((requests[1],), portfolio, now=NOW, target_requests=(normal,))
    assert len(solves) == len(captures) == len(publications) == 1
    assert solves[0][1]["incumbents"] == original_incumbents
    assert set(result.bindings) == {requests[1].intent.manage_intent_id}
    parent = next(p for p in result.targets.parents if p.parent_position_id == normal.position.position_id)
    assert parent.target_notional_usdt / parent.valuation_price == pytest.approx(.16)
    assert result.demand_sources[normal.position.position_id].demand == normal.demand
    assert store.latest(decision_at=result.decision_at) == result.targets
    with read_only_exposure_connection(path) as c:
        stored = json.loads(c.execute("SELECT payload_json FROM exposure_targets_v1").fetchone()[0])
        assert stored["desired_sources"][normal.position.position_id]["source"]["decision"]["decision_id"] == normal.decision.decision_id


def test_gate_empty_hold_reopen_and_partial_preserve_original_absolute_source(tmp_path):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    normal = target_request(requests[0])
    first = gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    # A new store object has no process-local demand memory.
    gate._exposure_targets_store = ExposureTargetsStore(store.path, clock=lambda:NOW)
    with sqlite3.connect(store.path) as c:
        c.execute("UPDATE shadow_account_positions SET quantity=.32,position_version=position_version+1 WHERE position_id=?",
                  (normal.position.position_id,))
    current = replace(portfolio, positions=(replace(portfolio.positions[0], quantity=.32,
        position_version=portfolio.positions[0].position_version+1), portfolio.positions[1]))
    second = gate.allocate_management_intents((), current, now=NOW)
    for result in (first, second):
        parent = next(p for p in result.targets.parents if p.parent_position_id == normal.position.position_id)
        assert parent.target_notional_usdt / parent.valuation_price == pytest.approx(.16)
        assert result.bindings == {} and result.demand_sources[normal.position.position_id].demand == normal.demand
    assert second.targets.parents[0].decision_revision == first.targets.parents[0].decision_revision+1


def test_gate_recovers_committed_source_before_new_basis_without_renewing_origin(tmp_path, monkeypatch):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    normal = target_request(requests[0])
    with monkeypatch.context() as patch:
        def fail_seal(_digest):
            raise OSError("fixture target publication interrupted")
        patch.setattr(store, "_seal", fail_seal)
        with pytest.raises(OSError, match="publication interrupted"):
            gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    with read_only_exposure_connection(store.path) as connection:
        original = dict(connection.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone())
    assert original["visible_at"] is None
    later = NOW + timedelta(seconds=2)
    gate._exposure_targets_store = ExposureTargetsStore(store.path, clock=lambda: later)
    result = gate.allocate_management_intents((), portfolio, now=later)
    assert result.demand_sources[normal.position.position_id].demand == normal.demand
    assert result.targets.parents[0].decision_revision == original["decision_revision"] + 1
    with read_only_exposure_connection(store.path) as connection:
        recovered = dict(connection.execute("SELECT * FROM exposure_targets_v1 WHERE decision_revision=?",
            (original["decision_revision"],)).fetchone())
    assert recovered == original | {"visible_at": later.timestamp()}


def test_gate_window_expiry_is_unknown_not_new_hold_and_never_revives_source(tmp_path):
    from auto_trade.risk.models import ExposureDemandValidity
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    normal = target_request(requests[0])
    normal = replace(normal, demand=replace(normal.demand, validity_kind=ExposureDemandValidity.WINDOW,
                                           expires_at=NOW+timedelta(seconds=1), episode_id=None))
    gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    store.clock = lambda:NOW+timedelta(seconds=1)
    result = gate.allocate_management_intents((), portfolio, now=NOW+timedelta(seconds=1))
    parent = next(p for p in result.targets.parents if p.parent_position_id == normal.position.position_id)
    assert parent.target_notional_usdt is None
    assert parent.requested_notional_usdt / parent.valuation_price == pytest.approx(.16)
    assert result.demand_sources[normal.position.position_id].demand == normal.demand


@pytest.mark.parametrize("kind", ["duplicate", "add_conflict", "I", "Q", "version", "clock", "geometry"])
def test_gate_rejects_target_source_splicing_before_publication(tmp_path, kind):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    normal = target_request(requests[0])
    additions = ()
    if kind == "I": normal = replace(normal, demand=replace(normal.demand, source_pending_increase_quantity=.1))
    if kind == "Q": normal = replace(normal, demand=replace(normal.demand, source_quantity=.3))
    if kind == "clock": normal = replace(normal, demand=replace(normal.demand, available_at=NOW+timedelta(seconds=1)))
    if kind == "version": normal = replace(normal, position=replace(normal.position, position_version=normal.position.position_version+1))
    if kind == "geometry": normal = replace(normal, position=replace(normal.position, current_stop=80))
    if kind == "add_conflict": additions = (requests[0],)
    with pytest.raises(ApprovalConflict):
        gate.allocate_management_intents(additions, portfolio, now=NOW,
            target_requests=(normal, normal) if kind == "duplicate" else (normal,))
    assert store.latest(decision_at=NOW) is None


def test_batch_one_solve_book_revision_and_exact_source_bindings(tmp_path, monkeypatch):
    path, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    solves = trace(monkeypatch, gate, "_allocate")
    captures = trace(monkeypatch, store, "capture_book")
    publications = trace(monkeypatch, store, "publish")
    arbitrations = trace(monkeypatch, gate._arbiter, "decide")
    result = gate.allocate_management_intents(requests, portfolio, now=NOW)
    assert isinstance(result, ManagementExposureBatch)
    assert len(solves) == len(captures) == len(publications) == len(arbitrations) == 1
    assert result.decision_at == NOW and result.targets is not None and not result.deferred
    allocation = solves[0][2]
    assert set(result.bindings) == {r.intent.manage_intent_id for r in requests}
    assert all(b.allocated_r > 0 for b in result.bindings.values())
    assert len({b.allocation_version for b in result.bindings.values()}) == 1
    with read_only_exposure_connection(path) as c:
        raw, = c.execute("SELECT * FROM exposure_targets_v1").fetchall()
    evidence = json.loads(raw["payload_json"])["allocation_evidence"]
    for request in requests:
        key = request.intent.manage_intent_id
        candidate = solves[0][0][0][key][0]
        assert candidate.selection_key == key
        assert candidate.edge is request.edge and candidate.feasibility is request.feasibility
        stamp = result.bindings[key]
        assert stamp.allocated_r == allocation.weight_for(key)
        assert stamp.allocation_version == allocation.allocation_version
        assert stamp.distribution_digest == allocation.distribution_digest
        parent = next(p for p in result.targets.parents if p.parent_position_id == request.position.position_id)
        assert parent.target_notional_usdt / parent.valuation_price == pytest.approx(
            request.position.open_quantity + stamp.allocated_r * portfolio.equity * gate._exposure_unit_r_fraction / 11)
        source, = evidence["source_inputs"][request.intent.symbol]
        assert source[:2] == [key, request.intent.payload_digest]
        assert source[7]["edge_digest"] == _source_digest(request.edge)
        assert source[7]["feasibility_digest"] == _source_digest(request.feasibility)
        assert source[7]["feasibility_as_of"] == request.feasibility.as_of.isoformat()
    assert ExposureTargetsStore(path, clock=lambda: NOW).latest(decision_at=NOW) == result.targets
    with pytest.raises(TypeError):
        result.bindings["fresh-arbitrary"] = next(iter(result.bindings.values()))


def test_singular_delegates_to_exact_batch_result_once(tmp_path, monkeypatch):
    _, _, portfolio, _, gate, intent, context, edge, feasibility = management_fixture(tmp_path)
    calls = trace(monkeypatch, gate, "allocate_management_intents")
    solves = trace(monkeypatch, gate, "_allocate")
    single = gate.allocate_management_intent(intent, context, edge, feasibility, portfolio, now=NOW)
    assert len(calls) == len(solves) == 1
    assert calls[0][0][0] == (ManagementAllocationRequest(intent, context, edge, feasibility),)
    assert single.binding is calls[0][2].bindings[intent.manage_intent_id]
    assert single.decision_at == calls[0][2].decision_at


@pytest.mark.parametrize("same_scenario", [False, True])
def test_competing_parents_do_not_share_scenario_selection_or_whole_batch_cap(tmp_path, same_scenario):
    path, _, portfolio, _, gate, requests = pair_fixture(tmp_path, same_scenario=same_scenario, same_symbol=True)
    result = gate.allocate_management_intents(tuple(reversed(requests)), portfolio, now=NOW)
    winners = [key for key, binding in result.bindings.items() if binding.allocated_r > 0]
    assert len(winners) == 1  # existing same-thesis/pool arbitration remains intact
    assert len(result.deferred) == 1
    with read_only_exposure_connection(path) as c:
        evidence = json.loads(c.execute("SELECT payload_json FROM exposure_targets_v1").fetchone()[0])["allocation_evidence"]
    winner = winners[0]
    assert result.bindings[winner].allocated_r == evidence["original_weights_r"][winner]
    assert sum(b.allocated_r for b in result.bindings.values()) == result.bindings[winner].allocated_r
    for request in requests:
        key = request.intent.manage_intent_id
        parent = next(p for p in result.targets.parents if p.parent_position_id == request.position.position_id)
        if key != winner:
            assert result.bindings[key].allocated_r == 0
            assert parent.target_notional_usdt == 40


@pytest.mark.parametrize("duplicate", ["request", "parent"])
def test_duplicate_request_or_parent_rejected_before_solve(tmp_path, monkeypatch, duplicate):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    second = requests[1]
    if duplicate == "request":
        changed = replace(second.intent, manage_intent_id=requests[0].intent.manage_intent_id)
        changed = replace(changed, payload_digest=expected_manage_intent_payload_digest(changed))
        second = replace(second, intent=changed)
    else:
        changed = replace(requests[0].intent, manage_intent_id=second.intent.manage_intent_id)
        changed = replace(changed, payload_digest=expected_manage_intent_payload_digest(changed))
        second = replace(requests[0], intent=changed)
    solves = trace(monkeypatch, gate, "_allocate")
    with pytest.raises(ApprovalConflict, match="duplicate"):
        gate.allocate_management_intents((requests[0], second), portfolio, now=NOW)
    assert not solves and store.latest(decision_at=NOW) is None


@pytest.mark.parametrize("fault", ["quantity", "version", "stop", "leverage", "digest", "band", "edge_identity",
                                  "future_edge", "future_feasibility", "expired_edge", "expired_intent", "expired_feasibility"])
def test_exact_geometry_and_knowledge_mismatch_rejects_entire_batch(tmp_path, fault):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    r = requests[1]
    if fault in ("quantity", "version", "stop", "leverage"):
        changes = {"quantity": {"open_quantity": .5}, "version": {"position_version": 8},
                   "stop": {"current_stop": 91}, "leverage": {"leverage": 3}}
        r = replace(r, position=replace(r.position, **changes[fault]))
    elif fault == "digest":
        r = replace(r, intent=replace(r.intent, payload_digest="corrupt"))
    elif fault == "band":
        changed = replace(r.intent, add_band=(89, 101))
        r = replace(r, intent=replace(changed, payload_digest=expected_manage_intent_payload_digest(changed)))
    elif fault == "edge_identity":
        r = replace(r, edge=replace(r.edge, scenario_id="not-this-parent"))
    elif fault == "future_edge":
        r = replace(r, edge=replace(r.edge, calibrated_at=NOW + timedelta(seconds=1)))
    elif fault == "future_feasibility":
        r = replace(r, feasibility=replace(r.feasibility, as_of=NOW + timedelta(seconds=1)))
    elif fault == "expired_edge":
        r = replace(r, edge=replace(r.edge, expires_at=NOW))
    elif fault == "expired_feasibility":
        r = replace(r, feasibility=replace(r.feasibility, as_of=NOW - timedelta(seconds=1), expires_at=NOW))
    else:
        changed = replace(r.intent, expires_at=NOW)
        r = replace(r, intent=replace(changed, payload_digest=expected_manage_intent_payload_digest(changed)))
    with pytest.raises(ApprovalConflict):
        gate.allocate_management_intents((requests[0], r), portfolio, now=NOW)
    assert store.latest(decision_at=NOW) is None


def test_empty_batch_projects_incumbent_hold_from_new_solve_and_new_revision(tmp_path, monkeypatch):
    path, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    first = gate.allocate_management_intents(requests, portfolio, now=NOW)
    solves = trace(monkeypatch, gate, "_allocate")
    second = gate.allocate_management_intents((), portfolio, now=NOW)
    assert len(solves) == 1 and solves[0][0][0] == {} and solves[0][1]["incumbents"]
    assert not second.bindings and not second.deferred and second.targets is not None
    assert all(p.target_notional_usdt == 40 for p in second.targets.parents)
    assert second.targets.parents[0].decision_revision == first.targets.parents[0].decision_revision + 1
    with read_only_exposure_connection(path) as c:
        versions = c.execute("SELECT allocation_version FROM exposure_targets_v1 ORDER BY decision_revision").fetchall()
    assert versions[1][0] == solves[0][2].allocation_version
    assert versions[1][0] != versions[0][0]
    assert store.latest(decision_at=NOW) == second.targets


def test_truly_empty_batch_is_noop_with_no_fake_binding(tmp_path, monkeypatch):
    path, _, portfolio, store, gate = gate_fixture(tmp_path)
    solves = trace(monkeypatch, gate, "_allocate")
    result = gate.allocate_management_intents((), portfolio, now=NOW)
    assert len(solves) == 1
    assert result.targets is None and not result.bindings and not result.deferred
    assert store.latest(decision_at=NOW) is None
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT COUNT(*) FROM exposure_targets_v1").fetchone()[0] == 0


def test_batch_uses_post_get_cutoff_and_does_not_publish_expired_request(tmp_path, monkeypatch):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    actual, quotes = [NOW], []
    store.clock = lambda: actual[0]
    original = gate._book_source.book_ticker
    def quote(symbol):
        quotes.append(symbol)
        actual[0] += timedelta(seconds=1)
        return original(symbol)
    gate._book_source.book_ticker = quote
    captures = trace(monkeypatch, store, "capture_book")
    result = gate.allocate_management_intents(requests, portfolio, now=NOW)
    assert len(captures) == 1 and captures[0][1]["as_of"] == result.decision_at
    assert sorted(quotes) == ["BTCUSDT", "ETHUSDT"]
    assert result.decision_at == NOW + timedelta(seconds=2)
    assert {p.as_of for p in result.targets.parents} == {result.decision_at}
    assert store.latest(decision_at=result.decision_at - timedelta(microseconds=1)) is None
    actual[0] = NOW + timedelta(seconds=29)
    with pytest.raises(ApprovalConflict, match="expired"):
        gate.allocate_management_intents(requests, portfolio, now=actual[0])
    assert store.latest(decision_at=actual[0]) == result.targets


def test_batch_rejects_actual_clock_regression_and_future_requested_cutoff(tmp_path):
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    with pytest.raises(ApprovalConflict, match="ahead of actual"):
        gate.allocate_management_intents(requests, portfolio, now=NOW + timedelta(seconds=1))
    with pytest.raises(ApprovalConflict, match="timezone-aware"):
        gate.allocate_management_intents(requests, portfolio, now=NOW.replace(tzinfo=None))
    assert store.latest(decision_at=NOW) is None


def test_batch_cas_rejects_parent_change_after_solve_before_publication(tmp_path, monkeypatch):
    path, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    original = gate._allocate
    def solve(*args, **kwargs):
        allocation = original(*args, **kwargs)
        with sqlite3.connect(path) as c:
            c.execute("UPDATE shadow_account_positions SET quantity=quantity+.1,position_version=8 WHERE position_id=?",
                      (requests[1].position.position_id,))
        return allocation
    monkeypatch.setattr(gate, "_allocate", solve)
    with pytest.raises(ApprovalConflict, match="CAS failed"):
        gate.allocate_management_intents(requests, portfolio, now=NOW)
    assert store.latest(decision_at=NOW) is None


def test_empty_batch_with_real_pending_partial_cancel_conserves_actual_hold(tmp_path):
    from types import SimpleNamespace
    from auto_trade.app.opportunity_gate import ArbiterOpportunityGate
    from auto_trade.execution.lifecycle import ExecutionStatus
    from auto_trade.storage.kill import KillPolicyTuning
    from auto_trade.risk.models import RiskLimits
    from auto_trade.risk.portfolio_reducer import SqlitePortfolioSnapshotStore
    from tests.auto_trade.storage.test_exposure_targets import working_target, own_fill
    from tests.auto_trade.risk.test_portfolio_reducer import MutableMarkReader

    path, effect, order, lease, _ = working_target(tmp_path)
    store = ExposureTargetsStore(path, clock=lambda: NOW)
    reducer = SqlitePortfolioSnapshotStore(path, mark_reader=MutableMarkReader(order.symbol, order.reference_price),
        reservation_reader=SimpleNamespace(current=lambda now: effect.read_active_reservations()),
        authority_store=effect.authority_store(), claim_counter=effect, allowed_symbols=frozenset({order.symbol}),
        correlation_clusters={order.symbol: "btc-beta"}, kill_tuning=KillPolicyTuning(window_minutes=10, count=5))
    gate = ArbiterOpportunityGate(book_source=SimpleNamespace(book_ticker=lambda symbol: SimpleNamespace(
        bid_price=order.reference_price, ask_price=order.reference_price)), portfolio_port=None,
        calibration_store=None, limits=RiskLimits(), depth_limit=100, feasibility_ttl=timedelta(seconds=30),
        ready_intent_reader=lambda: (), market_view_reader=None, exposure_targets_store=store,
        exposure_policy_version="batch-real-pending")
    def hold_quantity():
        batch = gate.allocate_management_intents((), reducer.current(NOW), now=NOW)
        parent, = batch.targets.parents
        assert batch.bindings == {}
        return parent.target_notional_usdt / parent.valuation_price
    try:
        assert hold_quantity() == pytest.approx(order.quantity)
        event = own_fill(effect, order, lease)
        effect.record_execution(event, lease)  # receipt retry cannot double Q
        assert hold_quantity() == pytest.approx(order.quantity)
        with sqlite3.connect(path) as c:
            c.execute("UPDATE risk_reservations SET state='release_pending' WHERE reservation_id=?", (order.reservation_id,))
        assert hold_quantity() == pytest.approx(order.quantity)  # cancellation request retains I
        own_fill(effect, order, lease, fraction=.5, sequence=2, status=ExecutionStatus.CANCELED)
        assert hold_quantity() == pytest.approx(order.quantity / 2)
    finally:
        reducer.close()


def test_two_requests_feed_exact_risk_bindings_and_sequential_parent_claims(tmp_path):
    from auto_trade.execution.models import build_add_approved_order
    from auto_trade.storage.exposure_targets import bind_order_target
    from auto_trade.risk.management import evaluate_management_intent
    from tests.auto_trade.storage.test_exposure_targets import connect
    from tests.auto_trade.risk.test_management_intent import _bracket

    path, _, portfolio, _, gate, requests = pair_fixture(tmp_path)
    result = gate.allocate_management_intents(requests, portfolio, now=NOW)
    orders = []
    for request in requests:
        binding = result.bindings[request.intent.manage_intent_id]
        decision = evaluate_management_intent(request.intent, request.position, request.edge, request.feasibility,
            portfolio, _bracket(symbol=request.intent.symbol), gate._limits, result.decision_at, allocation_binding=binding)
        assert decision.allowed, decision.reasons
        orders.append(build_add_approved_order(approval=decision.approval, decision_id=request.intent.decision_id,
            scenario_id=request.intent.scenario_id, cell_key=request.intent.cell_key,
            client_order_id="batch-" + request.intent.manage_intent_id, quantity=decision.approval.quantity))
    for order in orders:
        with connect(path) as c:
            parent = bind_order_target(c, order, decision_at=result.decision_at)
            assert parent.parent_position_id == position_identity(order.scenario_id, order.leg_id, order.symbol, order.side.value)
    with read_only_exposure_connection(path) as c:
        assert c.execute("SELECT COUNT(*) FROM exposure_targets_v1").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM exposure_order_bindings_v1").fetchone()[0] == 2


def test_request_cap_bounds_original_intent_in_same_solve_without_refreshing_it(tmp_path, monkeypatch):
    _, _, portfolio, _, gate, requests = pair_fixture(tmp_path)
    original = requests[0].intent
    cap = .12
    bounded = replace(requests[0], requested_quantity_cap=cap)
    solves = trace(monkeypatch, gate, "_allocate")
    result = gate.allocate_management_intents((bounded, requests[1]), portfolio, now=NOW)
    assert len(solves) == 1
    parent = next(p for p in result.targets.parents if p.parent_position_id == original.position_id)
    delta = parent.target_notional_usdt / parent.valuation_price - bounded.position.open_quantity
    assert 0 < delta <= cap + 1e-12
    assert result.bindings[original.manage_intent_id].allocated_r > 0
    assert bounded.intent is original and bounded.intent == requests[0].intent
    assert bounded.intent.created_at == original.created_at and bounded.intent.expires_at == original.expires_at
    candidate = solves[0][0][0][original.manage_intent_id][0]
    assert candidate.provisional_risk_cash <= cap * 11


@pytest.mark.parametrize("cap", [0, -1, True, float("nan"), float("inf")])
def test_invalid_original_quantity_cap_cannot_enter_management_allocation(tmp_path, cap):
    _, _, _, _, _, requests = pair_fixture(tmp_path)
    with pytest.raises(ValueError, match="quantity cap"):
        replace(requests[0], requested_quantity_cap=cap)


def test_zero_weight_request_cannot_occupy_the_selected_peers_arbiter_slot(tmp_path):
    from types import SimpleNamespace
    from tests.auto_trade.risk.test_exposure_target import allocation
    _, _, portfolio, _, gate, requests = pair_fixture(tmp_path, same_scenario=True)
    first, second = [r.intent.manage_intent_id for r in requests]
    gate._allocation_policy = SimpleNamespace(allocate=lambda *args, **kw: allocation({first: 0.0, second: .1}))
    result = gate.allocate_management_intents(requests, portfolio, now=NOW)
    assert result.bindings[first].allocated_r == 0
    assert result.bindings[second].allocated_r == .1
    assert set(result.deferred) == {first}


@pytest.mark.parametrize("withholding", ["arbiter", "zero_weight"])
@pytest.mark.parametrize("expired", [False, True])
def test_withheld_increase_retains_its_source_without_blocking_selected_peer(
    tmp_path, monkeypatch, withholding, expired,
):
    from auto_trade.risk.models import ExposureDemandValidity
    path, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    normal = target_request(requests[0])
    if expired:
        normal = replace(normal, demand=replace(normal.demand, validity_kind=ExposureDemandValidity.WINDOW,
            episode_id=None, expires_at=NOW + timedelta(seconds=1)))
    original = gate.allocate_management_intents((), portfolio, now=NOW, target_requests=(normal,))
    first, second = (r.intent.manage_intent_id for r in requests)
    now = NOW + timedelta(seconds=1) if expired else NOW
    store.clock = lambda: now
    if withholding == "arbiter":
        arbitrate = gate._arbiter.decide
        def withhold(*args, **kwargs):
            result = arbitrate(*args, **kwargs)
            assert first in result.selected_keys and second in result.selected_keys
            return replace(result, selected_keys=(second,),
                selected_scenario_ids=(requests[1].intent.scenario_id,),
                deferred_scenario_ids=(requests[0].intent.scenario_id,), reason="fixture:withheld-first")
        monkeypatch.setattr(gate._arbiter, "decide", withhold)
    else:
        allocate = gate._allocate
        def zero(*args, **kwargs):
            result = allocate(*args, **kwargs)
            assert result.weight_for(second) > 0
            weights = dict(result.weights) | {first: 0.0}
            return replace(result, weights=weights, allocated_r=sum(weights.values()))
        monkeypatch.setattr(gate, "_allocate", zero)
    solves = trace(monkeypatch, gate, "_allocate")
    publishes = trace(monkeypatch, store, "publish")
    result = gate.allocate_management_intents(requests, portfolio, now=now)
    assert len(solves) == len(publishes) == 1
    assert result.bindings[first].allocated_r == 0 and first in result.deferred
    assert result.bindings[second].allocated_r == solves[0][2].weight_for(second) > 0
    assert result.bindings[second].allocation_version == solves[0][2].allocation_version
    assert result.demand_sources[normal.position.position_id] == original.demand_sources[normal.position.position_id]
    parent = next(p for p in result.targets.parents if p.parent_position_id == normal.position.position_id)
    assert parent.target_notional_usdt == (None if expired else normal.demand.desired_quantity * parent.valuation_price)
    with read_only_exposure_connection(path) as connection:
        row = connection.execute(
            "SELECT payload_json,intent_bindings_json FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
        payload, bindings = json.loads(row[0]), json.loads(row[1])
    assert first not in bindings and second in bindings
    assert payload["desired_sources"][normal.position.position_id]["source"]["demand"]["request_id"] == normal.demand.request_id


def test_same_scenario_later_parent_wins_after_first_cannot_fit_actual_heat(tmp_path):
    path, _, portfolio, _, gate, requests = pair_fixture(tmp_path, same_scenario=True)
    gate._limits = replace(gate._limits, max_portfolio_heat_fraction=.005, max_trade_risk_fraction=.005,
        style_base_r={style: min(value, .005) for style, value in gate._limits.style_base_r.items()})
    changed = replace(requests[1].intent, max_add_quantity=.1)
    changed = replace(changed, payload_digest=expected_manage_intent_payload_digest(changed))
    requests = (requests[0], replace(requests[1], intent=changed))
    result = gate.allocate_management_intents(requests, portfolio, now=NOW)
    first, second = [r.intent.manage_intent_id for r in requests]
    with read_only_exposure_connection(path) as c:
        evidence = json.loads(c.execute("SELECT payload_json FROM exposure_targets_v1").fetchone()[0])["allocation_evidence"]
    assert evidence["original_weights_r"][first] > 0  # both reached arbitration, real shared solver
    assert result.bindings[first].allocated_r == 0 and first in result.deferred
    assert result.bindings[second].allocated_r == evidence["original_weights_r"][second] > 0
    parent = next(p for p in result.targets.parents if p.parent_position_id == requests[0].position.position_id)
    assert parent.target_notional_usdt == 40


@pytest.mark.parametrize("window", ["normal", "stress"])
def test_future_covariance_window_rejected_before_solve_even_if_other_window_wins(tmp_path, monkeypatch, window):
    from auto_trade.risk.joint_allocation import absent_windows
    _, _, portfolio, store, gate, requests = pair_fixture(tmp_path)
    windows = absent_windows("fixture")
    future = replace(getattr(windows, window), window_end=NOW + timedelta(seconds=1))
    monkeypatch.setattr(gate, "_resolve_covariance", lambda now: replace(windows, **{window: future}))
    solves = trace(monkeypatch, gate, "_allocate")
    with pytest.raises(ApprovalConflict, match="covariance is from the future"):
        gate.allocate_management_intents(requests, portfolio, now=NOW)
    assert not solves and store.latest(decision_at=NOW) is None
