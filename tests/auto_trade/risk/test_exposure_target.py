"""DX05: conserving targets, executable residuals and cumulative campaign loss."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
import math

import pytest

from auto_trade.risk.joint_allocation import (
    AllocationOpportunity, AllocationResult, ExposureAllocationInput, absent_covariance,
    build_exposure_targets, entry_stop_risk_cash, evaluate_campaign_budget,
    increase_headroom, reconcile_exposure_target, solve_allocation,
)
from auto_trade.risk.models import (
    CampaignBudgetState, ExposureCoordinates, OpenPositionContext,
    ParentExposureTarget, PendingExposureOrder, PositionRisk, Side,
)

NOW = datetime(2026, 9, 11, 12, tzinfo=timezone.utc)


def allocation(weights):
    return AllocationResult(MappingProxyType(weights), {}, absent_covariance("fixture"),
                            sum(weights.values()), 10.0, "distribution-v1", "allocation-v1")


def leg(key="a", **changes):
    values = dict(allocation_key=key, campaign_id="campaign-a", symbol="BTCUSDT", side=Side.LONG,
                  as_of=NOW, portfolio_version=3, reservation_version=4, valuation_price=100.0,
                  filled_quantity=.4, pending_increase_quantity=0.0, risk_per_quantity_cash=10.0,
                  requested_increase_quantity=1.0, parent_position_id="parent-a", position_version=7)
    values.update(changes)
    return ExposureAllocationInput(**values)


def build(result, inputs, **changes):
    kwargs = dict(as_of=NOW, portfolio_version=3, reservation_version=4, decision_revision=5,
                  equity_cash=1000.0, risk_unit_cash=10.0,
                  source_state_digests={row.symbol: "source-v1" for row in inputs}, policy_version="exposure-v1")
    kwargs.update(changes)
    return build_exposure_targets(result, inputs, **kwargs)


def parent(target=40.0, **changes):
    values = dict(symbol="BTCUSDT", as_of=NOW, portfolio_version=3, reservation_version=4,
                  decision_revision=5, binding_digest="binding", policy_version="exposure-v1",
                  valuation_price=100.0, campaign_id="campaign-a", side=Side.LONG,
                  target_notional_usdt=target, parent_position_id="parent-a", position_version=7)
    values.update(changes)
    return ParentExposureTarget(**values)


def delta(target, filled, orders=(), **changes):
    values = dict(observed=ExposureCoordinates(**{name: getattr(target, name) for name in ExposureCoordinates.__dataclass_fields__}),
                  parent_position_id=target.parent_position_id, planned_leg_id=target.planned_leg_id,
                  position_version=target.position_version, side=target.side,
                  filled_notional_usdt=filled, pending_orders=orders)
    values.update(changes)
    return reconcile_exposure_target(target, **values)


def exposure_demand(**changes):
    from auto_trade.risk.models import ParentExposureDemand, ExposureDemandValidity
    values = dict(request_id="desired-a", parent_position_id="parent-a", symbol="BTCUSDT", side=Side.LONG,
        source_position_version=7, source_quantity=.4, source_pending_increase_quantity=0., desired_quantity=.16,
        source_decision_id="reduce-a", source_decision_digest="decision-digest", source_evidence_digest="source-proof",
        source_policy_version="normal-policy", available_at=NOW, validity_kind=ExposureDemandValidity.WINDOW,
        expires_at=NOW + timedelta(minutes=1))
    return ParentExposureDemand(**(values | changes))


def exposure_release(**changes):
    from auto_trade.risk.models import ParentExposureRelease, ExposureDemandValidity
    values = dict(request_id="release-a", parent_position_id="parent-a", supersedes_request_id="desired-a",
        increase_intent_id="add-a", increase_intent_payload_digest="original-full-intent", increase_parent_key=("position", "parent-a"),
        planned_leg_id="rung-new", source_kind="manage_decision", source_ref_id="add-decision",
        source_digest="original-source", source_evidence_digest="new-market-proof", available_at=NOW,
        validity_kind=ExposureDemandValidity.WINDOW, expires_at=NOW+timedelta(seconds=20))
    return ParentExposureRelease(**(values | changes))


@pytest.mark.parametrize("disposition,weight,expected", [
    ("conditional", .2, 60), ("conditional", 0., 16), ("unknown", .2, None),
    ("restored", .2, 16), ("consumed", 0., 40)])
def test_release_projects_original_allocation_and_keeps_D(disposition, weight, expected):
    from auto_trade.risk.models import ExposureReleaseDisposition
    demand, release = exposure_demand(), exposure_release()
    row = leg("add-a", desired_exposure=demand, desired_release=release,
              release_disposition=ExposureReleaseDisposition(disposition))
    result = allocation({"add-a":weight, "b":.3})
    target = build(result, [row, leg("b", parent_position_id="parent-b", campaign_id="campaign-b")])
    assert target.parents[0].target_notional_usdt == expected
    assert target.parents[0].requested_notional_usdt == 16
    assert target.parents[1].target_notional_usdt == 70
    assert result.weights == {"add-a":weight, "b":.3}
    assert target.symbols[0].target_long_notional_usdt == (None if expected is None else expected+70)


def test_release_new_physical_leg_relation_conserves_owners_without_transferring_base():
    from auto_trade.risk.models import ExposureReleaseDisposition
    release = exposure_release(increase_parent_key=("planned_leg", "physical-new"), source_kind="scenario_candidate")
    prior = leg(None, desired_exposure=exposure_demand(), desired_release=release,
        release_disposition=ExposureReleaseDisposition.CONDITIONAL)
    new = leg("add-a", filled_quantity=0, parent_position_id=None, planned_leg_id="physical-new", position_version=None,
        desired_release=release, release_disposition=ExposureReleaseDisposition.CONDITIONAL)
    target = build(allocation({"add-a":.2}), [prior, new])
    by_key = {p.parent_key:p for p in target.parents}
    assert by_key[("position", "parent-a")].target_notional_usdt == 40
    assert by_key[("planned_leg", "physical-new")].target_notional_usdt == 20
    assert target.symbols[0].target_long_notional_usdt == 60
    with pytest.raises(ValueError, match="crosses"):
        build(allocation({"add-a":.2}), [prior, replace(new, campaign_id="foreign-root")])


@pytest.mark.parametrize("kind", ["expired", "unknown_conversion", "missing_result", "terminal", "unknown_D", "owner", "identity"])
def test_release_boundary_never_invents_permission(kind):
    from auto_trade.risk.models import ExposureReleaseDisposition
    demand, release = exposure_demand(), exposure_release()
    now = release.expires_at if kind == "expired" else NOW
    changes = dict(as_of=now, desired_exposure=demand, desired_release=release,
                   release_disposition=ExposureReleaseDisposition.CONDITIONAL)
    if kind == "unknown_conversion": changes["risk_per_quantity_cash"] = None
    if kind in ("terminal", "unknown_D"):
        changes["desired_exposure"] = replace(demand, desired_quantity=0 if kind == "terminal" else None)
    if kind == "owner": changes["desired_release"] = replace(release, parent_position_id="foreign")
    if kind == "identity": changes["desired_release"] = replace(release, increase_intent_id="foreign")
    if kind in ("terminal", "unknown_D", "owner", "identity"):
        with pytest.raises(ValueError): leg("add-a", **changes)
        return
    targets = build(None if kind == "missing_result" else allocation({"add-a":.2}), [leg("add-a", **changes)], as_of=now)
    assert targets.parents[0].target_notional_usdt == (16 if kind == "expired" else None)


def test_absolute_demand_survives_partial_current_version_without_releasing_solved_risk():
    demand = exposure_demand()
    rows = [leg(None, filled_quantity=.32, position_version=8, desired_exposure=demand),
            leg("b", parent_position_id="parent-b", campaign_id="campaign-b")]
    result = allocation({"b": .2})
    targets = build(result, rows)
    assert targets.parents[0].target_notional_usdt == 16
    assert targets.parents[1].target_notional_usdt == 60
    assert targets.symbols[0].gross_notional_usdt == 76
    assert targets.symbols[0].approved_risk_capacity_cash == 2
    remaining = delta(targets.parents[0], 32, (PendingExposureOrder("native", "reduce", 16),))
    assert remaining.cancel_requests == () and remaining.reduce_notional_usdt == 0
    assert result.weights == {"b": .2} and demand.source_quantity == .4


@pytest.mark.parametrize("desired", [None, 0, .16])
def test_demand_expiry_exact_preserves_recorded_absolute_request(desired):
    demand = exposure_demand(desired_quantity=desired)
    row = leg(None, as_of=demand.expires_at, desired_exposure=demand)
    result = build(allocation({}), [row], as_of=row.as_of)
    assert result.parents[0].target_notional_usdt is None
    assert result.parents[0].requested_notional_usdt == (None if desired is None else desired * 100)
    assert result.symbols[0].target_long_notional_usdt is None
    proposal = delta(result.parents[0], 40, (PendingExposureOrder("native", "reduce", 24),))
    assert proposal.cancel_requests == () and proposal.reduce_notional_usdt == 0


def test_episode_demand_does_not_readd_external_overclose_and_zero_is_explicit():
    from auto_trade.risk.models import ExposureDemandValidity
    demand = exposure_demand(validity_kind=ExposureDemandValidity.EPISODE, expires_at=None, episode_id="episode-a")
    row = leg(None, as_of=NOW+timedelta(days=2), filled_quantity=.1, position_version=9, desired_exposure=demand)
    target = build(allocation({}), [row], as_of=row.as_of).parents[0]
    assert target.target_notional_usdt == 10 and target.requested_notional_usdt == 16
    assert delta(target, 10).increase_notional_usdt == 0
    flat = build(allocation({}), [replace(row, desired_exposure=replace(demand, desired_quantity=0))], as_of=row.as_of)
    assert flat.parents[0].target_notional_usdt == 0
    assert build(None, [row], as_of=row.as_of).parents[0].target_notional_usdt is None


@pytest.mark.parametrize("changes", [{"desired_quantity":float("nan")}, {"desired_quantity":-.1},
    {"source_pending_increase_quantity":None}, {"source_quantity":True}, {"desired_quantity":.5},
    {"validity_kind":"window"}, {"expires_at":None}, {"expires_at":NOW},
    {"episode_id":"not-a-window"}, {"supersedes_request_id":"desired-a"}, {"source_position_version":True}])
def test_demand_rejects_unknown_source_math_and_invalid_validity(changes):
    with pytest.raises(ValueError):
        exposure_demand(**changes)


@pytest.mark.parametrize("changes", [{"parent_position_id":"other"}, {"side":Side.SHORT},
    {"available_at":NOW+timedelta(seconds=1)}, {"source_position_version":8}])
def test_demand_cannot_splice_parent_side_or_future_source(changes):
    with pytest.raises(ValueError):
        leg(None, desired_exposure=exposure_demand(**changes))


def test_demand_is_immutable_bound_into_target_and_cannot_free_allocate():
    demand = exposure_demand()
    with pytest.raises(FrozenInstanceError):
        demand.desired_quantity = 0
    with pytest.raises(ValueError, match="free increase"):
        leg("a", desired_exposure=demand)
    first = build(allocation({}), [leg(None, desired_exposure=demand)])
    second = build(allocation({}), [leg(None, desired_exposure=replace(demand, source_evidence_digest="changed"))])
    assert first.parents[0].binding_digest != second.parents[0].binding_digest


@pytest.mark.parametrize("notional", [1e-12, 1.0, 2995.2, 1e12])
@pytest.mark.parametrize("direction", [-1, 1])
def test_reconciliation_roundoff_does_not_create_a_new_economic_action(notional, direction):
    filled = math.nextafter(notional, math.inf if direction > 0 else 0.0)
    result = delta(parent(notional), filled)
    assert result.increase_notional_usdt == result.reduce_notional_usdt == 0
    assert result.cancel_requests == ()
    assert result.reason == "target_already_committed"
    # A real difference outside representational roundoff remains actionable,
    # including small amounts when the caller supplied no economic lot floor.
    changed = notional + direction * 16 * math.ulp(notional)
    material = delta(parent(notional), changed)
    assert (material.reduce_notional_usdt if direction > 0 else material.increase_notional_usdt) > 0


@pytest.mark.parametrize("kind,target,filled", [("increase", .3, .1), ("reduce", .1, .3)])
def test_pending_residual_roundoff_is_not_a_cancel_request(kind, target, filled):
    order = PendingExposureOrder("pending", kind, .2)
    result = delta(parent(target), filled, (order,))
    assert result.cancel_requests == ()
    assert result.increase_notional_usdt == result.reduce_notional_usdt == 0
    over = replace(order, remaining_notional_usdt=.2 + 16 * math.ulp(.3))
    assert len(delta(parent(target), filled, (over,)).cancel_requests) == 1


def test_emergency_still_closes_every_actual_positive_residual():
    result = delta(parent(1e-18), 1e-18, emergency=True)
    assert result.reduce_notional_usdt == 1e-18
    assert result.reason == "emergency_reduce"


def test_existing_allocation_funds_each_parent_once_without_weight_to_mu_conversion():
    rows = (leg(), leg("b", campaign_id="campaign-b", parent_position_id="parent-b"))
    solved = allocation({"a": .1, "b": .1})
    targets = build(solved, rows)
    assert targets.symbols[0].target_long_notional_usdt == pytest.approx(100.0)
    assert [row.target_notional_usdt for row in targets.campaigns] == pytest.approx([50, 50])
    assert sum(delta(row, 40).increase_notional_usdt for row in targets.parents) == pytest.approx(20)
    assert [row.unallocated_notional_usdt for row in targets.parents] == pytest.approx([90, 90])
    assert targets.symbols[0].approved_risk_capacity_cash == pytest.approx(2.0)
    assert targets.symbols[0].direction_preference is None
    assert build(solved, tuple(reversed(rows))) == targets
    assert solved.weights == {"a": .1, "b": .1}


def test_real_existing_solver_output_is_consumed_without_reoptimization():
    solved = solve_allocation((AllocationOpportunity("a", "BTCUSDT", "long", .1, .2, "setup"),),
                              absent_covariance("fixture"), capital_r=.2)
    target = build(solved, (leg(),)).parents[0]
    assert target.target_notional_usdt == pytest.approx(40 + solved.weight_for("a") * 10 / 10 * 100)


def test_multiple_columns_share_one_parent_commitment_and_preserve_pending_increase():
    rows = (leg(pending_increase_quantity=.2), leg("b", pending_increase_quantity=.2))
    targets = build(allocation({"a": .1, "b": .2}), rows)
    assert len(targets.parents) == 1
    assert targets.parents[0].target_notional_usdt == pytest.approx(90)
    assert targets.symbols[0].target_long_notional_usdt == pytest.approx(90)


def test_zero_r_retains_inventory_unknown_result_never_fabricates_flat():
    rows = (leg(),)
    assert build(allocation({"a": 0}), rows).parents[0].target_notional_usdt == 40
    unknown = build(None, rows)
    assert unknown.parents[0].target_notional_usdt is None
    assert unknown.symbols[0].target_long_notional_usdt is None
    assert unknown.symbols[0].gross_notional_usdt is None
    assert delta(unknown.parents[0], 40).reason == "target_unavailable"
    assert delta(parent(0), 40).reduce_notional_usdt == 40


def test_incumbent_only_and_first_entry_have_distinct_parent_identity():
    incumbent = leg(None, requested_increase_quantity=0)
    planned = leg("b", parent_position_id=None, planned_leg_id="parent-a", position_version=None,
                  filled_quantity=0, campaign_id="campaign-b")
    targets = build(allocation({"b": .1}), (incumbent, planned))
    assert {row.parent_key for row in targets.parents} == {("position", "parent-a"), ("planned_leg", "parent-a")}
    assert targets.symbols[0].target_long_notional_usdt == pytest.approx(50)


def test_unknown_r_conversion_does_not_become_zero_or_release_existing_risk():
    rows = (leg(risk_per_quantity_cash=None),)
    assert build(allocation({"a": .1}), rows).parents[0].target_notional_usdt is None
    assert build(allocation({"a": 0}), rows).parents[0].target_notional_usdt == 40


def test_hedged_zero_net_keeps_gross_and_leveraged_notional():
    rows = (leg(filled_quantity=10), leg("b", campaign_id="hedge", parent_position_id="short-parent",
                                           side=Side.SHORT, filled_quantity=10))
    target = build(allocation({"a": 0, "b": 0}), rows, equity_cash=100).symbols[0]
    assert target.net_notional_usdt == 0
    assert target.gross_notional_usdt == 2000
    assert target.gross_notional_usdt / target.equity_cash == 20


@pytest.mark.parametrize("field,value", [
    ("as_of", NOW + timedelta(seconds=1)), ("portfolio_version", 99), ("reservation_version", 99),
])
def test_input_shared_clock_and_versions_are_exact(field, value):
    with pytest.raises(ValueError, match="snapshot/version"):
        build(allocation({"a": 0}), (leg(**{field: value}),))


@pytest.mark.parametrize("field,value", [
    ("target_notional_usdt", float("nan")), ("target_notional_usdt", float("inf")),
    ("target_notional_usdt", -1), ("target_notional_usdt", True), ("unit", "BTC"),
    ("portfolio_version", True), ("reservation_version", -1), ("position_version", None),
    ("decision_revision", 1.0), ("as_of", NOW.replace(tzinfo=None)), ("valuation_price", 0),
])
def test_invalid_target_contracts_fail_at_construction(field, value):
    with pytest.raises(ValueError):
        parent(**{field: value})


def test_free_column_ownership_and_parent_facts_cannot_be_duplicated_or_spliced():
    with pytest.raises(ValueError, match="more than once"):
        build(allocation({"a": .1}), (leg(), leg(campaign_id="other", parent_position_id="other")))
    with pytest.raises(ValueError, match="every free"):
        build(allocation({"a": .1, "b": .1}), (leg(),))
    with pytest.raises(ValueError, match="conflicting"):
        build(allocation({"a": .1, "b": .1}), (leg(), leg("b", filled_quantity=.5)))
    with pytest.raises(ValueError, match="conflicting"):
        build(allocation({"a": .1, "b": .1}), (leg(), leg("b", campaign_id="alias")))
    with pytest.raises(ValueError, match="valuation"):
        build(allocation({"a": .1, "b": .1}), (leg(), leg("b", parent_position_id="other", valuation_price=101)))


def test_target_set_is_immutable_and_rejects_nonconserving_or_mixed_vectors():
    original = build(allocation({"a": .1}), (leg(),))
    with pytest.raises(FrozenInstanceError):
        original.parents[0].target_notional_usdt = 100
    with pytest.raises(ValueError, match="conservation"):
        replace(original, parents=(replace(original.parents[0], target_notional_usdt=49),))
    with pytest.raises(ValueError, match="mixed"):
        replace(original, parents=(replace(original.parents[0], binding_digest="other"),))
    with pytest.raises(ValueError, match="multiple campaigns"):
        replace(original, parents=original.parents * 2)


def test_target_binding_covers_versions_sources_conversion_and_asof():
    result = allocation({"a": .1})
    base = build(result, (leg(),))
    assert build(result, (leg(),), decision_revision=6).symbols[0].binding_digest != base.symbols[0].binding_digest
    assert build(result, (leg(),), source_state_digests={"BTCUSDT": "source-v2"}).symbols[0].binding_digest != base.symbols[0].binding_digest
    assert build(result, (leg(risk_per_quantity_cash=20),)).symbols[0].binding_digest != base.symbols[0].binding_digest
    with pytest.raises(ValueError, match="future"):
        build(replace(result, covariance=replace(result.covariance, window_end=NOW+timedelta(seconds=1))), (leg(),))


@pytest.mark.parametrize("target,filled,pending,expected", [(100,40,60,0), (100,60,40,0), (40,40,60,0), (100,40,20,40)])
def test_increase_headroom_is_only_the_uncommitted_increase(target, filled, pending, expected):
    assert increase_headroom(target, filled, pending) == expected


@pytest.mark.parametrize("bad", [None, True, -1, float("nan"), float("inf")])
def test_headroom_never_swallows_invalid_numbers_as_zero(bad):
    with pytest.raises(ValueError):
        increase_headroom(bad, 40, 0)


def test_cancel_increase_before_ordinary_reduction_and_keep_live_reservation():
    order = PendingExposureOrder("buy", "increase", 60)
    proposal = delta(parent(40), 40, (order,))
    assert [row[0] for row in proposal.cancel_requests] == ["buy"]
    assert proposal.increase_notional_usdt == proposal.reduce_notional_usdt == 0
    waiting = delta(parent(40), 40, (replace(order, cancel_pending=True),))
    assert waiting.cancel_requests == proposal.cancel_requests
    assert waiting.reason == "cancel_confirmation_pending"
    assert delta(parent(40), 40).reason == "target_already_committed"


def test_pending_reduction_is_not_requested_twice_and_conflicting_reduction_cancels_first():
    order = PendingExposureOrder("sell", "reduce", 60)
    assert delta(parent(40), 100, (order,)).reduce_notional_usdt == 0
    proposal = delta(parent(100), 40, (PendingExposureOrder("sell", "reduce", 20),))
    assert proposal.increase_notional_usdt == proposal.reduce_notional_usdt == 0
    assert proposal.cancel_requests
    assert delta(parent(40), 100, (replace(order, remaining_notional_usdt=20),)).reduce_notional_usdt == 40


def test_emergency_and_late_fill_only_protect_actual_uncovered_inventory():
    target = parent(0)
    inc = PendingExposureOrder("buy", "increase", 60, True)
    first = delta(target, 40, (inc,), emergency=True)
    assert first.cancel_requests and first.reduce_notional_usdt == 40
    # Original reduce has not yet filled. A late 20 fill creates just 20 new uncovered notional.
    late = delta(target, 60, (replace(inc, remaining_notional_usdt=40), PendingExposureOrder("protect", "reduce", 40)), emergency=True)
    assert late.reduce_notional_usdt == 20
    assert delta(target, 20, (), emergency=True).reduce_notional_usdt == 20
    assert delta(parent(None), 40, emergency=True).reduce_notional_usdt == 40


def test_equivalent_confirmed_ledgers_and_reordered_orders_have_identical_actions():
    target = parent(40)
    orders = (PendingExposureOrder("b", "increase", 20), PendingExposureOrder("a", "increase", 40))
    assert delta(target, 40, orders) == delta(target, 40, tuple(reversed(orders)))
    assert delta(target, 60) == delta(target, 60, (PendingExposureOrder("cancelled", "increase", 0),))
    with pytest.raises(ValueError, match="duplicate"):
        delta(target, 40, (orders[0], orders[0]))


def test_deadband_preserves_reason_and_emergency_bypasses_it():
    assert delta(parent(40), 41, rebalance_floor_notional_usdt=2).reason == "below_rebalance_cost_or_lot_floor"
    assert delta(parent(0), 1, emergency=True, rebalance_floor_notional_usdt=2).reduce_notional_usdt == 1


def test_the_deadband_is_applied_before_a_cancellation_is_generated():
    """U3 / A1-10: an ordinary drift inside the floor must not kill a live increase order.

    Counter-example: target 40, filled 39, a working increase of 2, floor 5. Headroom is 1, so
    the order over-shoots its headroom by 1 — but once it fills the parent holds 41, which is
    inside the very band the floor declares not worth trading. Cancelling the whole 2 for that
    1 is churn the deadband exists to prevent (and the bottom-of-function floor would have
    refused to trade the 1 back, so the old ordering contradicted itself).
    """
    order = PendingExposureOrder("buy", "increase", 2)
    inside = delta(parent(40), 39, (order,), rebalance_floor_notional_usdt=5)
    assert inside.cancel_requests == ()
    assert inside.increase_notional_usdt == inside.reduce_notional_usdt == 0
    assert inside.reason == "below_rebalance_cost_or_lot_floor"

    # OUTSIDE the band the old behaviour is unchanged: the over-shoot is real churn.
    outside = delta(parent(40), 39, (PendingExposureOrder("buy", "increase", 20),),
                    rebalance_floor_notional_usdt=5)
    assert [row[0] for row in outside.cancel_requests] == ["buy"]
    assert outside.reason == "cancel_confirmation_pending"

    # No floor supplied (the live default, and every terminal close) = byte-identical to before.
    assert delta(parent(40), 39, (order,)) == delta(parent(40), 39, (order,),
                                                   rebalance_floor_notional_usdt=0)


def test_the_deadband_never_shields_a_zero_target_or_large_opposing_orders():
    """REFUTE 반례 2건: 순(net) 표류만 보면 deadband 가 잘못된 것을 가려준다.

    ① 목표 0(=평탄화 지시)인데 대기 축소가 상쇄해 순 표류가 작을 수 있다 —
       ``terminal_close`` 는 축소가 이미 걸려 있으면 False 라 floor 가 살아 있고, 순 판정만
       쓰면 **목표 0 을 향해 걸려 있는 증가 주문**을 그대로 둔다.
    ② 크기가 큰 증가·축소가 서로 상쇄해 순 표류가 작을 수 있다 — 체결 경로에서는 ±(그 크기)
       만큼 목표를 벗어나며, 그것이 바로 취소 루프가 존재하는 이유인 churn 이다.
    """
    inc, red = PendingExposureOrder("buy", "increase", 2), PendingExposureOrder("sell", "reduce", 3)
    zero_target = delta(parent(0.0), 3, (inc, red), rebalance_floor_notional_usdt=5)
    assert [row[0] for row in zero_target.cancel_requests] == ["buy"]

    big_inc = PendingExposureOrder("buy", "increase", 10)
    big_red = PendingExposureOrder("sell", "reduce", 13)
    netted = delta(parent(100.0), 100, (big_inc, big_red), rebalance_floor_notional_usdt=5)
    assert sorted(row[0] for row in netted.cancel_requests) == ["buy", "sell"]
    assert netted.reason == "cancel_confirmation_pending"


def test_the_pre_existing_amount_floor_is_still_reachable():
    """REFUTE F-3: 새 분기가 바닥의 금액 floor 를 죽은 코드로 만들지 않았는지."""
    # desired == 0 excludes the new branch, so the ordinary reduce still meets the amount floor.
    shrunk = delta(parent(0.0), 3, (), rebalance_floor_notional_usdt=5)
    assert shrunk.reason == "below_rebalance_cost_or_lot_floor"
    assert shrunk.increase_notional_usdt == shrunk.reduce_notional_usdt == 0


def test_the_deadband_never_defers_an_emergency_or_a_real_reduction():
    """위험 상한 위반은 deadband 대상이 아니다 — 보호 레인은 그대로 즉시 처리한다."""
    inc = PendingExposureOrder("buy", "increase", 2)
    urgent = delta(parent(0), 39, (inc,), emergency=True, rebalance_floor_notional_usdt=1e9)
    assert [row[0] for row in urgent.cancel_requests] == ["buy"]
    assert urgent.reduce_notional_usdt == 39

    # An ordinary over-position far outside the band still reduces (and cancels the conflicting
    # increase first), exactly as before.
    over = delta(parent(40), 50, (inc,), rebalance_floor_notional_usdt=5)
    assert [row[0] for row in over.cancel_requests] == ["buy"]
    assert over.reason == "cancel_confirmation_pending"


def test_a_published_target_is_an_incremental_cap_over_what_the_parent_already_holds():
    """U3: target = 현재 보유(체결+대기) + 이번 해가 준 증분. 그래서 한 번만 물린다.

    ``increase_headroom`` (the reducer's own conversion back to a buyable amount) must return
    EXACTLY the solved increment and nothing else: if the target were absolute, or folded the
    base in twice, this identity breaks and the ADD lane would be allowed to re-buy inventory
    the parent already owns.
    """
    result = allocation({"a": .1})
    row = leg()
    targets = build(result, (row,))
    published = targets.parents[0]

    base = (row.filled_quantity + row.pending_increase_quantity) * row.valuation_price
    increment = result.weights["a"] * 10.0 / row.risk_per_quantity_cash * row.valuation_price
    # THE assertion that exercises production: ``build_exposure_targets`` publishes
    # current-holdings + this solve's increment, not an absolute number and not base twice.
    assert published.target_notional_usdt == pytest.approx(base + increment)
    # The two below are ALGEBRA on that identity, kept as executable documentation of what the
    # incremental cap means downstream — they cannot fail while the assertion above holds, so
    # they are not coverage (quant REFUTE F-13, 2026-09-13).
    assert increase_headroom(
        published.target_notional_usdt, base, 0.0
    ) == pytest.approx(increment)
    assert increase_headroom(published.target_notional_usdt, base + increment, 0.0) == 0.0


@pytest.mark.parametrize("changes", [{"position_version": 8}, {"parent_position_id": "other"}, {"side": Side.SHORT}])
def test_reducer_requires_the_exact_parent(changes):
    with pytest.raises(ValueError, match="parent"):
        delta(parent(40), 40, **changes)


def active(**changes):
    values = dict(position_id="p", position_version=1, symbol="BTCUSDT", side=Side.LONG,
                  open_quantity=1.0, entry_price=100.0, current_stop=90.0, leverage=2.0)
    values.update(changes)
    return OpenPositionContext(**values)


def budget(state=None, **changes):
    values = dict(realized_pnl_cash=0.0, paid_fee_cash=0.0, signed_funding_cash=0.0,
                  active_positions=(), pending_risk_cash=0.0, remaining_cost_tail_cash=0.0)
    values.update(changes)
    return evaluate_campaign_budget(state or CampaignBudgetState("root", 10.0, 0.0, "budget-v1"), **values)


def test_budget_uses_entry_cost_to_stop_not_mark_to_stop():
    heat_position = PositionRisk("p", "BTCUSDT", Side.LONG, 1, 100, 92, 90, 2, "majors", position_version=1)
    assert heat_position.risk_cash == 2
    result = budget(active_positions=(active(),))  # entry100/mark92/stop90 => active10, never2.
    assert result.active_stop_risk_cash == 10
    assert result.remaining_risk_cash == 0
    assert result.reason == "campaign_budget_exhausted"


def test_pending_to_active_partial_fill_conserves_risk_and_only_actual_cost_uses_loss():
    waiting = budget(pending_risk_cash=10)
    partial = budget(active_positions=(active(open_quantity=.4),), pending_risk_cash=6)
    assert waiting.remaining_risk_cash == partial.remaining_risk_cash == 0
    assert partial.state.loss_high_water_cash == 0
    charged = budget(partial.state, active_positions=(active(open_quantity=.4),), pending_risk_cash=6, paid_fee_cash=.2)
    assert charged.state.loss_high_water_cash == .2
    assert charged.reason == "campaign_budget_exceeded"


def test_zero_fill_attempts_never_consume_loss_and_profit_never_refills_old_loss_budget():
    state = CampaignBudgetState("root", 10, 0, "budget-v1")
    for _ in range(10):
        state = budget(state, pending_risk_cash=10).state
        state = budget(state).state
    assert state.loss_high_water_cash == 0
    loss = budget(state, realized_pnl_cash=-3)
    recovered = budget(loss.state, realized_pnl_cash=20)
    assert recovered.state.loss_high_water_cash == 3
    assert recovered.state.initial_risk_budget_cash == 10
    assert recovered.remaining_risk_cash == 7
    assert recovered.state.thesis_root_id == "root"
    assert budget(recovered.state, realized_pnl_cash=20) == recovered


def test_paid_fee_signed_funding_and_unpaid_tail_are_distinct_cash_terms():
    result = budget(realized_pnl_cash=-1, paid_fee_cash=2, signed_funding_cash=.5,
                    pending_risk_cash=1, remaining_cost_tail_cash=.5)
    assert result.net_realized_cash == -2.5
    assert result.state.loss_high_water_cash == 2.5
    assert result.remaining_risk_cash == 6
    assert budget(signed_funding_cash=-2).state.loss_high_water_cash == 2


def test_long_short_and_profit_side_stops_are_symmetric_without_netting_hedge_loss():
    assert entry_stop_risk_cash(quantity=2, entry_price=100, stop_price=110, side=Side.SHORT) == 20
    assert entry_stop_risk_cash(quantity=2, entry_price=100, stop_price=90, side=Side.SHORT) == 0
    assert entry_stop_risk_cash(quantity=2, entry_price=100, stop_price=110, side=Side.LONG) == 0
    result = budget(active_positions=(active(), active(position_id="short", side=Side.SHORT, current_stop=110)))
    assert result.active_stop_risk_cash == 20
    assert result.reason == "campaign_budget_exceeded"


@pytest.mark.parametrize("changes", [{"paid_fee_cash": None}, {"realized_pnl_cash": None},
                                   {"signed_funding_cash": None}, {"pending_risk_cash": None},
                                   {"remaining_cost_tail_cash": None}, {"active_positions": (active(current_stop=None),)}])
def test_unmeasured_budget_input_never_fabricates_capacity(changes):
    result = budget(**changes)
    assert result.remaining_risk_cash is None
    assert result.reason == "campaign_risk_unavailable"


def test_duplicate_parent_budget_and_nonfinite_cash_are_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        budget(active_positions=(active(), active()))
    for bad in (True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            budget(realized_pnl_cash=bad)
    with pytest.raises(ValueError):
        budget(paid_fee_cash=-1)


def test_campaign_symbol_ownership_and_requested_cap_are_not_silently_relaxed():
    with pytest.raises(ValueError, match="multiple symbols"):
        build(allocation({"a": .1, "b": .1}), (leg(), leg("b", symbol="ETHUSDT", parent_position_id="eth")))
    with pytest.raises(ValueError, match="declared request"):
        build(allocation({"a": .1}), (leg(requested_increase_quantity=.01),))
    with pytest.raises(ValueError, match="capital"):
        build(replace(allocation({"a": .1}), capital_r=.01), (leg(),))
    with pytest.raises(ValueError, match="total"):
        build(replace(allocation({"a": .1}), allocated_r=.2), (leg(),))


@pytest.mark.parametrize("field,value", [("reservation_version", 5), ("portfolio_version", 4),
                                       ("as_of", NOW+timedelta(seconds=1)), ("valuation_price", 101),
                                       ("binding_digest", "other"), ("decision_revision", 6)])
def test_reducer_rejects_spliced_valuation_and_shared_versions(field, value):
    target = parent(40)
    observed = ExposureCoordinates(**{name: getattr(target, name) for name in ExposureCoordinates.__dataclass_fields__})
    with pytest.raises(ValueError, match="snapshot"):
        delta(target, 40, observed=replace(observed, **{field: value}))


def test_parent_risk_version_cannot_be_a_boolean_even_if_numerically_equal():
    with pytest.raises(ValueError, match="position_version"):
        delta(parent(40, position_version=1), 40, position_version=True)
    with pytest.raises(ValueError, match="position_version"):
        active(position_version=True)


def test_reducer_residual_bounds_over_grid_and_partial_fill_path():
    for target_amount in (0, 40, 100):
        for filled in (0, 20, 40, 100):
            for inc in (0, 20, 60):
                for red in (0, 20, 60):
                    orders = (PendingExposureOrder("i", "increase", inc), PendingExposureOrder("r", "reduce", red))
                    ordinary = delta(parent(target_amount), filled, orders)
                    protective = delta(parent(target_amount), filled, orders, emergency=True)
                    assert ordinary.reduce_notional_usdt <= max(0, filled-red)
                    assert protective.reduce_notional_usdt == max(0, filled-red)
                    assert protective.increase_notional_usdt == 0
                    if ordinary.cancel_requests:
                        assert ordinary.increase_notional_usdt == ordinary.reduce_notional_usdt == 0
                    if ordinary.increase_notional_usdt:
                        assert red == 0
                        assert filled+inc+ordinary.increase_notional_usdt <= target_amount


def test_cumulative_losses_never_fall_even_after_recovery_and_cost_only_events():
    state = CampaignBudgetState("same-root", 10, 0, "budget-v1")
    for pnl, fee, funding, expected_loss in ((0,0,0,0), (0,1,0,1), (-2,1,-1,4), (20,1,1,4), (-7,1,0,8)):
        evaluation = budget(state, realized_pnl_cash=pnl, paid_fee_cash=fee, signed_funding_cash=funding)
        state = evaluation.state
        assert state.loss_high_water_cash == expected_loss
        assert state.initial_risk_budget_cash == 10
        assert evaluation.remaining_risk_cash == 10-expected_loss
