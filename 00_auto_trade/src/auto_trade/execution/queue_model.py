"""Deterministic public-data passive (maker) queue fill reducer (X7).

X7 mirrors the X6 aggressive shadow (``execute/shadow.py``): a pure function of
mainnet public market data with zero network / order / signing capability
(구조확정 4). 입력은 acceptance-time depth(``ShadowBook``)와 REST aggTrades 의
``PublicAggregateTrade`` tape 다. 구 배치 ``simulate_passive_fill``(개별 ``PublicTrade``
full-tape 전제)은 maker 캠페인 E-6 에서 이 incremental reducer 로 흡수·삭제됐다 —
aggressor 방향 무시(큐 과차감 낙관)·호출 간 누적 상태 부재·100ms 집계 순서 소실 세 축
전부 이쪽이 정직하게 다루기 때문이다(§7-9② 이중 경로 금지, git 이력에 원문 보존).

Conservative direction is single (브리프 §원칙 1 — every ambiguity resolves against
us). "Conservative" here means **adverse to the net-R / markout scoring signal**,
not adverse to a fill-rate KPI.

* Back-of-queue: at acceptance we sit behind the *entire* visible resting depth
  at our exact price level; a limit that would cross the spread is a taker, not a
  maker (rejected fail-closed).
* Cancellation credit is a lower bound — the default is 0.0 (we credit *no*
  queue-ahead cancellations). 다이얼 = ``execution.passive_cancellation_credit_ratio``.
* Side-aware queue consumption: LONG bid 는 seller-taker(``buyer_is_maker=True``)
  프린트만, SHORT ask 는 buyer-taker 만 큐를 소비한다.
* Strict-exceed fill: cumulative trade-through volume must strictly exceed the
  effective queue before any of our order fills; equality clears the queue only.
* Maker fills execute at *our own* limit price (no counterparty price
  improvement, even on a gap-through print).
* Post-fill markout is **worst-adverse** across every in-window print (방향 무관).
* Cursor continuity: ``last_aggregate_id`` 다음 배치 첫 행은 정확히 +1 — 구멍 난
  tape 는 "빈 구간 무체결"을 증명할 수 없어 거부한다(UNKNOWN_DATA 는 호출측 소관).

Terminality is resolved from the caller's coherent watermark ``as_of`` once the
batch is exhausted: past the deadline with residual unfilled is EXPIRED; cancel 은
durable store(``cancel_passive_order``)가 소유한다(집계 내부 순서 소실 — 설계 §③
race 계약). durable 영속·소비는 slice C1/E 가 소유하고, 이 모듈은 순수 전진만 한다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple

from auto_trade.execution.shadow import ShadowBook
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.strategies.models import Side


# Relative tolerance for float price-level identity / boundary comparisons.
_PRICE_TOL = 1e-9


class PassiveOutcome(str, Enum):
    """Terminal reason for the resting order over the observation window."""

    FILLED = "filled"
    CANCELED = "canceled"
    EXPIRED = "expired"
    RESTING = "resting"


def _positive_finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return float(value)


def _at_or_through(price: float, limit_price: float, side: Side) -> bool:
    """A trade at (or gapped through) our resting price consumes / fills us.

    For a resting buy (LONG bid at ``limit_price``) that is any print at or below
    the limit; for a resting sell (SHORT ask) any print at or above it. Away-side
    prints do not touch the level.
    """

    tol = limit_price * _PRICE_TOL
    if side is Side.LONG:
        return price <= limit_price + tol
    return price >= limit_price - tol


def _signed_markout_bps(price: float, limit_price: float, side: Side) -> float:
    """Signed post-fill markout in bps; negative = adverse (price moved against us).

    For a LONG maker buy, a print above the fill price is favourable (+); for a
    SHORT maker sell, a print below the fill price is favourable (+).
    """

    if side is Side.LONG:
        return (price - limit_price) / limit_price * 10_000
    return (limit_price - price) / limit_price * 10_000


def _queue_ahead(side: Side, limit_price: float, book: ShadowBook) -> float:
    """Back-of-queue: visible resting depth at exactly our price level.

    By the time trade-through reaches our price, any better-priced levels have
    already cleared, so the queue ahead of us is the same-price resting depth
    (we sit behind all of it — time priority). A maker limit that would cross the
    opposite touch is a taker, not passive, and is rejected (crossed fail-closed).
    """

    best_bid = book.bids[0].price
    best_ask = book.asks[0].price
    if side is Side.LONG:
        if limit_price >= best_ask - best_ask * _PRICE_TOL:
            raise ValueError("passive buy limit would cross the ask (taker, not maker)")
        levels = book.bids
    else:
        if limit_price <= best_bid + best_bid * _PRICE_TOL:
            raise ValueError("passive sell limit would cross the bid (taker, not maker)")
        levels = book.asks
    tol = limit_price * _PRICE_TOL
    return sum(
        level.quantity for level in levels if abs(level.price - limit_price) <= tol
    )


# ── incremental aggregate-tape reducer (maker 캠페인 슬라이스 B → E-6 단일화) ──────────────
# 설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §②·⑤C. durable 상태(slice C 가
# 영속화)를 받아 aggTrades 배치만큼 전진시키고 delta 를 반환한다 — X7 의 유일한 fill 표면
# (구 배치 함수는 E-6 흡수 판정으로 삭제, 모듈 docstring 참조).


@dataclass(frozen=True)
class PassiveTapeState:
    """maker 주문 하나의 tape-누적 상태 — slice C 가 durable row 로 영속화하는 순수 값.

    ``effective_queue_remaining`` 은 acceptance 시점 가시 큐(취소 크레딧 반영)에서 시작해
    같은 방향 aggressor 체결로만 줄어든다. ``last_aggregate_id`` 가 페이지 경계 연속성
    cursor(다음 배치 첫 행 = +1 강제)다."""

    effective_queue_remaining: float
    filled_quantity: float
    worst_markout_bps: Optional[float]
    last_aggregate_id: Optional[int]
    last_event_time: Optional[datetime]

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.effective_queue_remaining)
            or self.effective_queue_remaining < 0
        ):
            raise ValueError("effective_queue_remaining must be finite and non-negative")
        if not math.isfinite(self.filled_quantity) or self.filled_quantity < 0:
            raise ValueError("filled_quantity must be finite and non-negative")


@dataclass(frozen=True)
class PassiveAdvance:
    """한 배치 전진의 결과 — 새 상태 + 이번 배치 delta + (있다면) 종결 증거."""

    state: PassiveTapeState
    delta_filled_quantity: float
    outcome: Optional[PassiveOutcome]


def open_passive_state(
    *,
    side: Side,
    limit_price: float,
    book: ShadowBook,
    cancellation_credit_ratio: float = 0.0,
) -> PassiveTapeState:
    """Acceptance book 에서 maker 주문의 초기 tape 상태를 연다 (back-of-queue 보수 큐).

    배치 함수와 동일한 ``_queue_ahead`` 재사용 — 교차 limit 은 taker 라 거부(fail-closed),
    큐 = 같은 가격 레벨의 가시 잔량 전체(시간 우선순위상 우리는 맨 뒤)."""
    limit_price = _positive_finite(limit_price, "limit_price")
    if not isinstance(book, ShadowBook):
        raise ValueError("book must be a ShadowBook")
    if (
        not math.isfinite(cancellation_credit_ratio)
        or not 0 <= cancellation_credit_ratio < 1
    ):
        raise ValueError("cancellation credit ratio must be in [0, 1)")
    queue_ahead = _queue_ahead(side, limit_price, book)
    return PassiveTapeState(
        effective_queue_remaining=queue_ahead * (1 - cancellation_credit_ratio),
        filled_quantity=0.0,
        worst_markout_bps=None,
        last_aggregate_id=None,
        last_event_time=None,
    )


def _queue_consuming(side: Side, buyer_is_maker: bool) -> bool:
    """이 aggressor 방향의 체결이 우리 레벨의 큐를 먹는가 (설계 §② 판정).

    LONG bid 는 seller-taker(``buyer_is_maker=True``)만, SHORT ask 는
    buyer-taker(``False``)만 큐를 소비한다. 반대 방향 프린트를 합산하면 큐가 과차감돼
    체결이 낙관 편향된다 — markout 증거로는 모든 프린트를 쓰되 큐/체결 축적에선 거른다."""
    return buyer_is_maker if side is Side.LONG else not buyer_is_maker


def advance_passive_fill(
    *,
    symbol: str,
    side: Side,
    requested_quantity: float,
    limit_price: float,
    state: PassiveTapeState,
    aggregates: Tuple[PublicAggregateTrade, ...],
    accepted_at: datetime,
    deadline: datetime,
    as_of: datetime,
) -> PassiveAdvance:
    """aggregate 배치 하나만큼 maker 주문 상태를 전진시킨다 (pure — durable 영속은 slice C).

    배치 검증(fail-closed): 심볼 일치 · cursor 연속성(``state.last_aggregate_id`` 다음 행은 정확히
    +1 — 구멍 난 tape 는 "빈 구간 무체결"을 증명 못 하므로 거부) · 배치 내부 +1 연속성 ·
    event_time 비회귀·acceptance 이전 금지·``as_of`` 초과 금지(lookahead — R6 규율).

    100ms 집계 보수 처리(설계 §②): aggregate 의 단일 스탬프 ``T`` 가 deadline 을 넘으면
    그 묶음 전체가 만료 이후다(부분 인정 없음 — 체결 주장에 보수적). 내부 순서 소실로
    cancel/fill race 는 이 함수 밖(호출측이 cancel 순간까지 tape 를 먼저 전진 — 그때까지의
    체결은 전부 유효 = 우리에게 불리한 방향 유지)에서 다룬다.

    큐/체결: 같은 방향 aggressor + ``_at_or_through`` 프린트만 큐를 소비하고, 큐가 0 이
    된 뒤의 잔여 수량만 우리를 채운다(strict-exceed 등가 — 큐와 정확히 같은 수량은 큐만
    비운다). markout 은 첫 체결 이후의 **모든** in-window 프린트(방향 무관)로 worst-adverse
    를 갱신한다(배치 함수와 동일 부호 계약)."""
    requested_quantity = _positive_finite(requested_quantity, "requested_quantity")
    limit_price = _positive_finite(limit_price, "limit_price")
    if not isinstance(side, Side):
        raise ValueError("side must be LONG or SHORT")
    if not isinstance(state, PassiveTapeState):
        raise ValueError("state must be a PassiveTapeState")
    normalized_symbol = symbol.strip().upper()
    if not normalized_symbol:
        raise ValueError("symbol must be non-empty")
    for name, value in (("accepted_at", accepted_at), ("deadline", deadline), ("as_of", as_of)):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{name} must be timezone-aware")
    if state.filled_quantity > requested_quantity * (1 + _PRICE_TOL):
        raise ValueError("state filled_quantity exceeds the requested quantity")

    queue_remaining = state.effective_queue_remaining
    filled = state.filled_quantity
    worst_markout = state.worst_markout_bps
    previous_id = state.last_aggregate_id
    previous_time = state.last_event_time
    delta_filled = 0.0
    # A completed fill remains terminal while later polls finish its measurement window.
    # Reinitializing terminality on each batch turns an already-filled order into EXPIRED
    # on an empty deadline poll, and makes its result depend on the page partition.
    outcome: Optional[PassiveOutcome] = (
        PassiveOutcome.FILLED if filled == requested_quantity else None
    )

    for aggregate in aggregates:
        if not isinstance(aggregate, PublicAggregateTrade):
            raise ValueError("aggregates must contain PublicAggregateTrade values")
        if aggregate.symbol != normalized_symbol:
            raise ValueError("aggregate symbol does not match the order symbol")
        if previous_id is not None and aggregate.aggregate_id != previous_id + 1:
            raise ValueError(
                "aggregate tape gap (non-contiguous) is fail-closed: "
                f"{previous_id} -> {aggregate.aggregate_id}"
            )
        if aggregate.event_time < accepted_at:
            raise ValueError("aggregate predates order acceptance")
        if aggregate.event_time > as_of:
            raise ValueError(
                "aggregate event_time cannot follow the coherent watermark (lookahead)"
            )
        if previous_time is not None and aggregate.event_time < previous_time:
            raise ValueError("aggregate event_time cannot regress")
        previous_id = aggregate.aggregate_id
        previous_time = aggregate.event_time

        within_window = aggregate.event_time <= deadline
        if outcome is None:
            if not within_window:
                outcome = PassiveOutcome.EXPIRED
            elif (
                _at_or_through(aggregate.price, limit_price, side)
                and _queue_consuming(side, aggregate.buyer_is_maker)
            ):
                # Ordinary depth excludes RPI orders. A supplied nq=0 must never
                # drain its queue; old archives lacking nq retain the explicit q model.
                quantity = aggregate.queue_quantity
                if queue_remaining > 0:
                    consumed = min(queue_remaining, quantity)
                    queue_remaining -= consumed
                    quantity -= consumed
                if quantity > 0 and queue_remaining <= 0:
                    take = min(quantity, requested_quantity - filled)
                    filled += take
                    delta_filled += take
                    if filled >= requested_quantity - requested_quantity * _PRICE_TOL:
                        delta_filled += requested_quantity - filled
                        filled = requested_quantity
                        outcome = PassiveOutcome.FILLED

        if filled > 0 and within_window:
            markout = _signed_markout_bps(aggregate.price, limit_price, side)
            worst_markout = (
                markout if worst_markout is None else min(worst_markout, markout)
            )

    if outcome is None and as_of > deadline:
        # 배치가 소진됐고 워터마크가 deadline 을 지났다 — 미체결 잔량은 만료다.
        outcome = PassiveOutcome.EXPIRED

    return PassiveAdvance(
        state=PassiveTapeState(
            effective_queue_remaining=queue_remaining,
            filled_quantity=filled,
            worst_markout_bps=worst_markout,
            last_aggregate_id=previous_id,
            last_event_time=previous_time,
        ),
        delta_filled_quantity=delta_filled,
        outcome=outcome,
    )


__all__ = [
    "PassiveAdvance",
    "PassiveOutcome",
    "PassiveTapeState",
    "advance_passive_fill",
    "open_passive_state",
]
