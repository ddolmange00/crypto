"""DX05 pure entry/ADD sizing: actual min-combine, no runtime or ledger I/O."""
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.heat import project_heat
from auto_trade.risk.management import evaluate_management_intent
from auto_trade.risk.models import CampaignRiskCapacity, RiskLimits
from auto_trade.risk.sizing import ResolvedSizing, SizingTrace, resolve_leg_sizing
from auto_trade.risk.units import risk_geometry
from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.scenario.models import PriceBand
from auto_trade.strategy.models import Side
from tests.auto_trade.risk import test_engine as entry
from tests.auto_trade.risk import test_management_intent as manage

NOW = entry.NOW


def capacity(**changes):
    values = dict(thesis_root_id=entry._intent().thesis_id, as_of=NOW, portfolio_version=3, availability="known",
                  initial_risk_budget_cash=100.0, loss_high_water_cash=0.0,
                  active_stop_risk_cash=0.0, pending_risk_cash=0.0, remaining_cost_tail_cash=0.0)
    values.update(changes)
    return CampaignRiskCapacity(**values)


def evaluate(lane, **changes):
    module = entry if lane == "entry" else manage
    values = dict(intent=module._intent(), edge=module._edge(), feasibility=module._feasibility(),
                  portfolio=module._portfolio(), bracket=module._bracket(),
                  limits=RiskLimits(min_size_fraction_of_intent=0.0), now=NOW)
    if lane == "add":
        values["position"] = manage._position()
        values["campaign_thesis_root_id"] = entry._intent().thesis_id
    values.update(changes)
    return (evaluate_entry_intent if lane == "entry" else evaluate_management_intent)(**values)


def direct(**changes):
    limits = RiskLimits(min_size_fraction_of_intent=0.0)
    portfolio = entry._portfolio()
    values = dict(geometry=risk_geometry(entry_price=100.0, stop_price=90.0, side=Side.LONG),
                  symbol="BTCUSDT", allocation_frac=1.0, reservation_group_id="reserve-scenario-1",
                  candidate_cluster="btc-beta", edge=entry._edge(), feasibility=entry._feasibility(),
                  portfolio=portfolio, bracket=entry._bracket(), limits=limits,
                  heat=project_heat(portfolio, limits), capacity_exhausted_reason="no_capacity")
    values["campaign_thesis_root_id"] = entry._intent().thesis_id
    values.update(changes)
    return resolve_leg_sizing(**values)


@pytest.mark.parametrize("lane", ["entry", "add"])
def test_absent_and_explicit_none_context_preserve_entire_legacy_decision(lane):
    previous = evaluate(lane)
    assert previous.allowed
    assert evaluate(lane, campaign_capacity=None) == previous


def test_entry_alias_matches_both_declared_ids_before_consuming_canonical_budget():
    intent = entry._intent()
    inherited = capacity(thesis_root_id="older-root", source_scenario_id=intent.scenario_id,
                         source_thesis_id=intent.thesis_id, loss_high_water_cash=3.0)
    assert evaluate("entry", campaign_capacity=inherited).allowed
    for field in ("source_scenario_id", "source_thesis_id"):
        denied = evaluate("entry", campaign_capacity=replace(inherited, **{field: "another-declaration"}))
        assert not denied.allowed and denied.reasons == ("campaign_declaration_mismatch",)


@pytest.mark.parametrize("lane", ["entry", "add"])
@pytest.mark.parametrize("field", ["loss_high_water_cash", "active_stop_risk_cash", "pending_risk_cash",
                                   "remaining_cost_tail_cash"])
def test_unknown_required_campaign_amount_denies_increase(lane, field):
    result = evaluate(lane, campaign_capacity=capacity(**{field: None}))
    assert not result.allowed and result.approval is None and result.reservation is None
    assert result.reasons == ("campaign_risk_unavailable",)


@pytest.mark.parametrize("lane", ["entry", "add"])
def test_explicit_unavailable_cannot_use_numerically_attractive_budget(lane):
    result = evaluate(lane, campaign_capacity=capacity(availability="unavailable", initial_risk_budget_cash=1e9))
    assert not result.allowed and result.reasons == ("campaign_risk_unavailable",)


@pytest.mark.parametrize("lane", ["entry", "add"])
@pytest.mark.parametrize("change,reason", [
    ({"portfolio_version": 4}, "campaign_portfolio_version_mismatch"),
    ({"as_of": NOW + timedelta(microseconds=1)}, "campaign_capacity_from_future"),
])
def test_campaign_version_and_actual_evaluation_cutoff_are_enforced(lane, change, reason):
    result = evaluate(lane, campaign_capacity=capacity(**change))
    assert not result.allowed and result.reasons == (reason,)


