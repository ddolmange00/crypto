from __future__ import annotations

import pytest

from auto_trade.execute.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill
from auto_trade.strategy.models import Side


def book() -> ShadowBook:
    return ShadowBook(
        bids=(ShadowLevel(99.9, 2.0), ShadowLevel(99.8, 3.0)),
        asks=(ShadowLevel(100.1, 1.0), ShadowLevel(100.2, 2.0)),
        source_frame_id="book-1",
    )


def test_long_market_shadow_fill_walks_asks_and_computes_realized_cost() -> None:
    result = simulate_aggressive_fill(
        side=Side.LONG,
        requested_quantity=2.0,
        reference_price=100.0,
        book=book(),
        taker_fee_rate=0.0004,
        latency_adverse_move_bps=0.0,
    )

    assert result.filled_quantity == 2.0
    assert result.unfilled_quantity == 0
    assert result.average_fill_price == pytest.approx((100.1 + 100.2) / 2)
    assert result.fee_quote == pytest.approx(result.filled_notional * 0.0004)
    assert result.slippage_bps > 0


def test_insufficient_visible_depth_is_partial_not_phantom_full_fill() -> None:
    result = simulate_aggressive_fill(
        side=Side.LONG,
        requested_quantity=10.0,
        reference_price=100.0,
        book=book(),
        taker_fee_rate=0.0004,
        latency_adverse_move_bps=0.0,
    )
    assert result.filled_quantity == 3.0
    assert result.unfilled_quantity == 7.0
    assert result.partial


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
def test_latency_adverse_move_worsens_fill_for_both_sides(side) -> None:
    base = simulate_aggressive_fill(
        side=side,
        requested_quantity=1.0,
        reference_price=100.0,
        book=book(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    delayed = simulate_aggressive_fill(
        side=side,
        requested_quantity=1.0,
        reference_price=100.0,
        book=book(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=10.0,
    )
    if side is Side.LONG:
        assert delayed.average_fill_price > base.average_fill_price
    else:
        assert delayed.average_fill_price < base.average_fill_price
    assert delayed.slippage_bps > base.slippage_bps


def test_shadow_book_rejects_crossed_or_unsorted_depth() -> None:
    with pytest.raises(ValueError, match="asks"):
        ShadowBook(
            bids=(ShadowLevel(99.0, 1.0),),
            asks=(ShadowLevel(101.0, 1.0), ShadowLevel(100.0, 1.0)),
            source_frame_id="bad",
        )
    with pytest.raises(ValueError, match="crossed"):
        ShadowBook(
            bids=(ShadowLevel(101.0, 1.0),),
            asks=(ShadowLevel(100.0, 1.0),),
            source_frame_id="crossed",
        )
