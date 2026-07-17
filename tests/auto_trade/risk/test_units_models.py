from dataclasses import fields
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    PositionRisk,
    RiskApproval,
    RiskLimits,
    RiskReservation,
    ReservationState,
)
from auto_trade.risk.units import (
    quantity_from_risk,
    risk_geometry,
    risk_from_quantity,
)
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def test_risk_units_are_explicit_and_dimensionally_consistent():
    geometry = risk_geometry(entry_price=100.0, stop_price=98.0, side=Side.LONG)
    assert geometry.stop_distance_quote == 2.0
    assert geometry.stop_fraction == 0.02

    quantity, notional = quantity_from_risk(
        equity=10_000.0,
        risk_fraction=0.01,
        geometry=geometry,
    )
    assert quantity == pytest.approx(50.0)
    assert notional == pytest.approx(5_000.0)
    assert risk_from_quantity(quantity, geometry) == pytest.approx(100.0)


def test_quantity_and_notional_share_one_float_identity_for_reservation_binding():
    geometry = risk_geometry(entry_price=100.0, stop_price=95.0, side=Side.LONG)
    quantity, notional = quantity_from_risk(
        equity=10_000.0,
        risk_fraction=0.01 * 0.9,
        geometry=geometry,
    )

    assert notional == quantity * geometry.entry_price


@pytest.mark.parametrize(
    ("entry", "stop", "side"),
    ((100, 100, Side.LONG), (100, 101, Side.LONG), (100, 99, Side.SHORT)),
)
def test_stop_geometry_must_be_nonzero_and_side_correct(entry, stop, side):
    with pytest.raises(ValueError):
        risk_geometry(entry_price=entry, stop_price=stop, side=side)


def test_limits_reject_nonfinite_out_of_range_and_margin_above_equity():
    with pytest.raises(ValueError):
        RiskLimits(max_total_margin_fraction=2.0)
    with pytest.raises(ValueError):
        RiskLimits(max_trade_risk_fraction=float("nan"))
    with pytest.raises(ValueError):
        RiskLimits(max_portfolio_heat_fraction=0.04, max_trade_risk_fraction=0.05)
    with pytest.raises(ValueError, match="max_trade_risk_fraction"):
        RiskLimits(
            max_trade_risk_fraction=1.0,
            max_portfolio_heat_fraction=1.0,
            max_cluster_heat_fraction=1.0,
        )
    with pytest.raises(ValueError, match="max_portfolio_heat_fraction"):
        RiskLimits(max_portfolio_heat_fraction=1.0)
    with pytest.raises(ValueError, match="max_cluster_heat_fraction"):
        RiskLimits(max_cluster_heat_fraction=1.0)


def test_missing_stop_is_representable_but_not_converted_to_zero_risk():
    position = PositionRisk(
        position_id="position-1",
        symbol="BTCUSDT",
        side=Side.LONG,
        quantity=1.0,
        entry_price=100.0,
        mark_price=105.0,
        stop_price=None,
        leverage=2,
        correlation_cluster="btc-beta",
    )
    assert position.stop_price is None
    assert position.risk_cash is None


def test_reservation_and_approval_are_bound_to_identity_versions():
    reservation = RiskReservation(
        reservation_id="reservation-1",
        group_id="reserve-scenario-1",
        intent_id="intent-1",
        intent_payload_digest="digest-1",
        portfolio_version=7,
        version=3,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=100.0,
        notional=5000.0,
        initial_margin=1000.0,
        state=ReservationState.RESERVED,
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
    )
    snapshot = PortfolioRiskSnapshot(
        version=7,
        as_of=NOW,
        equity=10_000.0,
        available_balance=8_000.0,
        daily_pnl=0.0,
        drawdown_fraction=0.0,
        positions=(),
        reservations=(reservation,),
        kill_entries=False,
        kill_epoch=2,
        allowed_symbols=frozenset({"BTCUSDT"}),
        bracket_version="brackets-1",
        health_version="health-4",
        correlation_clusters={"BTCUSDT": "btc-beta"},
    )
    assert snapshot.reservations[0].portfolio_version == snapshot.version

    approval = RiskApproval(
        approval_id="approval-1",
        intent_id="intent-1",
        intent_payload_digest="digest-1",
        portfolio_version=7,
        kill_epoch=2,
        bracket_version="brackets-1",
        health_version="health-4",
        reservation_id="reservation-1",
        reservation_version=3,
        edge_digest="edge-digest-1",
        feasibility_digest="feasibility-digest-1",
        symbol="BTCUSDT",
        side=Side.LONG,
        leg_id="leg1",
        approved_entry_price=100.0,
        stop_price=98.0,
        quantity=50.0,
        notional=5000.0,
        risk_cash=100.0,
        leverage=5,
        initial_margin=1000.0,
        arming_state="armed_tiered",
        constraint_bindings=("trade_risk",),
        issued_at=NOW,
        expires_at=NOW + timedelta(seconds=5),
        policy_version="risk-v1",
    )
    assert approval.intent_payload_digest == reservation.intent_payload_digest
    names = {field.name for field in fields(RiskApproval)}
    assert {
        "intent_payload_digest",
        "portfolio_version",
        "kill_epoch",
        "bracket_version",
        "health_version",
        "reservation_version",
        "edge_digest",
        "feasibility_digest",
        "arming_state",
    } <= names
