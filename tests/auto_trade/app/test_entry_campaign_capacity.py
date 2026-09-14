"""Bounded entry-service campaign contracts; actual risk gates, no runtime loops."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import hashlib

import pytest

from auto_trade.app import entry_service
from auto_trade.app.entry_service import EntryPreparationAction
from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.execution.approval import ApprovalConflict
from auto_trade.execution.models import OrderKind
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.risk.models import CampaignRiskCapacity, RiskLimits
from auto_trade.setup.models import PriceBand
from auto_trade.strategies.models import Side
from tests.auto_trade.app.test_entry_service import EffectStoreSpy, _service
from tests.auto_trade.entry.test_models_idempotency import _scenario
from tests.auto_trade.risk.test_engine import (
    NOW, _bracket, _edge, _feasibility, _intent, _portfolio, _short_intent,
)


class CapacityReaderSpy(EffectStoreSpy):
    """The inherited strict prepare signature also exercises None compatibility."""

    def __init__(self, capacity):
        super().__init__([], [])
        self.capacity = capacity
        self.reads = []

    def read_campaign_risk_capacity(self, **arguments):
        self.reads.append(arguments)
        return self.capacity


class CampaignEffectSpy(CapacityReaderSpy):
    def __init__(self, capacity):
        super().__init__(capacity)
        self.cost_arguments = []

    def prepare(self, order, reservation, *, campaign_cost_rates, campaign_unpaid_entry_book_quote):
        self.cost_arguments.append((campaign_cost_rates, campaign_unpaid_entry_book_quote))
        return super().prepare(order, reservation)


def _capacity(**changes):
    values = dict(
        thesis_root_id=_intent().thesis_id, as_of=NOW, portfolio_version=3,
        availability="known", initial_risk_budget_cash=100.0,
        loss_high_water_cash=0.0, active_stop_risk_cash=0.0,
        pending_risk_cash=0.0, remaining_cost_tail_cash=0.0,
    )
    values.update(changes)
    return CampaignRiskCapacity(**values)


def _arguments(*, side=Side.LONG, confirmed=False, **changes):
    intent = _intent() if side is Side.LONG else _short_intent(
        PriceBand(99.0, 101.0, 100.0), boundary=105.0,
    )
    if confirmed:
        intent = replace(intent, trigger_evidence=replace(intent.trigger_evidence, confirmed_beyond_band=True))
        intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    values = dict(
        intent=intent, feasibility=_feasibility(), portfolio=_portfolio(),
        bracket=_bracket(), limits=RiskLimits(min_size_fraction_of_intent=0.0), now=NOW,
    )
    values.update(changes)
    return values


def _passive(price):
    return EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, price, 120.0, ("fixture",))


@pytest.fixture
def evaluations(monkeypatch):
    actual = entry_service.evaluate_entry_intent
    calls = []

    def evaluate(*args, **kwargs):
        decision = actual(*args, **kwargs)
        calls.append((args, kwargs, decision))
        return decision

    monkeypatch.setattr(entry_service, "evaluate_entry_intent", evaluate)
    return calls


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_one_exact_capacity_read_is_shared_by_both_actual_evaluations(side, evaluations):
    capacity = _capacity()
    store = CampaignEffectSpy(capacity)
    arguments = _arguments(side=side, portfolio=_portfolio(as_of=NOW - timedelta(seconds=1)))
    plan = _passive(100.0)
    quantities = []

    def resolve(quantity):
        assert store.calls == []
        assert len(evaluations) == 1
        quantities.append(quantity)
        # A second read would see changed cash. This tick must retain its first snapshot.
        store.capacity = _capacity(availability="unavailable", remaining_cost_tail_cash=None)
        return plan

    result = _service(store, edge=_edge(side=side)).prepare(**arguments, execution_plan_resolver=resolve)
    assert result.action is EntryPreparationAction.PREPARED
    assert len(evaluations) == 2
    assert all(call[1]["campaign_capacity"] is capacity for call in evaluations)
    assert evaluations[0][1]["execution_plan"] is None
    assert evaluations[1][1]["execution_plan"] is plan
    assert result.decision is evaluations[1][2]
    assert quantities == [result.order.quantity]
    intent = arguments["intent"]
    expected_id = "v3e-" + hashlib.sha256(f"{intent.intent_id}|{intent.payload_digest}".encode()).hexdigest()[:24]
    assert store.reads == [dict(
        scenario_id=intent.scenario_id, symbol=intent.symbol, side=side,
        as_of=NOW, portfolio_version=arguments["portfolio"].version,
        rates=arguments["limits"].cost_rates, exclude_client_order_id=expected_id,
    )]
    assert result.order.client_order_id == expected_id
    assert len(store.calls) == 1


@pytest.mark.parametrize("reader", ["missing", "returns_none"])
@pytest.mark.parametrize("two_passes", [False, True])
def test_legacy_reader_compatibility_keeps_full_decision_and_strict_prepare_signature(reader, two_passes, evaluations):
    store = EffectStoreSpy([], []) if reader == "missing" else CapacityReaderSpy(None)
    arguments = _arguments()
    if two_passes:
        arguments["execution_plan_resolver"] = lambda quantity: _passive(100.0)
    baseline = _service(EffectStoreSpy([], [])).prepare(**arguments)
    evaluations.clear()
    result = _service(store).prepare(**arguments)
    assert result == baseline
    assert result.action is EntryPreparationAction.PREPARED
    assert len(store.calls) == 1
    assert len(evaluations) == (2 if two_passes else 1)
    assert all(call[1]["campaign_capacity"] is None for call in evaluations)
    if reader == "returns_none":
        assert len(store.reads) == 1


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"as_of": NOW + timedelta(microseconds=1)}, "campaign_capacity_from_future"),
        ({"portfolio_version": 2}, "campaign_portfolio_version_mismatch"),
        ({"portfolio_version": 4}, "campaign_portfolio_version_mismatch"),
        ({"thesis_root_id": "other-root"}, "campaign_root_mismatch"),
        ({"availability": "unavailable"}, "campaign_risk_unavailable"),
        ({"remaining_cost_tail_cash": None}, "campaign_risk_unavailable"),
        ({"pending_risk_cash": 100.0}, "campaign_budget_exhausted"),
    ],
)
def test_capacity_denial_has_no_effect_or_route_resolution(change, reason, evaluations):
    capacity = _capacity(**change)
    store = CampaignEffectSpy(capacity)

    def downstream(*args):
        pytest.fail("denied capacity reached downstream preparation")

    result = _service(store).prepare(
        **_arguments(), execution_plan_resolver=downstream,
        passive_measurement_spec_factory=downstream,
    )
    assert result.action is EntryPreparationAction.RISK_DENIED
    assert result.decision.reasons == (reason,)
    assert result.decision.approval is None and result.decision.reservation is None
    assert result.order is None and result.effect is None
    assert store.calls == store.cost_arguments == []
    assert len(store.reads) == len(evaluations) == 1
    assert evaluations[0][1]["campaign_capacity"] is capacity
    assert [(row.decision, row.reasons, row.observed_at) for row in store.telemetry] == [
        ("deny", (reason,), NOW),
    ]


@pytest.mark.parametrize("value", [{}, "unavailable", False, 0])
def test_untyped_reader_result_is_an_error_before_calibration_or_effect(value, evaluations):
    store = CapacityReaderSpy(value)
    service = _service(store)
    with pytest.raises(TypeError, match="CampaignRiskCapacity or None"):
        service.prepare(**_arguments())
    assert len(store.reads) == 1
    assert evaluations == store.calls == store.telemetry == service._calibration_store.calls == []


@pytest.mark.parametrize("error_type", [ValueError, TypeError, RuntimeError, ApprovalConflict])
def test_reader_error_propagates_without_legacy_fallback(error_type, evaluations):
    failure = error_type("fixture reader failed")

    class BrokenReader(CapacityReaderSpy):
        def read_campaign_risk_capacity(self, **arguments):
            super().read_campaign_risk_capacity(**arguments)
            raise failure

    store = BrokenReader(None)
    service = _service(store)
    with pytest.raises(error_type) as raised:
        service.prepare(**_arguments())
    assert raised.value is failure
    assert len(store.reads) == 1
    assert evaluations == store.calls == store.telemetry == service._calibration_store.calls == []


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("route", ["band", "e4", "passive", "passive_e4", "confirmed_passive"])
def test_prepare_binds_exact_approved_price_and_unpaid_cost_coordinates(side, route, evaluations):
    long = side is Side.LONG
    limits = RiskLimits(round_trip_fee_fraction=0.004, latency_leg_cost_fraction=0.0003,
                        min_size_fraction_of_intent=0.0)
    arguments = _arguments(side=side, confirmed=route == "confirmed_passive", limits=limits)
    expected_entry = 101.0 if long else 99.0
    if route in ("e4", "passive_e4"):
        expected_entry = 103.0 if long else 97.0
        arguments["sizing_reference"] = expected_entry
    if route.startswith("passive"):
        arguments["execution_plan"] = _passive(100.0)
    elif route == "confirmed_passive":
        expected_entry = 105.0 if long else 95.0
        arguments["execution_plan"] = _passive(expected_entry)
    store = CampaignEffectSpy(_capacity())
    result = _service(store, edge=_edge(side=side)).prepare(**arguments)
    assert result.action is EntryPreparationAction.PREPARED, result.decision.reasons
    approval, geometry, order = result.decision.approval, result.decision.geometry, result.order
    assert approval.approved_entry_price == expected_entry
    assert order.reference_price == expected_entry
    assert order.reference_price != arguments["intent"].entry_band.reference
    assert order.quantity == approval.quantity
    assert order.notional == pytest.approx(approval.notional)
    assert order.risk_cash == pytest.approx(approval.risk_cash)
    if "passive" in route:
        assert order.order_kind is OrderKind.LIMIT and order.post_only
        assert order.limit_price == arguments["execution_plan"].limit_price
    else:
        assert order.order_kind is OrderKind.MARKET and order.limit_price is None
    # Source tail: (.05 impact + .02 adverse selection + .1 gap) * 5 = .85.
    rates, book = store.cost_arguments[0]
    assert rates == limits.cost_rates == store.reads[0]["rates"]
    assert rates.fee_leg_fraction == 0.002 and rates.latency_leg_fraction == 0.0003
    assert book == pytest.approx(0.85)
    assert geometry.adverse_entry == pytest.approx(expected_entry + (0.85 if long else -0.85))
    # Independently compute entry cash and exit cash, including fee/latency products.
    entry, stop = Decimal(str(expected_entry)), Decimal(95 if long else 105)
    fee, latency, residual = Decimal(".002"), Decimal(".0003"), Decimal(".85")
    if long:
        entry_fill = (entry + residual) * (1 + latency)
        exit_fill = stop * (1 - latency)
        unpaid = entry_fill + entry_fill * fee - entry + stop - exit_fill + exit_fill * fee
    else:
        entry_fill = (entry - residual) * (1 - latency)
        exit_fill = stop * (1 + latency)
        unpaid = entry - entry_fill + entry_fill * fee + exit_fill + exit_fill * fee - stop
    assert approval.stop_price == float(stop)
    unit_cash = abs(entry - stop) + unpaid
    trace = evaluations[-1][1]["sizing_trace"]
    assert trace.candidates["campaign_budget"] == pytest.approx(float(Decimal(100) / unit_cash * entry))
    assert approval.quantity * float(unit_cash) <= 100.0
    assert "campaign_budget" in approval.constraint_bindings


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_zero_residual_book_is_passed_as_known_zero(side):
    feasibility = _feasibility(spread_r=0.0, expected_impact_r=0.0, impact_tail_r=0.0,
                               adverse_selection_r=0.0, gap_through_r=0.0)
    store = CampaignEffectSpy(_capacity())
    arguments = _arguments(side=side, feasibility=feasibility,
                           sizing_reference=103.0 if side is Side.LONG else 97.0)
    result = _service(store, edge=_edge(side=side)).prepare(**arguments)
    assert result.action is EntryPreparationAction.PREPARED, result.decision.reasons
    assert result.decision.geometry.adverse_entry == result.decision.approval.approved_entry_price
    assert store.cost_arguments == [(arguments["limits"].cost_rates, 0.0)]


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_actual_passive_quantity_change_denies_before_effect(side, evaluations):
    store = CampaignEffectSpy(_capacity())
    quantities = []

    def resolve(quantity):
        quantities.append(quantity)
        return _passive(105.0 if side is Side.LONG else 95.0)

    def measurement(*args):
        pytest.fail("quantity-change denial reached measurement preparation")

    result = _service(store, edge=_edge(side=side)).prepare(
        **_arguments(side=side, confirmed=True), execution_plan_resolver=resolve,
        passive_measurement_spec_factory=measurement,
    )
    assert len(store.reads) == 1 and len(evaluations) == 2
    preview, final = (call[2] for call in evaluations)
    assert preview.allowed and final.allowed
    assert final.approval.quantity < preview.approval.quantity
    assert quantities == [preview.approval.quantity]
    assert evaluations[0][1]["campaign_capacity"] is evaluations[1][1]["campaign_capacity"]
    assert result.action is EntryPreparationAction.RISK_DENIED
    assert result.decision.reasons == ("campaign_execution_quantity_changed",)
    assert result.decision.approval is None and result.decision.reservation is None
    assert result.decision.geometry is final.geometry
    assert result.order is None and result.effect is None
    assert store.calls == store.cost_arguments == []
    assert [row.decision for row in store.telemetry] == ["deny"]


@pytest.mark.parametrize("reader", ["missing", "returns_none"])
def test_legacy_quantity_change_still_raises_runtime_error(reader, monkeypatch):
    actual = entry_service.evaluate_entry_intent
    decisions = []

    def changed_second_evaluation(*args, **kwargs):
        # Inject a conflicting venue cap into the second actual gate result.
        # Ordinary legacy routes retain quantity; this exercises their invariant failure.
        if decisions:
            args = (*args[:4], replace(args[4], max_notional=100.0), *args[5:])
        decision = actual(*args, **kwargs)
        decisions.append(decision)
        return decision

    monkeypatch.setattr(entry_service, "evaluate_entry_intent", changed_second_evaluation)
    store = EffectStoreSpy([], []) if reader == "missing" else CapacityReaderSpy(None)
    with pytest.raises(RuntimeError, match="execution route changed the quantity"):
        _service(store).prepare(**_arguments(), execution_plan_resolver=lambda quantity: _passive(100.0))
    assert len(decisions) == 2 and all(decision.allowed for decision in decisions)
    assert decisions[1].approval.quantity < decisions[0].approval.quantity
    assert store.calls == store.telemetry == []


def test_fresh_sqlite_campaign_prepare_and_pending_reader_use_same_cash_basis(tmp_path):
    path = tmp_path / "campaign-entry.sqlite3"
    clock = lambda: NOW
    scenarios = SqliteScenarioStore(path, knowledge_clock=clock)
    effects = SqliteEffectStore(path, knowledge_clock=clock)
    arguments = _arguments(sizing_reference=103.0)
    portfolio, intent, limits = arguments["portfolio"], arguments["intent"], arguments["limits"]
    try:
        scenarios.write_candidate(_scenario())
        authority = effects.authority_store()
        authority.initialize(kill_epoch=portfolio.kill_epoch, portfolio_version=portfolio.version,
                             bracket_version=portfolio.bracket_version, health_version=portfolio.health_version)
        authority.clear()
        read_arguments = dict(scenario_id=intent.scenario_id, symbol=intent.symbol, side=intent.side,
                              as_of=NOW, portfolio_version=portfolio.version, rates=limits.cost_rates)
        fresh = effects.read_campaign_risk_capacity(**read_arguments)
        assert fresh == _capacity(availability="new", initial_risk_budget_cash=None,
                                 source_scenario_id=intent.scenario_id, source_thesis_id=intent.thesis_id)
        assert effects.counts() == {"reservations": 0, "approvals": 0, "outbox": 0}
        result = _service(effects).prepare(**arguments)
        assert result.action is EntryPreparationAction.PREPARED, result.decision.reasons
        order, reservation = result.order, result.decision.reservation
        pending = effects.read_campaign_risk_capacity(**read_arguments)
        assert pending.availability == "known"
        assert pending.initial_risk_budget_cash == reservation.group_risk_cap_cash
        assert pending.loss_high_water_cash == pending.active_stop_risk_cash == 0.0
        assert pending.pending_risk_cash == pytest.approx(reservation.risk_cash)
        # 103.85 adverse entry; .05% fee and .01% latency on each leg's own price.
        entry_fill = Decimal("103.85") * Decimal("1.0001")
        exit_fill = Decimal(95) * Decimal(".9999")
        unpaid = entry_fill * Decimal("1.0005") - Decimal(103) + Decimal(95) - exit_fill * Decimal(".9995")
        assert order.reference_price == 103.0
        assert pending.remaining_cost_tail_cash == pytest.approx(order.quantity * float(unpaid))
        own_excluded = effects.read_campaign_risk_capacity(
            **read_arguments, exclude_client_order_id=order.client_order_id,
        )
        assert own_excluded == replace(pending, pending_risk_cash=0.0, remaining_cost_tail_cash=0.0)
        assert effects.read_campaign_risk_capacity(
            **read_arguments, exclude_client_order_id=order.client_order_id + "-different",
        ) == pending
        replay = _service(effects).prepare(**arguments)
        assert replay.action is EntryPreparationAction.REPLAY
        assert replay.order == order
        assert effects.read_campaign_risk_capacity(**read_arguments) == pending
        assert effects.counts() == {"reservations": 1, "approvals": 1, "outbox": 1}
    finally:
        effects.close()
        scenarios.close()
