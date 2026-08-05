from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.idempotency import (
    build_entry_intent,
    expected_entry_intent_payload_digest,
)
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.models import (
    PortfolioRiskSnapshot,
    PositionRisk,
    RiskLimits,
    RiskReservation,
    ReservationState,
    VenueBracket,
)
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility, FeasibilityQuality
from auto_trade.scenario.models import LegRole
from auto_trade.strategy.models import Side
from tests.auto_trade.entry.test_models_idempotency import _cell_key, _evidence, _scenario


NOW = datetime(2026, 7, 16, 12, 2, tzinfo=timezone.utc)


def _intent():
    scenario = _scenario()
    evidence = _evidence()
    return build_entry_intent(
        scenario,
        scenario.legs[0],
        evidence,
        decision_id="decision-1",
        cell_key=_cell_key(),
    )


def _add_intent():
    """A LEG1 intent re-roled to a follow-on ADD leg (same setup identity/allocation).

    ADD/LEG2 are exempt from the same-symbol setup dedup *only with own-setup
    attribution* (a same-side parent position or a same-group reservation), so this is
    the canonical intent for exercising min-combine against same-side same-symbol
    exposure.
    """
    base = replace(_intent(), leg_role=LegRole.ADD)
    return replace(base, payload_digest=expected_entry_intent_payload_digest(base))


def _leg2_intent():
    """A LEG1 intent re-roled to a follow-on LEG2 leg (same setup identity)."""
    base = replace(_intent(), leg_role=LegRole.LEG2)
    return replace(base, payload_digest=expected_entry_intent_payload_digest(base))


def _edge(**overrides):
    values = dict(
        strategy_id="A_pullback_swing",
        scenario_id="scenario-1",
        regime="trend",
        side=Side.LONG,
        style="swing",
        graduated=True,
        calibration_band="B",
        liquidity_state="normal",
        n_eff=100.0,
        gross_r_mean=1.2,
        cost_r=0.1,
        funding_r=0.0,
        net_r_mean=1.1,
        net_r_lcb=1.0,
        gross_r_lcb=1.2,
        cost_r_tail=0.2,
        capacity_notional=100_000.0,
        calibrated_at=NOW - timedelta(days=1),
        expires_at=NOW + timedelta(hours=1),
        model_version="edge-v1",
        provenance=("locked-walk-forward",),
    )
    values.update(overrides)
    if "gross_r_lcb" not in overrides:
        values["gross_r_lcb"] = values["net_r_lcb"] + values["cost_r_tail"] + values["funding_r"]
    return EdgeEstimate(**values)


def _feasibility(**overrides):
    values = dict(
        scenario_id="scenario-1",
        as_of=NOW - timedelta(seconds=1),
        expires_at=NOW + timedelta(seconds=30),
        liquidity_state="normal",
        spread_r=0.01,
        expected_impact_r=0.02,
        impact_tail_r=0.05,
        fill_probability=0.8,
        adverse_selection_r=0.02,
        participation_cap=0.1,
        capacity_notional=100_000.0,
        assumed_notional=100_000.0,
        latency_budget_ms=500,
        gap_through_r=0.1,
        cancel_risk=0.05,
        quality=FeasibilityQuality.VALID,
        provenance=("public-depth-replay",),
    )
    values.update(overrides)
    return ExecutionFeasibility(**values)


def _portfolio(
    *,
    positions=(),
    reservations=(),
    kill=False,
    daily=0.0,
    drawdown=0.0,
    as_of=NOW,
    protection_debt_quantity=0.0,
    correlation_clusters=None,
):
    return PortfolioRiskSnapshot(
        version=3,
        as_of=as_of,
        equity=10_000.0,
        available_balance=8_000.0,
        daily_pnl=daily,
        drawdown_fraction=drawdown,
        positions=positions,
        reservations=reservations,
        kill_entries=kill,
        kill_epoch=4,
        allowed_symbols=frozenset({"BTCUSDT"}),
        bracket_version="brackets-v1",
        health_version="health-v1",
        correlation_clusters=correlation_clusters or {"BTCUSDT": "btc-beta"},
        protection_debt_quantity=protection_debt_quantity,
    )


