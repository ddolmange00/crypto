"""Slice 42h claim-time residual bound for a management REDUCE (설계패스 장치 ②).

``SqliteEffectStore.claim`` re-reads the current open shadow quantity inside the claim
transaction and denies a REDUCE that would close more than the position currently has open —
the belt-and-suspenders that closes the manage/exit double-close race. These tests open a real
shadow position, drift it with a partial reduce (or a full flatten), then claim a stale reduce
and assert the typed denial. A within-open reduce still claims cleanly (no regression).
"""

from __future__ import annotations

from datetime import timedelta

from auto_trade.execution.approval import ApprovalContext
from auto_trade.execution.models import (
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_reduce_order,
)
from auto_trade.storage.effect_store import SqliteEffectStore
from tests.auto_trade.execution.test_models_approval import NOW
from tests.auto_trade.storage.test_shadow_account_ledger import (
    _claim_entry,
    _fill,
    _lease,
    _order,
    _reduce,
)


def _reduce_context(order) -> ApprovalContext:
    # A REDUCE skips the authority/version checks in _durable_denial_reason (구조확정2
    # risk-reduction carve-out); only expires_at matters, and NOW+5s precedes the 5-min window.
    return ApprovalContext(
        now=NOW + timedelta(seconds=5),
        portfolio_version=order.portfolio_version,
        reservation_version=order.reservation_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
        kill_epoch=order.kill_epoch,
        kill_entries=False,
    )


def _flatten(entry_order, projection, *, client_order_id: str):
    approval = ManagementApproval(
        management_approval_id=f"flatten-{client_order_id}",
        position_ref=PositionRef(
            entry_order.scenario_id,
            entry_order.leg_id,
            entry_order.symbol,
            entry_order.side,
        ),
        action=OrderAction.REDUCE,
        quantity=projection.cumulative_filled_quantity,
        close_position=True,
        stop_price=None,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return build_reduce_order(approval, projection, client_order_id=client_order_id, close_reason="manage:test")


def _open_position(store, path):
    entry_order, decision = _order()
    store.prepare(entry_order, decision.reservation)
    lease = _lease(path)
    _claim_entry(store, entry_order, decision, lease)
    entry_projection = store.record_execution(
        _fill(entry_order, event_id="entry-fill", price=entry_order.reference_price),
        lease,
    )
    return entry_order, entry_projection, lease


def test_claim_denies_a_reduce_that_exceeds_the_current_open_quantity(tmp_path) -> None:
    path = tmp_path / "reduce-exceeds.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, lease = _open_position(store, path)
    open_qty = entry_order.quantity

    # A partial reduce shrinks the open position to 0.3 * open_qty.
    first = _reduce(
        entry_order, entry_projection, quantity=open_qty * 0.7, client_order_id="reduce-drift"
    )
    store.prepare_management(first)
    store.record_execution(
        _fill(
            first,
            event_id="reduce-drift-fill",
            price=entry_order.reference_price,
            sequence=2,
        ),
        lease,
    )

    # A stale reduce sized 0.6 * open_qty: below the entry-filled quantity (so build_reduce_order
    # accepts it) but above the CURRENT open 0.3 * open_qty — the claim must deny it.
    stale = _reduce(
        entry_order, entry_projection, quantity=open_qty * 0.6, client_order_id="reduce-stale"
    )
    store.prepare_management(stale)
    outcome = store.claim(stale, _reduce_context(stale), lease)

    assert outcome.acquired is False
    assert outcome.reason == "reduce_exceeds_open"


def test_claim_denies_a_reduce_when_the_position_is_already_closed(tmp_path) -> None:
    path = tmp_path / "reduce-not-open.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, lease = _open_position(store, path)

    # Fully flatten the position (its shadow_account_positions row is deleted).
    flatten = _flatten(entry_order, entry_projection, client_order_id="flatten-order")
    store.prepare_management(flatten)
    store.record_execution(
        _fill(
            flatten,
            event_id="flatten-fill",
            price=entry_order.reference_price,
            sequence=2,
        ),
        lease,
    )
    assert store.read_shadow_account().open_positions == ()

    # A stale reduce racing the already-settled position denies at claim (double-close guard).
    stale = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="reduce-late",
    )
    store.prepare_management(stale)
    outcome = store.claim(stale, _reduce_context(stale), lease)

    assert outcome.acquired is False
    assert outcome.reason == "position_not_open"


def test_claim_allows_a_reduce_within_the_open_quantity(tmp_path) -> None:
    path = tmp_path / "reduce-ok.sqlite3"
    store = SqliteEffectStore(path, shadow_fee_rate=0.0)
    entry_order, entry_projection, lease = _open_position(store, path)

    reduce = _reduce(
        entry_order,
        entry_projection,
        quantity=entry_order.quantity * 0.5,
        client_order_id="reduce-ok",
    )
    store.prepare_management(reduce)
    outcome = store.claim(reduce, _reduce_context(reduce), lease)

    assert outcome.acquired is True
    assert outcome.reason == "claimed"
