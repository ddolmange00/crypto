from dataclasses import replace

import pytest

import auto_trade.risk.edge_policy as edge_policy
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.risk.engine import evaluate_entry_intent
from auto_trade.risk.heat import project_heat
from auto_trade.risk.models import PositionRisk, RiskLimits
from auto_trade.strategies.models import Side
from tests.auto_trade.risk.test_engine import (
    NOW,
    _bracket,
    _edge,
    _feasibility,
    _intent,
    _portfolio,
)


EXPECTED_BASE_R = {"scalp": 0.005, "day": 0.01, "swing": 0.01}
EXPECTED_TIERS = {
    "scalp": {"C": 0.6, "B": 1.0, "A": 1.3},
    "day": {"C": 0.7, "B": 1.0, "A": 1.4},
    "swing": {"C": 0.7, "B": 1.0, "A": 1.4},
}


def test_research_grounded_style_band_defaults_and_c_tier_are_active():
    limits = RiskLimits()

    assert dict(limits.style_base_r) == EXPECTED_BASE_R
    assert {style: dict(bands) for style, bands in limits.tier_mult.items()} == EXPECTED_TIERS
    for style, bands in EXPECTED_TIERS.items():
        for band, multiplier in bands.items():
            sizing = edge_policy.edge_sizing(
                _edge(style=style, calibration_band=band), limits
            )
            assert sizing.risk_fraction == pytest.approx(
                EXPECTED_BASE_R[style] * multiplier
            )
            assert sizing.risk_fraction > 0
            assert sizing.arming_state == "armed_tiered"


def test_ungraduated_edge_uses_style_base_without_lcb_or_band_scaling():
    sizing = edge_policy.edge_sizing(
        _edge(
            style="scalp",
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
        ),
        RiskLimits(),
    )

    assert sizing.risk_fraction == pytest.approx(0.005)
    assert sizing.arming_state == "bootstrap"


def test_edge_sizing_prices_the_live_execution_tail_not_only_the_edges_own_cost():
    """The gate used to feed the edge its OWN tail back, so the book never entered sizing.

    ``economically_selectable`` takes ``max(edge.cost_r_tail, execution_cost_tail_r)``; passing
    ``edge.cost_r_tail`` made that max a no-op. This edge clears its own 0.02R tail and fails the
    04 feasibility tail (spread + impact_tail + adverse_selection + gap_through = 0.18R).
    """
    thin_edge = _edge(cost_r_tail=0.02, net_r_lcb=0.05)
    limits = RiskLimits()
    live_tail = _feasibility().conservative_cost_tail_r

    assert live_tail == pytest.approx(0.18)
    own_tail_only = edge_policy.edge_sizing(thin_edge, limits)
    against_the_book = edge_policy.edge_sizing(
        thin_edge, limits, execution_cost_tail_r=live_tail
    )

    assert own_tail_only.arming_state == "armed_tiered"
    assert own_tail_only.risk_fraction > 0
    assert against_the_book.arming_state == "armed_gated"
    assert against_the_book.risk_fraction == 0.0


def test_edge_sizing_default_tail_is_byte_identical_to_the_edges_own_tail():
    """``0.0`` must be a faithful fallback for callers holding no feasibility, not a relaxation."""
    limits = RiskLimits()
    for band in ("C", "B", "A"):
        edge = _edge(calibration_band=band)
        assert edge_policy.edge_sizing(edge, limits) == edge_policy.edge_sizing(
            edge, limits, execution_cost_tail_r=edge.cost_r_tail
        )
        # A tail cheaper than the edge's own history changes nothing (the max keeps cost_r_tail).
        assert edge_policy.edge_sizing(
            edge, limits, execution_cost_tail_r=edge.cost_r_tail / 2.0
        ) == edge_policy.edge_sizing(edge, limits)


@pytest.mark.parametrize("bad_tail", (float("nan"), float("inf"), -0.01, True))
def test_edge_sizing_refuses_a_non_finite_or_negative_execution_tail(bad_tail):
    """A NaN would make every comparison False and silently arm a cell the tail should gate."""
    with pytest.raises(ValueError, match="execution_cost_tail_r"):
        edge_policy.edge_sizing(_edge(), RiskLimits(), execution_cost_tail_r=bad_tail)


def test_risk_owned_provisional_cash_uses_the_same_tier_policy_as_entry():
    cash = edge_policy.provisional_risk_cash(
        _edge(style="swing", calibration_band="A"),
        equity=10_000.0,
        limits=RiskLimits(),
    )

    assert cash == pytest.approx(140.0)


def test_non_monotone_tier_table_fails_closed_at_configuration_load():
    broken = {
        style: dict(bands) for style, bands in EXPECTED_TIERS.items()
    }
    broken["swing"] = {"C": 0.7, "B": 1.0, "A": 0.9}

    with pytest.raises(ValueError, match="A >= B >= C"):
        RiskLimits(tier_mult=broken)


@pytest.mark.parametrize(
    ("style", "band"),
    tuple(
        (style, band)
        for style in EXPECTED_TIERS
        for band in ("C", "B", "A")
    ),
)
def test_every_style_band_has_a_live_liquidation_safe_cell(style, band):
    base_intent = _intent()
    intent = replace(
        base_intent,
        style=style,
        cell_key=replace(base_intent.cell_key, style=style),
    )
    intent = replace(
        intent,
        payload_digest=expected_entry_intent_payload_digest(intent),
    )
    decision = evaluate_entry_intent(
        intent,
        _edge(style=style, calibration_band=band),
        _feasibility(),
        _portfolio(),
        _bracket(),
        RiskLimits(),
        NOW,
    )

    assert decision.allowed
    assert decision.approval.leverage >= 1


def test_heat_budget_is_cash_based_and_subtracts_registered_exposure():
    position = PositionRisk(
        "position-1",
        "BTCUSDT",
        Side.LONG,
        50.0,
        100.0,
        100.0,
        98.0,
        5,
        "btc-beta",
    )
    budget = project_heat(_portfolio(positions=(position,)), RiskLimits())

    assert budget.unknown_reason is None
    assert budget.portfolio_remaining_cash == pytest.approx(500.0)
    assert budget.cluster_remaining_cash["btc-beta"] == pytest.approx(300.0)


def test_unregistered_position_cluster_makes_heat_budget_fail_closed():
    position = PositionRisk(
        "position-1",
        "ETHUSDT",
        Side.LONG,
        1.0,
        100.0,
        100.0,
        98.0,
        5,
        "eth-beta",
    )
    budget = project_heat(_portfolio(positions=(position,)), RiskLimits())

    assert budget.unknown_reason == "portfolio_heat_unregistered_cluster:position-1"
    assert budget.portfolio_remaining_cash == 0.0
    assert all(value == 0.0 for value in budget.cluster_remaining_cash.values())
