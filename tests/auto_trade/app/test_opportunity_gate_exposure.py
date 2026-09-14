import json
import sqlite3
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from auto_trade.app.opportunity_gate import ArbiterOpportunityGate, PendingEntryIntent
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import position_identity
from auto_trade.storage.exposure_targets import bind_order_target, read_only_exposure_connection
from auto_trade.storage.trade_campaign_ledger import campaign_identity
from auto_trade.risk.economic_geometry import sizing_risk_per_unit
from auto_trade.risk.models import RiskLimits
from tests.auto_trade.storage.test_exposure_targets import runtime, connect
from tests.auto_trade.risk.test_engine import _intent, _edge
from tests.auto_trade.setup.test_feasibility_builder import _deep_book
from tests.auto_trade.execution.test_models_approval import NOW


def gate_fixture(tmp_path):
    path, effect, portfolio, store = runtime(tmp_path, parents=False)
    books = SimpleNamespace(book_ticker=lambda symbol: SimpleNamespace(bid_price=99.9, ask_price=100.1, received_at=NOW),
                            depth=lambda symbol, limit: replace(_deep_book(), received_at=NOW))
    calibration = SimpleNamespace(lookup=lambda cell, now, **kw: _edge(scenario_id=kw["scenario_id"],
        expires_at=kw["expires_at"], liquidity_state=kw["liquidity_state"]))
    gate = ArbiterOpportunityGate(book_source=books, portfolio_port=SimpleNamespace(current=lambda now: portfolio),
        calibration_store=calibration, limits=RiskLimits(), depth_limit=100,
        feasibility_ttl=timedelta(seconds=30), ready_intent_reader=lambda: (), market_view_reader=None,
        exposure_targets_store=store, exposure_policy_version="dx05-fixture")
    return path, effect, portfolio, store, gate


def test_real_candidate_feasibility_solve_arbiter_publish_and_bound_order(tmp_path):
    path, _, portfolio, store, gate = gate_fixture(tmp_path)
    intent = _intent()
    item = PendingEntryIntent(intent.scenario_id, intent.leg_id, intent)
    report = gate.admit((item,), now=NOW)
    assert report.admitted == {item.key}, report.deferred
    targets = store.latest(decision_at=NOW)
    target, = targets.parents
    distance = sizing_risk_per_unit(side=intent.side, entry_reference=intent.entry_band.reference,
        band_low=intent.entry_band.low, band_high=intent.entry_band.high, armed_stop=intent.invalidation.boundary)
    stamp = report.allocations[item.key]
    expected = stamp.allocated_r * portfolio.equity * gate._exposure_unit_r_fraction / distance
    assert target.target_notional_usdt / target.valuation_price == pytest.approx(expected)
    assert target.campaign_id == campaign_identity(intent.thesis_id, intent.scenario_id)
    assert target.planned_leg_id == position_identity(intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value)
    with read_only_exposure_connection(path) as c:
        raw = c.execute("SELECT * FROM exposure_targets_v1").fetchone()
    audit = json.loads(raw["payload_json"])["allocation_evidence"]
    assert audit["risk_unit_cash"] == portfolio.equity * gate._exposure_unit_r_fraction
    assert audit["source_inputs"][intent.symbol][0][3] == distance
    assert audit["original_weights_r"][intent.scenario_id] == stamp.allocated_r
    order = SimpleNamespace(action=OrderAction.ENTRY, intent_id=intent.intent_id, intent_payload_digest=intent.payload_digest,
        scenario_id=intent.scenario_id, leg_id=intent.leg_id, symbol=intent.symbol, side=intent.side,
        allocation_version=stamp.allocation_version, distribution_digest=stamp.distribution_digest,
        portfolio_version=portfolio.version, client_order_id="gate-order", quantity=expected / 2, payload_digest="approved-payload")
    with connect(path) as c:
        assert bind_order_target(c, order, decision_at=NOW) == target
        assert bind_order_target(c, order, decision_at=NOW) == target
        with pytest.raises(ApprovalConflict, match="intent"):
            bind_order_target(c, SimpleNamespace(**(vars(order) | {"intent_id": "foreign-intent"})), decision_at=NOW)
        with pytest.raises(ApprovalConflict, match="allocation/distribution"):
            bind_order_target(c, SimpleNamespace(**(vars(order) | {"allocation_version": "fresh-but-unbound"})), decision_at=NOW)


