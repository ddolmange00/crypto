"""Pure campaign headroom and unpaid execution cash contracts."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from auto_trade.execution_costs import RoundTripCostRates
from auto_trade.risk.joint_allocation import (
    campaign_remaining_risk_cash,
    campaign_unpaid_cost_per_unit,
)
from auto_trade.risk.models import CampaignRiskCapacity
from auto_trade.strategies.models import Side


NOW = datetime(2026, 9, 11, 12, tzinfo=timezone.utc)
USED_FIELDS = (
    "loss_high_water_cash",
    "active_stop_risk_cash",
    "pending_risk_cash",
    "remaining_cost_tail_cash",
)
INVALID_AMOUNTS = (
    pytest.param(-1.0, id="negative"),
    pytest.param(True, id="true"),
    pytest.param(False, id="false"),
    pytest.param(float("nan"), id="nan"),
    pytest.param(float("inf"), id="positive-infinity"),
    pytest.param(float("-inf"), id="negative-infinity"),
    pytest.param("1", id="numeric-string"),
)


def _capacity(**changes):
    values = dict(
        thesis_root_id="campaign-root",
        as_of=NOW,
        portfolio_version=7,
        availability="known",
        initial_risk_budget_cash=100.0,
        loss_high_water_cash=7.0,
        active_stop_risk_cash=13.0,
        pending_risk_cash=17.0,
        remaining_cost_tail_cash=19.0,
    )
    values.update(changes)
    return CampaignRiskCapacity(**values)


def _new_capacity(**changes):
    values = dict.fromkeys(USED_FIELDS, 0.0)
    values.update(availability="new", initial_risk_budget_cash=None)
    values.update(changes)
    return _capacity(**values)


def test_capacity_is_frozen_and_keyword_only():
    capacity = _capacity()
    with pytest.raises(FrozenInstanceError):
        capacity.pending_risk_cash = 0.0
    with pytest.raises(TypeError):
        CampaignRiskCapacity("campaign-root", NOW, 7, "known", 100, 7, 13, 17, 19)
    assert capacity.pending_risk_cash == 17.0


@pytest.mark.parametrize(
    "changes",
    [
        {"thesis_root_id": " "},
        {"thesis_root_id": None},
        {"as_of": NOW.replace(tzinfo=None)},
        {"as_of": "2026-09-11"},
        {"portfolio_version": -1},
        {"portfolio_version": True},
        {"portfolio_version": 1.0},
        {"availability": "unknown"},
        {"availability": None},
    ],
)
def test_capacity_rejects_invalid_identity_cutoff_version_or_status(changes):
    with pytest.raises(ValueError):
        _capacity(**changes)


@pytest.mark.parametrize("field", ("initial_risk_budget_cash", *USED_FIELDS))
@pytest.mark.parametrize("value", INVALID_AMOUNTS)
def test_capacity_rejects_invalid_cash(field, value):
    with pytest.raises(ValueError, match=field):
        _capacity(**{field: value})


@pytest.mark.parametrize("budget", [0.0, 100.0])
def test_new_zero_used_capacity_receives_current_budget(budget):
    capacity = _new_capacity()
    assert capacity.initial_risk_budget_cash is None
    assert campaign_remaining_risk_cash(capacity, current_group_budget_cash=budget) == budget


@pytest.mark.parametrize("initial", [0.0, 100.0])
def test_new_capacity_cannot_claim_an_existing_initial_budget(initial):
    with pytest.raises(ValueError, match="new campaign"):
        _new_capacity(initial_risk_budget_cash=initial)


@pytest.mark.parametrize("field", USED_FIELDS)
@pytest.mark.parametrize("value", [None, 1.0])
def test_new_capacity_requires_explicit_zero_for_every_used_term(field, value):
    with pytest.raises(ValueError, match="new campaign"):
        _new_capacity(**{field: value})


def test_known_capacity_requires_initial_budget_and_zero_is_not_new():
    with pytest.raises(ValueError, match="initial budget"):
        _capacity(initial_risk_budget_cash=None)
    capacity = replace(_new_capacity(), availability="known", initial_risk_budget_cash=0.0)
    assert campaign_remaining_risk_cash(capacity, current_group_budget_cash=100.0) == 0.0


@pytest.mark.parametrize("field", USED_FIELDS)
@pytest.mark.parametrize("current", [0.0, 100.0])
def test_unknown_used_term_inhibits_even_when_current_budget_is_zero(field, current):
    capacity = _capacity(**{field: None})
    assert campaign_remaining_risk_cash(capacity, current_group_budget_cash=current) is None


@pytest.mark.parametrize("amount", [None, 0.0, 1.0])
def test_unavailable_capacity_never_becomes_headroom(amount):
    values = dict.fromkeys(("initial_risk_budget_cash", *USED_FIELDS), amount)
    capacity = _capacity(availability="unavailable", **values)
    assert campaign_remaining_risk_cash(capacity, current_group_budget_cash=100.0) is None


@pytest.mark.parametrize(
    "current,expected",
    [(100.0, 44.0), (80.0, 24.0), (56.0, 0.0), (10.0, 0.0), (1000.0, 44.0)],
)
def test_remaining_clamps_first_budget_and_subtracts_each_used_term_once(current, expected):
    # Used cash is 7 + 13 + 17 + 19 = 56, against a GROSS budget.
    capacity = _capacity()
    assert campaign_remaining_risk_cash(capacity, current_group_budget_cash=current) == expected


def test_gross_budget_growth_does_not_refresh_initial_budget_or_erase_loss():
    capacity = _capacity()
    before = replace(capacity)
    # A later profitable portfolio may increase the current group allowance.
    results = [
        campaign_remaining_risk_cash(capacity, current_group_budget_cash=budget)
        for budget in (100.0, 1000.0, 80.0, 1000.0)
    ]
    assert results == [44.0, 44.0, 24.0, 44.0]
    assert capacity == before


@pytest.mark.parametrize("current", [*INVALID_AMOUNTS, pytest.param(None, id="none")])
def test_remaining_rejects_invalid_current_budget(current):
    with pytest.raises(ValueError, match="current_group_budget_cash"):
        campaign_remaining_risk_cash(_capacity(), current_group_budget_cash=current)


def test_remaining_requires_capacity_model():
    with pytest.raises(ValueError, match="CampaignRiskCapacity"):
        campaign_remaining_risk_cash(None, current_group_budget_cash=100.0)


@pytest.mark.parametrize("side,stop", [(Side.LONG, 90.0), (Side.SHORT, 110.0)])
@pytest.mark.parametrize("entry_fee", [None, 0.003, 0.0])
@pytest.mark.parametrize("entry_latency_realized", [False, True])
@pytest.mark.parametrize("book", [0.0, 2.0])
def test_pending_cost_matches_independent_execution_cash_flows(
    side, stop, entry_fee, entry_latency_realized, book
):
    rates = RoundTripCostRates(
        fee_leg_fraction=0.01,
        latency_leg_fraction=0.02,
        entry_fee_leg_fraction=entry_fee,
        entry_latency_realized=entry_latency_realized,
    )
    # Decimal cash receipts/payments, independent of production leg helpers.
    fee_in = Decimal("0.01") if entry_fee is None else Decimal(str(entry_fee))
    fee_out, latency = Decimal("0.01"), Decimal("0.02")
    latency_in = Decimal(0) if entry_latency_realized else latency
    entry, stop_d, book_d = Decimal(100), Decimal(str(stop)), Decimal(str(book))
    if side is Side.LONG:
        entry_fill = (entry + book_d) * (1 + latency_in)
        exit_fill = stop_d * (1 - latency)
        expected = (entry_fill + entry_fill * fee_in - entry) + (
            stop_d - exit_fill + exit_fill * fee_out
        )
    else:
        entry_fill = (entry - book_d) * (1 - latency_in)
        exit_fill = stop_d * (1 + latency)
        expected = (entry - entry_fill + entry_fill * fee_in) + (
            exit_fill + exit_fill * fee_out - stop_d
        )
    actual = campaign_unpaid_cost_per_unit(
        side=side, rates=rates, stop_price=stop,
        entry_price=100.0, unpaid_entry_book_quote=book,
    )
    assert actual == pytest.approx(float(expected), rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(
    "side,stop,expected", [(Side.LONG, 90.0, 2.682), (Side.SHORT, 110.0, 3.322)]
)
@pytest.mark.parametrize("book", [None, 0.0])
def test_filled_quantity_owes_only_exit_and_never_recharges_paid_entry(side, stop, expected, book):
    # LONG: 90 - 88.2 + .882; SHORT: 112.2 + 1.122 - 110.
    for entry_fee in (None, 0.0, 0.9):
        for realized in (False, True):
            rates = RoundTripCostRates(0.01, 0.02, realized, entry_fee)
            assert campaign_unpaid_cost_per_unit(
                side=side, rates=rates, stop_price=stop,
                entry_price=None, unpaid_entry_book_quote=book,
            ) == pytest.approx(expected, rel=1e-12, abs=1e-12)


@pytest.mark.parametrize(
    "side,stop,pending_per_unit,exit_per_unit,expected_remaining",
    [
        (Side.LONG, 90.0, "7.03412", "2.682", "130.71516"),
        (Side.SHORT, 110.0, "7.57012", "3.322", "125.04316"),
    ],
)
def test_partial_fill_partitions_paid_entry_and_pending_tail_once(
    side, stop, pending_per_unit, exit_per_unit, expected_remaining
):
    rates = RoundTripCostRates(0.01, 0.02, entry_fee_leg_fraction=0.003)
    filled, pending = 3, 7
    active_cost = campaign_unpaid_cost_per_unit(
        side=side, rates=rates, stop_price=stop,
        entry_price=None, unpaid_entry_book_quote=None,
    )
    pending_cost = campaign_unpaid_cost_per_unit(
        side=side, rates=rates, stop_price=stop,
        entry_price=100.0, unpaid_entry_book_quote=2.0,
    )
    # LONG entry: 104.04 + .31212 - 100; SHORT: 100 - 96.04 + .28812.
    expected_tail = filled * Decimal(exit_per_unit) + pending * Decimal(pending_per_unit)
    tail = filled * active_cost + pending * pending_cost
    assert tail == pytest.approx(float(expected_tail), rel=1e-12)
    capacity = _capacity(
        initial_risk_budget_cash=300.0,
        loss_high_water_cash=12.0,
        active_stop_risk_cash=filled * 10.0,
        pending_risk_cash=pending * 10.0,
        remaining_cost_tail_cash=tail,
    )
    # Reference-to-stop risk excludes the residual book move, charged in tail.
    assert campaign_remaining_risk_cash(
        capacity, current_group_budget_cash=300.0,
    ) == pytest.approx(float(Decimal(expected_remaining)), rel=1e-12)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("entry,book,expected", [(None, None, 0.0), (100.0, 0.0, 0.0), (100.0, 2.0, 2.0)])
def test_zero_rates_leave_only_unpaid_book_move(side, entry, book, expected):
    assert campaign_unpaid_cost_per_unit(
        side=side, rates=RoundTripCostRates(0.0, 0.0), stop_price=90.0,
        entry_price=entry, unpaid_entry_book_quote=book,
    ) == expected


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize(
    "stop,entry,book", [(None, None, None), (None, 100.0, 2.0), (90.0, 100.0, None)]
)
def test_missing_stop_or_required_pending_book_inhibits_even_with_zero_rates(side, stop, entry, book):
    assert campaign_unpaid_cost_per_unit(
        side=side, rates=RoundTripCostRates(0.0, 0.0), stop_price=stop,
        entry_price=entry, unpaid_entry_book_quote=book,
    ) is None


@pytest.mark.parametrize("field", ["stop_price", "entry_price", "unpaid_entry_book_quote"])
@pytest.mark.parametrize("value", INVALID_AMOUNTS)
def test_cost_rejects_invalid_price_or_book_amount(field, value):
    arguments = dict(stop_price=90.0, entry_price=100.0, unpaid_entry_book_quote=2.0)
    arguments[field] = value
    with pytest.raises(ValueError, match=field):
        campaign_unpaid_cost_per_unit(side=Side.LONG, rates=RoundTripCostRates(0.01, 0.02), **arguments)


@pytest.mark.parametrize("field", ["stop_price", "entry_price"])
def test_cost_rejects_zero_required_price(field):
    arguments = dict(stop_price=90.0, entry_price=100.0, unpaid_entry_book_quote=0.0)
    arguments[field] = 0.0
    with pytest.raises(ValueError, match="positive"):
        campaign_unpaid_cost_per_unit(side=Side.LONG, rates=RoundTripCostRates(0.0, 0.0), **arguments)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_filled_quantity_cannot_owe_entry_book_move(side):
    with pytest.raises(ValueError, match="active quantity"):
        campaign_unpaid_cost_per_unit(
            side=side, rates=RoundTripCostRates(0.01, 0.02), stop_price=90.0,
            entry_price=None, unpaid_entry_book_quote=2.0,
        )


@pytest.mark.parametrize("book", [100.0, 101.0])
def test_short_residual_book_must_leave_positive_adverse_entry(book):
    with pytest.raises(ValueError, match="positive"):
        campaign_unpaid_cost_per_unit(
            side=Side.SHORT, rates=RoundTripCostRates(0.0, 0.0), stop_price=110.0,
            entry_price=100.0, unpaid_entry_book_quote=book,
        )


@pytest.mark.parametrize("side,rates", [("LONG", RoundTripCostRates(0.0, 0.0)), (Side.LONG, None)])
def test_cost_requires_existing_side_and_rate_models(side, rates):
    with pytest.raises(ValueError, match="Side and RoundTripCostRates"):
        campaign_unpaid_cost_per_unit(
            side=side, rates=rates, stop_price=90.0,
            entry_price=100.0, unpaid_entry_book_quote=0.0,
        )
