"""P2-KX cost-honest kill-exit flatten evaluator (pure core).

The pre-slice would-flatten seed valued a hypothetical kill exit at the MARK — a price nobody can
trade at. These tests lock the cost-honest replacement: the position is walked out against the
opposite side of the REAL public book with the SAME taker fee + latency assumption every shadow
fill pays, so "그때 청산했다면 얻었을 net-R" is an executable number.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.position.kill_counterfactual import (
    DISPOSITION_FLATTENED,
    DISPOSITION_OBSERVED,
    estimate_kill_flatten,
)
from auto_trade.strategies.models import Side


_AS_OF = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _book(*, as_of: datetime = _AS_OF) -> ShadowBook:
    # Bid depth is deliberately THIN at the top so a 3-unit exit must walk two levels.
    return ShadowBook(
        bids=(
            ShadowLevel(price=99.0, quantity=1.0),
            ShadowLevel(price=98.0, quantity=5.0),
        ),
        asks=(
            ShadowLevel(price=101.0, quantity=1.0),
            ShadowLevel(price=102.0, quantity=5.0),
        ),
        source_frame_id="test-depth:BTCUSDT",
        as_of=as_of,
    )


def _estimate(**overrides):
    kwargs = dict(
        disposition=DISPOSITION_OBSERVED,
        position_side=Side.LONG,
        open_quantity=3.0,
        average_entry_price=100.0,
        initial_risk_cash=30.0,  # 1R = 10.0 price distance on 3 units
        initial_quantity=3.0,
        mark=100.0,
        book=_book(),
        accepted_at=_AS_OF,
        taker_fee_rate=0.0005,
        latency_adverse_move_bps=1.0,
    )
    kwargs.update(overrides)
    return estimate_kill_flatten(**kwargs)


def test_executable_flatten_costs_more_than_the_mark_only_seed() -> None:
    # 대표님 질문 "청산했다면 얼마?" 의 정직한 답: 반대편 호가를 걸어가고 · taker 수수료를 내고 ·
    # 결정→집행 지연만큼 불리하게 밀린 가격. mark-only 는 그 셋을 전부 0 으로 가정한 값이다.
    estimate = _estimate()

    # LONG exit sells into the bids: 1 @ 99 then 2 @ 98, each pushed 1bp adverse (x0.9999).
    raw_average = (1 * 99.0 + 2 * 98.0) / 3.0
    expected_price = raw_average * (1 - 1.0 / 10_000)
    assert estimate.executable_price == pytest.approx(expected_price)
    assert estimate.top_of_book_price == pytest.approx(99.0)
    assert estimate.depth_levels_consumed == 2
    assert estimate.complete is True
    assert estimate.unfilled_quantity == pytest.approx(0.0)

    # Fee is charged on the executed notional at the taker rate (fees.py SSOT rate injected).
    assert estimate.fee_quote == pytest.approx(expected_price * 3.0 * 0.0005)

    # Cash P&L: sold 3 units at the executable price against a 100.0 entry, minus the fee.
    gross = (expected_price - 100.0) * 3.0
    assert estimate.gross_pnl_quote == pytest.approx(gross)
    assert estimate.net_pnl_quote == pytest.approx(gross - estimate.fee_quote)

    # R space: the mark-only seed says exactly BREAKEVEN (mark == entry); the executable one is a
    # real loss. The delta IS the execution cost — that is the number the promotion decision needs.
    assert estimate.mark_only_net_r == pytest.approx(0.0)
    assert estimate.net_r == pytest.approx((gross - estimate.fee_quote) / 30.0)
    assert estimate.net_r < 0.0
    assert estimate.cost_r == pytest.approx(estimate.mark_only_net_r - estimate.net_r)
    assert estimate.cost_r > 0.0


def test_cost_components_are_separated_into_impact_and_latency() -> None:
    estimate = _estimate()
    # Book impact = walking past the best bid, measured BEFORE the latency multiplier so the two
    # cost sources are attributable separately (a thin book and a slow decision are different bugs).
    raw_average = (1 * 99.0 + 2 * 98.0) / 3.0
    assert estimate.book_impact_bps == pytest.approx((99.0 - raw_average) / 99.0 * 10_000)
    assert estimate.latency_adverse_move_bps == pytest.approx(1.0)
    # Total adverse slippage vs the mark is what the shadow fill reports (same polarity: + = adverse).
    assert estimate.slippage_bps > estimate.book_impact_bps


def test_cost_r_splits_into_execution_cost_and_price_drift() -> None:
    """S2 (2026-07-27): ``cost_r`` mixed TWO clocks, so its documented ``>= 0`` was false.

    ``mark`` is the manage frame's coherent watermark price (up to 90s old, older still on the kill
    path) while the book is fetched at decision time, so their difference carries the market's move as
    well as execution cost. Reproduced here with a stale mark of 98.0 under a book whose best bid is
    99.0: the price rose in our favour between the two clocks, the mark-only seed therefore UNDERSTATES
    what the exit is worth, and the legacy total goes NEGATIVE even though nothing about the execution
    got cheaper. The split isolates that: ``drift_r`` carries the (signed) move, ``execution_cost_r``
    carries fee + walk + latency and stays >= 0.
    """
    estimate = _estimate(mark=98.0)

    raw_average = (1 * 99.0 + 2 * 98.0) / 3.0
    executable = raw_average * (1 - 1.0 / 10_000)
    basis = 30.0
    # Execution cost is measured entirely inside the BOOK's clock: touch (99.0) vs what we actually
    # get walking that same book, plus the fee. It cannot be negative — a taker never beats the touch.
    expected_execution = (
        (99.0 - 100.0) * 3.0 - ((executable - 100.0) * 3.0 - estimate.fee_quote)
    ) / basis
    assert estimate.execution_cost_r == pytest.approx(expected_execution)
    assert estimate.execution_cost_r > 0.0
    # Drift is the SIGNED move from the (stale) frame mark to the book's touch — not a cost.
    assert estimate.drift_r == pytest.approx((98.0 - 99.0) * 3.0 / basis)
    assert estimate.drift_r < 0.0
    # The legacy total is exactly their sum, and it is NOT sign-constrained.
    assert estimate.cost_r == pytest.approx(
        estimate.execution_cost_r + estimate.drift_r
    )
    assert estimate.cost_r == pytest.approx(estimate.mark_only_net_r - estimate.net_r)
    assert estimate.cost_r < 0.0  # the false ``>= 0`` invariant, reproduced deliberately


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("mark", (90.0, 100.0, 110.0))
def test_execution_cost_is_non_negative_whatever_the_drift(side, mark) -> None:
    # The invariant that actually holds, on both sides and at any stale-mark distance: the split puts
    # non-negativity where it is provable (inside one clock) instead of asserting it across two.
    estimate = _estimate(position_side=side, mark=mark)
    assert estimate.execution_cost_r >= 0.0
    assert estimate.cost_r == pytest.approx(
        estimate.execution_cost_r + estimate.drift_r
    )


def test_short_side_is_symmetric_and_buys_the_asks() -> None:
    estimate = _estimate(position_side=Side.SHORT)
    raw_average = (1 * 101.0 + 2 * 102.0) / 3.0
    expected_price = raw_average * (1 + 1.0 / 10_000)
    assert estimate.executable_price == pytest.approx(expected_price)
    assert estimate.top_of_book_price == pytest.approx(101.0)
    # A SHORT closed ABOVE its entry loses; both sides are adverse, so cost_r stays positive.
    assert estimate.gross_pnl_quote == pytest.approx((100.0 - expected_price) * 3.0)
    assert estimate.cost_r > 0.0
    assert estimate.mark_only_net_r == pytest.approx(0.0)


def test_depth_exhaustion_is_reported_not_extrapolated() -> None:
    # Visible depth (6 units) cannot absorb a 10-unit exit. The estimate must say so instead of
    # inventing liquidity below the last level (결측을 값으로 위장하지 않는다).
    estimate = _estimate(open_quantity=10.0, initial_quantity=10.0, initial_risk_cash=100.0)
    assert estimate.filled_quantity == pytest.approx(6.0)
    assert estimate.unfilled_quantity == pytest.approx(4.0)
    assert estimate.complete is False
    # Both R legs are computed on the FILLED quantity, so the mark-only/executable delta stays a
    # pure execution-cost comparison rather than a partial-coverage artifact.
    assert estimate.mark_only_net_r == pytest.approx(0.0)
    assert estimate.cost_r == pytest.approx(-estimate.net_r)


def test_missing_risk_basis_yields_no_r_but_keeps_the_cash_facts() -> None:
    estimate = _estimate(initial_risk_cash=None)
    assert estimate.net_r is None
    assert estimate.mark_only_net_r is None
    assert estimate.cost_r is None
    assert estimate.execution_cost_r is None  # 결측을 0 으로 위장하지 않는다
    assert estimate.drift_r is None
    assert estimate.risk_cash_basis is None
    assert estimate.net_pnl_quote == pytest.approx(
        estimate.gross_pnl_quote - estimate.fee_quote
    )


def test_book_after_the_decision_instant_is_refused_as_lookahead() -> None:
    # PIT red line: a counterfactual must be priced on the book that EXISTED at the kill instant.
    with pytest.raises(ValueError):
        _estimate(book=_book(as_of=_AS_OF + timedelta(seconds=1)), accepted_at=_AS_OF)


def test_payload_is_json_ready_and_carries_the_book_identity() -> None:
    estimate = _estimate(disposition=DISPOSITION_FLATTENED)
    payload = estimate.payload()
    assert payload["disposition"] == DISPOSITION_FLATTENED
    assert payload["book_frame_id"] == "test-depth:BTCUSDT"
    # ISO string, not a datetime: the durable ledger codec stores the payload verbatim and would
    # raise on a datetime (the tick's fail-soft handler would then silently drop the record).
    assert payload["book_as_of"] == _AS_OF.isoformat()
    assert payload["fill_model"] == "public_book_taker"
    for key in (
        "executable_price",
        "top_of_book_price",
        "requested_quantity",
        "filled_quantity",
        "unfilled_quantity",
        "fee_quote",
        "slippage_bps",
        "book_impact_bps",
        "taker_fee_rate",
        "latency_adverse_move_bps",
        "gross_pnl_quote",
        "net_pnl_quote",
        "net_r",
        "mark_only_net_r",
        "execution_cost_r",
        "drift_r",
        "cost_r",
    ):
        assert key in payload


def test_non_positive_open_quantity_is_rejected() -> None:
    with pytest.raises(ValueError):
        _estimate(open_quantity=0.0)