@pytest.mark.parametrize("lane", ["entry", "add"])
def test_capacity_after_portfolio_timestamp_before_now_is_valid_at_same_version(lane):
    module = entry if lane == "entry" else manage
    portfolio = module._portfolio(as_of=NOW - timedelta(seconds=2))
    trace = SizingTrace()
    result = evaluate(lane, portfolio=portfolio, sizing_trace=trace,
                      campaign_capacity=capacity(as_of=NOW - timedelta(milliseconds=100)))
    assert result.allowed, result.reasons
    assert "campaign_budget" in trace.candidates


@pytest.mark.parametrize("lane", ["entry", "add"])
def test_exhausted_campaign_refuses_without_minting_approval_or_reservation(lane):
    trace = SizingTrace()
    result = evaluate(lane, sizing_trace=trace, campaign_capacity=capacity(
        loss_high_water_cash=3.0, active_stop_risk_cash=90.0, pending_risk_cash=5.0,
        remaining_cost_tail_cash=2.0,
    ))
    assert not result.allowed and result.approval is None and result.reservation is None
    assert result.reasons == ("campaign_budget_exhausted",)
    assert trace.candidates["campaign_budget"] == 0.0


def test_direct_sizing_subtracts_existing_risk_once_from_gross_group_B():
    pending = manage._same_group_reservation(risk_cash=10.0)
    portfolio = entry._portfolio(reservations=(pending,))
    limits = RiskLimits(min_size_fraction_of_intent=0.0)
    trace = SizingTrace()
    row = direct(portfolio=portfolio, heat=project_heat(portfolio, limits), trace=trace,
                 existing_leg_risk_cash=10.0, decision_at=NOW, increment_unpaid_cost_quote=1.0,
                 campaign_capacity=capacity(loss_high_water_cash=5.0, active_stop_risk_cash=10.0,
                                            pending_risk_cash=10.0, remaining_cost_tail_cash=5.0))
    assert isinstance(row, ResolvedSizing), row
    assert trace.candidates["campaign_budget"] == pytest.approx(70.0 / 11.0 * 100.0)
    assert row.quantity == pytest.approx(6.363)
    assert row.quantity * 11.0 <= 70.0
    assert row.risk_cash == pytest.approx(row.quantity * 10.0)


def test_current_gross_budget_can_reduce_initial_B_but_never_expand_it():
    trace = SizingTrace()
    common = dict(decision_at=NOW, increment_unpaid_cost_quote=0.0, trace=trace)
    first = direct(campaign_capacity=capacity(initial_risk_budget_cash=100.0), **common)
    assert isinstance(first, ResolvedSizing)
    assert trace.candidates["campaign_budget"] == pytest.approx(1000.0)
    larger = direct(campaign_capacity=capacity(initial_risk_budget_cash=1e9), **common)
    assert isinstance(larger, ResolvedSizing)
    assert trace.candidates["campaign_budget"] == pytest.approx(larger.group_risk_cap_cash / 10.0 * 100.0)
    new = direct(campaign_capacity=capacity(availability="new", initial_risk_budget_cash=None), **common)
    assert new == larger


@pytest.mark.parametrize("changes,reason", [
    ({"decision_at": None}, "campaign_evaluation_time_unavailable"),
    ({"increment_unpaid_cost_quote": None}, "campaign_risk_unavailable"),
])
def test_direct_context_does_not_invent_clock_or_zero_increment_cost(changes, reason):
    params = dict(campaign_capacity=capacity(), decision_at=NOW, increment_unpaid_cost_quote=1.0)
    params.update(changes)
    assert direct(**params) == reason


@pytest.mark.parametrize("cost", [True, -0.1, float("nan"), float("inf")])
def test_direct_sizing_rejects_nonfinite_or_negative_increment_cost(cost):
    with pytest.raises(ValueError, match="increment_unpaid_cost_quote"):
        direct(campaign_capacity=capacity(), decision_at=NOW, increment_unpaid_cost_quote=cost)


