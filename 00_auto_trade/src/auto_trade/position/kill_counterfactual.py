"""Cost-honest kill-exit flatten evaluator (P2-KX) — "그때 청산했다면" 을 집행 가능 가격으로 계산한다.

The kill-exit lane records what a kill-demanded flatten of ONE open position would (or does) cost.
Before this module that record was a MARK-only seed: the mark, the open quantity and the favorable-R
at the mark. A mark is not a price anybody can trade at, so a promotion decision taken on it would be
priced on a fill that does not exist — the flatten looks free, and the "kill vs hold" comparison is
biased toward killing by exactly the execution cost it omitted.

This evaluator replaces that seed with the SAME economics every shadow fill already pays
(:func:`auto_trade.execution.shadow.simulate_aggressive_fill` — no second fill model is invented here):

  * the position is walked out against the OPPOSITE side of the real public book (a LONG sells into
    the bids, a SHORT buys the asks), so thin depth shows up as a worse average price,
  * every consumed level is pushed ``latency_adverse_move_bps`` AGAINST us (the decide→execute gap),
  * the executed notional pays the taker fee (``app/fees.py`` SSOT rate, injected by the caller),
  * depth exhaustion is REPORTED (``unfilled_quantity`` / ``complete``), never extrapolated past the
    last visible level.

R-space output (the numbers the 09 join consumes):

    per_unit_risk    = initial_risk_cash / initial_quantity         (the 08 favorable-R denominator)
    risk_cash_basis  = per_unit_risk x filled_quantity
    mark_only_net_r  = sign x (mark - avg_entry) x filled / risk_cash_basis    <- the pre-slice seed
    benchmark_net_r  = sign x (top_of_book - avg_entry) x filled / risk_cash_basis
    net_r            = (gross_pnl - fee) / risk_cash_basis                     <- executable
    execution_cost_r = benchmark_net_r - net_r  >= 0            <- fee + book walk + latency ONLY
    drift_r          = mark_only_net_r - benchmark_net_r        <- price move between the two clocks
    cost_r           = execution_cost_r + drift_r  ( = mark_only_net_r - net_r )

TWO CLOCKS, TWO NUMBERS (2026-07-27 fix — a false invariant removed). ``mark`` is the manage FRAME's
coherent watermark price (up to the 90s mark-freshness bound old) while ``book`` is fetched at decision
time, so their difference is NOT execution cost: it also contains whatever the price did in between.
The old single ``cost_r`` mixed the two and was documented as ``>= 0``, which a drifting price falsifies
(a LONG whose price rose between the watermark and the book yields ``cost_r < 0``). The decomposition
above puts the non-negativity exactly where it holds: ``execution_cost_r`` is measured entirely INSIDE
the book's own clock (top-of-book at ``book.as_of`` vs the price we actually get walking that same
book), so it is >= 0 by construction — a taker never beats the touch and the fee is never negative.
``drift_r`` is SIGNED and is not a cost at all; it is the market's move, reported separately so a
consumer can normalize it away (or study it). ``cost_r`` is retained as their sum for continuity with
the pre-split rows.

``mark_only_net_r`` is deliberately the SAME quantity the old seed recorded as ``favorable_r`` (the
price-based R at the mark), so ``cost_r`` is exactly what the mark-only seed was hiding. Every leg is
computed on the FILLED quantity so a depth-exhausted exit compares like with like (a coverage gap is
reported separately rather than smuggled into the R delta).

Denominator note (§3-J, latent): this is the 08 ENTRY-leg R unit, NOT the 09 blended net-R unit
(``effect_store`` divides realized P&L by the SUM of every ENTRY+ADD leg's ``initial_risk_cash``). The
two agree for a single-leg, un-reduced position and diverge after an ADD — so the 09 join only forms a
hold-vs-flatten delta when it has verified that provenance, and the cash fields are recorded alongside
the R fields so a consumer can always re-normalize.

Pure: no I/O, no store, no order. Every input is passed in; the caller owns fail-soft.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Optional

from auto_trade.execution.shadow import ShadowBook, simulate_aggressive_fill
from auto_trade.strategies.models import Side

#: The kill matched an OBSERVE reason and the position was HELD — the record is a counterfactual.
DISPOSITION_OBSERVED = "observed"
#: The kill DEMANDED a real flatten — the record is the cost of the exit the tick made. It is recorded
#: AFTER that exit executes (구조확정 2: no measurement I/O in front of a risk-reducing action), so it
#: is not an ex-ante price: quantity and mark are the pre-exit frame's, the book is the one just after.
DISPOSITION_FLATTENED = "flattened"
_DISPOSITIONS = (DISPOSITION_OBSERVED, DISPOSITION_FLATTENED)

#: Provenance label for the fill economics used (one model, shared with the live reduce path).
FILL_MODEL = "public_book_taker"

_BPS_PER_UNIT = 10_000.0


@dataclass(frozen=True)
class KillFlattenEstimate:
    """One position's executable flatten valuation at the kill instant (immutable, json-ready)."""

    disposition: str
    fill_model: str
    book_frame_id: str
    book_digest: str
    book_as_of: datetime
    depth_levels_consumed: int
    reference_mark: float
    top_of_book_price: float
    executable_price: float
    requested_quantity: float
    filled_quantity: float
    unfilled_quantity: float
    complete: bool
    taker_fee_rate: float
    latency_adverse_move_bps: float
    book_impact_bps: float
    slippage_bps: float
    fee_quote: float
    gross_pnl_quote: float
    net_pnl_quote: float
    incremental_gross_pnl_quote: float
    incremental_net_pnl_quote: float
    risk_cash_basis: Optional[float]
    net_r: Optional[float]
    incremental_net_r: Optional[float]
    mark_only_net_r: Optional[float]
    #: Pure execution cost in R (fee + book walk + latency), measured inside the BOOK's own clock.
    #: Non-negative by construction — see the module docstring's two-clock note.
    execution_cost_r: Optional[float]
    #: SIGNED price move between the frame watermark mark and the book's top of book, in R. NOT a cost.
    drift_r: Optional[float]
    #: ``execution_cost_r + drift_r`` — the total delta vs the pre-slice mark-only seed (may be < 0).
    cost_r: Optional[float]

    def payload(self) -> Dict[str, object]:
        """The flat 09-event payload fragment (every value plain-json — no datetime objects).

        ``book_as_of`` is emitted as an ISO-8601 STRING: the durable ledger codec
        (``learn.ledger.serialize_event``) stores the payload as-is and would raise on a datetime,
        which the tick's fail-soft handler would swallow — losing the whole record to a type error.
        """
        return {
            "disposition": self.disposition,
            "fill_model": self.fill_model,
            "book_frame_id": self.book_frame_id,
            "book_digest": self.book_digest,
            "book_as_of": self.book_as_of.isoformat(),
            "depth_levels_consumed": self.depth_levels_consumed,
            "reference_mark": self.reference_mark,
            "top_of_book_price": self.top_of_book_price,
            "executable_price": self.executable_price,
            "requested_quantity": self.requested_quantity,
            "filled_quantity": self.filled_quantity,
            "unfilled_quantity": self.unfilled_quantity,
            "complete": self.complete,
            "taker_fee_rate": self.taker_fee_rate,
            "latency_adverse_move_bps": self.latency_adverse_move_bps,
            "book_impact_bps": self.book_impact_bps,
            "slippage_bps": self.slippage_bps,
            "fee_quote": self.fee_quote,
            "gross_pnl_quote": self.gross_pnl_quote,
            "net_pnl_quote": self.net_pnl_quote,
            "incremental_gross_pnl_quote": self.incremental_gross_pnl_quote,
            "incremental_net_pnl_quote": self.incremental_net_pnl_quote,
            "risk_cash_basis": self.risk_cash_basis,
            "net_r": self.net_r,
            "incremental_net_r": self.incremental_net_r,
            "mark_only_net_r": self.mark_only_net_r,
            "execution_cost_r": self.execution_cost_r,
            "drift_r": self.drift_r,
            "cost_r": self.cost_r,
        }


