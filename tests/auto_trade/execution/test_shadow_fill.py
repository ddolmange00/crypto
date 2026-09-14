from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill
from auto_trade.strategies.models import Side


ACCEPTED = datetime(2026, 7, 18, tzinfo=timezone.utc)
AS_OF = ACCEPTED - timedelta(seconds=1)  # book captured before acceptance


def book(*, as_of: datetime = AS_OF) -> ShadowBook:
    return ShadowBook(
        bids=(ShadowLevel(99.9, 2.0), ShadowLevel(99.8, 3.0)),
        asks=(ShadowLevel(100.1, 1.0), ShadowLevel(100.2, 2.0)),
        source_frame_id="book-1",
        as_of=as_of,
    )


def test_long_market_shadow_fill_walks_asks_and_computes_realized_cost() -> None:
    result = simulate_aggressive_fill(
        side=Side.LONG,
        requested_quantity=2.0,
        reference_price=100.0,
        book=book(),
        accepted_at=ACCEPTED,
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
        accepted_at=ACCEPTED,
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
        accepted_at=ACCEPTED,
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    delayed = simulate_aggressive_fill(
        side=side,
        requested_quantity=1.0,
        reference_price=100.0,
        book=book(),
        accepted_at=ACCEPTED,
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
            as_of=AS_OF,
        )
    with pytest.raises(ValueError, match="crossed"):
        ShadowBook(
            bids=(ShadowLevel(101.0, 1.0),),
            asks=(ShadowLevel(100.0, 1.0),),
            source_frame_id="crossed",
            as_of=AS_OF,
        )


def test_shadow_book_rejects_naive_as_of() -> None:
    with pytest.raises(ValueError, match="as_of"):
        ShadowBook(
            bids=(ShadowLevel(99.9, 1.0),),
            asks=(ShadowLevel(100.1, 1.0),),
            source_frame_id="naive",
            as_of=datetime(2026, 7, 18),
        )


def test_future_book_as_of_is_lookahead_fail_closed() -> None:
    # A book captured after acceptance would inject future liquidity → rejected.
    future_book = book(as_of=ACCEPTED + timedelta(seconds=1))
    with pytest.raises(ValueError, match="lookahead"):
        simulate_aggressive_fill(
            side=Side.LONG,
            requested_quantity=1.0,
            reference_price=100.0,
            book=future_book,
            accepted_at=ACCEPTED,
            taker_fee_rate=0.0,
            latency_adverse_move_bps=0.0,
        )


def test_the_fill_carries_the_executing_books_top_of_book() -> None:
    """E-6 (2026-09-03 관측 갭): 원장의 ``slippage_bps`` 는 밴드 reference 기준이라
    "시장이 선언 좌표에서 얼마나 벗어났나"이지 실행 슬리피지가 아니다. 체결 시점 top-of-book
    을 같이 남겨야 두 성분(시장 변위 vs 호가 walk+지연)이 사후에 분리된다."""
    result = simulate_aggressive_fill(
        side=Side.LONG,
        requested_quantity=2.0,
        reference_price=100.0,
        book=book(),
        accepted_at=ACCEPTED,
        taker_fee_rate=0.0004,
        latency_adverse_move_bps=0.0,
    )

    assert result.book_best_bid == pytest.approx(99.9)
    assert result.book_best_ask == pytest.approx(100.1)
    # 분해 항등식: 지연 0 이면 (체결가 - best ask) 가 순수 호가 walk 성분이다.
    walk = result.average_fill_price - result.book_best_ask
    assert walk == pytest.approx(0.05)  # 1.0@100.1 + 1.0@100.2 -> 100.15