def test_real_gate_multiple_candidate_legs_share_one_solve_not_whole_r_per_leg(tmp_path):
    _, _, portfolio, store, gate = gate_fixture(tmp_path)
    first = replace(_intent(), allocation_frac=.5)
    first = replace(first, payload_digest=expected_entry_intent_payload_digest(first))
    second = replace(first, intent_id="second-leg", leg_id="leg2")
    second = replace(second, payload_digest=expected_entry_intent_payload_digest(second))
    items = tuple(PendingEntryIntent(i.scenario_id, i.leg_id, i) for i in (first, second))
    report = gate.admit(items, now=NOW)
    assert report.admitted == {item.key for item in items}, report.deferred
    targets = store.latest(decision_at=NOW)
    assert len(targets.parents) == 2
    assert targets.parents[0].target_notional_usdt == pytest.approx(targets.parents[1].target_notional_usdt)
    assert targets.symbols[0].target_long_notional_usdt == pytest.approx(sum(p.target_notional_usdt for p in targets.parents))
    assert len({stamp.allocation_version for stamp in report.allocations.values()}) == 1


def test_publication_failure_defers_real_gate_admission(tmp_path):
    _, _, _, store, gate = gate_fixture(tmp_path)
    store.clock = lambda: NOW - timedelta(seconds=1)
    intent = _intent()
    report = gate.admit((PendingEntryIntent(intent.scenario_id, intent.leg_id, intent),), now=NOW)
    assert not report.admitted
    assert list(report.deferred.values()) == ["exposure:publication_failed"]


def test_empty_candidate_tick_republishes_actual_incumbents_without_new_sizing(tmp_path):
    _, _, portfolio, store = runtime(tmp_path)
    gate = ArbiterOpportunityGate(book_source=SimpleNamespace(book_ticker=lambda symbol: SimpleNamespace(bid_price=99.9, ask_price=100.1)),
        portfolio_port=SimpleNamespace(current=lambda now: portfolio), calibration_store=None, limits=RiskLimits(),
        depth_limit=100, feasibility_ttl=timedelta(seconds=30), ready_intent_reader=lambda: (), market_view_reader=None,
        exposure_targets_store=store, exposure_policy_version="fixture")
    report = gate.admit((), now=NOW)
    assert not report.admitted
    targets = store.latest(decision_at=NOW)
    assert targets is not None
    assert [p.target_notional_usdt for p in targets.parents] == pytest.approx([40, 40])


def test_read_cutoff_selects_earlier_visible_but_claim_refuses_future_supersession(tmp_path):
    path, _, _, store, gate = gate_fixture(tmp_path)
    intent = _intent()
    gate.admit((PendingEntryIntent(intent.scenario_id, intent.leg_id, intent),), now=NOW)
    first = store.latest(decision_at=NOW)
    assert first is not None
    with sqlite3.connect(path) as c:
        row = c.execute("SELECT * FROM exposure_targets_v1").fetchone()
        replacement = list(row)
        replacement[0] += 1
        replacement[1] = "future-binding"
        replacement[2] = (NOW + timedelta(seconds=1)).timestamp()
        replacement[-1] = None
        c.execute("INSERT INTO exposure_targets_v1 VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", replacement)
    assert store.latest(decision_at=NOW) == first
    order = SimpleNamespace(action=OrderAction.ENTRY)
    with connect(path) as c, pytest.raises(ApprovalConflict, match="not yet eligible"):
        bind_order_target(c, order, decision_at=NOW)


