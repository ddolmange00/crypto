"""Fill realism: direction, role asymmetry, determinism, validation."""
import pytest

from research.lab.r3_execution.fill_realism import (
    apply_latency_shift,
    calculate_fill_price,
    calculate_market_impact_bps,
    calculate_slippage_quote,
    calculate_spread_cost_bps,
    estimate_partial_fill,
)


def test_taker_crosses_half_spread_maker_improves():
    assert calculate_spread_cost_bps(role="taker", spread_bps=2.0) == pytest.approx(1.0)
    assert calculate_spread_cost_bps(role="maker", spread_bps=2.0) == pytest.approx(-1.0)


def test_latency_adverse_direction():
    assert apply_latency_shift(
        price=100.0, side="LONG", shift_bps=10.0, role="taker"
    ) == pytest.approx(100.1)
    assert apply_latency_shift(
        price=100.0, side="SHORT", shift_bps=10.0, role="taker"
    ) == pytest.approx(99.9)
    assert (
        apply_latency_shift(price=100.0, side="LONG", shift_bps=10.0, role="maker")
        == 100.0
    )


def test_partial_fill_splits_exactly():
    split = estimate_partial_fill(requested_qty=1.0, fill_ratio=0.6)
    assert split.filled_qty == pytest.approx(0.6)
    assert split.residual_qty == pytest.approx(0.4)
    assert split.filled_qty + split.residual_qty == pytest.approx(1.0)


def test_partial_fill_ratio_bounds():
    with pytest.raises(ValueError):
        estimate_partial_fill(requested_qty=1.0, fill_ratio=1.5)


def test_impact_grows_with_size():
    small = calculate_market_impact_bps(
        order_qty=1.0, reference_depth_qty=100.0, slope_bps=2.0
    )
    big = calculate_market_impact_bps(
        order_qty=10.0, reference_depth_qty=100.0, slope_bps=2.0
    )
    assert big == pytest.approx(10 * small)


def test_taker_fill_worse_than_maker_same_mid():
    taker = calculate_fill_price(
        mid_price=100.0,
        side="LONG",
        role="taker",
        spread_bps=2.0,
        slippage_bps=1.0,
        latency_shift_bps=1.0,
        impact_bps=1.0,
    )
    maker = calculate_fill_price(
        mid_price=100.0,
        side="LONG",
        role="maker",
        spread_bps=2.0,
        slippage_bps=1.0,
        latency_shift_bps=1.0,
        impact_bps=1.0,
    )
    assert taker > 100.0
    assert maker < taker


def test_slippage_non_negative():
    assert calculate_slippage_quote(
        notional_quote=-2_000.0, slippage_bps=1.0
    ) == pytest.approx(0.2)


def test_invalid_price_rejected():
    with pytest.raises(ValueError):
        calculate_fill_price(
            mid_price=-1.0,
            side="LONG",
            role="taker",
            spread_bps=1.0,
            slippage_bps=1.0,
            latency_shift_bps=0.0,
            impact_bps=0.0,
        )
