"""Fee schedule anchors: Regular 2/5 bps, BNB 10%, rebate stacking, VIP1."""
import pytest

from research.lab.r3_execution.fee_schedule import (
    BNB_DISCOUNT_FRACTION,
    MAX_REBATE_SHARE_FRACTION,
    calculate_effective_fee_bps,
    calculate_fee_quote,
    tier_rate,
)


def test_regular_anchors():
    assert tier_rate(tier_name="regular", role="maker") == 2.0
    assert tier_rate(tier_name="regular", role="taker") == 5.0


def test_vip1_anchors():
    assert tier_rate(tier_name="vip1", role="maker") == 1.6
    assert tier_rate(tier_name="vip1", role="taker") == 4.0


def test_bnb_discount_ten_percent():
    assert BNB_DISCOUNT_FRACTION == 0.10
    assert calculate_effective_fee_bps(
        base_bps=5.0, bnb_discount_fraction=0.10
    ) == pytest.approx(4.5)


def test_rebate_stacks_after_bnb():
    assert MAX_REBATE_SHARE_FRACTION == 0.20
    assert calculate_effective_fee_bps(
        base_bps=5.0, bnb_discount_fraction=0.10, rebate_share_fraction=0.20
    ) == pytest.approx(5.0 * 0.9 * 0.8)


def test_rebate_above_public_max_rejected():
    with pytest.raises(ValueError):
        calculate_effective_fee_bps(base_bps=5.0, rebate_share_fraction=0.21)


def test_fee_quote_one_leg():
    assert calculate_fee_quote(notional_quote=1_000.0, fee_bps=5.0) == pytest.approx(0.5)


def test_unknown_tier_rejected():
    with pytest.raises(ValueError):
        tier_rate(tier_name="vip99", role="taker")