def test_legacy_noop_requires_explicit_replay_and_does_not_disable_real_target_assembly(tmp_path):
    path, _, _, _, _ = gate_fixture(tmp_path)
    order = SimpleNamespace(action=OrderAction.ENTRY)
    with connect(path) as c:
        assert bind_order_target(c, order, decision_at=NOW, replay=True) is None
        with pytest.raises(ApprovalConflict, match="no recorded"):
            bind_order_target(c, order, decision_at=NOW)


def test_quote_without_receipt_uses_actual_post_get_clock_not_exchange_event_time(tmp_path):
    from auto_trade.market_data.sources.binance_rest import BookTickerQuote
    path, _, _, store, gate = gate_fixture(tmp_path)
    actual = [NOW]
    captures = []
    capture = store.capture_book
    def capture_at(portfolio, *, as_of, **kwargs):
        captures.append(as_of)
        return capture(portfolio, as_of=as_of, **kwargs)
    store.capture_book = capture_at
    store.clock = lambda: actual[0]
    def get_quote(symbol):
        actual[0] += timedelta(seconds=1)
        return BookTickerQuote(symbol=symbol, bid_price=99.9, ask_price=100.1,
                               bid_quantity=1000.0, ask_quantity=1000.0, event_time=NOW)
    gate._book_source.book_ticker = get_quote
    intent = _intent()
    report = gate.admit((PendingEntryIntent(intent.scenario_id, intent.leg_id, intent),), now=NOW)
    assert report.admitted, report.deferred
    assert captures[0] >= NOW + timedelta(seconds=1)  # earlier candidate GET already completed
    assert captures[-1] == actual[0] > captures[0]    # final valuation GET receipt
    assert store.latest(decision_at=actual[0] - timedelta(microseconds=1)) is None
    assert store.latest(decision_at=actual[0]).symbols[0].as_of == actual[0]
    with read_only_exposure_connection(path) as c:
        raw = c.execute("SELECT as_of,written_at,visible_at FROM exposure_targets_v1").fetchone()
        assert tuple(raw) == (actual[0].timestamp(),) * 3


def test_clock_below_post_get_knowledge_cannot_publish_backdated_quote(tmp_path):
    _, _, _, store, gate = gate_fixture(tmp_path)
    actual = [NOW]
    captures = []
    capture = store.capture_book
    def capture_at(portfolio, *, as_of):
        captures.append(as_of)
        result = capture(portfolio, as_of=as_of)
        if len(captures) == 2:
            actual[0] = NOW  # physical write regresses after the post-GET capture
        return result
    store.capture_book = capture_at
    store.clock = lambda: actual[0]
    def get_quote(symbol):
        actual[0] += timedelta(seconds=1)
        return SimpleNamespace(bid_price=99.9, ask_price=100.1, event_time=NOW)
    gate._book_source.book_ticker = get_quote
    intent = _intent()
    report = gate.admit((PendingEntryIntent(intent.scenario_id, intent.leg_id, intent),), now=NOW)
    assert not report.admitted
    assert list(report.deferred.values()) == ["exposure:publication_failed"]
    assert store.latest(decision_at=NOW + timedelta(days=1)) is None


