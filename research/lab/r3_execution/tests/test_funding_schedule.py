"""Funding: sign, settlement count, cap clamp, validation."""
import pytest

from research.lab.r3_execution.funding_schedule import (
    FundingSpec,
    calculate_funding_quote,
)


def test_long_pays_short_receives():
    spec = FundingSpec(rate_8h_bps=1.0, cap_8h_bps=5.0)
    long_cost = calculate_funding_quote(
        side="LONG", position_qty=1.0, mark_price=10_000.0, settlements=1, spec=spec
    )
    short_cost = calculate_funding_quote(
        side="SHORT", position_qty=1.0, mark_price=10_000.0, settlements=1, spec=spec
    )
    assert long_cost == pytest.approx(1.0)
    assert short_cost == pytest.approx(-1.0)


def test_settlements_scale_linearly():
    spec = FundingSpec(rate_8h_bps=1.0, cap_8h_bps=5.0)
    one = calculate_funding_quote(
        side="LONG", position_qty=1.0, mark_price=10_000.0, settlements=1, spec=spec
    )
    three = calculate_funding_quote(
        side="LONG", position_qty=1.0, mark_price=10_000.0, settlements=3, spec=spec
    )
    assert three == pytest.approx(3 * one)


def test_cap_clamps_rate():
    spec = FundingSpec(rate_8h_bps=30.0, cap_8h_bps=5.0)
    assert calculate_funding_quote(
        side="LONG", position_qty=1.0, mark_price=10_000.0, settlements=1, spec=spec
    ) == pytest.approx(5.0)


def test_negative_settlements_rejected():
    spec = FundingSpec(rate_8h_bps=1.0, cap_8h_bps=5.0)
    with pytest.raises(ValueError):
        calculate_funding_quote(
            side="LONG",
            position_qty=1.0,
            mark_price=10_000.0,
            settlements=-1,
            spec=spec,
        )