def _levels_consumed(book: ShadowBook, close_side: Side, filled_quantity: float) -> int:
    """How many book levels the fill consumed — derived from the SAME fill's filled quantity.

    Counting only (no price is re-derived here): the fill model owns the economics, this is the
    depth-consumption evidence the promotion decision needs ("한 호가로 끝났나, 다섯 단을 먹었나").
    """
    levels = book.asks if close_side is Side.LONG else book.bids
    remaining = filled_quantity
    consumed = 0
    for level in levels:
        if remaining <= 1e-12:
            break
        consumed += 1
        remaining -= level.quantity
    return consumed


def estimate_kill_flatten(
    *,
    disposition: str,
    position_side: Side,
    open_quantity: float,
    average_entry_price: float,
    initial_risk_cash: Optional[float],
    initial_quantity: Optional[float],
    mark: float,
    book: ShadowBook,
    accepted_at: datetime,
    taker_fee_rate: float,
    latency_adverse_move_bps: float,
) -> KillFlattenEstimate:
    """Value flattening ``open_quantity`` of this position against ``book`` at the kill instant.

    Raises :class:`ValueError` on any input the shadow fill model rejects (non-finite / non-positive
    quantity or price, a crossed book, no visible depth, or ``book.as_of > accepted_at`` — the
    lookahead guard). The caller records the mark-only seed and logs when this raises; a missing
    valuation is never faked.
    """
    if disposition not in _DISPOSITIONS:
        raise ValueError(f"unknown kill-exit disposition: {disposition}")
    for name, value in (
        ("open_quantity", open_quantity),
        ("average_entry_price", average_entry_price),
        ("mark", mark),
    ):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")

    # A LONG position exits by SELLING (a SHORT order into the bids) and vice versa.
    close_side = Side.SHORT if position_side is Side.LONG else Side.LONG
    fill = simulate_aggressive_fill(
        side=close_side,
        requested_quantity=open_quantity,
        reference_price=mark,
        book=book,
        accepted_at=accepted_at,
        taker_fee_rate=taker_fee_rate,
        latency_adverse_move_bps=latency_adverse_move_bps,
    )

    # The latency assumption is a UNIFORM multiplier on every consumed level, so dividing it out
    # recovers the pure book-walk average exactly (no second walk, no re-priced levels).
    latency_fraction = latency_adverse_move_bps / _BPS_PER_UNIT
    adverse_multiplier = (
        1 + latency_fraction if close_side is Side.LONG else 1 - latency_fraction
    )
    raw_average = fill.average_fill_price / adverse_multiplier
    top_of_book = (book.asks if close_side is Side.LONG else book.bids)[0].price
    book_impact_bps = (
        (raw_average / top_of_book - 1) * _BPS_PER_UNIT
        if close_side is Side.LONG
        else (1 - raw_average / top_of_book) * _BPS_PER_UNIT
    )

    filled = fill.filled_quantity
    executable_price = fill.average_fill_price
    sign = 1.0 if position_side is Side.LONG else -1.0
    gross_pnl = sign * (executable_price - average_entry_price) * filled
    net_pnl = gross_pnl - fill.fee_quote
    incremental_gross_pnl = sign * (executable_price - mark) * filled
    incremental_net_pnl = incremental_gross_pnl - fill.fee_quote

    # R basis: the ORIGINAL entry's per-unit risk (the 08 favorable-R denominator) applied to the
    # quantity actually exited. None (never zero-filled) when the immutable entry risk is absent.
    risk_cash_basis: Optional[float] = None
    net_r: Optional[float] = None
    incremental_net_r: Optional[float] = None
    mark_only_net_r: Optional[float] = None
    execution_cost_r: Optional[float] = None
    drift_r: Optional[float] = None
    cost_r: Optional[float] = None
    if (
        initial_risk_cash is not None
        and initial_quantity is not None
        and math.isfinite(initial_risk_cash)
        and math.isfinite(initial_quantity)
        and initial_risk_cash > 0
        and initial_quantity > 0
    ):
        risk_cash_basis = (initial_risk_cash / initial_quantity) * filled
        if risk_cash_basis > 0:
            net_r = net_pnl / risk_cash_basis
            incremental_net_r = incremental_net_pnl / risk_cash_basis
            mark_only_net_r = (sign * (mark - average_entry_price) * filled) / risk_cash_basis
            # The BOOK-clock benchmark: what this exit would have realized at the touch, with no fee,
            # no depth walk and no latency. Everything between it and ``net_r`` is execution cost
            # (>= 0); everything between it and ``mark_only_net_r`` is price drift across the two
            # clocks (signed, not a cost). See the module docstring.
            benchmark_net_r = (
                sign * (top_of_book - average_entry_price) * filled
            ) / risk_cash_basis
            execution_cost_r = benchmark_net_r - net_r
            drift_r = mark_only_net_r - benchmark_net_r
            cost_r = execution_cost_r + drift_r
        else:  # pragma: no cover - filled > 0 and per-unit risk > 0 make this unreachable
            risk_cash_basis = None

    return KillFlattenEstimate(
        disposition=disposition,
        fill_model=FILL_MODEL,
        book_frame_id=fill.source_frame_id,
        book_digest=fill.book_digest,
        book_as_of=book.as_of,
        depth_levels_consumed=_levels_consumed(book, close_side, filled),
        reference_mark=mark,
        top_of_book_price=top_of_book,
        executable_price=executable_price,
        requested_quantity=fill.requested_quantity,
        filled_quantity=filled,
        unfilled_quantity=fill.unfilled_quantity,
        complete=fill.unfilled_quantity <= 1e-9,
        taker_fee_rate=taker_fee_rate,
        latency_adverse_move_bps=latency_adverse_move_bps,
        book_impact_bps=book_impact_bps,
        slippage_bps=fill.slippage_bps,
        fee_quote=fill.fee_quote,
        gross_pnl_quote=gross_pnl,
        net_pnl_quote=net_pnl,
        incremental_gross_pnl_quote=incremental_gross_pnl,
        incremental_net_pnl_quote=incremental_net_pnl,
        risk_cash_basis=risk_cash_basis,
        net_r=net_r,
        incremental_net_r=incremental_net_r,
        mark_only_net_r=mark_only_net_r,
        execution_cost_r=execution_cost_r,
        drift_r=drift_r,
        cost_r=cost_r,
    )


__all__ = [
    "DISPOSITION_FLATTENED",
    "DISPOSITION_OBSERVED",
    "FILL_MODEL",
    "KillFlattenEstimate",
    "estimate_kill_flatten",
]
