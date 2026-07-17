from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.execute.lifecycle import ExecutionEvent, ExecutionStatus
from auto_trade.execute.models import (
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_protective_order,
)
from auto_trade.infra.effect_store import SqliteEffectStore
from auto_trade.infra.ownership import SqliteOwnershipStore
from tests.auto_trade.execute.test_models_approval import NOW, _order


def _lease(path):
    return SqliteOwnershipStore(path).acquire(
        "effect-outbox", "shadow-account-test", NOW, timedelta(minutes=10)
    )


def _fill(order, *, event_id: str, price: float, sequence: int = 1):
    return ExecutionEvent(
        event_id=event_id,
        client_order_id=order.client_order_id,
        exchange_order_id=f"exchange:{order.client_order_id}",
        status=ExecutionStatus.FILLED,
        cumulative_filled_quantity=order.quantity,
        average_fill_price=price,
        source_sequence=sequence,
        observed_at=NOW + timedelta(seconds=sequence),
    )


def _protective_close(entry_order, projection, *, stop_price: float):
    approval = ManagementApproval(
        management_approval_id="account-stop-close",
        position_ref=PositionRef(
            scenario_id=entry_order.scenario_id,
            leg_id=entry_order.leg_id,
            symbol=entry_order.symbol,
            side=entry_order.side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=stop_price,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_protective_order(
        approval,
        projection,
        client_order_id="account-stop-order",
    )


def test_fill_accounting_is_exactly_once_durable_and_charges_positive_fees(tmp_path) -> None:
    path = tmp_path / "account.sqlite3"
    seed = 1_000.0
    fee_rate = 0.001
    store = SqliteEffectStore(
        path,
        shadow_seed_equity=seed,
        shadow_fee_rate=fee_rate,
        shadow_peak_sanity_max=0.25,
    )
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    entry_price = entry_order.reference_price
    entry_fill = _fill(entry_order, event_id="account-entry-fill", price=entry_price)
    entry_projection = store.record_execution(entry_fill, lease)

    stop_price = entry_price * 0.99
    protective = _protective_close(entry_order, entry_projection, stop_price=stop_price)
    store.prepare_management(protective)
    close_fill = _fill(protective, event_id="account-stop-fill", price=stop_price)
    store.record_execution(close_fill, lease)

    state = store.read_shadow_account()
    quantity = entry_order.quantity
    expected_realized = (stop_price - entry_price) * quantity
    expected_fees = (
        entry_price * quantity * fee_rate + stop_price * quantity * fee_rate
    )
    assert state.realized_pnl == pytest.approx(expected_realized)
    assert state.fees_paid == pytest.approx(expected_fees)
    assert state.cash_balance == pytest.approx(seed + expected_realized - expected_fees)
    assert state.open_positions == ()

    # Exact event replay after restart must not charge or realize twice.
    restarted = SqliteEffectStore(
        path,
        shadow_seed_equity=seed,
        shadow_fee_rate=fee_rate,
        shadow_peak_sanity_max=0.25,
    )
    assert restarted.record_execution(close_fill, lease) == store.read_projection(
        protective.client_order_id
    )
    assert restarted.read_shadow_account() == state
