"""DX08 actual cash/deployed risk, identity coverage, and tmp SQLite producers."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.execution.models import OrderAction, build_reduce_order
from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.research.learn.attribution import aggregate_trade_campaign_economics, attribute_position
from tests.auto_trade.research.learn.test_attribution import NOW, _fill
from tests.auto_trade.storage.test_causal_clock_regression import effect_funding_case


AT = NOW + timedelta(hours=2)


def _entry(event="entry", parent="alias-a:leg-1", *, quantity=1.0, risk=10.0, fee=1.0):
    return _fill(event, OrderAction.ENTRY, quantity, NOW, position_id=parent,
                 initial_risk_cash=risk, fee_quote=fee)


def _exit(event="exit", parent="alias-a:leg-1", *, quantity=1.0, risk=10.0,
          pnl=14.0, fee=1.0, entry_fee=1.0, funding=0.0):
    net = pnl - fee - entry_fee + funding
    return replace(_fill(event, OrderAction.REDUCE, quantity, NOW + timedelta(hours=1), position_id=parent,
        initial_risk_cash=risk, realized_pnl=pnl, fee_quote=fee, allocated_entry_fee_quote=entry_fee,
        net_pnl=net, net_r=net / risk if risk else None), allocated_funding_quote=funding)


def _source(fills, *, funded_empty_parent=None, funding=0.0, metadata=True):
    """Explicit synthetic source contract; real producer coverage is tested below."""
    parents = sorted({f.position_id for f in fills} | ({funded_empty_parent} if funded_empty_parent else set()))
    layers = []
    for parent in parents:
        own = tuple(f for f in fills if f.position_id == parent)
        entries = tuple(f for f in own if f.action in (OrderAction.ENTRY, OrderAction.ADD))
        exits = tuple(f for f in own if f.action in (OrderAction.REDUCE, OrderAction.PROTECT))
        funded = sum(f.initial_risk_cash for f in entries)
        allocated = sum(f.initial_risk_cash for f in exits)
        quantity = sum(f.quantity for f in entries) - sum(f.quantity for f in exits)
        row = dict(layer_id="layer:" + parent, parent_position_id=parent, trade_campaign_id="campaign-real",
            written_at=NOW.timestamp(), visible_at=NOW.timestamp(), fill_ids=[f.event_id for f in own],
            open_qty=quantity, funded_initial_risk_cash=funded, allocated_initial_risk_cash=allocated,
            remaining_initial_risk_cash=funded-allocated, remaining_accounting_basis_price=100.0 if quantity else None,
            remaining_accounting_cost_cash=quantity*100, realized_pnl=sum(f.realized_pnl for f in own),
            fee_cash=sum(f.fee_quote for f in own), net_pnl=sum(f.net_pnl for f in exits if f.net_pnl is not None))
        if metadata:
            row["fill_allocations"] = [dict(event_id=f.event_id, share=1.0,
                signed_quantity=f.quantity if f in entries else -f.quantity) for f in own]
        layers.append(row)
    campaign = dict(trade_campaign_id="campaign-real", thesis_root_id="same-origin-root", scenario_id="canonical-scenario",
        initial_risk_budget_cash=9999.0, as_of=AT.isoformat(), written_at=NOW.timestamp(), visible_at=NOW.timestamp(),
        provenance="recorded", layers=layers, realized_pnl=sum(f.realized_pnl for f in fills),
        fee_cash=sum(f.fee_quote for f in fills),
        cumulative_net_cash=sum(f.realized_pnl-f.fee_quote for f in fills)+funding)
    if metadata:
        campaign.update(signed_funding_cash=funding, funding_complete=True, order_coverage_complete=True, pending_order_ids=[])
    attrs = tuple(attribute_position(position_id=parent, records=(), fills=tuple(f for f in fills if f.position_id == parent))
                  for parent in parents)
    return campaign, attrs


def _aggregate(campaign, attrs, fills, *, as_of=AT):
    return aggregate_trade_campaign_economics(attrs, campaign["layers"], campaign=campaign, fills=fills, as_of=as_of)


def test_multiple_alias_parents_use_actual_cash_and_unique_deployed_risk_once():
    fills = (_entry(), _exit(), _entry("entry-b", "alias-b:leg-2", risk=30, fee=.5),
             _exit("exit-b", "alias-b:leg-2", risk=30, pnl=-5, fee=.5, entry_fee=.5))
    source, attrs = _source(fills)
    original = deepcopy((source, attrs, fills))
    result = _aggregate(source, attrs, fills)
    assert result.net_cash == 6 and result.deployed_initial_risk_cash == 40
    assert result.campaign_net_r == .15
    assert result.campaign_net_r != sum(p.economics.realized_net_r for p in attrs)
    assert result.deployed_initial_risk_cash != source["initial_risk_budget_cash"]
    assert result.position_count == result.layer_count == result.entry_fill_count == result.exit_fill_count == 2
    assert result.sample_count == 1 and result.is_win is True
    assert result.coverage == "complete" and result.reasons == ()
    assert _aggregate(source, tuple(reversed(attrs)), tuple(reversed(fills))) == result
    assert _aggregate(source, attrs, (*fills, fills[0], fills[-1])) == result
    assert (source, attrs, fills) == original


def test_open_partial_cash_includes_paid_entry_fee_and_unallocated_funding():
    fills = (_entry(quantity=10, risk=20), _exit(quantity=4, risk=8, pnl=40, fee=.4, entry_fee=.4))
    source, attrs = _source(fills, funding=-3)
    result = _aggregate(source, attrs, fills)
    assert result.state == "partial" and result.sample_count == 0 and result.is_win is None
    assert result.net_cash == pytest.approx(35.6)  # gross40 - all paid fees1.4 - settled funding3
    assert result.closed_slice_net_pnl == pytest.approx(39.2)
    assert result.campaign_net_r == pytest.approx(35.6/20)
    assert result.closed_slice_net_r == pytest.approx(39.2/8)
    assert result.remaining_quantity == 6 and result.remaining_initial_risk_cash == 12
    assert result.deployed_initial_risk_cash == result.allocated_initial_risk_cash + result.remaining_initial_risk_cash
    assert result.remaining_accounting_cost_cash == 600
    assert result.paid_fee_cash == pytest.approx(1.4)  # allocated entry fee is not paid again


def _shared_exit_source():
    fills = (_entry(quantity=1, risk=10, fee=.1),
             replace(_entry("add", quantity=3, risk=30, fee=.3), action=OrderAction.ADD),
             _exit(quantity=2, risk=20, pnl=20, fee=.2, entry_fee=.2))
    source, attrs = _source(fills)
    combined, = source["layers"]
    source["layers"] = []
    for entry, fraction in zip(fills[:2], (.25, .75)):
        row = deepcopy(combined)
        row.update(layer_id=entry.event_id, fill_ids=[entry.event_id, "exit"],
            open_qty=2*fraction, funded_initial_risk_cash=entry.initial_risk_cash,
            allocated_initial_risk_cash=20*fraction, remaining_initial_risk_cash=20*fraction,
            remaining_accounting_cost_cash=200*fraction, realized_pnl=20*fraction,
            fee_cash=entry.fee_quote+.2*fraction,
            fill_allocations=[dict(event_id=entry.event_id, share=1.0, signed_quantity=entry.quantity),
                              dict(event_id="exit", share=fraction, signed_quantity=-2*fraction)])
        source["layers"].append(row)
    return source, attrs, fills


def test_shared_physical_exit_across_layers_is_not_a_second_fee_risk_or_win():
    source, attrs, fills = _shared_exit_source()
    result = _aggregate(source, attrs, fills)
    assert result.entry_fill_count == 2 and result.exit_fill_count == 1 and result.layer_count == 2
    assert result.paid_fee_cash == pytest.approx(.6)
    assert result.net_cash == pytest.approx(19.4)
    assert result.deployed_initial_risk_cash == 40 and result.allocated_initial_risk_cash == 20
    assert result.closed_slice_net_pnl == pytest.approx(19.6)
    assert sum(row.closed_slice_net_pnl for row in result.layers) == pytest.approx(result.closed_slice_net_pnl)
    assert result.sample_count == 0 and result.is_win is None


@pytest.mark.parametrize("field", ["open_qty", "funded_initial_risk_cash", "allocated_initial_risk_cash", "fee_cash", "realized_pnl"])
def test_sibling_redistribution_cannot_hide_behind_correct_parent_totals(field):
    source, attrs, fills = _shared_exit_source()
    source["layers"][0][field] += .05
    source["layers"][1][field] -= .05
    with pytest.raises(ValueError, match="layer_"):
        _aggregate(source, attrs, fills)


def test_partial_entry_fills_share_one_order_but_each_funds_its_own_risk_once():
    first = _entry(quantity=1, risk=10)
    second = replace(_entry("entry-piece-2", quantity=3, risk=30), client_order_id=first.client_order_id)
    fills = (first, second, _exit(quantity=4, risk=40, pnl=6, entry_fee=2))
    source, attrs = _source(fills)
    result = _aggregate(source, attrs, (*fills, first, second))
    assert result.entry_fill_count == 2 and result.position_count == result.layer_count == 1
    assert result.deployed_initial_risk_cash == 40 and result.net_cash == 3
    assert result.sample_count == 1 and result.campaign_net_r == .075


@pytest.mark.parametrize("short", [False, True])
def test_fee_rebate_and_signed_slippage_are_reported_without_deducting_again(short):
    from auto_trade.strategies.models import Side

    fills = (replace(_entry(fee=-.2), benchmark_price=99),
             replace(_exit(pnl=14, entry_fee=-.2), benchmark_price=101))
    if short:
        fills = tuple(replace(f, side=Side.SHORT if f.side is Side.LONG else Side.LONG,
                              position_side=Side.SHORT, price=200-f.price, benchmark_price=200-f.benchmark_price) for f in fills)
    source, attrs = _source(fills)
    result = _aggregate(source, attrs, fills)
    assert result.slippage_cash == 2
    assert result.paid_fee_cash == pytest.approx(.8)
    assert result.net_cash == result.closed_slice_net_pnl == pytest.approx(13.2)
    assert result.campaign_net_r == pytest.approx(1.32) and result.sample_count == 1


def test_positive_residual_risk_is_not_closed_by_legacy_position_quantity_tolerance():
    fills = (_entry(quantity=1e-12), _exit(quantity=5e-13, risk=5, entry_fee=.5))
    source, attrs = _source(fills)
    assert attrs[0].economics.is_closed  # original position/calibration tolerance is preserved
    result = _aggregate(source, attrs, fills)
    assert result.remaining_quantity == 5e-13 and result.remaining_initial_risk_cash == 5
    assert result.state == "partial" and result.sample_count == 0


@pytest.mark.parametrize("clock_field", ["written_at", "visible_at"])
def test_missing_source_receipt_retains_cash_but_never_attests_r_or_win(clock_field):
    fills = (_entry(), _exit())
    source, attrs = _source(fills)
    source["layers"][0][clock_field] = None
    result = _aggregate(source, attrs, fills)
    assert result.net_cash == 12 and result.deployed_initial_risk_cash == 10
    assert result.campaign_net_r is result.closed_slice_net_r is None
    assert result.sample_count == 0 and "source_receipt_unknown" in result.reasons


def test_null_deployed_risk_is_not_replaced_with_closed_slice_risk_or_budget():
    fills = (_entry(), _exit())
    source, _ = _source(fills)
    fills = (replace(fills[0], initial_risk_cash=None), fills[1])
    source["layers"][0]["funded_initial_risk_cash"] = None
    attrs = (attribute_position(position_id=fills[0].position_id, records=(), fills=fills),)
    result = _aggregate(source, attrs, fills)
    assert result.deployed_initial_risk_cash is result.campaign_net_r is None
    assert result.allocated_initial_risk_cash == 10 and result.closed_slice_net_r == 1.2
    assert result.sample_count == 0 and "deployed_risk_unknown" in result.reasons


@pytest.mark.parametrize("fault", ["stale_economics", "duplicate_position", "missing_position", "unrecorded", "selected_only"])
def test_attribution_join_requires_complete_exact_recorded_campaign(fault):
    source, attrs, fills = _shared_exit_source()
    layers = source["layers"]
    if fault == "stale_economics":
        attrs = (replace(attrs[0], economics=replace(attrs[0].economics, total_fees=99)),)
    elif fault == "duplicate_position":
        attrs = (*attrs, attrs[0])
    elif fault == "missing_position":
        attrs = ()
    elif fault == "unrecorded":
        source["provenance"] = "inferred"
    elif fault == "selected_only":
        layers = layers[:1]
    with pytest.raises(ValueError):
        aggregate_trade_campaign_economics(attrs, layers, campaign=source, fills=fills, as_of=AT)


@pytest.mark.parametrize("unknown", ["net", "funding", "cash", "risk", "coverage"])
def test_unknown_economics_never_become_zero_or_a_completed_win(unknown):
    fills = (_entry(), _exit())
    if unknown == "net":
        fills = (fills[0], replace(fills[1], net_pnl=None, net_r=None))
    if unknown == "funding":
        fills = (fills[0], replace(fills[1], funding_complete=False))
    if unknown == "risk":
        fills = (replace(fills[0], initial_risk_cash=0), replace(fills[1], initial_risk_cash=0, net_r=None))
    source, attrs = _source(fills, metadata=unknown != "coverage")
    if unknown == "cash":
        source["cumulative_net_cash"] = None
    if unknown == "funding":
        source["funding_complete"] = False
    result = _aggregate(source, attrs, fills)
    assert result.sample_count == 0 and result.is_win is None and result.reasons
    if unknown in ("net", "funding"):
        assert result.closed_slice_net_pnl is None and result.closed_slice_net_r is None
        assert result.layers[0].closed_slice_net_pnl is None
    if unknown in ("cash", "risk"):
        assert result.campaign_net_r is None
    if unknown == "coverage":
        assert result.funding_complete is None and not result.layer_allocation_complete
        assert result.layers[0].closed_slice_net_pnl is None
        assert result.net_cash == 12  # available actual cash is not discarded


def test_failed_birth_and_live_unfunded_attempt_are_retained_without_independent_sample():
    source, attrs = _source((), funded_empty_parent="prepared-parent")
    result = _aggregate(source, attrs, ())
    assert result.state == "failed_birth" and result.position_count == result.layer_count == 1
    assert result.entry_fill_count == result.sample_count == 0 and result.campaign_net_r is None
    source["pending_order_ids"] = ["live-ready-order"]
    result = _aggregate(source, attrs, ())
    assert result.state == "unfunded" and "orders_pending" in result.reasons
    source.pop("order_coverage_complete")
    result = _aggregate(source, attrs, ())
    assert result.state == "unfunded" and "order_coverage_unknown" in result.reasons


@pytest.mark.parametrize("fault", ["foreign_parent", "conflict_fill", "duplicate_layer", "wrong_campaign",
    "cross_parent_layer", "missing_fill", "future_source", "future_fill", "other_cutoff", "wrong_share", "wrong_inventory"])
def test_identity_and_vintage_corruption_are_rejected(fault):
    fills = (_entry(), _exit())
    source, attrs = _source(fills)
    if fault == "foreign_parent":
        fills = (*fills, _entry("foreign", "unrelated-parent"))
    elif fault == "conflict_fill":
        fills = (*fills, replace(fills[0], fee_quote=99))
    elif fault == "duplicate_layer":
        source["layers"].append(deepcopy(source["layers"][0]))
    elif fault == "wrong_campaign":
        source["layers"][0]["trade_campaign_id"] = "other-campaign"
    elif fault == "cross_parent_layer":
        source["layers"][0]["parent_position_id"] = "other-parent"
    elif fault == "missing_fill":
        fills = fills[:-1]
    elif fault == "future_source":
        source["layers"][0]["visible_at"] = (AT + timedelta(seconds=1)).timestamp()
    elif fault == "future_fill":
        fills = (fills[0], replace(fills[1], available_at=AT+timedelta(seconds=1)))
    elif fault == "other_cutoff":
        source["as_of"] = (AT+timedelta(seconds=1)).isoformat()
    elif fault == "wrong_share":
        source["layers"][0]["fill_allocations"][1]["share"] = .5
    elif fault == "wrong_inventory":
        source["layers"][0]["open_qty"] = 1.0
    with pytest.raises(ValueError):
        _aggregate(source, attrs, fills)


def _read_actual(store, at):
    campaigns = store.read_trade_campaigns(as_of=at)
    all_fills = store.read_shadow_fills(as_of=at)
    result = []
    for source in campaigns:
        parents = {row["parent_position_id"] for row in source["layers"]}
        fills = tuple(fill for fill in all_fills if fill.position_id in parents)
        attrs = tuple(attribute_position(position_id=p, records=(), fills=tuple(f for f in fills if f.position_id == p))
                      for p in sorted(parents))
        result.append(aggregate_trade_campaign_economics(attrs, source["layers"], campaign=source, fills=fills, as_of=at))
    return tuple(result)


def test_actual_entry_funding_retry_and_readonly_reopen_preserve_cash_and_unique_risk(tmp_path):
    from auto_trade.market_data.models import FundingSettlementFact
    from tests.auto_trade.app.test_exit_execution import _open_bracketed_position
    from tests.auto_trade.scan_fixtures import BASE

    assembled, _, _, _ = _open_bracketed_position(tmp_path)
    try:
        store = assembled.effect_store
        parent, = store.read_shadow_account().open_positions
        at = BASE + timedelta(hours=8)
        store._knowledge_clock = lambda: at
        before, = _read_actual(store, at)
        event = FundingSettlementFact(settlement_at=at, available_at=at,
            funding_rate=3/(parent.quantity*parent.average_entry_price), mark_price=parent.average_entry_price)
        assert store.accrue_exact_position_funding(parent.position_id, settlements=(event,), now=at) == pytest.approx(-3)
        charged, = _read_actual(store, at)
        assert charged.net_cash == pytest.approx(before.net_cash-3)
        assert charged.deployed_initial_risk_cash == before.deployed_initial_risk_cash
        assert charged.campaign_net_r == pytest.approx(charged.net_cash/charged.deployed_initial_risk_cash)
        assert charged.closed_slice_net_pnl == 0 and charged.sample_count == 0
        assert store.accrue_exact_position_funding(parent.position_id, settlements=(event,), now=at) == 0
        assert _read_actual(store, at) == (charged,)
        reader = SqliteEffectStore(store.capture_source_path, initialize=False, read_only=True)
        try:
            assert _read_actual(reader, at) == (charged,)
        finally:
            reader.close()
    finally:
        assembled.close()


def test_actual_late_zero_cash_funding_completion_preserves_old_cutoff_and_cash(tmp_path):
    from tests.auto_trade.storage.test_campaign_management_root_receipt import _closed_root, _complete_zero_cash_funding

    with _closed_root(tmp_path) as state:
        close_at = state.clock[0]
        before, = _read_actual(state.effects, close_at)
        assert before.state == "closed" and before.closed_slice_net_pnl is None
        assert "exit_funding_incomplete" in before.reasons and before.sample_count == 0
        completed_at = _complete_zero_cash_funding(state)
        after, = _read_actual(state.effects, completed_at)
        assert after.closed_slice_net_pnl == pytest.approx(after.net_cash)
        assert "exit_funding_incomplete" not in after.reasons
        assert after.net_cash == before.net_cash
        assert after.deployed_initial_risk_cash == before.deployed_initial_risk_cash
        assert after.campaign_net_r == before.campaign_net_r
        assert after.exit_fill_ids == before.exit_fill_ids
        assert _read_actual(state.effects, close_at) == (before,)
        reader = SqliteEffectStore(state.effects.capture_source_path, initialize=False, read_only=True)
        try:
            assert _read_actual(reader, close_at) == (before,)
            assert _read_actual(reader, completed_at) == (after,)
        finally:
            reader.close()


@pytest.mark.parametrize("amount", [-3.0, 3.0])
def test_actual_backdated_close_funding_reversal_is_once_and_never_rewrites_old_cash(effect_funding_case, amount):
    store, clock, parent, lease, settled, fact, close = effect_funding_case
    clock[0] = settled
    assert store.accrue_exact_position_funding(parent.position_id, settlements=(fact(amount),), now=settled) == pytest.approx(amount)
    before, = _read_actual(store, settled)
    clock[0] = close.available_at
    store.record_execution(close, lease)
    after, = _read_actual(store, close.available_at)
    account = store.read_shadow_account()
    assert account.funding_pnl == pytest.approx(0)
    assert after.net_cash == pytest.approx(account.realized_pnl-account.fees_paid)
    exit_fee = after.paid_fee_cash-before.paid_fee_cash
    assert after.net_cash-before.net_cash == pytest.approx(-amount-exit_fee)
    assert after.deployed_initial_risk_cash == before.deployed_initial_risk_cash
    assert after.entry_fill_count == before.entry_fill_count == 1
    assert after.exit_fill_count == 1
    assert _read_actual(store, settled) == (before,)
    store.record_execution(close, lease)
    assert _read_actual(store, close.available_at) == (after,)


def test_actual_cancelled_unfilled_campaign_remains_visible_with_unknown_order_coverage(tmp_path):
    from tests.auto_trade.storage.test_campaign_root_lifecycle import prepared, terminate

    clock, scenarios, effects, candidate, order, _ = prepared(tmp_path)
    try:
        before, = _read_actual(effects, clock[0])
        terminate(clock, scenarios, effects, candidate, order)
        after, = _read_actual(effects, clock[0])
        assert after.trade_campaign_id == before.trade_campaign_id
        assert after.position_count == after.layer_count == 1
        assert after.net_cash == after.deployed_initial_risk_cash == 0
        assert after.entry_fill_ids == after.exit_fill_ids == ()
        assert after.campaign_net_r is None and after.sample_count == 0
        # The ledger now derives same-snapshot order coverage from original receipts
        # (``_campaign_order_coverage``): a terminated, never-filled campaign with complete
        # coverage and no pending orders is a ``failed_birth``, not an unknown-coverage ``unfunded``.
        assert after.state == "failed_birth" and "order_coverage_unknown" not in after.reasons
    finally:
        scenarios.close()
        effects.close()


def test_actual_selected_layer_close_preserves_physical_parent_average_cost(tmp_path):
    from tests.auto_trade.app.test_manage_add_execution import (
        _open_bracketed_position, _run_add, _add_pipeline, _add_intent, _reduce_approval, _lease, _ADD_NOW,
    )

    assembled, _, _, _ = _open_bracketed_position(tmp_path)
    try:
        store = assembled.effect_store
        initial, = store.read_open_protective_positions()
        assert _run_add(assembled, _add_pipeline(assembled), _add_intent(initial))
        parent, = store.read_open_protective_positions()
        at = _ADD_NOW + timedelta(seconds=1)
        source, = store.read_trade_campaigns(as_of=at)
        selected = next(row for row in source["layers"] if row["entry_role"] == "scout")
        quantity = initial.open_quantity/4
        order = build_reduce_order(replace(_reduce_approval(parent), quantity=quantity, close_position=False),
            parent.entry_projection, client_order_id="dx08-selected", close_reason="manage:campaign_layer")
        store.prepare_management(order, selected_layer_id=selected["layer_id"])
        price = parent.average_entry_price+1000
        store.record_execution(ExecutionEvent(event_id="dx08-selected-fill", client_order_id=order.client_order_id,
            exchange_order_id="shadow-dx08", status=ExecutionStatus.FILLED, cumulative_filled_quantity=quantity,
            average_fill_price=price, source_sequence=1, observed_at=at), _lease(assembled))
        result, = _read_actual(store, at)
        selected_result = next(row for row in result.layers if row.layer_id == selected["layer_id"])
        assert selected_result.realized_pnl_cash == pytest.approx(quantity*1000)
        assert selected_result.realized_pnl_cash != pytest.approx(quantity*(price-initial.average_entry_price))
        assert all(row.remaining_accounting_basis_price == pytest.approx(parent.average_entry_price) for row in result.layers)
        assert result.deployed_initial_risk_cash == pytest.approx(result.allocated_initial_risk_cash+result.remaining_initial_risk_cash)
        assert result.layer_count == 2 and result.position_count == 1 and result.entry_fill_count == 2
        assert result.sample_count == 0 and result.state == "partial"
        account = store.read_shadow_account()
        assert result.net_cash == pytest.approx(account.realized_pnl-account.fees_paid+account.funding_pnl)
    finally:
        assembled.close()


@pytest.mark.parametrize("short", [False, True])
def test_per_layer_attribution_totals_reconcile_to_the_campaign_total(short):
    """Every per-layer (scenario-leg) number must add up to the campaign number it decomposes.

    A breakdown that does not sum to its own total is worse than no breakdown: it lets a reader
    attribute the SAME cash twice, or lose a leg entirely, while both views look internally
    plausible. Two funded parents of different size, one winner and one loser, with signed funding
    and a fee rebate on one side, so a sign error in any single term would break the identity.
    """
    sign = -1 if short else 1
    fills = (
        _entry(risk=10, fee=1.0),
        _exit(risk=10, pnl=14.0 * sign, fee=1.0, entry_fee=1.0, funding=-0.5),
        _entry("entry-b", "alias-b:leg-2", quantity=3.0, risk=30, fee=-0.25),
        _exit("exit-b", "alias-b:leg-2", quantity=3.0, risk=30, pnl=-5.0 * sign,
              fee=0.5, entry_fee=-0.25, funding=0.25),
    )
    source, attrs = _source(fills, funding=-0.25)
    result = _aggregate(source, attrs, fills)

    assert result.layer_count == 2 and result.position_count == 2
    assert sum(layer.realized_pnl_cash for layer in result.layers) == pytest.approx(
        result.realized_pnl_cash
    )
    assert sum(layer.paid_fee_cash for layer in result.layers) == pytest.approx(
        result.paid_fee_cash
    )
    assert sum(
        layer.funded_initial_risk_cash for layer in result.layers
    ) == pytest.approx(result.deployed_initial_risk_cash)
    assert sum(
        layer.allocated_initial_risk_cash for layer in result.layers
    ) == pytest.approx(result.allocated_initial_risk_cash)
    assert sum(
        layer.remaining_initial_risk_cash for layer in result.layers
    ) == pytest.approx(result.remaining_initial_risk_cash)
    assert sum(layer.remaining_quantity for layer in result.layers) == pytest.approx(
        result.remaining_quantity
    )
    assert sum(layer.closed_slice_net_pnl for layer in result.layers) == pytest.approx(
        result.closed_slice_net_pnl
    )
    # The risk partition closes too: what was funded is either still at risk or was allocated out.
    assert result.allocated_initial_risk_cash + result.remaining_initial_risk_cash == (
        pytest.approx(result.deployed_initial_risk_cash)
    )
    # And the campaign R is the ONE cash-over-deployed-risk ratio, never a sum of layer ratios.
    assert result.campaign_net_r == pytest.approx(
        result.net_cash / result.deployed_initial_risk_cash
    )

