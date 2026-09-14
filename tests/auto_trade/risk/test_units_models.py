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
    fill_risk_drift,
    quantity_from_risk,
    risk_geometry,
    risk_from_quantity,
)
from auto_trade.strategies.models import Side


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


def test_fill_risk_drift_is_one_at_the_approved_entry_and_side_symmetric():
    # LONG: approved entry 100 / stop 95 -> budget 5. A fill AT the reference is exactly 1.0; a fill
    # 1.0 above it carries 6/5 = 1.2 of the budgeted R, and a fill BELOW it (favourable) < 1.
    budget = 5.0
    assert fill_risk_drift(
        fill_price=100.0, stop_price=95.0, budgeted_risk_per_unit=budget
    ) == pytest.approx(1.0)
    assert fill_risk_drift(
        fill_price=101.0, stop_price=95.0, budgeted_risk_per_unit=budget
    ) == pytest.approx(1.2)
    assert fill_risk_drift(
        fill_price=99.5, stop_price=95.0, budgeted_risk_per_unit=budget
    ) == pytest.approx(0.9)
    # SHORT is the mirror image (approved entry 100 / stop 105): the adverse fill is BELOW the
    # reference and must produce the SAME multiple — the guard cannot be a LONG-only accident.
    assert fill_risk_drift(
        fill_price=100.0, stop_price=105.0, budgeted_risk_per_unit=budget
    ) == pytest.approx(1.0)
    assert fill_risk_drift(
        fill_price=99.0, stop_price=105.0, budgeted_risk_per_unit=budget
    ) == pytest.approx(1.2)
    assert fill_risk_drift(
        fill_price=100.5, stop_price=105.0, budgeted_risk_per_unit=budget
    ) == pytest.approx(0.9)


@pytest.mark.parametrize(
    ("fill", "stop", "budget"),
    (
        (100.0, 95.0, 0.0),            # div-by-zero budget
        (100.0, 95.0, -1.0),           # negative budget
        (100.0, 95.0, float("nan")),   # NaN budget (NaN comparisons would slip a bare > check)
        (float("nan"), 95.0, 5.0),     # NaN fill
        (0.0, 95.0, 5.0),              # non-positive price
        (100.0, 0.0, 5.0),             # non-positive stop
    ),
)
def test_fill_risk_drift_refuses_degenerate_inputs(fill, stop, budget):
    # The ratio is a gate denominator: a zero/NaN budget must RAISE, never silently return inf/NaN
    # (``NaN > cap`` is False, i.e. a NaN would PASS the guard it is supposed to fail).
    with pytest.raises(ValueError):
        fill_risk_drift(
            fill_price=fill, stop_price=stop, budgeted_risk_per_unit=budget
        )


def test_limits_bound_max_fill_risk_drift_on_both_sides():
    # 1.0 exactly would refuse every fill that pays a single tick of adverse slippage = a
    # permanently closed entry lane; non-finite would disable the ceiling silently; ABOVE 2.0 the
    # ceiling admits twice the budgeted R (the worst measured drift was 1.80x), i.e. the gate is off.
    # The upper bound is deliberately doubled with the config registry's (1.0, 2.0]: the registry
    # only guards the dial FILE, this dataclass guards every direct construction.
    for bad in (1.0, 0.5, 2.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="max_fill_risk_drift"):
            RiskLimits(max_fill_risk_drift=bad)
    assert RiskLimits().max_fill_risk_drift == pytest.approx(1.8)
    assert RiskLimits(max_fill_risk_drift=2.0).max_fill_risk_drift == pytest.approx(2.0)


def test_limits_require_a_positive_finite_reward_to_risk_floor():
    # 0 이하는 게이트를 조용히 끄는 값(모든 비가 0 이상)이고, 비유한은 모든 목표형 진입을 영구
    # 거부한다 — 둘 다 표현 가능해서는 안 된다. 기본 1.2 = BM1 의 reward>=risk 승격 + 집행비용 여유.
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="min_reward_to_risk"):
            RiskLimits(min_reward_to_risk=bad)
    assert RiskLimits().min_reward_to_risk == pytest.approx(1.2)
    assert RiskLimits(min_reward_to_risk=2.5).min_reward_to_risk == pytest.approx(2.5)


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
        geometry_digest="geometry-digest-1",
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


def test_per_leg_margin_fraction_must_fit_inside_the_total_margin_budget():
    assert RiskLimits().per_leg_margin_fraction is None
    assert RiskLimits().effective_per_leg_margin_fraction == pytest.approx(0.5)
    assert RiskLimits(per_leg_margin_fraction=0.1).effective_per_leg_margin_fraction == (
        pytest.approx(0.1)
    )
    for bad in (0.0, -0.1, 0.6, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="per_leg_margin_fraction"):
            RiskLimits(per_leg_margin_fraction=bad)
    # The bound follows the total budget, not a fixed 0.5.
    assert RiskLimits(
        max_total_margin_fraction=1.0, per_leg_margin_fraction=0.8
    ).per_leg_margin_fraction == pytest.approx(0.8)


def test_min_size_fraction_of_intent_defaults_on_and_allows_off_only_directly():
    assert RiskLimits().min_size_fraction_of_intent == pytest.approx(0.25)
    assert RiskLimits(min_size_fraction_of_intent=0.0).min_size_fraction_of_intent == 0.0
    for bad in (-0.1, 1.5, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match="min_size_fraction_of_intent"):
            RiskLimits(min_size_fraction_of_intent=bad)
