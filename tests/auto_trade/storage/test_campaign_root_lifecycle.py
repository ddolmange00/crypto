"""Trading root provenance across real approval, cancellation and scenario cleanup."""
import json
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import build_approved_order, OrderAction, OrderKind
from auto_trade.storage.effect_store import SqliteEffectStore, ReservationCapExceeded
from auto_trade.storage.kill import AuthorityVersionStore
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.storage.trade_campaign_ledger import (
    CampaignIdentityUnavailable, resolve_campaign_identity, read_campaign_capacity,
)
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.joint_allocation import campaign_remaining_risk_cash
from auto_trade.risk.models import RiskLimits
from auto_trade.execution_costs import RoundTripCostRates
from auto_trade.setup.models import TradeCampaignSpec
from tests.auto_trade.entry.test_models_idempotency import _scenario, _evidence, _cell_key
from tests.auto_trade.execution.test_models_approval import NOW, _order
from tests.auto_trade.storage.test_effect_store import _ready_authority
from tests.auto_trade.risk import test_engine as risk

COST = dict(campaign_cost_rates=RoundTripCostRates(0, 0), campaign_unpaid_entry_book_quote=0)


def prepared(tmp_path):
    clock = [NOW]
    path = tmp_path / "runtime.sqlite3"
    scenarios = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    candidate = replace(_scenario(), closed_setup_source_digest="window-1", closed_setup_at=_scenario().created_at)
    scenarios.write_candidate(candidate)
    effects = SqliteEffectStore(path, knowledge_clock=lambda: clock[0])
    order, decision = _order()
    effects.prepare(order, decision.reservation, **COST)
    _ready_authority(effects, order)
    return clock, scenarios, effects, candidate, order, decision


def query(effects, candidate, now):
    with sqlite3.connect(effects._path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        identity = resolve_campaign_identity(connection, scenario_id=candidate.scenario_id,
            symbol=candidate.symbol, side=candidate.side, as_of=now)
        capacity = read_campaign_capacity(connection, scenario_id=candidate.scenario_id,
            symbol=candidate.symbol, side=candidate.side, as_of=now, portfolio_version=9,
            rates=RoundTripCostRates(0, 0))
        return identity, capacity


def refreshed(candidate, *, at, source="window-2", **changes):
    return replace(candidate, scenario_id="scenario-next", input_digest="next-geometry",
        created_at=at, expires_at=at + timedelta(hours=1),
        legs=(replace(candidate.legs[0], band=replace(candidate.legs[0].band, high=101.1)),),
        thesis_plan=replace(candidate.thesis_plan, thesis_id="thesis-next"),
        closed_setup_source_digest=source, closed_setup_at=at if source is not None else None, **changes)


def terminate(clock, scenarios, effects, candidate, order):
    clock[0] = NOW + timedelta(seconds=2)
    current = scenarios.read_leg(candidate.scenario_id, candidate.legs[0].leg_id).runtime
    event = EntryEvent("invalidate", candidate.scenario_id, current.leg_id,
                       EntryEventType.INVALIDATED, current.revision + 1, clock[0])
    assert scenarios.apply_leg_event(candidate.scenario_id, current.leg_id,
        reduce_leg(current, event), expected_revision=current.revision)
    lease = SqliteOwnershipStore(effects._path).acquire("effect-outbox", "root-test", NOW, timedelta(minutes=10))
    assert effects.resume_entry_or_abandon(order.client_order_id, clock[0], lease,
        forced_reason="scenario_invalidated") == "scenario_invalidated"


def test_pending_approval_refresh_keeps_original_root_and_budget(tmp_path):
    clock, scenarios, effects, candidate, order, decision = prepared(tmp_path)
    initial, capacity = query(effects, candidate, NOW)
    clock[0] = NOW + timedelta(seconds=1)
    revised = refreshed(candidate, at=clock[0])
    scenarios.write_candidate(revised)
    again, current = query(effects, revised, clock[0])
    assert again.campaign_id == initial.campaign_id
    assert again.thesis_root_id == candidate.thesis_plan.thesis_id
    assert again.source_thesis_id == revised.thesis_plan.thesis_id
    assert current.availability == "known"
    assert current.initial_risk_budget_cash == capacity.initial_risk_budget_cash
    assert current.pending_risk_cash == pytest.approx(decision.reservation.risk_cash)
    assert current.source_scenario_id == revised.scenario_id
    assert current.source_thesis_id == revised.thesis_plan.thesis_id
    assert again.predecessor_id is None
    scenarios.close()
    effects.close()
    reopened = SqliteEffectStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: clock[0])
    assert query(reopened, revised, clock[0]) == (again, current)


