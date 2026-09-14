from __future__ import annotations

from datetime import timedelta

from auto_trade.execution.approval import ApprovalContext
from auto_trade.execution.models import OrderAction, OrderKind, build_approved_order
from auto_trade.storage.effect_store import EffectState, SqliteEffectStore
from auto_trade.storage.ownership import SqliteOwnershipStore
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import PortfolioRiskSnapshot, RiskLimits
from tests.auto_trade.risk.test_engine import (
    NOW,
    _bracket,
    _edge,
    _feasibility,
    _intent,
)


def _portfolio_from_authority(state) -> PortfolioRiskSnapshot:
    return PortfolioRiskSnapshot(
        version=state.portfolio_version,
        as_of=NOW,
        equity=10_000.0,
        available_balance=8_000.0,
        daily_pnl=0.0,
        drawdown_fraction=0.0,
        positions=(),
        reservations=(),
        kill_entries=state.kill_entries,
        kill_epoch=state.kill_epoch,
        allowed_symbols=frozenset({"BTCUSDT"}),
        bracket_version=state.bracket_version,
        health_version=state.health_version,
        correlation_clusters={"BTCUSDT": "btc-beta"},
    )


def test_engine_kill_denial_originates_from_authority_store(tmp_path) -> None:
    path = tmp_path / "runtime.sqlite3"
    effect_store = SqliteEffectStore(path)
    store = effect_store.authority_store()
    store.initialize(
        kill_epoch=4,
        portfolio_version=3,
        bracket_version="brackets-v1",
        health_version="health-v1",
    )
    clear_state = store.clear()
    approval_decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio_from_authority(clear_state),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert approval_decision.allowed
    intent = _intent()
    order = build_approved_order(
        intent=intent,
        approval=approval_decision.approval,
        action=OrderAction.ENTRY,
        order_kind=OrderKind.MARKET,
        client_order_id="v3-authority-integration",
        quantity=approval_decision.approval.quantity,
    )
    effect_store.prepare(order, approval_decision.reservation)

    store.trip("drawdown:operator")  # a METRIC kill (manual: is now reserved for the operator axis)
    killed_state = store.read()
    denied = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio_from_authority(killed_state),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not denied.allowed
    assert "kill_entries" in denied.reasons
    assert approval_decision.approval.kill_epoch != killed_state.kill_epoch
    lease = SqliteOwnershipStore(path).acquire(
        "effect-outbox", "executor-a", NOW, timedelta(minutes=1)
    )
    claim = effect_store.claim(
        order,
        ApprovalContext(
            now=NOW + timedelta(seconds=1),
            portfolio_version=clear_state.portfolio_version,
            reservation_version=approval_decision.reservation.version,
            bracket_version=clear_state.bracket_version,
            health_version=clear_state.health_version,
            kill_epoch=clear_state.kill_epoch,
            kill_entries=False,
        ),
        lease,
    )
    assert not claim.acquired
    assert claim.state is EffectState.DENIED
    assert claim.reason == "kill_entries"
