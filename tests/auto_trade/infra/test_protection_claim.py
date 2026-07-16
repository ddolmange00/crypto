from __future__ import annotations

import sqlite3
from datetime import timedelta
from importlib import import_module

from auto_trade.execute.approval import ApprovalContext
from auto_trade.execute.lifecycle import ExecutionEvent, ExecutionProjection, ExecutionStatus, apply_execution_event
from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import EffectState, SqliteEffectStore
from auto_trade.infra.ownership import SqliteOwnershipStore
from auto_trade.risk.models import ReservationState, RiskReservation
from auto_trade.strategy.models import Side
from tests.auto_trade.execute.test_models_approval import NOW, _context, _order


def _protective_order():
    models = import_module("auto_trade.execute.models")
    projection = ExecutionProjection.new("entry-order-1", requested_quantity=1.0)
    projection = apply_execution_event(
        projection,
        ExecutionEvent(
            event_id="fill-1",
            client_order_id=projection.client_order_id,
            exchange_order_id="exchange-entry-1",
            status=ExecutionStatus.PARTIALLY_FILLED,
            cumulative_filled_quantity=0.4,
            average_fill_price=100.0,
            source_sequence=1,
            observed_at=NOW,
        ),
    )
    approval = models.ManagementApproval(
        management_approval_id="management-protect-1",
        position_ref=models.PositionRef(
            scenario_id="scenario-1",
            leg_id="leg1",
            symbol="BTCUSDT",
            side=Side.LONG,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=98.0,
        take_profit_price=None,
        issued_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    return models.build_protective_order(
        approval,
        projection,
        client_order_id="protect-order-1",
    )


def _management_reservation(order) -> RiskReservation:
    return RiskReservation(
        reservation_id=order.reservation_id,
        group_id=order.reservation_id,
        intent_id=order.intent_id,
        intent_payload_digest=order.intent_payload_digest,
        portfolio_version=order.portfolio_version,
        version=order.reservation_version,
        symbol=order.symbol,
        side=order.side,
        correlation_cluster="mgmt:protection",
        risk_cash=order.risk_cash,
        notional=order.notional,
        initial_margin=order.notional,
        state=ReservationState.RESERVED,
        created_at=NOW,
        expires_at=order.expires_at,
        group_risk_cap_cash=order.risk_cash,
        portfolio_risk_cap_cash=order.risk_cash,
        cluster_risk_cap_cash=order.risk_cash,
        portfolio_margin_cap_cash=order.notional,
    )


def test_protect_claim_passes_during_kill_trip(tmp_path) -> None:
    protect_path = tmp_path / "protect.sqlite3"
    protect_order = _protective_order()
    protect_store = SqliteEffectStore(protect_path)
    protect_store.prepare(protect_order, _management_reservation(protect_order))
    protect_authority = protect_store.authority_store()
    protect_authority.initialize(
        kill_epoch=protect_order.kill_epoch,
        portfolio_version=protect_order.portfolio_version,
        bracket_version=protect_order.bracket_version,
        health_version=protect_order.health_version,
    )
    protect_authority.clear()
    protect_authority.trip("manual trip")
    protect_lease = SqliteOwnershipStore(protect_path).acquire(
        "effect-outbox", "executor-protect", NOW, timedelta(minutes=1)
    )
    protect_context = ApprovalContext(
        now=NOW + timedelta(seconds=1),
        portfolio_version=999,
        reservation_version=999,
        bracket_version="stale",
        health_version="stale",
        kill_epoch=999,
        kill_entries=True,
    )

    protected = protect_store.claim(protect_order, protect_context, protect_lease)

    assert protected.acquired
    assert protected.state is EffectState.CLAIMED

    entry_path = tmp_path / "entry.sqlite3"
    entry_order, entry_decision = _order()
    entry_store = SqliteEffectStore(entry_path)
    entry_store.prepare(entry_order, entry_decision.reservation)
    entry_authority = entry_store.authority_store()
    entry_authority.initialize(
        kill_epoch=entry_order.kill_epoch,
        portfolio_version=entry_order.portfolio_version,
        bracket_version=entry_order.bracket_version,
        health_version=entry_order.health_version,
    )
    entry_authority.clear()
    entry_authority.trip("manual trip")
    entry_lease = SqliteOwnershipStore(entry_path).acquire(
        "effect-outbox", "executor-entry", NOW, timedelta(minutes=1)
    )

    denied = entry_store.claim(entry_order, _context(entry_decision), entry_lease)

    assert not denied.acquired
    assert denied.state is EffectState.DENIED
    assert denied.reason == "kill_entries"


def test_protective_claim_never_counts_toward_entry_rate(tmp_path) -> None:
    """claimed_at feeds only the entry-rate kill metric; a protective re-arm
    burst must not trip (or count toward) the entry freq kill."""

    path = tmp_path / "protect-rate.sqlite3"
    order = _protective_order()
    store = SqliteEffectStore(path)
    store.prepare(order, _management_reservation(order))
    authority = store.authority_store()
    authority.initialize(
        kill_epoch=order.kill_epoch,
        portfolio_version=order.portfolio_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
    )
    authority.clear()
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-protect", NOW, timedelta(minutes=1)
    )

    claimed = store.claim(
        order,
        ApprovalContext(
            now=NOW + timedelta(seconds=1),
            portfolio_version=order.portfolio_version,
            reservation_version=order.reservation_version,
            bracket_version=order.bracket_version,
            health_version=order.health_version,
            kill_epoch=order.kill_epoch,
            kill_entries=False,
        ),
        lease,
    )

    assert claimed.acquired
    assert store.count_claims_since(NOW) == 0
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT claimed_at FROM effect_outbox WHERE approval_id = ?",
            (order.approval_id,),
        ).fetchone()
    assert row[0] is None
