"""X7 shadow passive (maker) fill queue simulator — conservative behaviour."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execute.queue_model import (
    PassiveFill,
    PassiveOutcome,
    simulate_passive_fill,
)
from auto_trade.execute.shadow import PublicTrade, ShadowBook, ShadowLevel
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 18, 0, 0, tzinfo=timezone.utc)
MAX_WAIT = timedelta(minutes=5)
SYMBOL = "BTCUSDT"


def _book(*, as_of: datetime = NOW - timedelta(seconds=1)) -> ShadowBook:
    return ShadowBook(
        bids=(ShadowLevel(100.0, 5.0), ShadowLevel(99.0, 8.0)),
        asks=(ShadowLevel(100.5, 4.0), ShadowLevel(101.0, 6.0)),
        source_frame_id="book-x7",
        as_of=as_of,
    )


def _trade(price: float, qty: float, seq: int, secs: int) -> PublicTrade:
    return PublicTrade(
        symbol=SYMBOL,
        trade_id=f"t{seq}",
        price=price,
        quantity=qty,
        event_time=NOW + timedelta(seconds=secs),
        source_sequence=seq,
    )


def _sim(**overrides) -> PassiveFill:
    kwargs = dict(
        symbol=SYMBOL,
        side=Side.LONG,
        requested_quantity=1.5,
        limit_price=100.0,
        book=_book(),
        trades=(),
        accepted_at=NOW,
        max_wait=MAX_WAIT,
        as_of=NOW + MAX_WAIT,  # watermark defaults to the deadline (RESTING boundary)
        maker_fee_rate=0.0002,
    )
    kwargs.update(overrides)
    return simulate_passive_fill(**kwargs)


# ── queue arithmetic: strict-exceed boundary ─────────────────────────────────


def test_trade_through_equal_to_queue_does_not_fill() -> None:
    # queue-ahead at the 100 bid level == 5.0; a trade-through of exactly 5.0
    # only clears the queue and must NOT fill us (strict exceed).
    result = _sim(trades=(_trade(100.0, 5.0, 1, 10),))
    assert result.trade_through_quantity == 5.0
    assert result.effective_queue_quantity == 5.0
    assert result.filled_quantity == 0.0
    assert result.average_fill_price is None
    assert result.outcome is PassiveOutcome.RESTING
    assert result.markout_bps is None


def test_trade_through_strictly_exceeding_queue_fills_only_the_excess() -> None:
    # cumulative through 7.0 - queue 5.0 = 2.0 fillable; requested 1.5 fully fills.
    result = _sim(
        requested_quantity=1.5,
        trades=(_trade(100.0, 5.0, 1, 10), _trade(100.0, 2.0, 2, 20)),
    )
    assert result.trade_through_quantity == 7.0
    assert result.filled_quantity == 1.5
    assert result.unfilled_quantity == 0.0
    assert result.average_fill_price == 100.0  # maker fills at its own price
    assert result.filled_notional == pytest.approx(1.5 * 100.0)
    assert result.fee_quote == pytest.approx(1.5 * 100.0 * 0.0002)
    assert result.outcome is PassiveOutcome.FILLED
    assert result.partial is False


def test_excess_below_request_is_partial_not_phantom_full_fill() -> None:
    # fillable 7-5=2.0 < requested 3.0 → partial, order remains resting.
    result = _sim(
        requested_quantity=3.0,
        trades=(_trade(100.0, 5.0, 1, 10), _trade(100.0, 2.0, 2, 20)),
    )
    assert result.filled_quantity == 2.0
    assert result.unfilled_quantity == 1.0
    assert result.partial is True
    assert result.outcome is PassiveOutcome.RESTING


def test_away_side_trades_do_not_consume_queue() -> None:
    # trade at 100.4 sits above our 100 bid (away side) — cannot fill a resting buy.
    result = _sim(trades=(_trade(100.4, 100.0, 1, 10),))
    assert result.trade_through_quantity == 0.0
    assert result.filled_quantity == 0.0
    assert result.outcome is PassiveOutcome.RESTING


def test_gap_through_below_limit_fills_at_own_price() -> None:
    # a print at 99 gaps through the 100 bid — the resting buy still fills at 100.
    result = _sim(
        requested_quantity=1.0,
        trades=(_trade(100.0, 5.0, 1, 10), _trade(99.0, 3.0, 2, 20)),
    )
    assert result.trade_through_quantity == 8.0
    assert result.filled_quantity == 1.0
    assert result.average_fill_price == 100.0
    assert result.outcome is PassiveOutcome.FILLED


def test_inside_spread_improving_limit_is_front_of_queue() -> None:
    # a buy at 100.25 improves inside the spread (no resting depth ahead).
    result = _sim(
        limit_price=100.25,
        requested_quantity=1.0,
        trades=(_trade(100.25, 1.0, 1, 10),),
    )
    assert result.queue_ahead_quantity == 0.0
    assert result.filled_quantity == 1.0
    assert result.outcome is PassiveOutcome.FILLED


# ── cancellation credit dial ─────────────────────────────────────────────────


def test_cancellation_credit_lowers_effective_queue_and_eases_fill() -> None:
    base = _sim(requested_quantity=1.0, trades=(_trade(100.0, 5.0, 1, 10),))
    credited = _sim(
        requested_quantity=1.0,
        cancellation_credit_ratio=0.5,
        trades=(_trade(100.0, 5.0, 1, 10),),
    )
    assert base.filled_quantity == 0.0  # zero credit → still behind full queue
    assert credited.effective_queue_quantity == 2.5
    assert credited.filled_quantity == 1.0  # 5 - 2.5 = 2.5 fillable
    assert credited.outcome is PassiveOutcome.FILLED


def test_default_cancellation_credit_is_zero_conservative() -> None:
    result = _sim(trades=(_trade(100.0, 5.0, 1, 10),))
    assert result.cancellation_credit_ratio == 0.0
    assert result.effective_queue_quantity == result.queue_ahead_quantity


# ── timeout ──────────────────────────────────────────────────────────────────


def test_trades_after_timeout_do_not_fill_and_order_expires() -> None:
    # queue clears (7-5=2 fillable) but the filling volume prints AFTER max_wait.
    # as_of (the coherent watermark) must cover every observed trade — a print can
    # never precede the watermark that admitted it — so as_of advances past the last
    # (post-deadline) trade while the deadline stays at accepted_at + max_wait.
    result = _sim(
        requested_quantity=1.5,
        trades=(
            _trade(100.0, 5.0, 1, 60),
            _trade(100.0, 2.0, 2, 400),  # 400s > 300s deadline
        ),
        as_of=NOW + timedelta(seconds=400),
    )
    assert result.trade_through_quantity == 5.0  # post-deadline volume dropped
    assert result.filled_quantity == 0.0
    assert result.outcome is PassiveOutcome.EXPIRED


def test_partial_before_timeout_is_kept_and_residual_expires() -> None:
    result = _sim(
        requested_quantity=3.0,
        trades=(
            _trade(100.0, 5.0, 1, 60),
            _trade(100.0, 2.0, 2, 120),
            _trade(100.0, 5.0, 3, 400),  # after deadline
        ),
        as_of=NOW + timedelta(seconds=400),
    )
    assert result.filled_quantity == 2.0  # only in-window through counts
    assert result.partial is True
    assert result.outcome is PassiveOutcome.EXPIRED


# ── cancel / fill race (both orders, conservative = fill wins ties) ───────────


def test_cancel_strictly_before_fill_wins_no_fill() -> None:
    # cancel at seq 1; the filling trade at seq 2 (> 1) must not fill.
    result = _sim(
        requested_quantity=1.0,
        cancel_at_sequence=1,
        trades=(_trade(100.0, 5.0, 1, 10), _trade(100.0, 2.0, 2, 20)),
    )
    assert result.trade_through_quantity == 5.0  # seq-2 volume excluded
    assert result.filled_quantity == 0.0
    assert result.outcome is PassiveOutcome.CANCELED


def test_fill_at_cancel_tie_sequence_wins_over_cancel() -> None:
    # cancel at seq 2 ties with the filling trade at seq 2 → fill wins (against us).
    result = _sim(
        requested_quantity=1.0,
        cancel_at_sequence=2,
        trades=(_trade(100.0, 5.0, 1, 10), _trade(100.0, 2.0, 2, 20)),
    )
    assert result.trade_through_quantity == 7.0
    assert result.filled_quantity == 1.0
    assert result.outcome is PassiveOutcome.FILLED


def test_cancel_after_partial_keeps_partial_and_cancels_residual() -> None:
    result = _sim(
        requested_quantity=3.0,
        cancel_at_sequence=2,
        trades=(
            _trade(100.0, 5.0, 1, 10),
            _trade(100.0, 2.0, 2, 20),
            _trade(100.0, 5.0, 3, 30),
        ),
    )
    assert result.filled_quantity == 2.0
    assert result.partial is True
    assert result.outcome is PassiveOutcome.CANCELED


# ── fail-closed: crossed / gapped / stale ────────────────────────────────────


def test_buy_limit_crossing_ask_is_rejected() -> None:
    with pytest.raises(ValueError, match="cross"):
        _sim(limit_price=100.5)  # >= best ask 100.5


def test_sell_limit_crossing_bid_is_rejected() -> None:
    with pytest.raises(ValueError, match="cross"):
        _sim(side=Side.SHORT, limit_price=100.0)  # <= best bid 100.0


def test_non_increasing_sequence_is_rejected() -> None:
    with pytest.raises(ValueError, match="sequence"):
        _sim(trades=(_trade(100.0, 1.0, 2, 10), _trade(100.0, 1.0, 2, 20)))


def test_out_of_order_sequence_is_rejected() -> None:
    with pytest.raises(ValueError, match="sequence"):
        _sim(trades=(_trade(100.0, 1.0, 3, 10), _trade(100.0, 1.0, 2, 20)))


def test_event_time_regression_is_rejected() -> None:
    with pytest.raises(ValueError, match="regress"):
        _sim(trades=(_trade(100.0, 1.0, 1, 30), _trade(100.0, 1.0, 2, 10)))


def test_trade_predating_acceptance_is_rejected() -> None:
    early = PublicTrade(
        symbol=SYMBOL,
        trade_id="early",
        price=100.0,
        quantity=1.0,
        event_time=NOW - timedelta(seconds=1),
        source_sequence=1,
    )
    with pytest.raises(ValueError, match="predates"):
        _sim(trades=(early,))


def test_foreign_symbol_trade_is_rejected() -> None:
    foreign = PublicTrade(
        symbol="ETHUSDT",
        trade_id="x",
        price=100.0,
        quantity=1.0,
        event_time=NOW + timedelta(seconds=10),
        source_sequence=1,
    )
    with pytest.raises(ValueError, match="symbol"):
        _sim(trades=(foreign,))


# ── seed / stream determinism ────────────────────────────────────────────────


def test_same_stream_yields_identical_result() -> None:
    trades = (_trade(100.0, 5.0, 1, 10), _trade(100.0, 3.0, 2, 20), _trade(99.5, 1.0, 3, 30))
    first = _sim(requested_quantity=2.0, trades=trades)
    second = _sim(requested_quantity=2.0, trades=trades)
    assert first == second


# ── post-fill markout (adverse selection) sign ───────────────────────────────


def test_long_fill_then_price_drop_is_adverse_negative_markout() -> None:
    result = _sim(
        requested_quantity=1.0,
        trades=(
            _trade(100.0, 7.0, 1, 10),  # fills the buy at 100
            _trade(99.0, 1.0, 2, 60),   # price fell after fill → adverse
        ),
    )
    assert result.filled_quantity == 1.0
    assert result.markout_bps == pytest.approx((99.0 - 100.0) / 100.0 * 10_000)
    assert result.markout_bps < 0


def test_long_fill_then_price_rise_clamps_to_zero_under_worst_markout() -> None:
    # Worst-adverse regime: a purely favourable post-fill drift manufactures no
    # positive edge — the fill print anchors the worst markout at 0.0.
    result = _sim(
        requested_quantity=1.0,
        trades=(
            _trade(100.0, 7.0, 1, 10),  # fill print anchors markout at 0
            _trade(101.0, 1.0, 2, 60),  # away side, favourable — clamped out
        ),
    )
    assert result.filled_quantity == 1.0
    assert result.markout_bps == 0.0
    assert result.markout_bps <= 0


def test_short_fill_then_price_rise_is_adverse_negative_markout() -> None:
    result = _sim(
        side=Side.SHORT,
        limit_price=100.5,
        requested_quantity=1.0,
        trades=(
            _trade(100.5, 6.0, 1, 10),  # fills the sell at 100.5 (ask depth 4)
            _trade(101.5, 1.0, 2, 60),  # price rose after sell → adverse
        ),
    )
    assert result.filled_quantity == 1.0
    assert result.average_fill_price == 100.5
    assert result.markout_bps == pytest.approx((100.5 - 101.5) / 100.5 * 10_000)
    assert result.markout_bps < 0


def test_no_fill_has_no_markout() -> None:
    result = _sim(trades=(_trade(100.0, 3.0, 1, 10),))
    assert result.filled_quantity == 0.0
    assert result.markout_bps is None
    assert result.adverse_cost_bps is None  # no fill => no cost signal


def test_adverse_markout_becomes_positive_adverse_cost() -> None:
    # markout is negative (adverse); adverse_cost_bps is its positive cost view.
    result = _sim(
        requested_quantity=1.0,
        trades=(
            _trade(100.0, 7.0, 1, 10),  # fills the buy at 100
            _trade(99.0, 1.0, 2, 60),   # price fell after fill → adverse
        ),
    )
    assert result.markout_bps < 0
    assert result.adverse_cost_bps == pytest.approx(-result.markout_bps)
    assert result.adverse_cost_bps > 0


def test_favorable_markout_clamps_adverse_cost_to_zero() -> None:
    # worst-adverse markout clamps to 0.0 → adverse cost is exactly 0.0, never negative.
    result = _sim(
        requested_quantity=1.0,
        trades=(
            _trade(100.0, 7.0, 1, 10),
            _trade(101.0, 1.0, 2, 60),  # away side, favourable — clamped out
        ),
    )
    assert result.markout_bps == 0.0
    assert result.adverse_cost_bps == 0.0


# ── input validation ─────────────────────────────────────────────────────────


def test_negative_cancellation_credit_is_rejected() -> None:
    with pytest.raises(ValueError, match="cancellation"):
        _sim(cancellation_credit_ratio=-0.1, trades=(_trade(100.0, 1.0, 1, 10),))


def test_credit_ratio_at_or_above_one_is_rejected() -> None:
    with pytest.raises(ValueError, match="cancellation"):
        _sim(cancellation_credit_ratio=1.0, trades=(_trade(100.0, 1.0, 1, 10),))


def test_non_positive_max_wait_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_wait"):
        _sim(max_wait=timedelta(0), trades=(_trade(100.0, 1.0, 1, 10),))


def test_future_book_as_of_is_lookahead_fail_closed() -> None:
    # A book snapshot captured after acceptance is future liquidity → rejected.
    with pytest.raises(ValueError, match="lookahead"):
        _sim(
            book=_book(as_of=NOW + timedelta(seconds=1)),
            trades=(_trade(100.0, 1.0, 1, 10),),
        )


def test_book_as_of_equal_to_acceptance_is_admissible_not_lookahead() -> None:
    # Boundary complement to the lookahead guard (strict >). A book snapshot captured
    # at the EXACT acceptance instant (as_of == accepted_at) reflects liquidity already
    # known at decision time, not future liquidity — only a strictly-later snapshot is
    # lookahead. Equality must be admitted, so the resting buy fills without raising.
    result = _sim(
        book=_book(as_of=NOW),  # == accepted_at (NOW)
        requested_quantity=1.0,
        trades=(_trade(100.0, 8.0, 1, 10),),  # clears the 5.0 queue with 3.0 excess
    )
    assert result.filled_quantity == 1.0
    assert result.outcome is PassiveOutcome.FILLED


def test_as_of_predating_acceptance_is_rejected() -> None:
    with pytest.raises(ValueError, match="as_of"):
        _sim(as_of=NOW - timedelta(seconds=1), trades=(_trade(100.0, 1.0, 1, 10),))


def test_naive_as_of_is_rejected() -> None:
    with pytest.raises(ValueError, match="as_of"):
        _sim(as_of=datetime(2026, 7, 18, 0, 5), trades=(_trade(100.0, 1.0, 1, 10),))


# ── deadline boundary (inclusive) ────────────────────────────────────────────


def test_event_time_equal_to_deadline_is_in_window_inclusive() -> None:
    # A print at exactly the deadline (event_time == deadline) is in-window and
    # fills; one just past it expires. Locks the inclusive boundary convention.
    at_deadline = _sim(
        requested_quantity=1.0,
        trades=(_trade(100.0, 7.0, 1, 300),),  # 300s == MAX_WAIT deadline
    )
    assert at_deadline.filled_quantity == 1.0
    assert at_deadline.average_fill_price == 100.0
    assert at_deadline.outcome is PassiveOutcome.FILLED

    past_deadline = _sim(
        requested_quantity=1.0,
        trades=(_trade(100.0, 7.0, 1, 301),),  # 301s > deadline
        as_of=NOW + timedelta(seconds=301),  # watermark covers the post-deadline print
    )
    assert past_deadline.filled_quantity == 0.0
    assert past_deadline.outcome is PassiveOutcome.EXPIRED


# ── sequence gap fail-closed ─────────────────────────────────────────────────


def test_sequence_gap_is_fail_closed() -> None:
    # seq 1 then seq 3 — a hole at seq 2 (a dropped event) cannot be proven
    # harmless, so it raises rather than under-counting trade-through.
    with pytest.raises(ValueError, match="gap"):
        _sim(trades=(_trade(100.0, 1.0, 1, 10), _trade(100.0, 1.0, 3, 20)))


def test_trade_after_as_of_is_fail_closed_lookahead() -> None:
    # X7 as_of guard: a trade whose event_time follows the coherent watermark is a
    # future print the decision could not have observed — consuming it would fill /
    # mark out against beyond-watermark evidence, so the stream is refused. Locked
    # before any consumer is wired (queue_model has no runtime producer yet).
    with pytest.raises(ValueError, match="watermark"):
        _sim(
            trades=(_trade(100.0, 7.0, 1, 120),),  # 120s
            as_of=NOW + timedelta(seconds=60),  # watermark only reaches 60s
        )


# ── front / back queue interval telemetry ────────────────────────────────────


def test_front_and_back_queue_bounds_bracket_the_fill() -> None:
    # trade-through 4.0 < queue 5.0: back-of-queue (scoring) does not fill, but
    # front-of-queue (queue_ahead=0) would fill the full request.
    result = _sim(
        requested_quantity=1.0,
        trades=(_trade(100.0, 4.0, 1, 10),),
    )
    assert result.filled_quantity == 0.0  # conservative back bound = scoring field
    assert result.filled_quantity_front_bound == 1.0  # optimistic front bound
    assert result.filled_quantity_front_bound >= result.filled_quantity
    assert result.outcome is PassiveOutcome.RESTING


def test_front_and_back_bounds_coincide_when_queue_fully_cleared() -> None:
    # trade-through 8.0 clears the 5.0 queue with 3.0 excess — both bounds fill.
    result = _sim(
        requested_quantity=1.0,
        trades=(_trade(100.0, 8.0, 1, 10),),
    )
    assert result.filled_quantity == 1.0
    assert result.filled_quantity_front_bound == 1.0


# ── worst-adverse markout (pick-off then recovery) ───────────────────────────


def test_pickoff_then_recovery_keeps_worst_adverse_markout() -> None:
    # grok S2 reproduction: fill, get picked off (-200bps), then price recovers to
    # +100bps. A last-print markout would report +100 (masking the pick-off); the
    # worst-adverse regime keeps the -200 adverse-selection evidence.
    result = _sim(
        requested_quantity=1.0,
        trades=(
            _trade(100.0, 7.0, 1, 10),   # fill at 100
            _trade(98.0, 1.0, 2, 60),    # picked off: -200 bps
            _trade(101.0, 1.0, 3, 120),  # recovers: +100 bps (last print)
        ),
    )
    assert result.filled_quantity == 1.0
    assert result.markout_bps == pytest.approx((98.0 - 100.0) / 100.0 * 10_000)
    assert result.markout_bps < 0


def test_short_fill_then_price_fall_is_favorable_clamped_to_zero() -> None:
    # SHORT fills at 100.5, then price falls to 99.5 (favourable for a short).
    # Under the worst regime the favourable move clamps to 0.0 (no false edge).
    result = _sim(
        side=Side.SHORT,
        limit_price=100.5,
        requested_quantity=1.0,
        trades=(
            _trade(100.5, 6.0, 1, 10),  # fills the sell (ask depth 4)
            _trade(99.5, 1.0, 2, 60),   # away side, favourable — clamped out
        ),
    )
    assert result.filled_quantity == 1.0
    assert result.markout_bps == 0.0
    assert result.markout_bps <= 0


# ── watermark-driven terminality (stream exhausted, order still open) ─────────


def test_watermark_past_deadline_expires_open_order() -> None:
    # No fills and the watermark is past the deadline → EXPIRED.
    result = _sim(as_of=NOW + timedelta(minutes=10), trades=())
    assert result.filled_quantity == 0.0
    assert result.outcome is PassiveOutcome.EXPIRED


def test_watermark_before_deadline_no_cancel_is_resting() -> None:
    # Watermark strictly before the deadline with no cancel → still RESTING.
    result = _sim(as_of=NOW + timedelta(minutes=1), trades=())
    assert result.outcome is PassiveOutcome.RESTING


def test_watermark_with_pending_cancel_cancels_residual() -> None:
    # Cancel requested at seq 5 but the stream exhausts at seq 1 (cancel never
    # reached in-stream); with the residual unfilled the watermark resolution
    # attributes it to the pending cancel → CANCELED.
    result = _sim(
        requested_quantity=1.0,
        cancel_at_sequence=5,
        as_of=NOW + timedelta(minutes=1),
        trades=(_trade(100.0, 1.0, 1, 10),),  # 1.0 < queue 5.0 → no fill
    )
    assert result.filled_quantity == 0.0
    assert result.outcome is PassiveOutcome.CANCELED


# ── maker 캠페인 슬라이스 B: incremental aggregate-tape reducer (설계 SSOT §②·⑤C) ──

from auto_trade.execute.queue_model import (
    PassiveTapeState,
    advance_passive_fill,
    open_passive_state,
)
from auto_trade.observe.models import PublicAggregateTrade


def _agg(aggregate_id: int, price: float, qty: float, secs: int, *, seller_taker: bool = True):
    """LONG bid 기준 기본 = seller-taker(buyer_is_maker=True) — 큐를 먹는 방향."""
    return PublicAggregateTrade(
        symbol=SYMBOL,
        aggregate_id=aggregate_id,
        first_trade_id=aggregate_id * 10,
        last_trade_id=aggregate_id * 10 + 2,
        price=price,
        quantity=qty,
        event_time=NOW + timedelta(seconds=secs),
        buyer_is_maker=seller_taker,
    )


def _open_state(**kwargs):
    return open_passive_state(side=Side.LONG, limit_price=100.0, book=_book(), **kwargs)


def test_advance_consumes_queue_then_fills_across_batches():
    """호출 간 누적: 배치1 이 큐 5.0 중 4.0 소비, 배치2 가 잔여 큐+체결 — delta 정확."""
    state = _open_state()
    assert state.effective_queue_remaining == 5.0
    first = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state, aggregates=(_agg(10, 100.0, 4.0, 1),),
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=2),
    )
    assert first.delta_filled_quantity == 0.0
    assert first.state.effective_queue_remaining == 1.0
    assert first.state.last_aggregate_id == 10
    second = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=first.state, aggregates=(_agg(11, 100.0, 2.5, 2),),
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=3),
    )
    # 2.5 중 1.0 은 잔여 큐, 1.5 가 우리 체결
    assert second.delta_filled_quantity == pytest.approx(1.5)
    assert second.state.filled_quantity == pytest.approx(1.5)
    assert second.outcome is None  # 아직 부분 체결 — RESTING 지속


def test_wrong_aggressor_side_never_consumes_the_queue():
    """설계 §②: LONG bid 는 seller-taker 만 큐를 먹는다 — buyer-taker 프린트 합산은 낙관 체결."""
    state = _open_state()
    advanced = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state,
        aggregates=(_agg(10, 100.0, 50.0, 1, seller_taker=False),),  # buyer-taker 대량
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=2),
    )
    assert advanced.state.effective_queue_remaining == 5.0  # 큐 불변
    assert advanced.delta_filled_quantity == 0.0


def test_exact_queue_clear_fills_nothing_strict_exceed_parity():
    state = _open_state()
    advanced = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state, aggregates=(_agg(10, 100.0, 5.0, 1),),  # 큐와 정확히 동일
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=2),
    )
    assert advanced.state.effective_queue_remaining == 0.0
    assert advanced.delta_filled_quantity == 0.0  # 등호는 큐만 비운다


def test_cursor_gap_between_batches_is_fail_closed():
    state = _open_state()
    first = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state, aggregates=(_agg(10, 100.0, 1.0, 1),),
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=2),
    )
    with pytest.raises(ValueError, match="gap"):
        advance_passive_fill(
            symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
            state=first.state, aggregates=(_agg(12, 100.0, 1.0, 3),),  # 11 건너뜀
            accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=4),
        )


def test_lookahead_aggregate_beyond_watermark_is_refused():
    state = _open_state()
    with pytest.raises(ValueError, match="lookahead"):
        advance_passive_fill(
            symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
            state=state, aggregates=(_agg(10, 100.0, 1.0, 10),),
            accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=2),
        )


def test_deadline_straddling_aggregate_expires_without_partial_credit():
    """100ms 집계 보수 처리: 단일 스탬프가 deadline 을 넘으면 묶음 전체가 만료 이후."""
    state = _open_state()
    advanced = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state, aggregates=(_agg(10, 100.0, 50.0, 61),),
        accepted_at=NOW, deadline=NOW + timedelta(seconds=60), as_of=NOW + timedelta(seconds=62),
    )
    assert advanced.outcome is PassiveOutcome.EXPIRED
    assert advanced.delta_filled_quantity == 0.0


def test_empty_batch_past_deadline_resolves_expired():
    state = _open_state()
    advanced = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state, aggregates=(),
        accepted_at=NOW, deadline=NOW + timedelta(seconds=60), as_of=NOW + timedelta(seconds=90),
    )
    assert advanced.outcome is PassiveOutcome.EXPIRED


def test_full_fill_terminal_and_markout_tracks_worst_adverse():
    state = PassiveTapeState(
        effective_queue_remaining=0.0, filled_quantity=0.0,
        worst_markout_bps=None, last_aggregate_id=None, last_event_time=None,
    )
    advanced = advance_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        state=state,
        aggregates=(
            _agg(10, 100.0, 2.0, 1),           # 전량 체결 → FILLED
            _agg(11, 99.0, 1.0, 2),            # 체결 후 -100bps 하락 프린트
            _agg(12, 100.4, 1.0, 3, seller_taker=False),  # 반대 방향도 markout 증거
        ),
        accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=4),
    )
    assert advanced.outcome is PassiveOutcome.FILLED
    assert advanced.state.filled_quantity == pytest.approx(2.0)
    assert advanced.delta_filled_quantity == pytest.approx(2.0)
    assert advanced.state.worst_markout_bps == pytest.approx(-100.0)  # worst 유지


def test_incremental_batches_match_the_batch_simulator_on_the_same_tape():
    """같은 tape(전부 큐-소비 방향)를 배치 함수와 reducer 로 각각 평가 — 체결·markout 일치."""
    prints = ((100.0, 3.0, 1), (100.0, 3.0, 2), (99.5, 1.0, 3))
    batch = simulate_passive_fill(
        symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
        book=_book(),
        trades=tuple(_trade(p, q, i + 1, s) for i, (p, q, s) in enumerate(prints)),
        accepted_at=NOW, max_wait=timedelta(minutes=5), as_of=NOW + timedelta(seconds=4),
        maker_fee_rate=0.0002,
    )
    state = _open_state()
    for index, (p, q, s) in enumerate(prints):
        advanced = advance_passive_fill(
            symbol=SYMBOL, side=Side.LONG, requested_quantity=2.0, limit_price=100.0,
            state=state, aggregates=(_agg(10 + index, p, q, s),),
            accepted_at=NOW, deadline=NOW + timedelta(minutes=5), as_of=NOW + timedelta(seconds=4),
        )
        state = advanced.state
    assert state.filled_quantity == pytest.approx(batch.filled_quantity)
    assert state.worst_markout_bps == pytest.approx(batch.markout_bps)