def _bracket(**overrides):
    values = dict(
        symbol="BTCUSDT",
        version="brackets-v1",
        max_notional=1_000_000.0,
        max_leverage=20,
        maintenance_margin_rate=0.004,
        maintenance_amount=0.0,
        margin_mode="isolated",
        as_of=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(hours=1),
        # ADD-1 venue order grid. These fixtures price BTCUSDT at a synthetic ~100 and exercise the
        # BUDGET gates, so the grid is deliberately fine and its minimums permissive — the venue
        # filter itself is exercised with realistic values in the dedicated tests below and in
        # tests/auto_trade/risk/test_venue_quantity_filter.py.
        step_size=0.001,
        min_quantity=0.001,
        min_notional=5.0,
    )
    values.update(overrides)
    return VenueBracket(**values)


def _thin_invalidation_intent(stop_price: float):
    """An entry whose THESIS invalidation sits a hair away (the live L1_fvg_reclaim_day geometry)."""
    base = _intent()
    thin = replace(base, invalidation=replace(base.invalidation, boundary=stop_price))
    return replace(thin, payload_digest=expected_entry_intent_payload_digest(thin))


def test_fee_floor_denies_a_stop_that_cannot_pay_for_its_own_round_trip():
    """THE 2026-07-21 POST-MORTEM LOCK (defence in depth). The stop is now the WIDER of the policy
    floor and the thesis invalidation, so under the SHIPPED policy (1.0x notional -> a 1.00% floor)
    this gate is redundant by construction — it can only fire if the notional policy is
    misconfigured wide enough to push the floor under the invalidation AND the invalidation is
    itself hair-thin. That is exactly the state that burned the account before the inversion:
    L1_fvg_reclaim_day ran a 0.108% median stop (min 0.007%) against a ~0.08% round trip, paid more
    in fees than its whole risk budget on 10 of 30 positions, and produced a 6% win rate. Keep the
    gate so a bad dial can never re-open that door."""
    entry = _intent().entry_band.reference
    decision = evaluate_entry_intent(
        _thin_invalidation_intent(entry * 0.9995),  # 0.05% invalidation
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        # 20x notional -> policy floor 1%/20 = 0.05%, so the max() is 0.05% and the round trip
        # (0.10% at the 2026-07-26 taker rate) costs 2.0R. Denied.
        RiskLimits(target_notional_fraction=20.0),
        NOW,
    )
    assert not decision.allowed
    assert "entry_cost_over_fee_floor" in decision.reasons


def test_target_fee_floor_denies_a_persisted_intent_under_runtime_fee():
    """Defence in depth: old durable scenarios bypass new materialization checks.

    The 06 gate owns the final risk-increase decision and receives the resolved runtime fee, so a
    READY intent restored from SQLite must be denied even when it was born under an older policy.
    """
    base = _intent()
    near = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=100.20, high=100.25, reference=100.225),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(near,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))

    decision = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(round_trip_fee_fraction=0.0012),
        NOW,
    )

    assert not decision.allowed
    assert "target_reward_under_fee_floor" in decision.reasons