def test_entry_book_at_adverse_touch_is_not_charged_the_spread_twice():
    trace = SizingTrace()
    result = evaluate("entry", sizing_reference=103.0, sizing_trace=trace, campaign_capacity=capacity())
    assert result.allowed, result.reasons
    geometry = result.geometry
    assert geometry.sizing_entry == 103.0
    # Existing source denominator is 5: touch->fill (.05+.02+.1)*5, no spread .01*5.
    book = 0.17 * 5.0
    assert geometry.adverse_entry == pytest.approx(103.0 + book)
    rates = RiskLimits().cost_rates
    entry_cost = (103.0 + book) * ((1 + rates.entry_fee_leg_rate) * (1 + rates.entry_latency_leg_fraction) - 1)
    exit_cost = geometry.armed_stop * (1 - (1 - rates.fee_leg_fraction) * (1 - rates.latency_leg_fraction))
    unit_cash = (103.0 - geometry.armed_stop) + book + entry_cost + exit_cost
    assert trace.candidates["campaign_budget"] == pytest.approx(100.0 / unit_cash * 103.0)
    assert result.approval.quantity * unit_cash <= 100.0
    assert result.approval.quantity == result.reservation.notional / 103.0


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_add_actual_paid_entry_fee_in_L_and_only_exit_tail_on_active_quantity(side):
    long = side is Side.LONG
    stop = 80.0 if long else 120.0
    intent = manage._intent(side=side, cell_key=manage._cell_key(side=side),
                            add_band=(90.0, 100.0) if long else (100.0, 110.0))
    position = manage._position(side=side, current_stop=stop)
    portfolio = manage._portfolio(positions=(manage._position_risk(side=side, stop_price=stop),))
    rates = RiskLimits().cost_rates
    exit_cost = stop * (1 - (1 - rates.fee_leg_fraction) * (1 - rates.latency_leg_fraction) if long else
                        (1 + rates.fee_leg_fraction) * (1 + rates.latency_leg_fraction) - 1)
    existing_tail = 2.0 * exit_cost
    paid_fee = 0.1
    trace = SizingTrace()
    result = evaluate("add", intent=intent, position=position, portfolio=portfolio,
                      edge=manage._edge(side=side), sizing_trace=trace,
                      campaign_capacity=capacity(loss_high_water_cash=paid_fee,
                          active_stop_risk_cash=40.0, remaining_cost_tail_cash=existing_tail))
    assert result.allowed, result.reasons
    # Full entry book tail is .18 * source denominator 1 for this ADD's midpoint anchor.
    adverse = 100.18 if long else 99.82
    entry_cost = adverse * ((1 + rates.entry_fee_leg_rate) * (1 + rates.entry_latency_leg_fraction) - 1 if long else
                            1 - (1 - rates.entry_fee_leg_rate) * (1 - rates.entry_latency_leg_fraction))
    unit_cash = 20.0 + 0.18 + entry_cost + exit_cost
    remaining = 100.0 - paid_fee - 40.0 - existing_tail
    assert trace.candidates["campaign_budget"] == pytest.approx(remaining / unit_cash * 100.0)
    assert result.approval.quantity * unit_cash <= remaining
    assert result.approval.quantity > 0 and "campaign_budget" in result.approval.constraint_bindings
    assert result.approval.quantity == pytest.approx(result.reservation.notional / 100.0)


def test_hazard_still_shrinks_whole_min_combine_after_campaign_candidate():
    base = evaluate("add", campaign_capacity=capacity(active_stop_risk_cash=40.0))
    shrunk = evaluate("add", campaign_capacity=capacity(active_stop_risk_cash=40.0), size_multiplier=0.8)
    assert base.allowed and shrunk.allowed
    assert shrunk.approval.quantity <= base.approval.quantity * 0.8 + 0.001
    assert shrunk.approval.constraint_bindings == base.approval.constraint_bindings


def test_declining_market_mark_cannot_free_entry_to_stop_campaign_budget():
    position = manage._position(open_quantity=1.0, entry_price=100.0, current_stop=90.0)
    portfolio = manage._portfolio(positions=(manage._position_risk(quantity=1.0, mark_price=92.0, stop_price=90.0),))
    intent = manage._intent(add_band=(95.0, 100.0))
    result = evaluate("add", position=position, portfolio=portfolio, intent=intent,
                      campaign_capacity=capacity(initial_risk_budget_cash=10.0, active_stop_risk_cash=10.0))
    assert not result.allowed and result.reasons == ("campaign_budget_exhausted",)


@pytest.mark.parametrize("lane", ["entry", "add"])
def test_other_root_budget_cannot_authorize_this_root_intent(lane):
    result = evaluate(lane, campaign_capacity=capacity(thesis_root_id="another-root", initial_risk_budget_cash=1e9))
    assert not result.allowed and result.reasons == ("campaign_root_mismatch",)


def test_add_and_direct_sizing_cannot_infer_parent_root_from_capacity_itself():
    result = evaluate("add", campaign_capacity=capacity(), campaign_thesis_root_id=None)
    assert not result.allowed and result.reasons == ("campaign_root_unavailable",)
    assert direct(campaign_capacity=capacity(), decision_at=NOW, increment_unpaid_cost_quote=0,
                  campaign_thesis_root_id=None) == "campaign_root_unavailable"


def test_venue_grid_float_snap_cannot_raise_a_campaign_budget():
    # Existing venue snapping tolerates sub-1e-9-lot IEEE gaps. Even that tiny
    # upward move cannot turn this campaign's strictly smaller budget into 10.
    result = direct(campaign_capacity=capacity(initial_risk_budget_cash=9.999999999995),
                    decision_at=NOW, increment_unpaid_cost_quote=0.0)
    assert result == "campaign_budget_exceeded"