def management_fixture(tmp_path):
    from tests.auto_trade.risk.test_management_intent import _intent as add_intent, _position, _edge, _feasibility
    path, effect, portfolio, store = runtime(tmp_path)
    physical = position_identity("scenario-a", "leg-a", "BTCUSDT", "long")
    with sqlite3.connect(path) as c:
        c.execute("UPDATE shadow_account_positions SET position_id=? WHERE position_id='parent-a'", (physical,))
        c.execute("UPDATE inventory_layers_v1 SET parent_position_id=? WHERE parent_position_id='parent-a'", (physical,))
    portfolio = replace(portfolio, positions=(replace(portfolio.positions[0], position_id=physical), portfolio.positions[1]))
    context = _position(position_id=physical, open_quantity=.4, current_stop=90, leverage=2)
    intent = add_intent(position_id=physical, scenario_id="scenario-a", leg_id="leg-a", add_band=(99.0, 101.0),
                        created_at=NOW - timedelta(seconds=1), expires_at=NOW + timedelta(seconds=30))
    edge = _edge(scenario_id="scenario-a", calibrated_at=NOW - timedelta(days=1), expires_at=NOW + timedelta(minutes=1))
    feasibility = _feasibility(scenario_id="scenario-a", as_of=NOW, expires_at=NOW + timedelta(seconds=30),
                               r_denominator_quote=11.0)
    gate = ArbiterOpportunityGate(book_source=SimpleNamespace(book_ticker=lambda symbol: SimpleNamespace(
        bid_price=99.9, ask_price=100.1, event_time=NOW)), portfolio_port=None, calibration_store=None,
        limits=RiskLimits(), depth_limit=100, feasibility_ttl=timedelta(seconds=30),
        ready_intent_reader=lambda: (), market_view_reader=None,
        exposure_targets_store=store, exposure_policy_version="fixture")
    return path, effect, portfolio, store, gate, intent, context, edge, feasibility


def test_management_candidate_uses_actual_joint_solve_then_risk_mincombine_and_add_dispatcher(tmp_path, monkeypatch):
    from auto_trade.risk.management import evaluate_management_intent
    from auto_trade.execution.models import build_add_approved_order
    from tests.auto_trade.risk.test_management_intent import _bracket
    path, _, portfolio, store, gate, intent, context, edge, feasibility = management_fixture(tmp_path)
    calls = []
    solve = gate._allocate
    def shared(priced, **kwargs):
        calls.append((priced, kwargs))
        return solve(priced, **kwargs)
    monkeypatch.setattr(gate, "_allocate", shared)
    result = gate.allocate_management_intent(intent, context, edge, feasibility, portfolio, now=NOW)
    assert len(calls) == 1 and list(calls[0][0]) == [intent.manage_intent_id]
    assert calls[0][1]["incumbents"]
    assert calls[0][1]["risk_unit_fractions"] == {intent.manage_intent_id: 11.0 / 101.0}
    assert result.binding.allocated_r > 0 and result.decision_at == NOW
    target_set = store.latest(decision_at=result.decision_at)
    parent = next(p for p in target_set.parents if p.parent_position_id == intent.position_id)
    assert parent.target_notional_usdt / parent.valuation_price == pytest.approx(
        context.open_quantity + result.binding.allocated_r * portfolio.equity * gate._exposure_unit_r_fraction / 11.0)
    other = next(p for p in target_set.parents if p.parent_position_id != intent.position_id)
    assert other.target_notional_usdt == 40  # another parent's target is not spent by this ADD
    decision = evaluate_management_intent(intent, context, edge, feasibility, portfolio, _bracket(),
        gate._limits, result.decision_at, allocation_binding=result.binding)
    assert decision.allowed, decision.reasons
    order = build_add_approved_order(approval=decision.approval, decision_id=intent.decision_id,
        scenario_id=intent.scenario_id, cell_key=intent.cell_key, client_order_id="bound-real-add",
        quantity=decision.approval.quantity)
    with connect(path) as c:
        assert bind_order_target(c, order, decision_at=result.decision_at) == parent
        raw = c.execute("SELECT * FROM exposure_targets_v1").fetchone()
        assert json.loads(raw["intent_bindings_json"])[intent.manage_intent_id] == ["position", intent.position_id]
        source = json.loads(raw["payload_json"])["allocation_evidence"]["source_inputs"][intent.symbol][0]
        assert source[0:2] == [intent.manage_intent_id, intent.payload_digest]
        assert source[3] == 11.0 and source[7]["position_version"] == context.position_version
        assert source[7]["planned_add_leg_id"] == intent.planned_add_leg_id