def test_target_fee_floor_consumes_the_feasibility_tail_not_only_the_birth_band():
    """A current execution tail can move a just-valid target below the runtime floor."""
    base = _intent()
    # 하한 0.3030%(왕복 0.10% / 0.33): 기본 tail 의 adverse entry 101.00 은 101.306 을 요구하고,
    # tail 이 늘어난 쪽(adverse 101.05)은 101.356 을 요구한다 — 그 사이에 목표를 둔다.
    target = replace(
        base.payoff.targets[0],
        band=replace(base.payoff.targets[0].band, low=101.32, high=101.40, reference=101.36),
    )
    intent = replace(base, payoff=replace(base.payoff, targets=(target,)))
    intent = replace(intent, payload_digest=expected_entry_intent_payload_digest(intent))

    allowed = evaluate_entry_intent(
        intent, _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    denied = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(gap_through_r=0.13),  # total tail 0.21R -> adverse entry 101.05
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert allowed.allowed
    assert not denied.allowed
    assert "target_reward_under_fee_floor" in denied.reasons


def test_targetless_signal_exit_intent_is_not_rejected_by_the_target_floor():
    base = _intent()
    targetless = replace(base, payoff=replace(base.payoff, targets=()))
    targetless = replace(
        targetless, payload_digest=expected_entry_intent_payload_digest(targetless)
    )

    decision = evaluate_entry_intent(
        targetless,
        _edge(),
        _feasibility(gap_through_r=0.50),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed


def test_policy_floor_widens_a_hair_thin_thesis_invalidation():
    """THE INVERSION'S CORE GUARANTEE: a razor invalidation can no longer buy a huge position.
    The policy floor (risk_fraction / target_notional_fraction = 1.00%) replaces it, so notional
    stays at the 1.0x-equity target instead of exploding to the notional cap."""
    entry = _intent().entry_band.reference
    decision = evaluate_entry_intent(
        _thin_invalidation_intent(entry * 0.9995),  # 0.05% invalidation
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    # Floor applied: stop is 1.00% below the 100.0 entry, not the 0.05% invalidation.
    assert decision.approval.stop_price == pytest.approx(99.0)
    assert decision.approval.notional == pytest.approx(9000.0)


def test_fee_floor_admits_the_default_notional_policy():
    """The floor must NOT choke off bootstrap data collection: the shipped 1.0x policy yields a
    1.00% stop (~3.2x the measured 15m ATR of the core symbols) at a 0.08R fee cost."""
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    assert "entry_cost_over_fee_floor" not in decision.reasons


def test_positive_after_cost_lcb_produces_digest_bound_approval_without_grade():
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    approval = decision.approval
    assert approval.intent_payload_digest == _intent().payload_digest
    assert approval.risk_cash == pytest.approx(90.0)
    # Sizing direction inverted (2026-07-21) but the stop is the WIDER of the policy floor
    # (risk_fraction/target_notional_fraction = 1.00%) and this fixture's thesis invalidation
    # (95.0 = 5.00%), so the invalidation still governs here and the geometry is unchanged.
    assert approval.notional == pytest.approx(1800.0)
    assert approval.quantity == pytest.approx(18.0)
    assert approval.stop_price == pytest.approx(95.0)
    assert decision.reservation.allocation_frac == pytest.approx(0.9)
    assert decision.reservation.group_risk_cap_cash == pytest.approx(100.0)
    assert approval.health_version == "health-v1"
    assert approval.reservation_version == decision.reservation.version
    assert approval.edge_digest
    assert approval.feasibility_digest
    assert approval.arming_state == "armed_tiered"
    assert not hasattr(approval, "grade")


@pytest.mark.parametrize(
    ("edge", "feasibility", "portfolio", "reason"),
    (
        (
            _edge(net_r_lcb=0.0),
            _feasibility(),
            _portfolio(),
            "edge_not_selectable_after_current_cost",
        ),
        (_edge(), _feasibility(quality=FeasibilityQuality.DEGRADED), _portfolio(), "execution_not_feasible"),
        (_edge(), _feasibility(), _portfolio(kill=True), "kill_entries"),
        (_edge(), _feasibility(), _portfolio(daily=-600.0), "daily_loss_limit"),
    ),
)
def test_hard_eligibility_gates_are_independent_of_kelly(edge, feasibility, portfolio, reason):
    decision = evaluate_entry_intent(
        _intent(), edge, feasibility, portfolio, _bracket(), RiskLimits(), NOW
    )
    assert not decision.allowed
    assert reason in decision.reasons


def test_future_edge_and_execution_evidence_fail_closed_at_risk_boundary() -> None:
    future_edge = evaluate_entry_intent(
        _intent(),
        _edge(calibrated_at=NOW + timedelta(seconds=1)),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    future_book = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(as_of=NOW + timedelta(seconds=1)),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not future_edge.allowed
    assert "edge_not_selectable" in future_edge.reasons
    assert not future_book.allowed
    assert "execution_not_feasible" in future_book.reasons


def test_current_execution_tail_cost_can_deny_an_old_positive_edge() -> None:
    feasibility = _feasibility(
        spread_r=0.20,
        impact_tail_r=0.50,
        adverse_selection_r=0.20,
        gap_through_r=0.40,
    )
    decision = evaluate_entry_intent(
        _intent(), _edge(), feasibility, _portfolio(), _bracket(), RiskLimits(), NOW
    )

    assert not decision.allowed
    assert "edge_not_selectable_after_current_cost" in decision.reasons


def test_bootstrap_edge_bypasses_economic_lcb_and_edge_capacity_only():
    bootstrap = _edge(
        graduated=False,
        calibration_band=None,
        n_eff=0.0,
        gross_r_mean=0.0,
        cost_r=0.0,
        funding_r=0.0,
        net_r_mean=0.0,
        net_r_lcb=0.0,
        gross_r_lcb=0.0,
        cost_r_tail=0.0,
        capacity_notional=0.0,
    )
    decision = evaluate_entry_intent(
        _intent(),
        bootstrap,
        _feasibility(capacity_notional=2_000.0),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed
    assert decision.approval.risk_cash == pytest.approx(90.0)
    assert decision.approval.arming_state == "bootstrap"
    assert "edge_capacity" not in decision.approval.constraint_bindings


def test_edge_style_must_match_entry_intent_style():
    decision = evaluate_entry_intent(
        _intent(),
        _edge(style="day"),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not decision.allowed
    assert "edge_style_mismatch" in decision.reasons


def test_edge_cell_key_must_exactly_match_the_point_in_time_intent_key():
    decision = evaluate_entry_intent(
        _intent(),
        _edge(regime="range"),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not decision.allowed
    assert "edge_cell_key_mismatch" in decision.reasons


def test_matching_forged_cell_key_pair_cannot_reuse_stale_intent_digest():
    intent = _intent()
    forged_key = replace(intent.cell_key, regime="range")
    forged_intent = replace(intent, cell_key=forged_key)

    decision = evaluate_entry_intent(
        forged_intent,
        _edge(regime="range"),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not decision.allowed
    assert "intent_payload_digest_mismatch" in decision.reasons


def test_capacity_and_existing_heat_shrink_via_min_combine():
    capacity_limited = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(capacity_notional=1000.0),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert capacity_limited.allowed
    assert capacity_limited.approval.notional == pytest.approx(1000.0)
    assert "execution_capacity" in capacity_limited.approval.constraint_bindings

    reservation = RiskReservation(
        reservation_id="existing-reservation",
        group_id="other-group",
        intent_id="other-intent",
        intent_payload_digest="other-digest",
        portfolio_version=3,
        version=1,
        symbol="ETHUSDT",
        side=Side.LONG,
        correlation_cluster="eth-beta",
        risk_cash=550.0,
        notional=27500.0,
        initial_margin=2750.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
    )
    heat_limited = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(
            reservations=(reservation,),
            correlation_clusters={"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta"},
        ),
        _bracket(), RiskLimits(), NOW
    )
    assert heat_limited.allowed
    assert heat_limited.approval.risk_cash == pytest.approx(50.0)
    assert "portfolio_heat" in heat_limited.approval.constraint_bindings


def test_exact_same_intent_with_active_reservation_is_denied_as_duplicate():
    first = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert first.allowed
    second = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(first.reservation,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert not second.allowed
    assert "intent_already_reserved" in second.reasons


def test_distinct_leg_intent_consumes_shared_ladder_budget():
    first = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert first.allowed
    second_intent = replace(
        _intent(),
        intent_id="intent-leg-2",
        leg_id="leg-2",
    )
    second_intent = replace(
        second_intent,
        payload_digest=expected_entry_intent_payload_digest(second_intent),
    )
    second = evaluate_entry_intent(
        second_intent,
        _edge(),
        _feasibility(),
        _portfolio(reservations=(first.reservation,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert second.allowed
    assert second.approval.risk_cash == pytest.approx(10.0)
    assert "group_budget" in second.approval.constraint_bindings


def test_open_position_without_stop_makes_heat_unknown_and_denies_new_risk():
    unknown = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 105.0, None, 2, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(positions=(unknown,)),
        _bracket(), RiskLimits(), NOW
    )
    assert not decision.allowed
    assert "portfolio_heat_unknown_stop" in decision.reasons


@pytest.mark.parametrize(
    ("portfolio", "reason"),
    (
        (_portfolio(as_of=NOW - timedelta(seconds=11)), "portfolio_snapshot_stale"),
        (_portfolio(protection_debt_quantity=0.1), "protection_debt"),
    ),
)
def test_stale_portfolio_or_protection_debt_denies_new_risk(portfolio, reason):
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), portfolio, _bracket(), RiskLimits(), NOW
    )
    assert not decision.allowed
    assert reason in decision.reasons


def test_margin_and_liquidation_cap_apply_after_edge_target():
    limits = RiskLimits(max_total_margin_fraction=0.01, max_leverage=3)
    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), limits, NOW
    )
    assert decision.allowed
    assert decision.approval.initial_margin <= 100.0 + 1e-9
    assert decision.approval.leverage <= 3
    assert "margin_capacity" in decision.approval.constraint_bindings


def test_venue_maintenance_amount_is_used_in_isolated_stop_buffer_model():
    limits = RiskLimits(max_total_margin_fraction=0.01, max_leverage=10)
    without_amount = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(maintenance_margin_rate=0.10, maintenance_amount=0.0),
        limits,
        NOW,
    )
    with_amount = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(maintenance_margin_rate=0.10, maintenance_amount=100.0),
        limits,
        NOW,
    )

    assert without_amount.allowed and with_amount.allowed
    assert without_amount.approval.notional == pytest.approx(600.0)
    assert with_amount.approval.notional == pytest.approx(1000.0)
    assert without_amount.approval.leverage == 6
    assert with_amount.approval.leverage == 10


def test_cluster_heat_min_combines_existing_position_and_new_risk() -> None:
    existing = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        175.0,
        100.0,
        100.0,
        98.0,
        10,
        "btc-beta",
    )
    limits = RiskLimits(
        max_trade_risk_fraction=0.03,
        max_portfolio_heat_fraction=0.06,
        max_cluster_heat_fraction=0.04,
        # Keep CLUSTER HEAT the binding constraint under the inverted sizing (2026-07-21): the
        # policy notional (1.0x equity) would otherwise trip the symbol-notional cap first and this
        # test would stop exercising the cluster-heat min-combine it exists for.
        max_symbol_notional_fraction=10.0,
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(),
        limits,
        NOW,
    )

    assert decision.allowed
    assert decision.approval.risk_cash == pytest.approx(50.0)
    assert "cluster_heat" in decision.approval.constraint_bindings


def test_symbol_notional_cap_subtracts_open_and_reserved_same_symbol_exposure():
    existing = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        10.0,
        100.0,
        100.0,
        99.0,
        10,
        "btc-beta",
    )
    pending = RiskReservation(
        reservation_id="pending-btc",
        group_id="other-group",
        intent_id="other-intent",
        intent_payload_digest="other-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=500.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,), reservations=(pending,)),
        _bracket(),
        RiskLimits(max_symbol_notional_fraction=0.20),
        NOW,
    )

    assert decision.allowed
    assert decision.approval.notional == pytest.approx(500.0)
    assert "symbol_notional" in decision.approval.constraint_bindings


def test_venue_bracket_cap_subtracts_existing_same_symbol_exposure():
    existing = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        90.0,
        100.0,
        100.0,
        99.0,
        10,
        "btc-beta",
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(max_notional=10_000.0),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed
    assert decision.approval.notional == pytest.approx(1_000.0)
    assert "venue_bracket" in decision.approval.constraint_bindings


def test_unknown_candidate_correlation_cluster_fails_closed() -> None:
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(correlation_clusters={"ETHUSDT": "eth-beta"}),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "correlation_cluster_unknown" in decision.reasons


def test_open_same_symbol_position_denies_a_new_primary_entry():
    existing = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def test_add_leg_is_exempt_from_the_same_symbol_setup_dedup():
    existing = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _add_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(existing,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_leg2_follow_on_is_exempt_even_when_leg1_already_filled():
    # V2 leg2 carve-out parity: a planned second leg adding to the *same* setup must
    # not be deduped against its own leg1 position (the ladder deepens after leg1 fills).
    filled_leg1 = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    base = replace(_intent(), leg_role=LegRole.LEG2)
    leg2 = replace(base, payload_digest=expected_entry_intent_payload_digest(base))
    decision = evaluate_entry_intent(
        leg2,
        _edge(),
        _feasibility(),
        _portfolio(positions=(filled_leg1,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_open_position_on_a_different_symbol_does_not_dedup():
    other = PositionRisk(
        "position-1", "ETHUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "eth-beta"
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(
            positions=(other,),
            correlation_clusters={"BTCUSDT": "btc-beta", "ETHUSDT": "eth-beta"},
        ),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_foreign_scenario_reservation_alone_denies_a_new_primary_entry():
    foreign = RiskReservation(
        reservation_id="foreign-btc",
        group_id="reserve-other-scenario",
        intent_id="other-intent",
        intent_payload_digest="other-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=500.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(foreign,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def test_opposite_side_same_symbol_position_denies_a_primary_leg1():
    # The LEG1 same-symbol blocker is side-agnostic (V2 duplicate_position_guard.py:104-107
    # matches on symbol + qty > 0 only): a SHORT already open on BTCUSDT still blocks a
    # fresh LONG LEG1 from stacking on the same symbol.
    opposite = PositionRisk(
        "position-1", "BTCUSDT", Side.SHORT, 1.0, 100.0, 100.0, 101.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(opposite,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def _own_group_reservation():
    return RiskReservation(
        reservation_id="own-group-reservation",
        group_id="reserve-scenario-1",
        intent_id="own-group-intent",
        intent_payload_digest="own-group-digest",
        portfolio_version=3,
        version=1,
        symbol="BTCUSDT",
        side=Side.LONG,
        correlation_cluster="btc-beta",
        risk_cash=10.0,
        notional=500.0,
        initial_margin=50.0,
        state=ReservationState.RESERVED,
        created_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(minutes=5),
        group_risk_cap_cash=100.0,
    )


def test_same_group_reservation_does_not_block_a_primary_leg1():
    # A same reservation_group_id active reservation is this setup's own other leg, so the
    # LEG1 dedup exempts it (only a *foreign*-group same-symbol reservation blocks). This
    # is the group carve-out branch: reserve-scenario-1 == the intent's group.
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(_own_group_reservation(),)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_leg2_facing_an_opposite_direction_position_is_denied_like_a_stack():
    # grok reproduction: a LEG2 LONG must NOT be waved through onto an existing SHORT on
    # the same symbol. The follow-on role alone is not own-setup attribution — with no
    # same-side parent and no same-group reservation this is an independent stack (V2
    # duplicate_position_guard.py:194 opposite_side_open).
    opposite = PositionRisk(
        "position-1", "BTCUSDT", Side.SHORT, 1.0, 100.0, 100.0, 101.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(opposite,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


def test_leg2_with_a_same_side_parent_position_is_exempt():
    # Normal scale-in: a same-direction open position is own-setup attribution (V2
    # duplicate_position_guard.py:196 scale_in_leg2_same_side), so the LEG2 add is allowed.
    parent = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 1.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(positions=(parent,)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_leg2_with_a_same_group_reservation_is_exempt():
    # The setup's own other leg (same reservation_group_id) is own-setup attribution, so a
    # LEG2 is not deduped against it even before any position of this setup is open.
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(reservations=(_own_group_reservation(),)),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert decision.allowed
    assert "symbol_position_exists" not in decision.reasons


def test_a_parentless_leg2_is_denied_like_a_primary_entry():
    # No same-side parent and no same-group reservation -> the LEG2 has no setup to add to,
    # so it is treated exactly like a new primary entry (V2 no_parent_position).
    decision = evaluate_entry_intent(
        _leg2_intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )
    assert not decision.allowed
    assert "symbol_position_exists" in decision.reasons


# ── maker E: reservation/approval TTL 의 집행 계획 결합 (설계 §③ "5초 reservation expiry") ──


def test_reservation_expiry_default_path_is_the_five_second_cap():
    from datetime import timedelta as _td

    decision = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.allowed
    assert decision.reservation.expires_at == NOW + _td(seconds=5)
    assert decision.approval.expires_at == NOW + _td(seconds=5)


def test_taker_plan_is_byte_identical_to_no_plan():
    from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute

    bare = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    routed = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        execution_plan=EntryExecutionPlan(
            EntryExecutionRoute.TAKER, None, None, ("aggressive_required",)
        ),
    )
    assert routed == bare


def test_passive_plan_binds_reservation_expiry_to_the_resting_budget():
    from datetime import timedelta as _td

    from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute

    plan = EntryExecutionPlan(
        EntryExecutionRoute.PASSIVE_THEN_TAKER, 99.9, 120.0, ("passive_preferred_resolved",)
    )
    decision = evaluate_entry_intent(
        _intent(),
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
        execution_plan=plan,
    )
    assert decision.allowed
    # 120s 예산 + 30s grace — feasibility(30s)·edge(1h)·bracket(1h) 만료는 min 에서 제외
    # (설계: resting 은 승인-입력 신선도 창 밖까지 기다리는 주문이다). intent TTL 은 상위
    # 시계로 남는다 — 이 픽스처의 intent 는 잔여 ~14분이라 비구속.
    assert decision.reservation.expires_at == NOW + _td(seconds=150)
    assert decision.approval.expires_at == NOW + _td(seconds=150)
    # 판정 자체(사이징·게이트)는 경로와 무관 — 승인 수량/스톱은 taker 와 동일해야 한다.
    bare = evaluate_entry_intent(
        _intent(), _edge(), _feasibility(), _portfolio(), _bracket(), RiskLimits(), NOW
    )
    assert decision.approval.quantity == bare.approval.quantity
    assert decision.approval.stop_price == bare.approval.stop_price


def test_passive_limit_over_fill_risk_drift_cap_is_denied_before_claim():
    """A known resting price cannot bypass the same risk multiple used at fill time."""
    from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
    from auto_trade.scenario.models import PriceBand

    base = _intent()
    wide_target = replace(
        base.payoff.targets[0],
        band=PriceBand(129.0, 131.0, 130.0),
    )
    intent = replace(
        base,
        entry_band=PriceBand(99.0, 110.0, 100.0),
        payoff=replace(base.payoff, targets=(wide_target,)),
    )
    intent = replace(
        intent,
        payload_digest=expected_entry_intent_payload_digest(intent),
    )
    plan = EntryExecutionPlan(
        EntryExecutionRoute.PASSIVE_THEN_TAKER,
        109.0,
        120.0,
        ("passive_preferred_resolved",),
    )

    decision = evaluate_entry_intent(
        intent,
        _edge(),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(max_fill_risk_drift=1.8),
        NOW,
        execution_plan=plan,
    )

    assert not decision.allowed
    assert decision.reasons == ("passive_limit_risk_drift_exceeded",)