@pytest.mark.parametrize("source", ["window-1", None])
def test_terminal_or_restart_alone_cannot_replenish_budget(tmp_path, source):
    clock, scenarios, effects, candidate, order, _ = prepared(tmp_path)
    original, _ = query(effects, candidate, NOW)
    terminate(clock, scenarios, effects, candidate, order)
    clock[0] = NOW + timedelta(minutes=1)
    revised = refreshed(candidate, at=clock[0], source=source)
    if source is None:
        revised = replace(revised, closed_setup_at=None)
    scenarios.write_candidate(revised)
    resolved, capacity = query(effects, revised, clock[0])
    assert resolved.campaign_id == original.campaign_id
    assert capacity.availability == "known" and capacity.pending_risk_cash == 0
    assert scenarios.read_leg(candidate.scenario_id, candidate.legs[0].leg_id) is None


def test_fresh_closed_setup_after_durable_terminal_gets_new_root_with_proof(tmp_path):
    clock, scenarios, effects, candidate, order, _ = prepared(tmp_path)
    original, _ = query(effects, candidate, NOW)
    terminate(clock, scenarios, effects, candidate, order)
    clock[0] = NOW + timedelta(minutes=1)
    revised = refreshed(candidate, at=clock[0])
    scenarios.write_candidate(revised)
    identity, capacity = query(effects, revised, clock[0])
    assert identity.campaign_id != original.campaign_id
    assert identity.predecessor_id == original.campaign_id
    assert json.loads(identity.succession_proof_json)["new_source"] == "window-2"
    assert capacity.availability == "new" and capacity.initial_risk_budget_cash is None
    # Use the existing 05→06→07 constructors, with no replacement order/intent IDs.
    intent = build_entry_intent(revised, revised.legs[0], replace(_evidence(), observed_at=clock[0]),
                               decision_id="new-root-entry", cell_key=_cell_key())
    portfolio = replace(risk._portfolio(as_of=clock[0]), version=9, kill_epoch=5, health_version="health-v2")
    decision = evaluate_entry_intent(intent, risk._edge(scenario_id=revised.scenario_id),
        risk._feasibility(scenario_id=revised.scenario_id, as_of=clock[0], expires_at=clock[0]+timedelta(seconds=30)),
        portfolio, risk._bracket(), RiskLimits(), clock[0], campaign_capacity=capacity)
    assert decision.allowed, decision.reasons
    next_order = build_approved_order(intent=intent, approval=decision.approval,
        action=OrderAction.ENTRY, order_kind=OrderKind.MARKET, client_order_id="next-root-order",
        quantity=decision.approval.quantity)
    effects.prepare(next_order, decision.reservation, **COST)
    with sqlite3.connect(effects._path) as connection:
        proof = connection.execute("SELECT predecessor_id,successor_id,visible_at FROM campaign_root_successions_v1").fetchall()
        assert proof == [(original.campaign_id, identity.campaign_id, clock[0].timestamp())]
    effects.prepare(next_order, decision.reservation, **COST)
    assert len(effects.read_trade_campaigns(as_of=clock[0])) == 2


def test_unsealed_archive_cannot_prove_a_new_root_and_recovery_is_not_backdated(tmp_path, monkeypatch):
    clock, scenarios, effects, candidate, order, _ = prepared(tmp_path)
    original, _ = query(effects, candidate, NOW)
    terminate(clock, scenarios, effects, candidate, order)
    clock[0] = NOW + timedelta(minutes=1)
    revised = refreshed(candidate, at=clock[0])
    monkeypatch.setattr(scenarios, "_seal_campaign_archives", lambda: (_ for _ in ()).throw(RuntimeError("crash")))
    scenarios.write_candidate(revised)
    with pytest.raises(CampaignIdentityUnavailable, match="receipt is unavailable"):
        query(effects, revised, clock[0])
    scenarios.close()
    clock[0] += timedelta(seconds=1)
    SqliteScenarioStore(effects._path, knowledge_clock=lambda: clock[0]).close()
    assert query(effects, revised, clock[0])[0].predecessor_id == original.campaign_id
    with pytest.raises(CampaignIdentityUnavailable, match="receipt is unavailable"):
        query(effects, revised, clock[0]-timedelta(seconds=1))