def test_management_candidate_refutes_context_version_and_future_evidence(tmp_path):
    path, _, portfolio, store, gate, intent, context, edge, feasibility = management_fixture(tmp_path)
    with pytest.raises(ApprovalConflict, match="parent/side/version"):
        gate.allocate_management_intent(intent, replace(context, position_version=8), edge, feasibility, portfolio, now=NOW)
    with pytest.raises(ApprovalConflict, match="portfolio geometry"):
        gate.allocate_management_intent(intent, replace(context, current_stop=95), edge, feasibility, portfolio, now=NOW)
    with pytest.raises(ApprovalConflict, match="future"):
        gate.allocate_management_intent(intent, context, edge, replace(feasibility, as_of=NOW + timedelta(seconds=1)), portfolio, now=NOW)
    assert store.latest(decision_at=NOW) is None


def test_management_zero_solved_weight_cannot_fall_back_to_global_residual(tmp_path):
    from tests.auto_trade.risk.test_exposure_target import allocation
    _, _, portfolio, store, gate, intent, context, edge, feasibility = management_fixture(tmp_path)
    gate._allocation_policy = SimpleNamespace(allocate=lambda *args, **kwargs: allocation({intent.manage_intent_id: 0.0}))
    with pytest.raises(ApprovalConflict, match="no joint allocation"):
        gate.allocate_management_intent(intent, context, edge, feasibility, portfolio, now=NOW)
    target = next(p for p in store.latest(decision_at=NOW).parents if p.parent_position_id == intent.position_id)
    assert target.target_notional_usdt == 40


def alias_fixture(tmp_path):
    """Real scenario codec with a seeded prior campaign/alias in the same runtime DB."""
    from auto_trade.storage.scenario_store import SqliteScenarioStore, serialize_candidate
    from auto_trade.storage.trade_campaign_ledger import _candidate_owner
    from tests.auto_trade.entry.test_models_idempotency import _scenario

    path, effect, portfolio, store, gate = gate_fixture(tmp_path)
    candidate = _scenario()
    scenario_store = SqliteScenarioStore(path, knowledge_clock=lambda: NOW)
    scenario_store.write_candidate(candidate)
    original = replace(candidate, scenario_id="original-scenario", thesis_plan=replace(
        candidate.thesis_plan, thesis_id="original-root"))
    encoded = serialize_candidate(original)
    with sqlite3.connect(path) as c:
        c.execute("INSERT INTO trade_campaigns_v1(trade_campaign_id,thesis_root_id,scenario_id,symbol,opened_at,"
            "initial_risk_budget_cash,budget_policy_version,written_at,visible_at) VALUES (?,?,?, ?,?,10,'policy',?,?)",
            ("original-campaign", "original-root", original.scenario_id, original.symbol, NOW.timestamp(), NOW.timestamp(), NOW.timestamp()))
        c.execute("INSERT INTO campaign_scenario_aliases_v1(scenario_id,trade_campaign_id,owner_digest,declared_thesis_id,"
            "candidate_json,written_at,visible_at) VALUES (?,?,?,?,?,?,?)", (original.scenario_id, "original-campaign",
            _candidate_owner(json.loads(encoded)), original.thesis_plan.thesis_id, encoded, NOW.timestamp(), NOW.timestamp()))
    return path, effect, portfolio, store, gate, _intent()


