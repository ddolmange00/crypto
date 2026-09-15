"""Pure DX06 proposals: physical quantities, cancellation fences, and hard actions."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.position.lifecycle import LifecycleState, propose_campaign_actions
from auto_trade.position.models import (
    CampaignActionPlan, CampaignAddOriginRef, DownstreamRoute, ManageAction, ManageDecision, Priority,
    Situation, SituationFact, TradeCampaignParent, TradeCampaignState, TradeCampaignView,
)
from auto_trade.position.priority import resolve_manage_action
from auto_trade.risk.joint_allocation import reconcile_exposure_target
from auto_trade.risk.models import (
    CampaignExposureTarget, ExposureCoordinates, ExposureTarget, ParentExposureTarget,
    PendingExposureOrder,
)
from auto_trade.strategies.models import Side
from tests.auto_trade.risk.test_engine import _bracket


NOW = datetime(2026, 9, 12, 1, tzinfo=timezone.utc)
PRICE = 5.0  # Deliberately not one: plans contain quantity, targets/pending contain USDT.
COORDINATES = dict(symbol="BTCUSDT", as_of=NOW, portfolio_version=7,
                   reservation_version=3, decision_revision=11, binding_digest="allocation-11",
                   policy_version="exposure-v1", valuation_price=PRICE)
CASH_FIELDS = (
    "initial_budget_cash", "remaining_budget_cash", "active_stop_risk_cash",
    "pending_risk_cash", "remaining_cost_tail_cash", "margin_available_cash",
)


def _parent(position_id="parent-a", **changes):
    values = dict(position_id=position_id, position_version=2, side=Side.LONG,
                  layer_ids=(position_id + ":layer",), remaining_quantity=100.0,
                  pending_orders=(), planned_add_leg_id=position_id + ":planned-rung",
                  add_band=(4.5, 5.0), lifecycle=LifecycleState.PROOF)
    values.update(changes)
    return TradeCampaignParent(**values)


def _order(order_id, kind, quantity, *, cancel_pending=False):
    return PendingExposureOrder(order_id, kind, quantity * PRICE, cancel_pending)


def _fact(situation):
    return SituationFact(situation, NOW, ("physical-evidence:" + situation.value,))


def _case(parents=None, quantities=(40.0,), *, campaign="campaign-a", side=Side.LONG, **changes):
    parents = (_parent(),) if parents is None else tuple(parents)
    assert len(parents) == len(quantities)
    rows = tuple(ParentExposureTarget(
        **COORDINATES, campaign_id=campaign, side=parent.side,
        parent_position_id=parent.position_id, position_version=parent.position_version,
        target_notional_usdt=None if quantity is None else quantity * PRICE,
    ) for parent, quantity in zip(parents, quantities))
    values = dict(**COORDINATES, trade_campaign_id=campaign, state=TradeCampaignState.BUILDING,
                  revision=4, evidence_digest="new-source", last_evidence_digest="old-source",
                  parents=parents, parent_targets=rows, parents_complete=True, invalidation=False,
                  initial_budget_cash=100.0, remaining_budget_cash=50.0,
                  active_stop_risk_cash=10.0, pending_risk_cash=0.0,
                  remaining_cost_tail_cash=2.0, margin_available_cash=200.0, net_cash=-5.0,
                  rebalance_bracket=_bracket(as_of=NOW - timedelta(seconds=1),
                      expires_at=NOW + timedelta(minutes=1)))
    values.update(changes)
    view = TradeCampaignView(**values)
    amounts = [row.target_notional_usdt for row in rows if row.side is side]
    target = CampaignExposureTarget(**COORDINATES, campaign_id=campaign, side=side,
        target_notional_usdt=None if any(value is None for value in amounts) else sum(amounts))
    return view, target


def _only(view, target, action, quantity):
    decisions = propose_campaign_actions(view, target)
    assert isinstance(decisions, tuple) and len(decisions) == 1
    decision = decisions[0]
    assert type(decision) is ManageDecision
    assert decision.action is action
    assert type(decision.campaign_plan) is CampaignActionPlan
    assert decision.campaign_plan.requested_quantity == pytest.approx(quantity)
    assert decision.campaign_plan.cancel_requests == ()
    return decision


def _desired_parent(*, quantity=100.0, desired=40.0, pending=(), expired=False, facts=None):
    from auto_trade.position.models import ProposedGeometry
    from auto_trade.risk.models import ParentExposureDemand, ExposureDemandValidity
    source = resolve_manage_action("parent-a", "original-market-frame", 1, (_fact(Situation.TARGET_ZONE_REACHED),),
        proposed_geometry=ProposedGeometry(exit_fraction=0.6, stop_price=4.0))
    demand = ParentExposureDemand(request_id="original-desired", parent_position_id="parent-a",
        symbol="BTCUSDT", side=Side.LONG, source_position_version=1, source_quantity=100.0,
        source_pending_increase_quantity=0.0, desired_quantity=desired,
        source_decision_id=source.decision_id, source_decision_digest="fixture-original-decision",
        source_evidence_digest="fixture-original-signal", source_policy_version=source.policy_version,
        available_at=NOW - timedelta(seconds=2),
        validity_kind=ExposureDemandValidity.WINDOW if expired else ExposureDemandValidity.EPISODE,
        expires_at=NOW if expired else None, episode_id=None if expired else "signal-episode")
    return _parent(remaining_quantity=quantity, pending_orders=pending,
        facts=(_fact(Situation.TARGET_ZONE_REACHED),) if facts is None else facts,
        desired_demand=demand, desired_decision=source)


@pytest.mark.parametrize("pending_reduce,expected", [(0.0, 60.0), (20.0, 40.0)])
def test_original_partial_source_retains_election_and_residual_stop(pending_reduce, expected):
    parent = _desired_parent(pending=() if not pending_reduce else (_order("old-reduce", "reduce", pending_reduce),))
    view, target = _case((parent,))
    decision = _only(view, target, ManageAction.PARTIAL_EXIT, expected)
    assert decision.priority is Priority.P3_PROFIT_PROTECT
    assert decision.situation is Situation.TARGET_ZONE_REACHED
    assert decision.policy_version == parent.desired_decision.policy_version
    assert decision.position_version == parent.position_version
    assert decision.frame_id != parent.desired_decision.frame_id
    assert decision.proposed_geometry.stop_price == 4.0
    assert decision.proposed_geometry.exit_fraction == pytest.approx(expected / 100)
    assert "desired_source:original-desired" in decision.evidence_refs
    assert set(parent.desired_decision.evidence_refs) <= set(decision.evidence_refs)


@pytest.mark.parametrize("quantity,pending_reduce", [(80.0, 40.0), (40.0, 0.0)])
def test_hold_and_own_fill_do_not_revoke_or_repeat_original_goal(quantity, pending_reduce):
    parent = _desired_parent(quantity=quantity,
        pending=() if not pending_reduce else (_order("working-reduce", "reduce", pending_reduce),),
        facts=(_fact(Situation.NO_MATERIAL_CHANGE),))
    view, target = _case((parent,))
    assert propose_campaign_actions(view, target) == ()


def test_expired_original_goal_is_unknown_and_does_not_cancel_pending_reduce():
    parent = _desired_parent(quantity=80.0, pending=(_order("working-reduce", "reduce", 40),), expired=True)
    view, target = _case((parent,), quantities=(None,))
    assert propose_campaign_actions(view, target) == ()
    bad_view, bad_target = _case((parent,), quantities=(80.0,))
    with pytest.raises(ValueError, match="inactive desired source"):
        propose_campaign_actions(bad_view, bad_target)


@pytest.mark.parametrize("quantity", [20.0, 60.0])
def test_target_cannot_change_the_original_partial_quantity_contract(quantity):
    view, target = _case((_desired_parent(),), quantities=(quantity,))
    with pytest.raises(ValueError, match="differs from its original desired source"):
        propose_campaign_actions(view, target)


def test_urgent_exit_retains_priority_over_the_original_ordinary_source():
    parent = _desired_parent(facts=(_fact(Situation.KILL_EXIT_REQUIRED),))
    view, target = _case((parent,))
    decision = _only(view, target, ManageAction.FULL_EXIT, 100.0)
    assert decision.situation is Situation.KILL_EXIT_REQUIRED
    assert decision.priority is Priority.P1_HARD_INVALIDATION


def test_campaign_parent_rejects_unpaired_or_wrong_original_source():
    parent = _desired_parent()
    with pytest.raises(ValueError, match="paired"):
        replace(parent, desired_decision=None)
    with pytest.raises(ValueError, match="another parent"):
        replace(parent, desired_demand=replace(parent.desired_demand, side=Side.SHORT))
    with pytest.raises(ValueError, match="from the future"):
        replace(parent, position_version=0)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("cancel_pending", [False, True])
def test_existing_sixty_reduce_fully_covers_hundred_to_forty(side, cancel_pending):
    parent = _parent(side=side, pending_orders=(
        _order("physical-reduce", "reduce", 60, cancel_pending=cancel_pending),
    ))
    view, target = _case((parent,), side=side)
    assert propose_campaign_actions(view, target) == ()
    assert parent.pending_orders[0].remaining_notional_usdt == 300.0


@pytest.mark.parametrize("target_quantity,pending_reduce,action,quantity", [
    (40.0, 20.0, ManageAction.PARTIAL_EXIT, 40.0),
    (0.0, 60.0, ManageAction.PARTIAL_EXIT, 40.0),
    (0.0, 0.0, ManageAction.FULL_EXIT, 100.0),
])
def test_reduce_subtracts_executable_residual_once(target_quantity, pending_reduce, action, quantity):
    parent = _parent(pending_orders=(_order("reduce", "reduce", pending_reduce),))
    view, target = _case((parent,), (target_quantity,))
    result = _only(view, target, action, quantity)
    assert result.required_downstream_route is DownstreamRoute.RISK_REDUCE
    assert result.campaign_plan.planned_add_leg_id is None
    assert quantity + pending_reduce <= parent.remaining_quantity
    if action is ManageAction.PARTIAL_EXIT:
        assert result.proposed_geometry.exit_fraction == pytest.approx(quantity / 100.0)
    else:
        assert result.proposed_geometry is None


def test_conflicting_increase_cancels_physical_ids_then_waits_before_reducing():
    parent = _parent(pending_orders=(
        _order("physical-z", "increase", 6), _order("physical-a", "increase", 4),
        _order("physical-reduce", "reduce", 20),
    ))
    view, target = _case((parent,))
    cancel, = propose_campaign_actions(view, target)
    assert cancel.action is ManageAction.CANCEL_RESTING
    plan = cancel.campaign_plan
    # The controller must forward the shared reconciler's exact physical request identities.
    delta = reconcile_exposure_target(view.parent_targets[0], observed=view,
        parent_position_id=parent.position_id, planned_leg_id=None,
        position_version=parent.position_version, side=parent.side,
        filled_notional_usdt=500.0, pending_orders=parent.pending_orders)
    assert plan.cancel_requests == delta.cancel_requests
    assert tuple(order_id for order_id, _ in plan.cancel_requests) == ("physical-a", "physical-z")
    assert len({request_id for _, request_id in plan.cancel_requests}) == 2
    assert all(request_id.startswith("exposure-cancel-") for _, request_id in plan.cancel_requests)
    assert plan.requested_quantity is None and plan.planned_add_leg_id is None
    assert parent.planned_add_leg_id not in {value for pair in plan.cancel_requests for value in pair}
    assert cancel.required_downstream_route is DownstreamRoute.RISK_REDUCE
    waiting = replace(parent, pending_orders=tuple(
        replace(order, cancel_pending=True) if order.kind == "increase" else order
        for order in parent.pending_orders))
    waiting_view = replace(view, revision=5, parents=(waiting,))
    assert propose_campaign_actions(waiting_view, target) == ()
    assert sum(order.remaining_notional_usdt for order in waiting.pending_orders if order.kind == "increase") == 50.0
    confirmed = replace(waiting, pending_orders=(parent.pending_orders[1],))
    assert confirmed.pending_orders[0].order_id == "physical-reduce"
    _only(replace(view, revision=6, parents=(confirmed,)), target, ManageAction.PARTIAL_EXIT, 40.0)


def test_late_fill_after_cancel_confirmation_uses_updated_actual_quantity():
    parent = _parent(remaining_quantity=105.0, position_version=3,
                     pending_orders=(_order("remaining-reduce", "reduce", 20),))
    view, target = _case((parent,))
    result = _only(view, target, ManageAction.PARTIAL_EXIT, 45.0)
    assert result.position_version == 3
    assert result.proposed_geometry.exit_fraction == pytest.approx(45 / 105)


@pytest.mark.parametrize("state", [TradeCampaignState.SCOUT, TradeCampaignState.BUILDING, TradeCampaignState.HARVESTING])
@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_fresh_add_is_bounded_by_target_less_inventory_and_pending_and_routes_to_risk(state, side):
    parent = _parent(side=side, remaining_quantity=40.0,
                     pending_orders=(_order("already-increasing", "increase", 5),))
    view, target = _case((parent,), (55.0,), state=state, side=side,
                        active_stop_risk_cash=0.0, pending_risk_cash=0.0, remaining_cost_tail_cash=0.0)
    result = _only(view, target, ManageAction.ADD_PARTIAL, 10.0)
    assert result.priority is Priority.P5_PLANNED_ADD
    assert result.required_downstream_route is DownstreamRoute.RISK_INCREASE
    assert result.proposed_geometry.add_band == parent.add_band
    assert result.campaign_plan.planned_add_leg_id == parent.planned_add_leg_id
    assert (40 + 5 + result.campaign_plan.requested_quantity) * PRICE == target.target_notional_usdt
    assert result.lifecycle_before is result.lifecycle_after is LifecycleState.PROOF


@pytest.mark.parametrize("field", CASH_FIELDS)
def test_any_unknown_required_cash_blocks_add(field):
    view, target = _case((_parent(remaining_quantity=40),), (60,), **{field: None})
    assert getattr(view, field) is None
    assert propose_campaign_actions(view, target) == ()


@pytest.mark.parametrize("change", [
    {"initial_budget_cash": 0.0}, {"remaining_budget_cash": 0.0}, {"margin_available_cash": 0.0},
    {"invalidation": None}, {"last_evidence_digest": "new-source"},
    {"state": TradeCampaignState.FLAT}, {"state": TradeCampaignState.FULL},
    {"state": TradeCampaignState.HEDGED}, {"state": TradeCampaignState.REDUCING},
])
def test_unfunded_unconfirmed_stale_source_or_non_add_state_cannot_add(change):
    view, target = _case((_parent(remaining_quantity=40),), (60,), **change)
    assert propose_campaign_actions(view, target) == ()


@pytest.mark.parametrize("change", [
    {"planned_add_leg_id": None}, {"add_band": None},
    {"consumed_add_leg_ids": ("parent-a:planned-rung",)},
    {"lifecycle": LifecycleState.CLOSED}, {"remaining_quantity": 0.0},
])
def test_missing_consumed_or_closed_parent_cannot_be_reopened_by_target(change):
    values = dict(remaining_quantity=40.0)
    values.update(change)
    view, target = _case((_parent(**values),), (60,))
    assert propose_campaign_actions(view, target) == ()


def test_updated_pending_and_filled_views_prevent_duplicate_add():
    parent = _parent(remaining_quantity=40)
    view, target = _case((parent,), (60,))
    first = _only(view, target, ManageAction.ADD_PARTIAL, 20.0)
    assert propose_campaign_actions(view, target) == (first,)
    pending = replace(parent, pending_orders=(_order("accepted-add", "increase", 20),))
    assert propose_campaign_actions(replace(view, revision=5, parents=(pending,)), target) == ()
    filled = replace(parent, remaining_quantity=60)
    assert propose_campaign_actions(replace(view, revision=6, parents=(filled,)), target) == ()
    assert view.parents[0].remaining_quantity == 40 and view.parents[0].pending_orders == ()


def _add_origin(**changes):
    values = dict(campaign_id="campaign-a", revision=3, decision_id="original-add-decision",
        quantity_cap=12.0, expires_at=NOW + timedelta(seconds=1))
    return CampaignAddOriginRef(**(values | changes))


def test_same_evidence_resumes_only_original_bounded_add_authority():
    origin = _add_origin()
    parent = _parent(remaining_quantity=40, add_origin=origin)
    view, target = _case((parent,), (60,), last_evidence_digest="new-source")
    decision = _only(view, target, ManageAction.ADD_PARTIAL, 12.0)
    assert decision.campaign_plan.add_origin is origin
    assert propose_campaign_actions(view, target) == (decision,)
    fresh_view = replace(view, parents=(replace(parent, add_origin=None),))
    assert propose_campaign_actions(fresh_view, target) == ()
    # A genuinely new source still permits the normal fresh path, bounded by
    # today's target. It does not edit the old origin or replenish its cap.
    fresh_view = replace(fresh_view, evidence_digest="actually-new-source")
    assert _only(fresh_view, target, ManageAction.ADD_PARTIAL, 20).campaign_plan.add_origin is None
    assert origin.quantity_cap == 12 and origin.expires_at == NOW + timedelta(seconds=1)


@pytest.mark.parametrize("expiry", [NOW, NOW - timedelta(microseconds=1)])
@pytest.mark.parametrize("fresh_evidence", [False, True])
def test_expired_original_add_cannot_be_renewed_by_new_receipt_or_target(expiry, fresh_evidence):
    parent = _parent(remaining_quantity=40, add_origin=_add_origin(expires_at=expiry))
    view, target = _case((parent,), (60,), last_evidence_digest="old-source" if fresh_evidence else "new-source")
    assert propose_campaign_actions(view, target) == ()


@pytest.mark.parametrize("change", [
    {"pending_orders": None}, {"pending_orders": (_order("same-add", "increase", 20),)},
    {"consumed_add_leg_ids": ("parent-a:planned-rung",)}, {"lifecycle": LifecycleState.CLOSED},
    {"remaining_quantity": 0.0},
])
def test_original_add_ref_never_overrides_actual_pending_consumption_or_closed_parent(change):
    parent = _parent(**(dict(remaining_quantity=40, add_origin=_add_origin()) | change))
    view, target = _case((parent,), (60,), last_evidence_digest="new-source")
    assert propose_campaign_actions(view, target) == ()


@pytest.mark.parametrize("situation", [Situation.LIQUIDATION_IMMINENT, Situation.THESIS_DISQUALIFIER_FIRED])
def test_urgent_exit_keeps_priority_over_original_add_resume(situation):
    parent = _parent(remaining_quantity=40, add_origin=_add_origin(), facts=(_fact(situation),))
    view, target = _case((parent,), (60,), last_evidence_digest="new-source")
    result = _only(view, target, ManageAction.FULL_EXIT, 40)
    assert result.campaign_plan.add_origin is None
    assert result.priority <= Priority.P1_HARD_INVALIDATION


@pytest.mark.parametrize("change", [{"campaign_id": "other"}, {"revision": 4}, {"revision": 5}])
def test_original_add_cannot_reference_another_campaign_or_current_future_election(change):
    parent = _parent(add_origin=_add_origin(**change))
    with pytest.raises(ValueError, match="origin must precede"):
        _case((parent,), (120,))


@pytest.mark.parametrize("change", [
    {"revision": 0}, {"revision": True}, {"quantity_cap": 0}, {"quantity_cap": float("nan")},
    {"quantity_cap": True}, {"expires_at": NOW.replace(tzinfo=None)}, {"expires_at": None},
    {"decision_id": ""}, {"campaign_id": " campaign-a"},
])
def test_original_add_ref_requires_original_finite_cap_clock_and_exact_identity(change):
    with pytest.raises(ValueError):
        _add_origin(**change)


@pytest.mark.parametrize("kind", ["quantity", "pending", "target"])
def test_unknown_inventory_pending_or_target_is_not_zero(kind):
    parent = _parent(remaining_quantity=None if kind == "quantity" else 100,
                     pending_orders=None if kind == "pending" else ())
    view, target = _case((parent,), (None if kind == "target" else 0,))
    assert propose_campaign_actions(view, target) == ()
    if kind == "quantity":
        assert view.current_long_notional_usdt is None
    if kind == "target":
        assert view.target_long_notional_usdt is None
    known_view, known_target = _case((_parent(pending_orders=()),), (0,))
    _only(known_view, known_target, ManageAction.FULL_EXIT, 100)


def test_incomplete_actual_coverage_keeps_known_target_but_cannot_increase():
    view, target = _case((_parent(remaining_quantity=40),), (60,), parents_complete=False)
    assert isinstance(view, ExposureCoordinates)
    assert view.current_long_notional_usdt is None and view.current_short_notional_usdt is None
    assert view.target_long_notional_usdt == 300 and view.target_short_notional_usdt == 0
    assert propose_campaign_actions(view, target) == ()


def test_two_parents_spend_only_their_own_conserved_campaign_target():
    parents = (_parent("parent-a", remaining_quantity=30), _parent("parent-b", remaining_quantity=10))
    view, target = _case(parents, (40, 15))
    actions = propose_campaign_actions(view, target)
    assert [(item.position_id, item.action, item.campaign_plan.requested_quantity) for item in actions] == [
        ("parent-a", ManageAction.ADD_PARTIAL, 10), ("parent-b", ManageAction.ADD_PARTIAL, 5),
    ]
    assert sum(item.campaign_plan.requested_quantity for item in actions) * PRICE == 75
    assert view.current_long_notional_usdt == 200 and target.target_notional_usdt == 275


def test_two_campaigns_cannot_each_spend_the_whole_symbol_target():
    actions = []
    for campaign, parent_id in (("campaign-a", "parent-a"), ("campaign-b", "parent-b")):
        view, target = _case((_parent(parent_id, remaining_quantity=40),), (50,), campaign=campaign)
        actions.append(_only(view, target, ManageAction.ADD_PARTIAL, 10))
    assert sum(item.campaign_plan.requested_quantity for item in actions) == 20
    assert len({item.idempotency_key for item in actions}) == 2
    assert {item.campaign_plan.trade_campaign_id for item in actions} == {"campaign-a", "campaign-b"}
    symbol_target = ExposureTarget(**COORDINATES, target_long_notional_usdt=500,
        target_short_notional_usdt=0, direction_preference=1, equity_cash=10000,
        approved_risk_capacity_cash=100, source_state_digest="symbol-source")
    with pytest.raises(ValueError, match="allocated campaign target"):
        propose_campaign_actions(view, symbol_target)


def test_planned_unfilled_target_is_conserved_without_becoming_a_physical_add():
    view, target = _case((_parent(remaining_quantity=40),), (50,))
    planned = ParentExposureTarget(**COORDINATES, campaign_id=view.trade_campaign_id, side=Side.LONG,
                                   planned_leg_id="unfilled-first-entry", target_notional_usdt=150)
    view = replace(view, parent_targets=(*view.parent_targets, planned))
    target = replace(target, target_notional_usdt=400)
    result = _only(view, target, ManageAction.ADD_PARTIAL, 10)
    assert result.position_id == "parent-a"
    assert view.target_long_notional_usdt == 400


def test_hedged_parents_keep_both_gross_legs_and_only_reduce_requested_side():
    parents = (_parent("long", remaining_quantity=40), _parent("short", side=Side.SHORT, remaining_quantity=40))
    view, target = _case(parents, (30, 40), state=TradeCampaignState.HEDGED)
    assert view.current_long_notional_usdt == view.current_short_notional_usdt == 200
    assert view.target_long_notional_usdt == 150 and view.target_short_notional_usdt == 200
    result = _only(view, target, ManageAction.PARTIAL_EXIT, 10)
    assert result.position_id == "long"


@pytest.mark.parametrize("blocker", ["unknown_quantity", "unknown_pending", "cancel_pending"])
@pytest.mark.parametrize("other_side", [Side.LONG, Side.SHORT])
def test_other_parent_uncertainty_blocks_campaign_add_but_not_exact_reduction(blocker, other_side):
    candidate = _parent("a-candidate", remaining_quantity=40)
    other = _parent("z-other", side=other_side, remaining_quantity=20,
        pending_orders=(_order("other-cancel", "increase", 5, cancel_pending=True),)
        if blocker == "cancel_pending" else ())
    if blocker == "unknown_quantity":
        other = replace(other, remaining_quantity=None)
    elif blocker == "unknown_pending":
        other = replace(other, pending_orders=None)
    view, target = _case((candidate, other), (60, 20))
    assert propose_campaign_actions(view, target) == ()
    reduction_view, reduction_target = _case((candidate, other), (10, 20))
    result = _only(reduction_view, reduction_target, ManageAction.PARTIAL_EXIT, 30)
    assert result.position_id == candidate.position_id


def test_later_sorted_parent_cancellation_suppresses_earlier_add_until_confirmation():
    candidate = _parent("a-add", remaining_quantity=40)
    conflicting = _parent("z-cancel", pending_orders=(
        _order("physical-increase", "increase", 10), _order("physical-reduce", "reduce", 20),
    ))
    view, target = _case((candidate, conflicting), (60, 40))
    cancellation, = propose_campaign_actions(view, target)
    assert cancellation.action is ManageAction.CANCEL_RESTING and cancellation.position_id == "z-cancel"
    assert [pair[0] for pair in cancellation.campaign_plan.cancel_requests] == ["physical-increase"]
    waiting = replace(conflicting, pending_orders=tuple(
        replace(order, cancel_pending=True) if order.kind == "increase" else order
        for order in conflicting.pending_orders))
    assert propose_campaign_actions(replace(view, revision=5, parents=(candidate, waiting)), target) == ()
    confirmed = replace(conflicting, pending_orders=(conflicting.pending_orders[1],))
    actions = propose_campaign_actions(replace(view, revision=6, parents=(candidate, confirmed)), target)
    assert {(item.position_id, item.action, item.campaign_plan.requested_quantity) for item in actions} == {
        ("a-add", ManageAction.ADD_PARTIAL, 20), ("z-cancel", ManageAction.PARTIAL_EXIT, 40),
    }


def test_recreated_view_and_permuted_inputs_produce_identical_ids_without_mutation():
    parents = tuple(_parent(name, layer_ids=(name + ":b", name + ":a"), pending_orders=(
        _order(name + ":z", "increase", 4), _order(name + ":a", "increase", 2),
    )) for name in ("parent-z", "parent-a"))
    view, target = _case(parents, (40, 40))
    before = deepcopy(view)
    first = propose_campaign_actions(view, target)
    restored = replace(deepcopy(view), parents=tuple(replace(parent,
        layer_ids=tuple(reversed(parent.layer_ids)), pending_orders=tuple(reversed(parent.pending_orders)))
        for parent in reversed(view.parents)), parent_targets=tuple(reversed(view.parent_targets)))
    assert restored is not view and restored.parents[0] is not view.parents[0]
    assert len(first) == 2 and all(item.action is ManageAction.CANCEL_RESTING for item in first)
    assert first == propose_campaign_actions(view, target) == propose_campaign_actions(restored, deepcopy(target))
    assert len({item.decision_id for item in first}) == len({item.idempotency_key for item in first}) == 2
    assert view == before


HARD_CASES = (
    (Situation.LIQUIDATION_IMMINENT, ManageAction.FULL_EXIT, Priority.P0_SAFETY),
    (Situation.EXCHANGE_DEGRADED_WITH_POSITION, ManageAction.PROTECT_OR_EXIT, Priority.P0_SAFETY),
    (Situation.PROTECTION_DEBT, ManageAction.REARM_PROTECTION, Priority.P0_SAFETY),
    (Situation.KILL_EXIT_REQUIRED, ManageAction.FULL_EXIT, Priority.P1_HARD_INVALIDATION),
    (Situation.STRUCTURAL_INVALIDATION, ManageAction.FULL_EXIT, Priority.P1_HARD_INVALIDATION),
    (Situation.THESIS_DISQUALIFIER_FIRED, ManageAction.FULL_EXIT, Priority.P1_HARD_INVALIDATION),
)


@pytest.mark.parametrize("situation,action,priority", HARD_CASES)
@pytest.mark.parametrize("missing", ["unknown_target", "stale_target", "absent_target", "unknown_pending", "unknown_quantity"])
def test_p0_p1_preserves_existing_election_and_physical_cancel_companion(situation, action, priority, missing):
    hard_parent = _parent("hard", facts=(_fact(situation),),
        remaining_quantity=None if missing == "unknown_quantity" else 100,
        pending_orders=None if missing == "unknown_pending" else (
            _order("old-reduce", "reduce", 60, cancel_pending=True),
            _order("already-canceling", "increase", 2, cancel_pending=True),
        ))
    companion = _parent("other", remaining_quantity=20, pending_orders=(
        _order("real-increase", "increase", 10), _order("empty-increase", "increase", 0),
    ))
    view, target = _case((hard_parent, companion),
                        (None, None) if missing == "unknown_target" else (40, 20))
    if missing == "stale_target":
        target = replace(target, as_of=NOW - timedelta(seconds=1), portfolio_version=6)
    elif missing == "absent_target":
        target = None
    hard, cancel = propose_campaign_actions(view, target)
    assert hard.action is action and hard.priority is priority and hard.position_id == "hard"
    assert hard.required_downstream_route is DownstreamRoute.RISK_REDUCE
    existing = resolve_manage_action(hard_parent.position_id, hard.frame_id, hard_parent.position_version,
        hard_parent.facts, lifecycle_before=hard_parent.lifecycle, lifecycle_after=hard_parent.lifecycle,
        p1_full_exit_overrides_protection_debt=True)
    assert replace(hard, decision_id=existing.decision_id, idempotency_key=existing.idempotency_key,
                   campaign_plan=None) == existing
    expected_quantity = 100.0 if action is ManageAction.FULL_EXIT and missing != "unknown_quantity" else None
    assert hard.campaign_plan.requested_quantity == expected_quantity
    assert cancel.action is ManageAction.CANCEL_RESTING and cancel.position_id == "other"
    assert cancel.required_downstream_route is DownstreamRoute.RISK_REDUCE
    assert tuple(pair[0] for pair in cancel.campaign_plan.cancel_requests) == ("real-increase",)
    assert cancel.campaign_plan.cancel_requests[0][1].startswith("campaign-cancel-")
    assert cancel.campaign_plan.planned_add_leg_id is None and cancel.campaign_plan.requested_quantity is None
    assert propose_campaign_actions(deepcopy(view), deepcopy(target)) == (hard, cancel)


def test_p1_dead_thesis_keeps_existing_override_of_p0_protection_debt():
    parent = _parent(facts=(_fact(Situation.PROTECTION_DEBT), _fact(Situation.STRUCTURAL_INVALIDATION)))
    view, target = _case((parent,), (None,))
    result = _only(view, target, ManageAction.FULL_EXIT, 100)
    assert result.situation is Situation.STRUCTURAL_INVALIDATION
    assert result.priority is Priority.P1_HARD_INVALIDATION
    assert Situation.PROTECTION_DEBT in result.suppressed_situations


def test_hard_close_tracks_actual_inventory_without_crediting_unfilled_reductions():
    parent = _parent(facts=(_fact(Situation.LIQUIDATION_IMMINENT),),
                     pending_orders=(_order("reduce", "reduce", 20),))
    view, target = _case((parent,), (None,))
    first = _only(view, target, ManageAction.FULL_EXIT, 100)
    changed = replace(view, parents=(replace(parent, pending_orders=(_order("reduce", "reduce", 60),)),))
    second = _only(changed, target, ManageAction.FULL_EXIT, 100)
    assert first == second
    filled = replace(changed, parents=(replace(parent, remaining_quantity=80, position_version=3),))
    third = _only(filled, target, ManageAction.FULL_EXIT, 80)
    assert first.decision_id != third.decision_id and first.idempotency_key != third.idempotency_key


def test_absolute_partial_keeps_positive_target_below_legacy_fraction_floor():
    from auto_trade.position.intent import build_reduce_directive
    from auto_trade.position.ports import ManageFrame, PositionSnapshot
    parent = _parent(remaining_quantity=100)
    view, target = _case((parent,), (.005,))
    result = _only(view, target, ManageAction.PARTIAL_EXIT, 99.995)
    frame = ManageFrame(frame_id=result.frame_id, observed_at=NOW, mark_price=PRICE,
        kill_exit_required=False, protected_quantity=100,
        position=PositionSnapshot(position_id=parent.position_id, position_version=parent.position_version,
            symbol=view.symbol, side=parent.side, entry_price=PRICE, open_quantity=100,
            scenario_id="fixture:absolute-target", leg_id="fixture:physical"))
    directive = build_reduce_directive(result, frame, issued_at=NOW, ttl_sec=30)
    assert directive.approval.quantity == 99.995
    assert not directive.approval.close_position and not directive.supersede.full_close
    assert directive.supersede.residual_quantity == pytest.approx(.005)
    assert target.target_notional_usdt == .025


@pytest.mark.parametrize("change", [
    {"invalidation": True}, {"state": TradeCampaignState.INVALIDATED},
    {"state": TradeCampaignState.EMERGENCY_EXIT},
])
def test_invalidated_or_emergency_campaign_exits_and_cancels_without_inventing_hedge(change):
    parent = _parent(pending_orders=(_order("actual-add", "increase", 5),))
    view, target = _case((parent,), (120,), **change)
    actions = propose_campaign_actions(view, target)
    assert [item.action for item in actions] == [ManageAction.FULL_EXIT, ManageAction.CANCEL_RESTING]
    assert actions[0].campaign_plan.requested_quantity == 100
    assert actions[1].campaign_plan.cancel_requests[0][0] == "actual-add"
    assert all(item.required_downstream_route is DownstreamRoute.RISK_REDUCE for item in actions)


@pytest.mark.parametrize("change", [
    {"as_of": NOW + timedelta(microseconds=1)}, {"as_of": NOW - timedelta(seconds=1)},
    {"portfolio_version": 8}, {"reservation_version": 4}, {"decision_revision": 12},
    {"binding_digest": "other-binding"}, {"policy_version": "other-policy"},
    {"valuation_price": 6.0}, {"symbol": "ETHUSDT"}, {"campaign_id": "other-campaign"},
])
def test_normal_controller_rejects_mismatched_target_coordinates(change):
    view, target = _case()
    with pytest.raises(ValueError, match="mismatch"):
        propose_campaign_actions(view, replace(target, **change))


@pytest.mark.parametrize("case", ["conservation", "unknown_conservation", "parent_version", "parent_side", "parent_campaign", "parent_binding", "missing_parent"])
def test_parent_target_identity_and_conservation_cannot_be_bypassed(case):
    view, target = _case()
    row = view.parent_targets[0]
    if case == "conservation":
        target = replace(target, target_notional_usdt=target.target_notional_usdt + 1)
    elif case == "unknown_conservation":
        target = replace(target, target_notional_usdt=None)
    elif case == "parent_version":
        view = replace(view, parent_targets=(replace(row, position_version=3),))
    elif case == "parent_side":
        view = replace(view, parents=(replace(view.parents[0], side=Side.SHORT),))
        target = replace(target, side=Side.SHORT)
    elif case == "parent_campaign":
        view = replace(view, parent_targets=(replace(row, campaign_id="other-campaign"),))
    elif case == "parent_binding":
        view = replace(view, parent_targets=(replace(row, binding_digest="other-binding"),))
    else:
        view = replace(view, parent_targets=(replace(row, parent_position_id="absent-parent"),))
    with pytest.raises(ValueError):
        propose_campaign_actions(view, target)


@pytest.mark.parametrize("owner", ["parent", "layer", "order", "target"])
def test_duplicate_physical_ownership_is_rejected(owner):
    first, second = _parent("first"), _parent("second")
    if owner == "parent":
        second = first
    elif owner == "layer":
        second = replace(second, layer_ids=first.layer_ids)
    elif owner == "order":
        shared = _order("one-physical-order", "increase", 1)
        first, second = replace(first, pending_orders=(shared,)), replace(second, pending_orders=(shared,))
    if owner == "target":
        view, _ = _case((first, second), (40, 40))
        with pytest.raises(ValueError, match="duplicated"):
            replace(view, parent_targets=(view.parent_targets[0], view.parent_targets[0]))
    else:
        with pytest.raises(ValueError, match="duplicated"):
            _case((first, second), (40, 40))


@pytest.mark.parametrize("changes", [
    {"remaining_quantity": -1}, {"remaining_quantity": True}, {"remaining_quantity": float("nan")},
    {"remaining_quantity": float("inf")}, {"side": "long"}, {"position_version": True},
    {"layer_ids": ("same", "same")}, {"pending_orders": ("order",)},
    {"facts": ("fact",)}, {"lifecycle": "closed"}, {"add_band": (5.0, 4.5)},
    {"pending_orders": (_order("same", "increase", 1), _order("same", "reduce", 1))},
])
def test_parent_rejects_invalid_types_amounts_and_duplicates(changes):
    with pytest.raises(ValueError):
        _parent(**changes)


@pytest.mark.parametrize("changes", [
    {"valuation_price": 0}, {"valuation_price": float("nan")}, {"unit": "BTC"},
    {"as_of": NOW.replace(tzinfo=None)}, {"state": "building"}, {"parents_complete": 1},
    {"invalidation": 0}, {"remaining_cost_tail_cash": float("inf")},
    {"margin_available_cash": -1}, {"net_cash": True}, {"evidence_digest": None},
    {"evidence_digest": " "}, {"parents": ("parent",)}, {"parent_targets": ("target",)},
])
def test_view_rejects_invalid_coordinates_types_and_missing_source_identity(changes):
    view, _ = _case()
    with pytest.raises(ValueError):
        replace(view, **changes)


def test_future_fact_and_quantity_valuation_overflow_are_rejected():
    future = replace(_fact(Situation.PROTECTION_DEBT), observed_at=NOW + timedelta(microseconds=1))
    with pytest.raises(ValueError, match="future"):
        _case((_parent(facts=(future,)),))
    with pytest.raises(ValueError, match="overflow"):
        _case((_parent(remaining_quantity=1e308),))


def _plan(**changes):
    values = dict(trade_campaign_id="campaign-a", campaign_revision=4, target_decision_revision=11,
                  target_binding_digest="allocation-11", reason="cancel-confirmation")
    values.update(changes)
    return CampaignActionPlan(**values)


@pytest.mark.parametrize("changes", [
    {"requested_quantity": -1}, {"requested_quantity": True}, {"requested_quantity": float("nan")},
    {"requested_quantity": float("inf")}, {"campaign_revision": True},
    {"cancel_requests": (("order",),)}, {"cancel_requests": (("order", "request", "extra"),)},
    {"cancel_requests": (("order", "one"), ("order", "two"))},
    {"cancel_requests": (("", "request"),)},
    {"cancel_requests": (("order", "request"),), "requested_quantity": 1},
    {"cancel_requests": (("order", "request"),), "planned_add_leg_id": "planned-rung"},
    pytest.param({"cancel_requests": ("ab",)}, id="string-is-not-order-request-pair"),
])
def test_action_plan_rejects_invalid_amounts_and_ambiguous_cancellation(changes):
    with pytest.raises(ValueError):
        _plan(**changes)


def test_models_are_frozen_and_cancel_plan_is_canonical_without_implied_quantity():
    view, target = _case()
    plan = _plan(cancel_requests=(("z-order", "z-request"), ("a-order", "a-request")))
    assert plan.cancel_requests == (("a-order", "a-request"), ("z-order", "z-request"))
    assert plan.requested_quantity is None and _plan(requested_quantity=0).requested_quantity == 0.0
    for instance, field, value in ((view, "revision", 5), (view.parents[0], "remaining_quantity", 0),
                                   (plan, "requested_quantity", 1)):
        with pytest.raises(FrozenInstanceError):
            setattr(instance, field, value)
    with pytest.raises(ValueError, match="TradeCampaignView"):
        propose_campaign_actions(None, target)
    with pytest.raises(ValueError, match="allocated campaign target"):
        propose_campaign_actions(view, None)


def test_zero_inventory_kill_cancels_increase_even_when_pending_equals_target():
    parent = _parent("killed", remaining_quantity=0, facts=(_fact(Situation.KILL_EXIT_REQUIRED),),
                     pending_orders=(_order("physical-entry", "increase", 20),))
    sibling = _parent("sibling", remaining_quantity=40)
    view, target = _case((parent, sibling), (20, 60))
    cancellation, = propose_campaign_actions(view, target)
    assert cancellation.action is ManageAction.CANCEL_RESTING
    assert cancellation.position_id == "killed"
    assert tuple(pair[0] for pair in cancellation.campaign_plan.cancel_requests) == ("physical-entry",)
    assert cancellation.campaign_plan.requested_quantity is None
    assert cancellation.campaign_plan.planned_add_leg_id is None
    waiting = replace(parent, pending_orders=(replace(parent.pending_orders[0], cancel_pending=True),))
    assert propose_campaign_actions(replace(view, parents=(waiting, sibling)), target) == ()


@pytest.mark.parametrize("situation", [Situation.ADVERSE_LIQUIDITY_SHIFT, Situation.TARGET_ZONE_REACHED])
@pytest.mark.parametrize("increase_state", ["absent", "open", "cancel_pending"])
def test_p2_p3_protection_preserves_pending_reduce_against_rising_target(situation, increase_state):
    reduce = _order("physical-protective-reduce", "reduce", 20)
    orders = (reduce,) if increase_state == "absent" else (reduce, _order(
        "physical-increase", "increase", 5, cancel_pending=increase_state == "cancel_pending"))
    protected = _parent("z-protected", facts=(_fact(situation),), pending_orders=orders)
    candidate = _parent("a-add", remaining_quantity=40)
    view, target = _case((candidate, protected), (60, 120))
    before = deepcopy(view)
    actions = propose_campaign_actions(view, target)
    if increase_state == "open":
        cancellation, = actions
        assert cancellation.action is ManageAction.CANCEL_RESTING
        assert cancellation.position_id == "z-protected"
        assert tuple(pair[0] for pair in cancellation.campaign_plan.cancel_requests) == ("physical-increase",)
        assert cancellation.campaign_plan.requested_quantity is None
        assert cancellation.campaign_plan.planned_add_leg_id is None
    else:
        assert actions == ()
    assert all(item.action is not ManageAction.ADD_PARTIAL for item in actions)
    assert view == before
    assert reduce.remaining_notional_usdt == 100.0 and not reduce.cancel_pending
    # The existing position lattice retains its reduction election; this controller
    # neither invents a partial quantity nor cancels that physical pending reduction.
    existing = resolve_manage_action(protected.position_id, "existing-position-frame",
                                     protected.position_version, protected.facts)
    assert existing.action is ManageAction.PARTIAL_EXIT
    assert existing.required_downstream_route is DownstreamRoute.RISK_REDUCE


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("delta,expected", [(.0005, 0), (.001, .001), (.0025, .002), (.005, .005)])
def test_optional_partial_preserves_grid_quantity_through_approval(side, delta, expected):
    from auto_trade.position.intent import build_reduce_directive
    from auto_trade.position.models import campaign_rebalance_bracket_digest
    from auto_trade.position.ports import ManageFrame, PositionSnapshot

    parent = _parent(side=side, remaining_quantity=.078)
    view, target = _case((parent,), (.078 - delta,), side=side)
    original = deepcopy((view, target))
    decisions = propose_campaign_actions(view, target)
    if expected == 0:
        assert decisions == ()
    else:
        decision, = decisions
        assert decision.action is ManageAction.PARTIAL_EXIT
        assert decision.campaign_plan.requested_quantity == expected
        assert decision.campaign_plan.rebalance_bracket_digest == campaign_rebalance_bracket_digest(view.rebalance_bracket)
        assert decision.campaign_plan.rebalance_bracket_version == view.rebalance_bracket.version
        frame = ManageFrame(frame_id="canonical-grid", observed_at=NOW, mark_price=PRICE,
            kill_exit_required=False, protected_quantity=.078, position=PositionSnapshot(
                position_id=parent.position_id, position_version=parent.position_version,
                symbol=view.symbol, side=side, entry_price=PRICE, open_quantity=.078,
                scenario_id="fixture-scenario", leg_id="fixture-leg"))
        directive = build_reduce_directive(decision, frame, issued_at=NOW, ttl_sec=30)
        assert directive.approval.quantity == expected
        assert directive.supersede.residual_quantity == .078 - expected
        if expected == .005:
            assert decision.proposed_geometry.exit_fraction * .078 != expected  # real float counterexample
        residual = replace(parent, remaining_quantity=.078 - expected)
        assert propose_campaign_actions(replace(view, parents=(residual,)), target) == ()
    assert (view, target) == original


@pytest.mark.parametrize("fault", ["missing", "future", "expired", "symbol", "margin"])
def test_unknown_bracket_blocks_only_optional_partial(fault):
    view, target = _case()
    bracket = view.rebalance_bracket
    bracket = {
        "missing": None,
        "future": replace(bracket, as_of=NOW + timedelta(microseconds=1)),
        "expired": replace(bracket, as_of=NOW - timedelta(minutes=2), expires_at=NOW - timedelta(microseconds=1)),
        "symbol": replace(bracket, symbol="ETHUSDT"),
        "margin": replace(bracket, margin_mode="cross"),
    }[fault]
    view = replace(view, rebalance_bracket=bracket)
    assert propose_campaign_actions(view, target) == ()
    closed_view, closed_target = _case(quantities=(0,), rebalance_bracket=bracket,
                                       rebalance_floor_notional_usdt=1e12)
    _only(closed_view, closed_target, ManageAction.FULL_EXIT, 100)
    for situation, action, priority in HARD_CASES:
        urgent = replace(view, parents=(replace(view.parents[0], facts=(_fact(situation),)),))
        decision, = propose_campaign_actions(urgent, None)
        assert (decision.action, decision.priority) == (action, priority)
        assert decision.campaign_plan.rebalance_bracket_digest is None


def test_partial_grid_does_not_import_entry_minimums_or_mutate_original_demand():
    parent = _desired_parent(quantity=.078, desired=.0725)
    view, target = _case((parent,), quantities=(.0725,))
    view = replace(view, rebalance_bracket=replace(view.rebalance_bracket,
        min_quantity=1000.0, min_notional=1e12))
    before = deepcopy(parent)
    decision = _only(view, target, ManageAction.PARTIAL_EXIT, .005)
    assert decision.campaign_plan.requested_quantity == .005
    assert decision.proposed_geometry.stop_price == 4.0
    assert parent == before and parent.desired_demand.desired_quantity == .0725
    remaining = .078 - .005
    assert .0725 <= remaining < .0725 + view.rebalance_bracket.step_size
    assert propose_campaign_actions(replace(view, parents=(replace(parent, remaining_quantity=remaining),)), target) == ()


def test_bracket_source_change_changes_partial_identity_without_changing_target():
    view, target = _case()
    first, = propose_campaign_actions(view, target)
    for change in ({"version": "brackets-v2"}, {"step_size": .002},
                   {"expires_at": view.rebalance_bracket.expires_at + timedelta(seconds=1)}):
        changed, = propose_campaign_actions(replace(view, rebalance_bracket=replace(view.rebalance_bracket, **change)), target)
        assert changed.campaign_plan.requested_quantity == first.campaign_plan.requested_quantity
        assert changed.campaign_plan.target_binding_digest == first.campaign_plan.target_binding_digest
        assert changed.campaign_plan.rebalance_bracket_digest != first.campaign_plan.rebalance_bracket_digest
        assert changed.decision_id != first.decision_id