def test_distinct_owner_cannot_inherit_another_strategy_campaign(tmp_path):
    clock, scenarios, effects, candidate, _, _ = prepared(tmp_path)
    first, _ = query(effects, candidate, NOW)
    revised = refreshed(candidate, at=NOW, strategy_id="different_strategy")
    scenarios.write_candidate(revised)
    other, capacity = query(effects, revised, NOW)
    assert other.campaign_id != first.campaign_id and other.predecessor_id is None
    assert capacity.availability == "new"


def test_explicit_spec_cannot_replace_the_real_candidate_root(tmp_path):
    clock, scenarios, effects, candidate, order, decision = prepared(tmp_path)
    counterfeit = TradeCampaignSpec("replacement-campaign", candidate.symbol, "replacement-root",
        NOW, decision.reservation.group_risk_cap_cash, order.policy_version, None)
    with pytest.raises(ApprovalConflict, match="cannot replace the declared root"):
        effects.prepare(order, decision.reservation, campaign_spec=counterfeit, **COST)
    assert len(effects.read_trade_campaigns(as_of=NOW)) == 1


def _database_dump(path):
    with sqlite3.connect(path) as connection:
        return tuple(connection.iterdump())


def _public_capacity(effects, candidate, at):
    with sqlite3.connect(effects._path) as connection:
        connection.row_factory = sqlite3.Row
        version = AuthorityVersionStore.read_from_connection(connection).portfolio_version
    return effects.read_campaign_risk_capacity(
        scenario_id=candidate.scenario_id, symbol=candidate.symbol, side=candidate.side,
        as_of=at, portfolio_version=version, rates=COST["campaign_cost_rates"],
    )


def test_backdated_candidate_requires_its_physical_receipt_after_reopen(tmp_path):
    clock, scenarios, effects, candidate, _, _ = prepared(tmp_path)
    # Distinct owner exercises the new-root grant, without inheriting an old alias.
    revised = refreshed(candidate, at=NOW, strategy_id="late-receipt-owner")
    clock[0] = NOW + timedelta(seconds=20)
    scenarios.write_candidate(revised)
    cutoff = NOW + timedelta(seconds=5)
    with pytest.raises(CampaignIdentityUnavailable, match="receipt is unavailable"):
        query(effects, revised, cutoff)
    assert _public_capacity(effects, revised, cutoff).availability == "unavailable"
    assert _public_capacity(effects, revised, clock[0]).availability == "new"
    scenarios.close()
    effects.close()
    scenarios = SqliteScenarioStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: clock[0])
    effects = SqliteEffectStore(tmp_path / "runtime.sqlite3", knowledge_clock=lambda: clock[0])
    assert _public_capacity(effects, revised, cutoff).availability == "unavailable"
    scenarios.close()
    effects.close()


@pytest.mark.parametrize("origin_receipt_retained", [True, False])
def test_alias_absence_cannot_reset_legacy_budget_or_unknown_owner(tmp_path, origin_receipt_retained):
    clock, scenarios, effects, candidate, order, _ = prepared(tmp_path)
    original, initial = query(effects, candidate, NOW)
    terminate(clock, scenarios, effects, candidate, order)
    # Migration fixture: preserve the actual approval/root/cash, remove metadata
    # absent from the old schema. No archived source ZIP or historical code needed.
    with sqlite3.connect(effects._path) as connection:
        connection.execute("DELETE FROM campaign_scenario_aliases_v1 WHERE scenario_id=?", (candidate.scenario_id,))
        if not origin_receipt_retained:
            connection.execute("DELETE FROM scenario_candidate_receipts_v1 WHERE scenario_id=?", (candidate.scenario_id,))
    clock[0] = NOW + timedelta(minutes=1)
    revised = refreshed(candidate, at=clock[0], source="window-1")
    scenarios.write_candidate(revised)
    assert scenarios.read_leg(candidate.scenario_id, candidate.legs[0].leg_id) is None
    before = _database_dump(effects._path)
    capacity = _public_capacity(effects, revised, clock[0])
    remaining = campaign_remaining_risk_cash(
        capacity, current_group_budget_cash=2 * initial.initial_risk_budget_cash,
    )
    if origin_receipt_retained:
        assert capacity.availability == "known"
        assert capacity.thesis_root_id == original.thesis_root_id
        assert capacity.initial_risk_budget_cash == initial.initial_risk_budget_cash
        assert remaining == initial.initial_risk_budget_cash
    else:
        assert capacity.availability == "unavailable"
        assert remaining is None
        with pytest.raises(CampaignIdentityUnavailable, match="owner is unproven"):
            query(effects, revised, clock[0])
    assert _database_dump(effects._path) == before
    scenarios.close()
    effects.close()