@pytest.mark.parametrize("limit_price", [99.9, 101.0])
@pytest.mark.parametrize("fee,latency", [(0.001, 0.0001), (0.004, 0.0003)])
def test_passive_campaign_reserves_same_limit_rates_and_stop_cost_as_taker(limit_price, fee, latency):
    limits = RiskLimits(round_trip_fee_fraction=fee, latency_leg_cost_fraction=latency,
                        min_size_fraction_of_intent=0.0)
    trace = SizingTrace()
    plan = EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, limit_price, 120.0, ("fixture",))
    passive = evaluate("entry", limits=limits, execution_plan=plan, sizing_trace=trace, campaign_capacity=capacity())
    taker = evaluate("entry", limits=limits, campaign_capacity=capacity())
    assert passive.allowed and taker.allowed
    assert passive.approval.quantity == taker.approval.quantity
    e, stop = passive.approval.approved_entry_price, passive.approval.stop_price
    adverse = passive.geometry.adverse_entry
    f = fee / 2.0
    unit_cash = e - stop + (adverse - e) + adverse * ((1 + f) * (1 + latency) - 1)
    unit_cash += stop * (1 - (1 - f) * (1 - latency))
    assert trace.candidates["campaign_budget"] == pytest.approx(100.0 / unit_cash * e)
    assert passive.approval.quantity * unit_cash <= 100.0
    assert passive.approval.approved_entry_price >= limit_price
    assert passive.approval.stop_price == passive.geometry.armed_stop


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("worse_quote", [False, True])
def test_confirmed_passive_limit_cannot_exceed_campaign_sizing_entry_bound(side, worse_quote):
    long = side is Side.LONG
    original = entry._intent() if long else entry._short_intent(PriceBand(99.0, 101.0, 100.0), boundary=105.0)
    intent = replace(original, trigger_evidence=replace(original.trigger_evidence, confirmed_beyond_band=True))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))
    limit_price = 105.0 if long else 95.0
    quote = (106.0 if long else 94.0) if worse_quote else None
    plan = EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, limit_price, 120.0, ("fixture",))
    result = evaluate("entry", intent=intent, edge=entry._edge(side=side), execution_plan=plan,
                      sizing_reference=quote, campaign_capacity=capacity())
    assert result.allowed, result.reasons
    assert result.approval.approved_entry_price == (quote if worse_quote else limit_price)
    assert result.approval.quantity * abs(plan.limit_price - result.approval.stop_price) <= 100.0


def test_the_allocation_ceiling_enters_the_min_combine_exactly_once():
    """U3 / A1-10: the allocation ceiling is ONE candidate of ``min(candidates)``, not a clamp.

    WHAT THIS DETECTS, precisely (quant REFUTE F-12, 2026-09-13 — the first docstring claimed
    more): a SCALING re-application. Verified mutation: adding
    ``allowed_notional = min(allowed_notional, candidates["allocation_cap"] * 0.5)`` after the
    min-combine makes the approved risk half the ceiling and this test fails. A literally
    REDUNDANT ``min`` of the same value is deliberately NOT detectable here, because
    ``min(min(x, c), c) == min(x, c)`` changes no output at all — there is no observable to
    assert on, so claiming to catch it would be false comfort. The hazard A1 actually named is
    the scaling one ("계수를 재곱하는 이중 사이징").

    The two equalities below are the operational definition of "applied once with no scaling":
    when the ceiling binds the approved risk IS the ceiling, and when it is slack the approval
    does not move at all (the non-increase invariant).
    """
    unbounded_trace = SizingTrace()
    unbounded = direct(trace=unbounded_trace)
    assert isinstance(unbounded, ResolvedSizing)
    assert "allocation_cap" not in unbounded_trace.candidates

    stop_distance = risk_geometry(
        entry_price=100.0, stop_price=90.0, side=Side.LONG
    ).stop_distance_quote
    ceiling = unbounded.risk_cash / 2.0

    trace = SizingTrace()
    bound = direct(max_risk_cash=ceiling, trace=trace)
    assert isinstance(bound, ResolvedSizing)
    assert [name for name in trace.candidates if name == "allocation_cap"] == ["allocation_cap"]
    assert trace.candidates["allocation_cap"] == pytest.approx(ceiling / stop_distance * 100.0)
    assert bound.bindings == ("allocation_cap",)
    assert bound.risk_cash == pytest.approx(ceiling, rel=1e-9)

    slack = direct(max_risk_cash=unbounded.risk_cash * 10.0)
    assert slack.risk_cash == pytest.approx(unbounded.risk_cash)
    assert slack.quantity == pytest.approx(unbounded.quantity)
