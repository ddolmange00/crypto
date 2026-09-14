"""X7 passive(maker) fill — incremental aggregate-tape reducer 계약 잠금.

구 배치 ``simulate_passive_fill`` 은 maker 캠페인 E-6 에서 흡수·삭제됐다(판정 근거:
production caller 0 · 입력 ``PublicTrade`` 의 생산자 0 · aggressor 방향 무시 = 큐 과차감
낙관 편향 · 호출 간 누적 상태 부재 — incremental 이 세 축 전부 상위호환, §7-9② 이중 경로
금지). 배치가 공유 헬퍼(_queue_ahead/_at_or_through)로 잠그던 계약(교차 거부·취소크레딧·
gap-through 자기가격 체결·inside-spread front-of-queue)은 여기 incremental 로 이식했다.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.execution.queue_model import (
    PassiveOutcome,
    PassiveTapeState,
    advance_passive_fill,
    open_passive_state,
)
from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 18, 0, 0, tzinfo=timezone.utc)
SYMBOL = "BTCUSDT"


def _book(*, as_of: datetime = NOW - timedelta(seconds=1)) -> ShadowBook:
    return ShadowBook(
        bids=(ShadowLevel(100.0, 5.0), ShadowLevel(99.0, 8.0)),
        asks=(ShadowLevel(100.5, 4.0), ShadowLevel(101.0, 6.0)),
        source_frame_id="book-x7",
        as_of=as_of,
    )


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


def _advance(state, aggregates, *, requested=2.0, deadline_s=300, as_of_s, side=Side.LONG,
             limit=100.0):
    return advance_passive_fill(
        symbol=SYMBOL, side=side, requested_quantity=requested, limit_price=limit,
        state=state, aggregates=aggregates, accepted_at=NOW,
        deadline=NOW + timedelta(seconds=deadline_s),
        as_of=NOW + timedelta(seconds=as_of_s),
    )


# ── acceptance(open_passive_state): 큐 산출·교차 거부·취소크레딧 (구 배치 이식) ──────────


def test_buy_limit_crossing_ask_is_rejected():
    with pytest.raises(ValueError, match="cross"):
        open_passive_state(side=Side.LONG, limit_price=100.5, book=_book())


def test_sell_limit_crossing_bid_is_rejected():
    with pytest.raises(ValueError, match="cross"):
        open_passive_state(side=Side.SHORT, limit_price=100.0, book=_book())


def test_inside_spread_improving_limit_opens_front_of_queue():
    # bid 100.0 / ask 100.5 사이의 개선 호가 — 같은 가격 레벨 잔량 0 = 큐 선두.
    state = open_passive_state(side=Side.LONG, limit_price=100.2, book=_book())
    assert state.effective_queue_remaining == 0.0


def test_cancellation_credit_lowers_the_effective_queue():
    conservative = _open_state()
    credited = _open_state(cancellation_credit_ratio=0.4)
    assert conservative.effective_queue_remaining == 5.0
    assert credited.effective_queue_remaining == pytest.approx(3.0)


def test_negative_or_full_cancellation_credit_is_rejected():
    with pytest.raises(ValueError):
        _open_state(cancellation_credit_ratio=-0.1)
    with pytest.raises(ValueError):
        _open_state(cancellation_credit_ratio=1.0)


# ── incremental reducer: 누적·side-aware·연속성·deadline·markout ─────────────────────────


def test_advance_consumes_queue_then_fills_across_batches():
    """호출 간 누적: 배치1 이 큐 5.0 중 4.0 소비, 배치2 가 잔여 큐+체결 — delta 정확."""
    state = _open_state()
    assert state.effective_queue_remaining == 5.0
    first = _advance(state, (_agg(10, 100.0, 4.0, 1),), as_of_s=2)
    assert first.delta_filled_quantity == 0.0
    assert first.state.effective_queue_remaining == 1.0
    assert first.state.last_aggregate_id == 10
    second = _advance(first.state, (_agg(11, 100.0, 2.5, 2),), as_of_s=3)
    # 2.5 중 1.0 은 잔여 큐, 1.5 가 우리 체결
    assert second.delta_filled_quantity == pytest.approx(1.5)
    assert second.state.filled_quantity == pytest.approx(1.5)
    assert second.outcome is None  # 아직 부분 체결 — RESTING 지속


def test_wrong_aggressor_side_never_consumes_the_queue():
    """설계 §②: LONG bid 는 seller-taker 만 큐를 먹는다 — buyer-taker 프린트 합산은 낙관 체결."""
    state = _open_state()
    advanced = _advance(
        state, (_agg(10, 100.0, 50.0, 1, seller_taker=False),), as_of_s=2
    )
    assert advanced.state.effective_queue_remaining == 5.0  # 큐 불변
    assert advanced.delta_filled_quantity == 0.0


def test_exact_queue_clear_fills_nothing_strict_exceed_parity():
    state = _open_state()
    advanced = _advance(state, (_agg(10, 100.0, 5.0, 1),), as_of_s=2)
    assert advanced.state.effective_queue_remaining == 0.0
    assert advanced.delta_filled_quantity == 0.0  # 등호는 큐만 비운다


def test_gap_through_below_limit_fills_at_own_price_semantics():
    """구 배치 이식: limit 아래를 관통하는 프린트도 우리 레벨을 지나간 것 — 큐 소비·체결."""
    state = _open_state()
    advanced = _advance(state, (_agg(10, 99.4, 6.0, 1),), as_of_s=2)
    assert advanced.state.effective_queue_remaining == 0.0
    assert advanced.delta_filled_quantity == pytest.approx(1.0)  # 6.0 − 큐 5.0


def test_cursor_gap_between_batches_is_fail_closed():
    state = _open_state()
    first = _advance(state, (_agg(10, 100.0, 1.0, 1),), as_of_s=2)
    with pytest.raises(ValueError, match="gap"):
        _advance(first.state, (_agg(12, 100.0, 1.0, 3),), as_of_s=4)  # 11 건너뜀


def test_lookahead_aggregate_beyond_watermark_is_refused():
    state = _open_state()
    with pytest.raises(ValueError, match="lookahead"):
        _advance(state, (_agg(10, 100.0, 1.0, 10),), as_of_s=2)


def test_deadline_straddling_aggregate_expires_without_partial_credit():
    """100ms 집계 보수 처리: 단일 스탬프가 deadline 을 넘으면 묶음 전체가 만료 이후."""
    state = _open_state()
    advanced = _advance(state, (_agg(10, 100.0, 50.0, 61),), deadline_s=60, as_of_s=62)
    assert advanced.outcome is PassiveOutcome.EXPIRED
    assert advanced.delta_filled_quantity == 0.0


def test_empty_batch_past_deadline_resolves_expired():
    state = _open_state()
    advanced = _advance(state, (), deadline_s=60, as_of_s=90)
    assert advanced.outcome is PassiveOutcome.EXPIRED


def test_full_fill_terminal_and_markout_tracks_worst_adverse():
    state = PassiveTapeState(
        effective_queue_remaining=0.0, filled_quantity=0.0,
        worst_markout_bps=None, last_aggregate_id=None, last_event_time=None,
    )
    advanced = _advance(
        state,
        (
            _agg(10, 100.0, 2.0, 1),           # 전량 체결 → FILLED
            _agg(11, 99.0, 1.0, 2),            # 체결 후 -100bps 하락 프린트
            _agg(12, 100.4, 1.0, 3, seller_taker=False),  # 반대 방향도 markout 증거
        ),
        as_of_s=4,
    )
    assert advanced.outcome is PassiveOutcome.FILLED
    assert advanced.state.filled_quantity == pytest.approx(2.0)
    assert advanced.delta_filled_quantity == pytest.approx(2.0)
    assert advanced.state.worst_markout_bps == pytest.approx(-100.0)  # worst 유지


def test_short_side_symmetry_buyer_taker_consumes_the_ask_queue():
    state = open_passive_state(side=Side.SHORT, limit_price=100.5, book=_book())
    assert state.effective_queue_remaining == 4.0
    advanced = _advance(
        state,
        (_agg(10, 100.5, 6.0, 1, seller_taker=False),),  # buyer-taker 만 SHORT 큐 소비
        as_of_s=2, side=Side.SHORT, limit=100.5,
    )
    assert advanced.state.effective_queue_remaining == 0.0
    assert advanced.delta_filled_quantity == pytest.approx(2.0)


@pytest.mark.parametrize("side", (Side.LONG, Side.SHORT))
@pytest.mark.parametrize("partition", ((1, 1, 1), (1, 2), (2, 1), (3,)))
def test_full_fill_and_markout_are_invariant_to_poll_partition(side, partition):
    initial = PassiveTapeState(0.0, 0.0, None, None, None)
    adverse = 99.0 if side is Side.LONG else 101.0
    tape = (
        _agg(10, 100.0, 2.0, 1, seller_taker=side is Side.LONG),
        _agg(11, adverse, 1.0, 2, seller_taker=side is Side.SHORT),
        _agg(12, 100.0, 1.0, 3, seller_taker=side is Side.SHORT),
    )
    expected = _advance(initial, tape, as_of_s=4, deadline_s=4, side=side)
    state, cursor, total_fill = initial, 0, 0.0
    for width in partition:
        chunk = tape[cursor:cursor + width]
        actual = _advance(state, chunk, as_of_s=cursor + width, deadline_s=4, side=side)
        cursor += width
        total_fill += actual.delta_filled_quantity
        state = actual.state
    # Measurement ends after the order filled, with no further trades.
    final = _advance(state, (), as_of_s=5, deadline_s=4, side=side)
    assert total_fill == pytest.approx(2.0)
    assert final.delta_filled_quantity == 0.0
    assert final.outcome is expected.outcome is PassiveOutcome.FILLED
    assert final.state == expected.state
    assert final.state.worst_markout_bps == pytest.approx(-100.0)


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_non_rpi_volume_drains_queue_without_dropping_zero_volume_ids(side):
    price = 100.0 if side is Side.LONG else 100.5
    initial = open_passive_state(side=side, limit_price=price, book=_book())
    queue = initial.effective_queue_remaining
    raw = tuple(replace(_agg(index, price, 100.0, index,
                            seller_taker=side is Side.LONG), normal_quantity=volume)
                for index, volume in enumerate((0.0, queue, 1.0), start=1))
    zero = _advance(initial, raw[:1], as_of_s=1, side=side, limit=price)
    assert zero.state.last_aggregate_id == 1
    assert zero.state.effective_queue_remaining == queue and zero.delta_filled_quantity == 0
    ahead = _advance(zero.state, raw[1:2], as_of_s=2, side=side, limit=price)
    assert ahead.state.effective_queue_remaining == 0 and ahead.delta_filled_quantity == 0
    final = _advance(ahead.state, raw[2:], as_of_s=3, side=side, limit=price)
    together = _advance(initial, raw, as_of_s=3, side=side, limit=price)
    assert final.state == together.state
    assert final.state.last_aggregate_id == 3 and final.state.filled_quantity == 1.0