@pytest.mark.parametrize("setup_second,is_successor", [(3, False), (4, False), (5, True)])
def test_new_setup_must_follow_durable_order_and_reservation_completion(tmp_path, setup_second, is_successor):
    clock, scenarios, effects, candidate, order, _ = prepared(tmp_path)
    original, _ = query(effects, candidate, NOW)
    clock[0] = NOW + timedelta(seconds=2)
    current = scenarios.read_leg(candidate.scenario_id, candidate.legs[0].leg_id).runtime
    event = EntryEvent("early-invalidation", candidate.scenario_id, current.leg_id,
        EntryEventType.INVALIDATED, current.revision + 1, clock[0])
    assert scenarios.apply_leg_event(candidate.scenario_id, current.leg_id,
        reduce_leg(current, event), expected_revision=current.revision)
    clock[0] = NOW + timedelta(seconds=4)
    lease = SqliteOwnershipStore(effects._path).acquire("effect-outbox", "root-test", NOW, timedelta(minutes=10))
    assert effects.resume_entry_or_abandon(order.client_order_id, clock[0], lease,
        forced_reason="scenario_invalidated") == "scenario_invalidated"
    resolved_at = clock[0]
    clock[0] = NOW + timedelta(seconds=6)
    revised = replace(refreshed(candidate, at=clock[0]), closed_setup_at=NOW+timedelta(seconds=setup_second))
    scenarios.write_candidate(revised)
    identity, capacity = query(effects, revised, clock[0])
    public = _public_capacity(effects, revised, clock[0])
    if is_successor:
        assert identity.predecessor_id == original.campaign_id
        assert capacity.availability == public.availability == "new"
        proof = json.loads(identity.succession_proof_json)
        assert proof["closed_at"] == resolved_at.timestamp()
        assert {fact[1] for fact in proof["terminal_facts"]} >= {"effect", "reservation"}
        assert all(fact[-1] is not None for fact in proof["terminal_facts"])
    else:
        assert identity.campaign_id == original.campaign_id
        assert identity.predecessor_id is None
        assert capacity.availability == public.availability == "known"
    scenarios.close()
    effects.close()