def test_refreshed_declaration_uses_original_campaign_in_snapshot_target_and_prepare(tmp_path):
    from auto_trade.storage.exposure_targets import ExposureTargetsStore
    path, _, portfolio, store, gate, intent = alias_fixture(tmp_path)
    requests = [(intent.scenario_id, intent.symbol, intent.side)]
    basis = store.capture_book(portfolio, as_of=NOW, campaign_requests=requests)
    identity = basis.campaign_identity_for(intent.scenario_id, symbol=intent.symbol, side=intent.side)
    assert (identity.campaign_id, identity.thesis_root_id, identity.origin_scenario_id, identity.source_thesis_id) == (
        "original-campaign", "original-root", "original-scenario", intent.thesis_id)
    with pytest.raises(ApprovalConflict, match="not captured"):
        basis.campaign_identity_for("not-requested", symbol=intent.symbol, side=intent.side)
    item = PendingEntryIntent(intent.scenario_id, intent.leg_id, intent)
    report = gate.admit((item,), now=NOW)
    assert report.admitted == {item.key}, report.deferred
    target, = store.latest(decision_at=NOW).parents
    assert target.campaign_id == "original-campaign"
    assert target.planned_leg_id == position_identity(intent.scenario_id, intent.leg_id, intent.symbol, intent.side.value)
    assert ExposureTargetsStore(path, clock=lambda: NOW).latest(decision_at=NOW).parents == (target,)
    stamp = report.allocations[item.key]
    order = SimpleNamespace(action=OrderAction.ENTRY, intent_id=intent.intent_id, intent_payload_digest=intent.payload_digest,
        scenario_id=intent.scenario_id, leg_id=intent.leg_id, symbol=intent.symbol, side=intent.side,
        allocation_version=stamp.allocation_version, distribution_digest=stamp.distribution_digest,
        portfolio_version=portfolio.version, client_order_id="refreshed-order", payload_digest="approved-payload",
        quantity=target.target_notional_usdt / target.valuation_price / 2)
    with connect(path) as c:
        assert bind_order_target(c, order, decision_at=NOW) == target
        raw = json.loads(c.execute("SELECT payload_json FROM exposure_targets_v1").fetchone()[0])
        assert raw["campaign_identities"] == json.loads(basis.campaign_identities_json)
        assert c.execute("SELECT COUNT(*),MIN(initial_risk_budget_cash) FROM trade_campaigns_v1").fetchone()[:] == (1, 10)
        assert c.execute("SELECT intent_id FROM exposure_order_bindings_v1").fetchone()[0] == intent.intent_id
    # Same physical book, changed root metadata: the prepared coordinates cannot be reused.
    with sqlite3.connect(path) as c:
        c.execute("UPDATE trade_campaigns_v1 SET thesis_root_id='tampered-root'")
    with connect(path) as c, pytest.raises(ApprovalConflict, match="identity changed"):
        bind_order_target(c, order, decision_at=NOW)


def test_root_metadata_change_after_snapshot_fails_publication_cas(tmp_path, monkeypatch):
    path, _, _, store, gate, intent = alias_fixture(tmp_path)
    publish = store.publish
    def changed(targets, **kwargs):
        with sqlite3.connect(path) as c:
            c.execute("UPDATE trade_campaigns_v1 SET thesis_root_id='changed-after-capture'")
        return publish(targets, **kwargs)
    monkeypatch.setattr(store, "publish", changed)
    report = gate.admit((PendingEntryIntent(intent.scenario_id, intent.leg_id, intent),), now=NOW)
    assert not report.admitted and list(report.deferred.values()) == ["exposure:publication_failed"]
    assert store.latest(decision_at=NOW) is None


def _management_clock_case(tmp_path, lead):
    """Run one management solve whose decision clock leads the store clock by ``lead``."""
    path, _, portfolio, store, gate, intent, context, edge, feasibility = management_fixture(tmp_path)
    store.clock = lambda: NOW  # the store's physical clock has not advanced with the tick
    return path, store, gate.allocate_management_intent, (intent, context, edge, feasibility, portfolio), NOW + lead


