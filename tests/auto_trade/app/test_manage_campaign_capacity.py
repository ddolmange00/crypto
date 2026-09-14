"""Small real ADD evaluator/assembler fixtures; no process, network or operating DB."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from auto_trade.app.manage_execution import ManageExecutionPipeline, _AddEvaluationCapture
from auto_trade.storage.effect_store import EffectOutcome, EffectState
from auto_trade.execution.models import OrderKind
from auto_trade.position.payoff import PayoffConfig
from auto_trade.market_data.models import BookLevel, OrderBookSnapshot
from auto_trade.risk.joint_allocation import AllocationBinding, campaign_unpaid_cost_per_unit
from auto_trade.risk.models import CampaignRiskCapacity, RiskLimits
from auto_trade.strategies.models import Side
from tests.auto_trade.risk.test_management_intent import (
    NOW, _intent, _portfolio, _position_risk, _edge, _bracket,
)


def _capacity(**changes):
    args = dict(thesis_root_id="actual-root", as_of=NOW, portfolio_version=3,
                availability="known", initial_risk_budget_cash=200.0,
                loss_high_water_cash=1.0, active_stop_risk_cash=40.0,
                pending_risk_cash=0.0, remaining_cost_tail_cash=0.2)
    args.update(changes)
    return CampaignRiskCapacity(**args)


class _Effects:
    def __init__(self, capacity, position):
        self.capacity, self.position = capacity, position
        self.reads, self.prepares, self.claims = [], [], []

    def read_campaign_risk_capacity(self, **kwargs):
        self.reads.append(kwargs)
        if isinstance(self.capacity, Exception):
            raise self.capacity
        return self.capacity

    def filled_add_rung_ids(self, *args):
        return ()

    def has_shadow_fill_event(self, *args):
        return False

    def count_unknown_orders_for_position(self, *args):
        return 0

    def resolve_add_attempt_client_order_id(self, logical, now):
        return logical + "-retry"

    def outbox_state(self, coid):
        return None

    def read_open_protective_positions(self):
        return (self.position,)

    def prepare(self, order, reservation, **kwargs):
        self.prepares.append((order, reservation, kwargs))
        return EffectOutcome(True, EffectState.READY, "prepared")

    def claim(self, order, context, lease):
        self.claims.append((order, context))
        return EffectOutcome(False, EffectState.DENIED, "fixture_stops_before_fill")


_DEFAULT_ADMISSION = object()


def _harness(*, capacity=None, side=Side.LONG, candidate_changes=None, clock=None,
             admission=_DEFAULT_ADMISSION):
    position_id = f"scenario-1:leg-1:BTCUSDT:{side.value}"
    stop = 80.0 if side is Side.LONG else 120.0
    position = NS(scenario_id="scenario-1", leg_id="leg-1", symbol="BTCUSDT",
                  position_side=side, open_quantity=2.0, average_entry_price=100.0,
                  entry_leverage=4, position_version=7,
                  protective_legs=(NS(order_kind=OrderKind.STOP_MARKET, stop_price=stop,
                                      projection=NS(terminal=False)),))
    risk = _position_risk(position_id=position_id, side=side, stop_price=stop)
    portfolio = _portfolio(positions=(risk,))
    intent = _intent(position_id=position_id, side=side, cell_key=_edge(side=side).cell_key,
                     add_band=(90.0, 100.0) if side is Side.LONG else (100.0, 110.0))
    effects = _Effects(capacity, position)
    candidate = dict(scenario_id="scenario-1", symbol="BTCUSDT", side=side,
                     created_at=NOW - timedelta(minutes=1), thesis_plan=NS(thesis_id="actual-root"))
    candidate.update(candidate_changes or {})
    reads = []

    def scenarios(now, **kwargs):
        reads.append((now, kwargs))
        return (NS(candidate=NS(**candidate)),)

    book = OrderBookSnapshot(last_update_id=1, bids=(BookLevel(99.99, 10000),),
                             asks=(BookLevel(100.01, 10000),), received_at=NOW + timedelta(seconds=1))
    portfolio_reads = []
    admission_reads = []

    def fixture_admission(*, intent, position, candidate, edge, feasibility,
                          portfolio, bracket, limits, campaign_capacity, now):
        # Match the published keyword-only protocol exactly; **kwargs would
        # hide missing or renamed fields at the application boundary.
        admission_reads.append(dict(intent=intent, position=position, candidate=candidate,
            edge=edge, feasibility=feasibility, portfolio=portfolio, bracket=bracket,
            limits=limits, campaign_capacity=campaign_capacity, now=now))
        # Isolated assembler fixture; real SQLite target publication is covered
        # by the gate/target integration suite, not this fake effect port.
        return AllocationBinding("fixture-joint-solve", "fixture-distribution", 2.0)

    if admission is _DEFAULT_ADMISSION:
        admission = None if capacity is None else fixture_admission

    def current(now):
        portfolio_reads.append(now)
        return portfolio

    pipeline = ManageExecutionPipeline(
        effect_store=effects, scenario_store=NS(active_scenarios=scenarios),
        snapshot_source=NS(latest=lambda: {}), book_source=NS(depth=lambda *args: book),
        bracket_source=NS(current=lambda *args: _bracket()), lease_store=NS(), lease_owner_id="fixture",
        limits=RiskLimits(), payoff_config=PayoffConfig(), taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0, calibration_store=NS(lookup=lambda *a, **kw: _edge(side=side)),
        portfolio_port=NS(current=current), knowledge_clock=clock or (lambda: NOW + timedelta(seconds=2)),
        add_admission=admission,
    )
    return NS(pipeline=pipeline, intent=intent, position=position, effects=effects,
              scenario_reads=reads, portfolio_reads=portfolio_reads, portfolio=portfolio,
              admission_reads=admission_reads)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_add_actual_candidate_capacity_cost_and_fresh_claim_clock(side):
    times = iter((NOW + timedelta(seconds=2), NOW + timedelta(seconds=3), NOW + timedelta(seconds=4)))
    h = _harness(capacity=_capacity(), side=side, clock=lambda: next(times))
    assert h.pipeline._execute_add(h.intent, 100.0, NS(), NOW) is False
    assert len(h.effects.reads) == len(h.effects.prepares) == len(h.effects.claims) == 1
    read, = h.effects.reads
    order, reservation, costs = h.effects.prepares[0]
    assert read == dict(scenario_id=h.intent.scenario_id, symbol=h.intent.symbol, side=side,
                        as_of=NOW + timedelta(seconds=2), portfolio_version=h.portfolio.version,
                        rates=h.pipeline._limits.cost_rates, exclude_client_order_id=order.client_order_id)
    assert h.portfolio_reads == [NOW]  # mark snapshot may precede the fresh book/evaluation
    assert h.scenario_reads[0][1]["include_scenario_ids"] == frozenset((h.intent.scenario_id,))
    assert order.approved_at == reservation.created_at == NOW + timedelta(seconds=3)
    assert len(h.admission_reads) == 1
    assert h.admission_reads[0]["campaign_capacity"] is h.effects.capacity
    assert h.admission_reads[0]["position"].position_id == h.intent.position_id
    assert h.admission_reads[0]["candidate"].thesis_plan.thesis_id == "actual-root"
    assert order.allocation_version == "fixture-joint-solve"
    assert h.effects.claims[0][1].now == NOW + timedelta(seconds=4)
    assert costs["campaign_cost_rates"] == h.pipeline._limits.cost_rates
    assert costs["planned_add_leg_id"] == h.intent.planned_add_leg_id
    # One flat book: no impact, .02 spread plus (.05 adverse + .10 gap) * R20.
    assert costs["campaign_unpaid_entry_book_quote"] == pytest.approx(3.02)
    unit = campaign_unpaid_cost_per_unit(side=side, rates=costs["campaign_cost_rates"],
        entry_price=order.reference_price, stop_price=order.stop_price,
        unpaid_entry_book_quote=costs["campaign_unpaid_entry_book_quote"])
    assert reservation.risk_cash + order.quantity * unit <= 200 - 1 - 40 - 0.2


@pytest.mark.parametrize("changes,reason", [
    ({"availability": "unavailable"}, "campaign_risk_unavailable"),
    ({"loss_high_water_cash": None}, "campaign_risk_unavailable"),
    ({"active_stop_risk_cash": None}, "campaign_risk_unavailable"),
    ({"pending_risk_cash": None}, "campaign_risk_unavailable"),
    ({"remaining_cost_tail_cash": None}, "campaign_risk_unavailable"),
    ({"as_of": NOW + timedelta(seconds=3)}, "campaign_capacity_from_future"),
    ({"portfolio_version": 4}, "campaign_portfolio_version_mismatch"),
    ({"thesis_root_id": "someone-elses-root"}, "campaign_root_mismatch"),
])
def test_unproven_campaign_cannot_prepare_add(changes, reason):
    h = _harness(capacity=_capacity(**changes))
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and reason in result.reasons
    assert h.effects.prepares == []


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_canonical_root_requires_actual_source_match_in_both_risk_passes(side, monkeypatch):
    import auto_trade.app.manage_execution as module

    capacity = _capacity(thesis_root_id="durable-canonical-root",
                         source_scenario_id="scenario-1", source_thesis_id="actual-root")
    h = _harness(capacity=capacity, side=side)
    evaluations = []
    actual_evaluate = module.evaluate_management_intent

    def evaluate(*args, **kwargs):
        evaluations.append(kwargs)
        return actual_evaluate(*args, **kwargs)

    monkeypatch.setattr(module, "evaluate_management_intent", evaluate)
    # The fixture claim stops execution after prepare; both gates are real.
    assert h.pipeline._execute_add(h.intent, 100.0, NS(), NOW) is False
    assert len(evaluations) == 2
    assert all(call["campaign_capacity"] is capacity for call in evaluations)
    assert all(call["campaign_thesis_root_id"] == "durable-canonical-root" for call in evaluations)
    assert len(h.effects.reads) == len(h.admission_reads) == len(h.effects.prepares) == 1
    assert h.admission_reads[0]["candidate"].thesis_plan.thesis_id == "actual-root"
    order, _, costs = h.effects.prepares[0]
    assert order.scenario_id == h.intent.scenario_id == h.position.scenario_id
    assert order.intent_id == h.intent.manage_intent_id
    assert costs["campaign_cost_rates"] == h.pipeline._limits.cost_rates


@pytest.mark.parametrize("corruption", [
    "source_scenario", "source_thesis", "physical_parent", "candidate_thesis", "candidate_missing",
    "candidate_future", "candidate_duplicate",
])
def test_source_mismatch_denies_before_allocation_and_prepare(corruption):
    source = dict(source_scenario_id="scenario-1", source_thesis_id="actual-root")
    if corruption == "source_scenario":
        source["source_scenario_id"] = "another-scenario"
    elif corruption == "source_thesis":
        source["source_thesis_id"] = "another-thesis"
    # Even equal root strings cannot waive explicit source proof.
    h = _harness(capacity=_capacity(**source))
    if corruption == "physical_parent":
        h.position.scenario_id = "another-physical-scenario"
    elif corruption == "candidate_thesis":
        original = h.pipeline._scenario_store.active_scenarios

        def changed(*args, **kwargs):
            rows = original(*args, **kwargs)
            rows[0].candidate.thesis_plan.thesis_id = "refined-but-not-this-source"
            return rows

        h.pipeline._scenario_store.active_scenarios = changed
    elif corruption == "candidate_missing":
        h.pipeline._scenario_store.active_scenarios = lambda *args, **kwargs: ()
    elif corruption in {"candidate_future", "candidate_duplicate"}:
        original = h.pipeline._scenario_store.active_scenarios

        def unproven(*args, **kwargs):
            rows = original(*args, **kwargs)
            if corruption == "candidate_future":
                rows[0].candidate.created_at = NOW + timedelta(seconds=3)
                return rows
            return rows + rows

        h.pipeline._scenario_store.active_scenarios = unproven
    records = []
    h.pipeline._risk_decision_store = NS(record=lambda record, **kw: records.append(record))
    if corruption == "physical_parent":
        # Exercise the independently supplied parent at the evaluator boundary;
        # _execute_add also refuses to select a different scenario's position.
        result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
        assert not result.allowed and result.reasons == ("campaign_source_mismatch",)
    else:
        assert h.pipeline._execute_add(h.intent, 100.0, NS(), NOW) is False
    assert len(h.effects.reads) == len(records) == 1
    assert records[0].reasons == ("campaign_source_mismatch",)
    assert records[0].evaluated_at == records[0].available_at == NOW + timedelta(seconds=2)
    assert records[0].approval_id is None and records[0].quantity is None
    assert h.effects.prepares == h.effects.claims == h.admission_reads == []


def test_absent_source_pair_still_requires_legacy_root_equality():
    h = _harness(capacity=_capacity(thesis_root_id="unproven-canonical-root"))
    assert h.effects.capacity.source_scenario_id is None
    assert h.effects.capacity.source_thesis_id is None
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and result.reasons == ("campaign_root_mismatch",)
    assert h.admission_reads == h.effects.prepares == []


@pytest.mark.parametrize("changes,reason", [
    ({"as_of": NOW + timedelta(seconds=3)}, "campaign_capacity_from_future"),
    ({"portfolio_version": 4}, "campaign_portfolio_version_mismatch"),
])
def test_verified_canonical_root_does_not_waive_capacity_causality(changes, reason):
    h = _harness(capacity=_capacity(thesis_root_id="canonical-root",
        source_scenario_id="scenario-1", source_thesis_id="actual-root", **changes))
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and result.reasons == (reason,)
    assert h.admission_reads == h.effects.prepares == h.effects.claims == []


@pytest.mark.parametrize("change", [
    {"symbol": "ETHUSDT"}, {"side": Side.SHORT},
    {"created_at": NOW + timedelta(seconds=3)}, {"scenario_id": "different-scenario"},
])
def test_capacity_root_is_never_its_own_provenance(change):
    h = _harness(capacity=_capacity(), candidate_changes=change)
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and result.reasons == ("campaign_root_unavailable",)


@pytest.mark.parametrize("count", [0, 2])
def test_missing_or_duplicate_actual_candidate_never_prepares(count):
    h = _harness(capacity=_capacity())
    original = h.pipeline._scenario_store.active_scenarios
    h.pipeline._scenario_store.active_scenarios = lambda *a, **kw: original(*a, **kw) * count
    assert h.pipeline._execute_add(h.intent, 100.0, NS(), NOW) is False
    assert h.effects.prepares == h.effects.claims == []


def test_real_reader_none_is_unattributed_legacy_without_fabricated_root_or_costs():
    h = _harness()
    capture = _AddEvaluationCapture()
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW, capture=capture)
    assert result.allowed
    assert capture.campaign_capacity is None and h.scenario_reads == []
    h.pipeline._execute_add(h.intent, 100.0, NS(), NOW)
    assert h.effects.prepares[0][2] == {"planned_add_leg_id": h.intent.planned_add_leg_id}


@pytest.mark.parametrize("value,error", [({}, TypeError), (RuntimeError("reader unavailable"), RuntimeError)])
def test_reader_failure_is_not_a_legacy_none(value, error):
    h = _harness(capacity=value)
    with pytest.raises(error):
        h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert h.effects.prepares == []


def test_naive_knowledge_clock_is_rejected_before_capacity_read():
    h = _harness(capacity=_capacity(), clock=lambda: NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="aware knowledge clock"):
        h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert h.effects.reads == h.effects.prepares == []


@pytest.mark.parametrize("binding", [None, AllocationBinding("", "", 1),
                                   AllocationBinding("a", "d", 0)])
def test_add_withheld_joint_allocation_never_uses_global_latest(binding):
    h = _harness(capacity=_capacity(), admission=lambda **kw: binding)
    h.pipeline._allocation_binding_reader = lambda: pytest.fail("global latest is not this intent's solve")
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and result.reasons == ("add_admission_withheld",)
    assert h.effects.prepares == []


def test_explicit_campaign_requires_admission_callback():
    h = _harness(capacity=_capacity(), admission=None)
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and result.reasons == ("add_admission_unavailable",)


def test_admission_delay_expires_original_inputs_without_renewal():
    clock = iter((NOW + timedelta(seconds=2), NOW + timedelta(seconds=70)))
    h = _harness(capacity=_capacity(), clock=lambda: next(clock))
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW)
    assert not result.allowed and "intent_stale" in result.reasons
    assert len(h.admission_reads) == len(h.effects.reads) == 1
    assert h.effects.prepares == []


def test_withheld_admission_verdict_does_not_backdate_callback_knowledge():
    clock = iter((NOW + timedelta(seconds=2), NOW + timedelta(seconds=6)))
    h = _harness(capacity=_capacity(), clock=lambda: next(clock), admission=lambda **kw: None)
    records = []
    h.pipeline._risk_decision_store = NS(record=lambda record, **kw: records.append(record))
    capture = _AddEvaluationCapture()
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW, capture=capture)
    assert result.reasons == ("add_admission_withheld",)
    assert records[0].evaluated_at == records[0].available_at == capture.decision_at == NOW + timedelta(seconds=6)
    assert h.effects.prepares == []


def test_batch_binding_is_consumed_without_replacing_the_shared_solve():
    h = _harness(capacity=_capacity(),
        admission=lambda **kw: pytest.fail("batch binding must not trigger another solve"))
    binding = AllocationBinding("campaign-batch", "distribution", 2.0)
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW, allocation_binding=binding)
    assert result.allowed
    assert result.approval.allocation_version == binding.allocation_version
    assert result.approval.distribution_digest == binding.distribution_digest
    assert len(h.effects.reads) == 1  # actual capacity is still re-read at execution
    assert h.admission_reads == []


@pytest.mark.parametrize("binding", [AllocationBinding("", "", 1), AllocationBinding("a", "d", 0)])
def test_unrecorded_or_zero_batch_binding_cannot_fall_back_to_single_admission(binding):
    h = _harness(capacity=_capacity())
    result = h.pipeline._evaluate_add(h.intent, h.position, NOW, allocation_binding=binding)
    assert not result.allowed and result.reasons == ("add_admission_withheld",)
    assert h.admission_reads == h.effects.prepares == []


def test_campaign_requested_quantity_is_not_silently_exceeded_before_prepare():
    h = _harness(capacity=_capacity())
    records = []
    h.pipeline._risk_decision_store = NS(record=lambda record, **kw: records.append(record))
    assert h.pipeline._execute_add(h.intent, 100.0, NS(), NOW,
        allocation_binding=AllocationBinding("campaign-batch", "distribution", 2.0),
        requested_quantity_cap=1e-12) is False
    assert h.effects.prepares == h.effects.claims == []
    assert records[-1].reasons == ("campaign_target_quantity_changed",)