def test_candidate_retry_and_capacity_read_do_not_resample_or_mutate(tmp_path, monkeypatch):
    _, scenarios, effects, candidate, _, _ = prepared(tmp_path)
    before = _database_dump(effects._path)
    def unexpected_clock():
        pytest.fail("exact retry/read sampled a physical clock")
    monkeypatch.setattr(scenarios, "_knowledge_clock", unexpected_clock)
    monkeypatch.setattr(effects, "_knowledge_clock", unexpected_clock)
    assert scenarios.write_candidate(candidate) == "replay_noop"
    assert _public_capacity(effects, candidate, NOW).availability == "known"
    with sqlite3.connect(effects._path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        assert read_campaign_capacity(connection, scenario_id=candidate.scenario_id,
            symbol=candidate.symbol, side=candidate.side, as_of=NOW, portfolio_version=9,
            rates=COST["campaign_cost_rates"]).availability == "known"
    assert _database_dump(effects._path) == before
    scenarios.close()
    effects.close()


@pytest.mark.parametrize("failing_table", ["scenario_candidate_receipts_v1", "scenario_legs"])
def test_candidate_source_and_physical_fence_roll_back_together(tmp_path, failing_table):
    clock, scenarios, effects, candidate, _, _ = prepared(tmp_path)
    clock[0] = NOW + timedelta(seconds=10)
    revised = refreshed(candidate, at=clock[0], strategy_id="rollback-owner")
    with sqlite3.connect(effects._path) as connection:
        connection.execute(f"CREATE TRIGGER fail_candidate BEFORE INSERT ON {failing_table} "
            "BEGIN SELECT RAISE(ABORT,'candidate_source_failure'); END")
    before = _database_dump(effects._path)
    with pytest.raises(sqlite3.IntegrityError, match="candidate_source_failure"):
        scenarios.write_candidate(revised)
    assert _database_dump(effects._path) == before
    assert scenarios.read_leg(revised.scenario_id, revised.legs[0].leg_id) is None
    scenarios.close()
    effects.close()


def test_candidate_event_floor_never_becomes_physical_clock(tmp_path):
    clock, scenarios, effects, candidate, _, _ = prepared(tmp_path)
    future_at = NOW + timedelta(days=1)
    future = refreshed(candidate, at=future_at, strategy_id="future-owner")
    scenarios.write_candidate(future)
    with sqlite3.connect(effects._path) as connection:
        assert connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='scenario_candidates'").fetchone() == (NOW.timestamp(),)
        assert connection.execute("SELECT written_at,visible_at FROM scenario_candidate_receipts_v1 WHERE scenario_id=?",
            (future.scenario_id,)).fetchone() == (future_at.timestamp(), future_at.timestamp())
    clock[0] = NOW + timedelta(seconds=1)
    following = replace(future, scenario_id="another-receipt", strategy_id="another-owner",
        created_at=clock[0], closed_setup_at=clock[0])
    assert scenarios.write_candidate(following) == "inserted"
    assert _public_capacity(effects, future, clock[0]).availability == "unavailable"
    scenarios.close()
    effects.close()


def test_candidate_seal_failure_preserves_source_fence_and_reopens_without_backdating(tmp_path, monkeypatch):
    clock, scenarios, effects, candidate, _, _ = prepared(tmp_path)
    clock[0] = NOW + timedelta(seconds=10)
    revised = refreshed(candidate, at=NOW, strategy_id="seal-owner")
    with sqlite3.connect(effects._path) as connection:
        connection.execute("CREATE TRIGGER fail_receipt_seal BEFORE UPDATE OF visible_at ON scenario_candidate_receipts_v1 "
            "BEGIN SELECT RAISE(ABORT,'candidate_seal_failure'); END")
    assert scenarios.write_candidate(revised) == "inserted"
    def receipt():
        with sqlite3.connect(effects._path) as connection:
            return connection.execute("SELECT written_at,visible_at FROM scenario_candidate_receipts_v1 WHERE scenario_id=?",
                (revised.scenario_id,)).fetchone()
    source_at = clock[0]
    assert receipt() == (source_at.timestamp(), None)
    with sqlite3.connect(effects._path) as connection:
        assert connection.execute("SELECT last_observed FROM visibility_clocks_v1 WHERE scope='scenario_candidates'").fetchone() == (source_at.timestamp(),)
    assert _public_capacity(effects, revised, source_at).availability == "unavailable"
    def unexpected_clock():
        pytest.fail("exact retry of an unsealed candidate sampled a clock")
    with monkeypatch.context() as patch:
        patch.setattr(scenarios, "_knowledge_clock", unexpected_clock)
        before = _database_dump(effects._path)
        assert scenarios.write_candidate(revised) == "replay_noop"
        assert _database_dump(effects._path) == before
    with sqlite3.connect(effects._path) as connection:
        connection.execute("DROP TRIGGER fail_receipt_seal")
    clock[0] = source_at - timedelta(seconds=1)
    with pytest.raises(ValueError, match="clock regressed"):
        scenarios._seal_campaign_archives()
    assert receipt() == (source_at.timestamp(), None)
    scenarios.close()
    clock[0] = source_at + timedelta(seconds=1)
    scenarios = SqliteScenarioStore(effects._path, knowledge_clock=lambda: clock[0])
    assert receipt() == (source_at.timestamp(), clock[0].timestamp())
    assert _public_capacity(effects, revised, source_at).availability == "unavailable"
    assert _public_capacity(effects, revised, clock[0]).availability == "new"
    scenarios.close()
    effects.close()
