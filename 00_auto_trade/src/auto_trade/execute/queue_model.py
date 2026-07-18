"""Deterministic public-data passive (maker) queue fill simulator.

X7 mirrors the X6 aggressive shadow (``execute/shadow.py``): a pure function of
mainnet public market data with zero network / order / signing capability
(구조확정 4). It reuses X6's event-stream model verbatim — ``ShadowBook`` supplies
the acceptance-time price-level depth and ``PublicTrade`` supplies the individual
trade-through prints. No new event types are introduced (no dualization).

Conservative direction is single (브리프 §원칙 1 — every ambiguity resolves against
us). "Conservative" here means **adverse to the net-R / markout scoring signal**,
not adverse to a fill-rate KPI: when a tie or an ambiguity could inflate estimated
edge we resolve it downward so the shadow never front-runs live P&L.

* Back-of-queue: at acceptance we sit behind the *entire* visible resting depth
  at our exact price level (``queue_ahead_quantity``).
* Cancellation credit is a lower bound — the default is 0.0 (we credit *no*
  queue-ahead cancellations). It is a paper-tuning dial, not a live knob.
* Strict-exceed fill: cumulative trade-through volume must strictly exceed the
  effective queue before any of our order fills; equality clears the queue only.
* Cancel / fill race resolves against us — a fill that prints at or before the
  cancel sequence wins the tie (we are left holding the position we tried to
  cancel). "Wins the tie" is scoring-adverse (we keep exposure), not a fill-rate
  claim.
* Maker fills execute at *our own* limit price (no counterparty price
  improvement, even on a gap-through print).
* Post-fill markout is **worst-adverse**: over every in-window print at or after
  the fill we keep the *minimum* signed markout (most adverse). A pick-off that
  later recovers therefore keeps its negative markout instead of being masked by
  a favourable last print. Because a maker only fills at prices no better than its
  limit, the fill print itself anchors the worst markout at ``<= 0`` — a purely
  favourable post-fill drift clamps to ``0.0`` (no manufactured positive edge).
* Front/back interval telemetry: the fill is evaluated twice as a pure function —
  ``filled_quantity`` is the back-of-queue conservative bound consumed by 09
  scoring, ``filled_quantity_front_bound`` is the optimistic front-of-queue
  (``queue_ahead = 0``) bound exposed for interval telemetry only.

Terminality is resolved from the caller's coherent-field watermark ``as_of`` once
the trade stream is exhausted (a pure input, not wall-clock): past the deadline
with residual unfilled is EXPIRED, an unreached cancel request is CANCELED, and a
still-open order before the deadline is RESTING.

Fail-closed on stale / crossed / gapped input, matching X6: a limit that would
cross the spread is a taker not a maker (rejected); a non-increasing or
non-contiguous source sequence (a dropped-event hole means we cannot prove nothing
filled in the gap), a regressing event time, a trade predating acceptance, or a
foreign symbol all raise rather than guess. NOTE (X6 transfer, shadow.py 무접촉):
``execute/shadow.py`` validates strictly-increasing but not *contiguous* source
sequence — it shares this gap and needs the same fail-closed guard in a later
slice (not modified here).

Execution-cost convention (shared with X6 ``execute/shadow.py``): a cost field is
**positive = adverse to us**. ``markout_bps`` here is the signed adverse-selection
signal (negative = adverse), while ``adverse_cost_bps`` is its cost representation
``max(0.0, -markout_bps)`` — the field 09 consumes so maker (X7) and taker
(X6 ``ShadowFill.slippage_bps``) fills carry one cost polarity.

Lifecycle wiring (X4b/X5 protective orders, X9 integration) is out of scope for
this slice — this module only produces the conservative fill evidence that 09
scoring consumes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional, Tuple

from auto_trade.execute.shadow import PublicTrade, ShadowBook
from auto_trade.strategy.models import Side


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


def _validate_stream(
    trades: Tuple[PublicTrade, ...],
    symbol: str,
    accepted_at: datetime,
    as_of: datetime,
) -> None:
    """Fail-closed integrity gate over the ordered trade stream (raises, no fill).

    Runs once so the two fill evaluations (back / front bound) consume an
    already-validated stream. Gap fail-closed: after the first print, source
    sequence must be *contiguous* — a hole means a dropped event we cannot prove
    was harmless, so we refuse rather than guess.

    Lookahead fail-closed (X7 as_of guard): a trade whose ``event_time`` follows
    the caller's coherent watermark ``as_of`` is a future print that this decision
    could not have observed. Consuming it would fill / mark out against evidence from
    beyond the watermark (the same R6 discipline the shadow book already enforces via
    ``as_of``), so the stream is refused rather than replayed. This contract is locked
    before any consumer is wired so a future producer cannot inject an as_of-following
    trade.
    """

    previous_sequence = 0
    previous_time: Optional[datetime] = None
    for trade in trades:
        if not isinstance(trade, PublicTrade):
            raise ValueError("trades must contain PublicTrade values")
        if trade.symbol != symbol:
            raise ValueError("trade symbol does not match the order symbol")
        if trade.source_sequence <= previous_sequence:
            raise ValueError("trade source sequence must strictly increase")
        if previous_sequence and trade.source_sequence != previous_sequence + 1:
            raise ValueError("trade source sequence gap (non-contiguous) is fail-closed")
        if trade.event_time < accepted_at:
            raise ValueError("trade predates order acceptance")
        if trade.event_time > as_of:
            raise ValueError("trade event_time cannot follow the coherent watermark (lookahead)")
        if previous_time is not None and trade.event_time < previous_time:
            raise ValueError("trade event_time cannot regress")
        previous_sequence = trade.source_sequence
        previous_time = trade.event_time


def _accumulate_fill(
    trades: Tuple[PublicTrade, ...],
    *,
    effective_queue: float,
    requested_quantity: float,
    limit_price: float,
    side: Side,
    deadline: datetime,
    cancel_at_sequence: Optional[int],
) -> Tuple[float, float, Optional[PassiveOutcome], Optional[float]]:
    """Pure fill accumulation over an already-validated stream.

    Returns ``(filled, cumulative_through, terminal, worst_markout_bps)``. Called
    twice by ``simulate_passive_fill``: with the real ``effective_queue``
    (back-of-queue, conservative) and with ``0.0`` (front-of-queue, optimistic).
    """

    cumulative_through = 0.0
    filled = 0.0
    terminal: Optional[PassiveOutcome] = None
    worst_markout_bps: Optional[float] = None

    for trade in trades:
        within_window = trade.event_time <= deadline

        if terminal is None:
            if not within_window:
                # First evidence the deadline elapsed with the order still open.
                terminal = PassiveOutcome.EXPIRED
            elif (
                cancel_at_sequence is not None
                and trade.source_sequence > cancel_at_sequence
            ):
                # Cancel strictly precedes this print (tie already resolved in
                # favour of the fill below) — the residual is cancelled.
                terminal = PassiveOutcome.CANCELED
            elif _at_or_through(trade.price, limit_price, side):
                cumulative_through += trade.quantity
                fillable = cumulative_through - effective_queue
                if fillable > 0:
                    filled = min(fillable, requested_quantity)
                    if filled >= requested_quantity - requested_quantity * _PRICE_TOL:
                        filled = requested_quantity
                        terminal = PassiveOutcome.FILLED

        if filled > 0 and within_window:
            # Post-fill adverse-selection horizon: keep the worst (minimum) signed
            # markout across the fill print and every subsequent in-window print.
            markout = _signed_markout_bps(trade.price, limit_price, side)
            worst_markout_bps = (
                markout if worst_markout_bps is None else min(worst_markout_bps, markout)
            )

    return filled, cumulative_through, terminal, worst_markout_bps


@dataclass(frozen=True)
class PassiveFill:
    symbol: str
    side: Side
    requested_quantity: float
    limit_price: float
    filled_quantity: float  # back-of-queue conservative bound (09 scoring consumes this)
    unfilled_quantity: float
    filled_quantity_front_bound: float  # front-of-queue optimistic bound (telemetry only)
    average_fill_price: Optional[float]
    filled_notional: float
    fee_quote: float
    queue_ahead_quantity: float
    effective_queue_quantity: float
    cancellation_credit_ratio: float
    trade_through_quantity: float
    queue_remaining_quantity: float
    outcome: PassiveOutcome
    markout_bps: Optional[float]
    # Execution-cost convention (positive = adverse to us): the worst-adverse
    # markout expressed as a non-negative cost. markout_bps is the signed
    # adverse-selection SIGNAL (<= 0 for a maker fill); adverse_cost_bps is its
    # cost view = max(0.0, -markout_bps), aligned in sign with X6
    # ShadowFill.slippage_bps so 09 consumes one cost polarity across maker and
    # taker fills (no fill => None).
    adverse_cost_bps: Optional[float]
    source_frame_id: str

    @property
    def partial(self) -> bool:
        return 0 < self.filled_quantity < self.requested_quantity

    @property
    def filled(self) -> bool:
        return self.outcome is PassiveOutcome.FILLED


def simulate_passive_fill(
    *,
    symbol: str,
    side: Side,
    requested_quantity: float,
    limit_price: float,
    book: ShadowBook,
    trades: Tuple[PublicTrade, ...],
    accepted_at: datetime,
    max_wait: timedelta,
    as_of: datetime,
    maker_fee_rate: float,
    cancellation_credit_ratio: float = 0.0,
    cancel_at_sequence: Optional[int] = None,
) -> PassiveFill:
    if not isinstance(side, Side):
        raise ValueError("side must be LONG or SHORT")
    requested_quantity = _positive_finite(requested_quantity, "requested_quantity")
    limit_price = _positive_finite(limit_price, "limit_price")
    if not isinstance(book, ShadowBook):
        raise ValueError("book must be a ShadowBook")
    normalized_symbol = symbol.strip().upper()
    if not normalized_symbol:
        raise ValueError("symbol must be non-empty")
    if accepted_at.tzinfo is None or accepted_at.utcoffset() is None:
        raise ValueError("accepted_at must be timezone-aware")
    if book.as_of > accepted_at:
        raise ValueError("shadow book as_of cannot follow order acceptance (lookahead)")
    if not isinstance(max_wait, timedelta) or max_wait <= timedelta(0):
        raise ValueError("max_wait must be a positive timedelta")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    if as_of < accepted_at:
        raise ValueError("as_of cannot predate order acceptance")
    if not math.isfinite(maker_fee_rate) or not 0 <= maker_fee_rate < 1:
        raise ValueError("maker fee rate must be in [0, 1)")
    if (
        not math.isfinite(cancellation_credit_ratio)
        or not 0 <= cancellation_credit_ratio < 1
    ):
        raise ValueError("cancellation credit ratio must be in [0, 1)")
    if cancel_at_sequence is not None and (
        isinstance(cancel_at_sequence, bool)
        or not isinstance(cancel_at_sequence, int)
        or cancel_at_sequence < 1
    ):
        raise ValueError("cancel_at_sequence must be a positive integer")

    queue_ahead = _queue_ahead(side, limit_price, book)
    effective_queue = queue_ahead * (1 - cancellation_credit_ratio)
    deadline = accepted_at + max_wait

    # Validate the ordered stream once, then evaluate the pure fill twice.
    _validate_stream(trades, normalized_symbol, accepted_at, as_of)
    filled, cumulative_through, terminal, worst_markout_bps = _accumulate_fill(
        trades,
        effective_queue=effective_queue,
        requested_quantity=requested_quantity,
        limit_price=limit_price,
        side=side,
        deadline=deadline,
        cancel_at_sequence=cancel_at_sequence,
    )
    filled_front_bound, _, _, _ = _accumulate_fill(
        trades,
        effective_queue=0.0,
        requested_quantity=requested_quantity,
        limit_price=limit_price,
        side=side,
        deadline=deadline,
        cancel_at_sequence=cancel_at_sequence,
    )

    if terminal is None:
        # Stream exhausted with the order still open — resolve terminality from the
        # caller's coherent watermark (terminal None ⟹ residual is unfilled).
        if as_of > deadline:
            terminal = PassiveOutcome.EXPIRED
        elif cancel_at_sequence is not None:
            terminal = PassiveOutcome.CANCELED
        else:
            terminal = PassiveOutcome.RESTING

    average_fill_price = limit_price if filled > 0 else None
    filled_notional = filled * limit_price
    fee_quote = filled_notional * maker_fee_rate
    queue_remaining = max(effective_queue - cumulative_through, 0.0)
    markout_bps = worst_markout_bps if filled > 0 else None
    adverse_cost_bps = None if markout_bps is None else max(0.0, -markout_bps)

    return PassiveFill(
        symbol=normalized_symbol,
        side=side,
        requested_quantity=requested_quantity,
        limit_price=limit_price,
        filled_quantity=filled,
        unfilled_quantity=requested_quantity - filled,
        filled_quantity_front_bound=filled_front_bound,
        average_fill_price=average_fill_price,
        filled_notional=filled_notional,
        fee_quote=fee_quote,
        queue_ahead_quantity=queue_ahead,
        effective_queue_quantity=effective_queue,
        cancellation_credit_ratio=cancellation_credit_ratio,
        trade_through_quantity=cumulative_through,
        queue_remaining_quantity=queue_remaining,
        outcome=terminal,
        markout_bps=markout_bps,
        adverse_cost_bps=adverse_cost_bps,
        source_frame_id=book.source_frame_id,
    )


__all__ = [
    "PassiveFill",
    "PassiveOutcome",
    "simulate_passive_fill",
]