def test_management_allocation_absorbs_a_microsecond_decision_clock_tie(tmp_path):
    """+2us ahead of the store clock is the tick's tie-breaker: allowed, and every write floors.

    ``app/ticks.RuntimeTicks._monotonic_now`` adds 1us per tie, so the decision coordinate handed
    to the gate can lead the exposure store's own clock. Within
    ``MANAGEMENT_ALLOCATION_CLOCK_TIEBREAK_TOLERANCE`` that is bookkeeping, not a clock fault.
    """
    from auto_trade.app.opportunity_gate import MANAGEMENT_ALLOCATION_CLOCK_TIEBREAK_TOLERANCE
    lead = timedelta(microseconds=2)
    assert lead < MANAGEMENT_ALLOCATION_CLOCK_TIEBREAK_TOLERANCE
    path, store, solve, args, now = _management_clock_case(tmp_path, lead)

    result = solve(*args, now=now)

    assert result.binding.allocated_r > 0
    # Every durable write is stamped at or after the decision clock it records.
    assert result.decision_at >= now
    with read_only_exposure_connection(path) as c:
        row = c.execute("SELECT * FROM exposure_targets_v1 ORDER BY decision_revision DESC LIMIT 1").fetchone()
    assert row["as_of"] >= now.timestamp()
    assert row["written_at"] >= row["as_of"]
    assert row["visible_at"] >= row["written_at"]


def test_management_allocation_still_refuses_a_clock_skew_past_the_tiebreak(tmp_path):
    """+5ms is a real backwards host-clock step, not a tie-breaker — fail closed."""
    path, store, solve, args, now = _management_clock_case(tmp_path, timedelta(milliseconds=5))
    with pytest.raises(ApprovalConflict, match="decision clock is ahead of actual clock"):
        solve(*args, now=now)


def test_a_pre_ledger_parent_neither_blocks_entry_admission_nor_gets_a_campaign_target(tmp_path):
    """2026-09-13 live: entries must not depend on a campaign row existing for old positions.

    The two positions open since 09-11/12 carry no ``inventory_layers_v1`` row. They stay owners
    (their inventory is real exposure), but no campaign-scoped target can be minted for them
    without inventing a thesis root and a risk budget. The entry lane must publish its own targets
    anyway — the earlier refusal killed the watch worker and tripped the kill authority.
    """
    from auto_trade.storage.exposure_targets import ExposureTargetsStore
    path, effect, portfolio, store = runtime(tmp_path, parents=True)
    legacy = portfolio.positions[1].position_id
    with sqlite3.connect(path) as c:
        c.execute("DELETE FROM inventory_layers_v1 WHERE parent_position_id=?", (legacy,))
    books = SimpleNamespace(book_ticker=lambda symbol: SimpleNamespace(bid_price=99.9, ask_price=100.1, received_at=NOW),
                            depth=lambda symbol, limit: replace(_deep_book(), received_at=NOW))
    calibration = SimpleNamespace(lookup=lambda cell, now, **kw: _edge(scenario_id=kw["scenario_id"],
        expires_at=kw["expires_at"], liquidity_state=kw["liquidity_state"]))
    gate = ArbiterOpportunityGate(book_source=books, portfolio_port=SimpleNamespace(current=lambda now: portfolio),
        calibration_store=calibration, limits=RiskLimits(), depth_limit=100,
        feasibility_ttl=timedelta(seconds=30), ready_intent_reader=lambda: (), market_view_reader=None,
        exposure_targets_store=store, exposure_policy_version="legacy-fixture")

    intent = _intent()
    item = PendingEntryIntent(intent.scenario_id, intent.leg_id, intent)
    report = gate.admit((item,), now=NOW)

    assert report.admitted == {item.key}, report.deferred
    targets = store.latest(decision_at=NOW)
    parents = {t.parent_position_id for t in targets.parents}
    assert legacy not in parents  # no campaign target is invented for it
    # Its inventory is still priced: the parent stays an owner, it just carries no campaign id.
    owners = {o["parent_position_id"]: o for o in json.loads(store.capture_book(portfolio, as_of=NOW).owners_json)}
    assert owners[legacy]["campaign_id"] is None
    assert owners[legacy]["filled_quantity"] == pytest.approx(portfolio.positions[1].quantity)
