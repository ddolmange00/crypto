from datetime import datetime, timedelta, timezone
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor

import pytest

from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.execute.approval import (
    ApprovalConflict,
    ApprovalContext,
    ApprovalState,
    InMemoryApprovalLedger,
    SqliteApprovalLedger,
)
from auto_trade.execute.models import OrderAction, OrderKind, build_approved_order
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits, VenueBracket
from tests.auto_trade.entry.test_models_idempotency import _evidence, _scenario
from tests.auto_trade.risk.test_engine import _edge, _feasibility


NOW = datetime(2026, 7, 16, 12, 3, tzinfo=timezone.utc)


def _decision_and_intent():
    scenario = _scenario()
    intent = build_entry_intent(
        scenario, scenario.legs[0], _evidence(), decision_id="decision-1"
    )
    portfolio = PortfolioRiskSnapshot(
        version=9,
        as_of=NOW,
        equity=10_000.0,
        available_balance=8_000.0,
        daily_pnl=0.0,
        drawdown_fraction=0.0,
        positions=(),
        reservations=(),
        kill_entries=False,
        kill_epoch=5,
        allowed_symbols=frozenset({"BTCUSDT"}),
        bracket_version="brackets-v1",
        health_version="health-v2",
        correlation_clusters={"BTCUSDT": "btc-beta"},
    )
    bracket = VenueBracket(
        symbol="BTCUSDT",
        version="brackets-v1",
        max_notional=1_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.004,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(hours=1),
    )
    decision = evaluate_entry_intent(
        intent,
        _edge(expires_at=NOW + timedelta(hours=1)),
        _feasibility(expires_at=NOW + timedelta(seconds=30)),
        portfolio,
        bracket,
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    return decision, intent


def _order():
    decision, intent = _decision_and_intent()
    order = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id="v3-approval-1",
        quantity=decision.approval.quantity,
    )
    return order, decision


def _context(decision, **changes):
    values = dict(
        now=NOW + timedelta(seconds=1),
        portfolio_version=9,
        reservation_version=decision.reservation.version,
        bracket_version="brackets-v1",
        health_version="health-v2",
        kill_epoch=5,
        kill_entries=False,
    )
    values.update(changes)
    return ApprovalContext(**values)


def test_approved_order_binds_all_upstream_proofs_and_never_increases_quantity():
    order, decision = _order()
    assert order.payload_digest
    assert order.edge_digest == decision.approval.edge_digest
    assert order.feasibility_digest == decision.approval.feasibility_digest
    assert order.quantity <= decision.approval.quantity
    assert order.notional <= decision.approval.notional

    with pytest.raises(ValueError, match="quantity exceeds approval"):
        build_approved_order(
            intent=_decision_and_intent()[1],
            approval=decision.approval,
            action=OrderAction.ENTRY,
            order_kind=OrderKind.MARKET,
            client_order_id="v3-too-large",
            quantity=decision.approval.quantity + 0.0001,
        )


@pytest.mark.parametrize(
    "change",
    (
        {"expires_at": NOW + timedelta(seconds=4)},
        {"kill_epoch": 99},
        {"health_version": "health-forged"},
        {"reservation_version": 99},
        {"edge_digest": "edge-forged"},
    ),
)
def test_order_payload_digest_binds_every_authority_proof(change):
    order, _ = _order()
    with pytest.raises(ValueError, match="payload digest mismatch"):
        replace(order, **change)


@pytest.mark.parametrize("action", (OrderAction.REDUCE, OrderAction.PROTECT))
def test_entry_approval_cannot_be_reused_for_position_management(action):
    decision, intent = _decision_and_intent()
    with pytest.raises(ValueError, match="position-bound management approval"):
        build_approved_order(
            intent=intent,
            approval=decision.approval,
            action=action,
            order_kind=OrderKind.MARKET,
            client_order_id=f"v3-{action.value}",
            quantity=decision.approval.quantity / 2,
        )


@pytest.mark.parametrize(
    ("change", "reason"),
    (
        ({"kill_epoch": 6}, "kill_epoch_changed"),
        ({"kill_entries": True}, "kill_entries"),
        ({"portfolio_version": 10}, "portfolio_version_changed"),
        ({"reservation_version": 2}, "reservation_version_changed"),
        ({"health_version": "health-v3"}, "health_version_changed"),
    ),
)
def test_consume_once_rechecks_context_before_granting_submit(change, reason):
    order, decision = _order()
    ledger = InMemoryApprovalLedger()
    ledger.prepare(order)

    outcome = ledger.consume_once(order, _context(decision, **change))

    assert not outcome.acquired
    assert outcome.state is ApprovalState.DENIED
    assert outcome.reason == reason


def test_consume_once_is_idempotent_and_detects_payload_collision():
    order, decision = _order()
    ledger = InMemoryApprovalLedger()
    ledger.prepare(order)

    first = ledger.consume_once(order, _context(decision))
    second = ledger.consume_once(order, _context(decision))

    assert first.acquired
    assert first.state is ApprovalState.SUBMITTING
    assert not second.acquired
    assert second.state is ApprovalState.SUBMITTING
    assert second.reason == "already_consumed"

    _, intent = _decision_and_intent()
    collision = build_approved_order(
        intent=intent,
        approval=decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id=order.client_order_id,
        quantity=order.quantity / 2,
    )
    with pytest.raises(ApprovalConflict, match="payload"):
        ledger.consume_once(collision, _context(decision))


def test_sqlite_ledger_is_exactly_once_across_restart_and_concurrent_consumers(tmp_path):
    order, decision = _order()
    path = tmp_path / "execution-effects.sqlite3"
    first_process = SqliteApprovalLedger(path)
    first_process.prepare(order)

    def consume():
        return SqliteApprovalLedger(path).consume_once(order, _context(decision))

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: consume(), range(2)))

    assert sum(item.acquired for item in outcomes) == 1
    replay = SqliteApprovalLedger(path).consume_once(order, _context(decision))
    assert not replay.acquired
    assert replay.state is ApprovalState.SUBMITTING
    assert replay.reason == "already_consumed"
