"""Bounded MODEL cost measurement, independent of the selected execution style.

Actual received public books/tape feed X6/X7; this module has no IO, order,
position, return or edge-calibration capability. Full maker fill does not finish
measurement: worst-adverse markout uses the original inclusive deadline.
``as_of`` is the caller's assertion of complete tape coverage, not wall-clock now.
The caller must establish initial coverage and preserve raw evidence/visibility;
X7 checks subsequent aggregate continuity. No synthetic tape or historical book
interpolation is permitted. Residual completion uses the first supplied actual
book at/after deadline; its real timestamp includes operational delay.

Consumer census contract: retain spec context_key, model_version, MODEL
provenance, decision book, original horizon, rates, quantities, coverage_as_of,
completion_book.as_of and closed/unevaluable reasons. Only comparable contexts
may feed cost statistics; this does not establish outcome or alpha evidence.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields, replace
from datetime import datetime
from typing import Mapping

from auto_trade.execution.queue_model import (
    PassiveTapeState, advance_passive_fill, open_passive_state,
)
from auto_trade.execution.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill
from auto_trade.execution_costs import PassiveEntrySample
from auto_trade.market_data.models import PublicAggregateTrade
from auto_trade.strategies.models import Side


PASSIVE_MEASUREMENT_MODEL_VERSION = "paper_queue_model_v2"
_LEGACY_MODEL_VERSION = "paper_queue_model_v1"
PASSIVE_MEASUREMENT_PROVENANCE = "MODEL"


def _number(value: object, name: str, *, positive: bool = False) -> None:
    try:
        valid = (
            not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and (value > 0 if positive else value >= 0)
        )
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"{name} must be a finite {'positive' if positive else 'non-negative'} number")


def _aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _book(book: ShadowBook) -> None:
    if not isinstance(book, ShadowBook):
        raise ValueError("book must be a ShadowBook")
    _aware(book.as_of, "book.as_of")
    _text(book.source_frame_id, "source_frame_id")
    for level in book.bids + book.asks:
        if not isinstance(level, ShadowLevel):
            raise ValueError("book levels must be ShadowLevel values")
        _number(level.price, "book price", positive=True)
        _number(level.quantity, "book quantity", positive=True)


def _book_dict(book: ShadowBook) -> dict[str, object]:
    return {
        "bids": [{"price": p.price, "quantity": p.quantity} for p in book.bids],
        "asks": [{"price": p.price, "quantity": p.quantity} for p in book.asks],
        "source_frame_id": book.source_frame_id, "as_of": book.as_of.isoformat(),
    }


def _book_from_dict(payload: Mapping[str, object]) -> ShadowBook:
    values = dict(payload)
    values["as_of"] = datetime.fromisoformat(values["as_of"])
    for name in ("bids", "asks"):
        values[name] = tuple(ShadowLevel(**level) for level in values[name])
    return ShadowBook(**values)


def _payload(payload: Mapping[str, object], cls: type) -> dict[str, object]:
    if not isinstance(payload, Mapping):
        raise ValueError("measurement payload must be a mapping")
    values = dict(payload)
    if values.pop("provenance", None) != PASSIVE_MEASUREMENT_PROVENANCE:
        raise ValueError("measurement provenance must be MODEL")
    if set(values) != {f.name for f in fields(cls)}:
        raise ValueError("measurement payload fields do not match the model contract")
    return values


@dataclass(frozen=True)
class PassiveMeasurementSpec:
    """Immutable MODEL conditioning contract; observation_id is the root identity.

    context_key is an opaque caller-defined string (e.g. canonical policy/context
    digest), never a mutable mapping. No selected-style field: both styles share
    the same candidate measurement. Changing the model requires a new version.
    """

    observation_id: str
    symbol: str
    side: Side
    requested_quantity: float
    limit_price: float
    accepted_at: datetime
    deadline: datetime
    decision_book: ShadowBook
    context_key: str
    taker_fee_rate: float
    maker_fee_rate: float
    latency_adverse_move_bps: float
    cancellation_credit_ratio: float = 0.0
    model_version: str = PASSIVE_MEASUREMENT_MODEL_VERSION

    def __post_init__(self) -> None:
        for name in ("observation_id", "symbol", "context_key"):
            _text(getattr(self, name), name)
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if not isinstance(self.side, Side):
            raise ValueError("side must be LONG or SHORT")
        for name in ("requested_quantity", "limit_price"):
            _number(getattr(self, name), name, positive=True)
        for name in ("accepted_at", "deadline"):
            _aware(getattr(self, name), name)
        if self.deadline <= self.accepted_at:
            raise ValueError("deadline must follow accepted_at")
        _book(self.decision_book)
        if self.decision_book.as_of > self.accepted_at:
            raise ValueError("decision book cannot follow accepted_at (lookahead)")
        for name in ("taker_fee_rate", "maker_fee_rate", "cancellation_credit_ratio"):
            _number(getattr(self, name), name)
            if getattr(self, name) >= 1:
                raise ValueError(f"{name} must be in [0, 1)")
        _number(self.latency_adverse_move_bps, "latency_adverse_move_bps")
        if self.side is Side.SHORT and self.latency_adverse_move_bps >= 10_000:
            raise ValueError("latency adverse move produces a non-positive price")
        if self.model_version not in (PASSIVE_MEASUREMENT_MODEL_VERSION, _LEGACY_MODEL_VERSION):
            raise ValueError("unsupported measurement model_version")

    @property
    def provenance(self) -> str:
        return PASSIVE_MEASUREMENT_PROVENANCE

    @property
    def decision_mid_price(self) -> float:
        return self.decision_book.bids[0].price / 2 + self.decision_book.asks[0].price / 2

    def to_dict(self) -> dict[str, object]:
        values = {f.name: getattr(self, f.name) for f in fields(self)}
        values.update(
            provenance=self.provenance, side=self.side.value,
            accepted_at=self.accepted_at.isoformat(), deadline=self.deadline.isoformat(),
            decision_book=_book_dict(self.decision_book),
        )
        return values

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> PassiveMeasurementSpec:
        values = _payload(payload, cls)
        values["side"] = Side(values["side"])
        for name in ("accepted_at", "deadline"):
            values[name] = datetime.fromisoformat(values[name])
        values["decision_book"] = _book_from_dict(values["decision_book"])
        return cls(**values)


@dataclass(frozen=True)
class PassiveMeasurementExpectation:
    """An approved candidate independent of successful measurement delivery.

    Legacy order facts can prove identity without preserving the original spec.
    That absence must never be repaired with a newly observed book or deadline.
    """

    observation_id: str
    spec: PassiveMeasurementSpec | None
    symbol: str | None = None
    side: Side | None = None
    requested_quantity: float | None = None


@dataclass(frozen=True)
class PassiveMeasurementState:
    """Replayable MODEL state; coverage completion is separate from X7 fill completion.

    closed_reason is horizon_complete or unevaluable. Missing completion depth is
    terminal and explicit; a missing completion *book* leaves the state open for
    its first actual receipt. The immutable spec freezes the initial benchmark.
    """

    spec: PassiveMeasurementSpec
    tape_state: PassiveTapeState
    coverage_as_of: datetime
    initial_taker_price: float | None
    completion_book: ShadowBook | None = None
    fallback_taker_price: float | None = None
    closed: bool = False
    closed_reason: str | None = None
    unevaluable_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.spec, PassiveMeasurementSpec):
            raise ValueError("spec must be PassiveMeasurementSpec")
        if not isinstance(self.tape_state, PassiveTapeState):
            raise ValueError("tape_state must be PassiveTapeState")
        _aware(self.coverage_as_of, "coverage_as_of")
        if self.coverage_as_of < self.spec.accepted_at:
            raise ValueError("coverage_as_of predates accepted_at")
        tape = self.tape_state
        _number(tape.filled_quantity, "filled_quantity")
        _number(tape.effective_queue_remaining, "effective_queue_remaining")
        if tape.filled_quantity > self.spec.requested_quantity:
            raise ValueError("filled_quantity exceeds requested_quantity")
        if (tape.last_aggregate_id is None) != (tape.last_event_time is None):
            raise ValueError("tape cursor id/time must both be present or absent")
        if tape.filled_quantity > 0 and tape.last_aggregate_id is None:
            raise ValueError("filled tape requires an aggregate cursor")
        if tape.last_aggregate_id is not None:
            if isinstance(tape.last_aggregate_id, bool) or not isinstance(tape.last_aggregate_id, int) or tape.last_aggregate_id < 0:
                raise ValueError("invalid last_aggregate_id")
            _aware(tape.last_event_time, "last_event_time")
            if not self.spec.accepted_at <= tape.last_event_time <= self.coverage_as_of:
                raise ValueError("tape time outside coverage")
        if tape.worst_markout_bps is not None:
            if isinstance(tape.worst_markout_bps, bool) or not isinstance(tape.worst_markout_bps, (int, float)):
                raise ValueError("worst_markout_bps must be a finite number")
            _number(abs(tape.worst_markout_bps), "worst_markout_bps")
        for name in ("initial_taker_price", "fallback_taker_price"):
            if getattr(self, name) is not None:
                _number(getattr(self, name), name, positive=True)
        if self.completion_book is not None:
            _book(self.completion_book)
            if self.completion_book.as_of < self.spec.deadline or self.coverage_as_of < self.spec.deadline:
                raise ValueError("completion book requires the original horizon to be covered")
        if not isinstance(self.closed, bool):
            raise ValueError("closed must be bool")
        if self.closed != (self.closed_reason is not None):
            raise ValueError("closed and closed_reason disagree")
        if self.closed_reason not in (None, "horizon_complete", "unevaluable"):
            raise ValueError("unsupported closed_reason")
        if self.closed_reason == "horizon_complete":
            if self.coverage_as_of < self.spec.deadline or self.unevaluable_reason is not None:
                raise ValueError("measurement horizon is not complete")
            if self.initial_taker_price is None:
                raise ValueError("completed measurement lacks initial benchmark")
            if tape.filled_quantity > 0 and tape.worst_markout_bps is None:
                raise ValueError("completed measurement lacks markout")
            if tape.filled_quantity < self.spec.requested_quantity and (
                self.completion_book is None or self.fallback_taker_price is None
            ):
                raise ValueError("completed measurement lacks residual benchmark")
        if self.closed_reason == "unevaluable" and not self.unevaluable_reason:
            raise ValueError("unevaluable measurement requires a reason")

    @property
    def provenance(self) -> str:
        return PASSIVE_MEASUREMENT_PROVENANCE

    def to_dict(self) -> dict[str, object]:
        values = {f.name: getattr(self, f.name) for f in fields(self)}
        tape = {f.name: getattr(self.tape_state, f.name) for f in fields(self.tape_state)}
        if tape["last_event_time"] is not None:
            tape["last_event_time"] = tape["last_event_time"].isoformat()
        values.update(
            provenance=self.provenance, spec=self.spec.to_dict(), tape_state=tape,
            coverage_as_of=self.coverage_as_of.isoformat(),
            completion_book=None if self.completion_book is None else _book_dict(self.completion_book),
        )
        return values

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> PassiveMeasurementState:
        values = _payload(payload, cls)
        values["spec"] = PassiveMeasurementSpec.from_dict(values["spec"])
        values["coverage_as_of"] = datetime.fromisoformat(values["coverage_as_of"])
        tape = dict(values["tape_state"])
        if tape["last_event_time"] is not None:
            tape["last_event_time"] = datetime.fromisoformat(tape["last_event_time"])
        values["tape_state"] = PassiveTapeState(**tape)
        if values["completion_book"] is not None:
            values["completion_book"] = _book_from_dict(values["completion_book"])
        state = cls(**values)
        # A stored positive number alone is not the benchmark contract. Reuse
        # the retained actual inputs to reject partial/tampered price restores.
        spec = state.spec
        if state.initial_taker_price != _taker_price(spec, spec.decision_book, spec.requested_quantity):
            raise ValueError("initial benchmark disagrees with retained decision book")
        residual = spec.requested_quantity - state.tape_state.filled_quantity
        expected = None
        if residual > 0 and state.completion_book is not None:
            expected = _taker_price(spec, state.completion_book, residual)
        if state.fallback_taker_price != expected:
            raise ValueError("fallback benchmark disagrees with retained completion book")
        return state


def _taker_price(spec: PassiveMeasurementSpec, book: ShadowBook, quantity: float) -> float | None:
    levels = book.asks if spec.side is Side.LONG else book.bids
    # X6 has an absolute 1e-15 stop tolerance: independently prove full depth so
    # that dust/tiny requests cannot turn a partial visible book into a full one.
    try:
        depth = math.fsum(level.quantity for level in levels)
    except OverflowError:
        return None
    if depth < quantity:
        return None
    fill = simulate_aggressive_fill(
        side=spec.side, requested_quantity=quantity, reference_price=spec.decision_mid_price,
        book=book, accepted_at=book.as_of, taker_fee_rate=spec.taker_fee_rate,
        latency_adverse_move_bps=spec.latency_adverse_move_bps,
    )
    if fill.filled_quantity < quantity or fill.unfilled_quantity > 0:
        return None
    if not all(math.isfinite(v) for v in (fill.average_fill_price, fill.fee_quote, fill.filled_notional)):
        return None
    return fill.average_fill_price


def start_passive_measurement(spec: PassiveMeasurementSpec) -> PassiveMeasurementState:
    """Freeze initial full-quantity X6 benchmark and initialize the existing X7 queue."""
    if not isinstance(spec, PassiveMeasurementSpec):
        raise ValueError("spec must be PassiveMeasurementSpec")
    tape = open_passive_state(
        side=spec.side, limit_price=spec.limit_price, book=spec.decision_book,
        cancellation_credit_ratio=spec.cancellation_credit_ratio,
    )
    price = _taker_price(spec, spec.decision_book, spec.requested_quantity)
    return PassiveMeasurementState(
        spec=spec, tape_state=tape, coverage_as_of=spec.accepted_at,
        initial_taker_price=price, closed=price is None,
        closed_reason="unevaluable" if price is None else None,
        unevaluable_reason="initial_taker_unmeasured" if price is None else None,
    )


def advance_passive_measurement(
    state: PassiveMeasurementState,
    aggregates: tuple[PublicAggregateTrade, ...],
    as_of: datetime,
    completion_book: ShadowBook | None = None,
    *,
    coverage_complete: bool = True,
    evaluation_as_of: datetime | None = None,
) -> PassiveMeasurementState:
    """Advance complete tape coverage; close only after the fixed measurement horizon.

    Invalid/gapped/future inputs raise ValueError without changing the old state.
    ``coverage_complete=False`` keeps the horizon open for a full-page tail at
    the inclusive deadline; a timestamp alone does not prove all equal-time rows
    have arrived. Stores may stage the first completion book while draining that
    backlog and supply it once the original horizon is completely covered. Its
    later receipt is an independent clock, never evidence of additional tape coverage.
    ``evaluation_as_of`` is the actual knowledge/receipt cutoff (default as_of).
    It must be at/after coherent coverage and bounds aggregate.available_at;
    honest late receipt must not be mistaken for future event data. The store
    retains this clock and completeness flag with raw revision evidence.
    Empty complete polls assert coverage too. A closed state accepts empty repeat polls
    unchanged, but refuses new evidence instead of silently discarding it.
    """
    if not isinstance(state, PassiveMeasurementState):
        raise ValueError("state must be PassiveMeasurementState")
    _aware(as_of, "as_of")
    if not isinstance(coverage_complete, bool):
        raise ValueError("coverage_complete must be bool")
    if as_of < state.coverage_as_of:
        raise ValueError("as_of cannot regress coverage")
    evaluation_as_of = as_of if evaluation_as_of is None else evaluation_as_of
    _aware(evaluation_as_of, "evaluation_as_of")
    if evaluation_as_of < as_of:
        raise ValueError("evaluation_as_of cannot precede coherent as_of")
    spec = state.spec
    if completion_book is not None:
        _book(completion_book)
        if as_of < spec.deadline or not coverage_complete:
            raise ValueError("completion book must be staged until horizon coverage is complete")
        if not spec.deadline <= completion_book.as_of <= evaluation_as_of:
            raise ValueError("completion book must be at/after deadline and no later than evaluation_as_of")
    aggregates = tuple(aggregates)
    if state.closed:
        if aggregates or (completion_book is not None and completion_book != state.completion_book):
            raise ValueError("closed measurement cannot accept new evidence")
        return state
    for aggregate in aggregates:
        if not isinstance(aggregate, PublicAggregateTrade):
            raise ValueError("aggregates must contain PublicAggregateTrade values")
        _number(aggregate.price, "aggregate price", positive=True)
        _number(aggregate.quantity, "aggregate quantity", positive=True)
        if aggregate.available_at is not None and aggregate.available_at > evaluation_as_of:
            raise ValueError("aggregate available_at cannot follow evaluation_as_of (lookahead)")
    tape = state.tape_state
    unsupported_quantity = False
    # X7 rounds near-full quantities up. Preserve its model, but do not present
    # invented dust as a measured full fill. Per-row conservation catches the
    # snap identically across all caller page partitions, including later rows.
    for batch in ((aggregate,) for aggregate in aggregates) if aggregates else ((),):
        # Frozen v1 measurements keep their original q-only arithmetic, including
        # pending observations completed after an upgrade. New cohorts use v2 only.
        if spec.model_version == _LEGACY_MODEL_VERSION:
            batch = tuple(replace(item, normal_quantity=None) for item in batch)
        advanced = advance_passive_fill(
            symbol=spec.symbol, side=spec.side, requested_quantity=spec.requested_quantity,
            limit_price=spec.limit_price, state=tape, aggregates=batch,
            accepted_at=spec.accepted_at, deadline=spec.deadline, as_of=as_of,
        )
        if batch:
            available = max(0.0, batch[0].queue_quantity - tape.effective_queue_remaining)
            upper = min(spec.requested_quantity, tape.filled_quantity + available)
            unsupported_quantity |= advanced.state.filled_quantity > upper
        tape = advanced.state
    next_state = replace(state, tape_state=tape, coverage_as_of=as_of)
    if unsupported_quantity:
        return replace(next_state, closed=True, closed_reason="unevaluable",
                       unevaluable_reason="passive_quantity_unmeasured")
    if as_of < spec.deadline or not coverage_complete:
        return next_state
    residual = spec.requested_quantity - tape.filled_quantity
    if residual > 0 and completion_book is None:
        return replace(next_state, unevaluable_reason="completion_book_missing")
    fallback = None if residual == 0 else _taker_price(spec, completion_book, residual)
    reason = "residual_taker_unmeasured" if residual > 0 and fallback is None else None
    return replace(
        next_state, completion_book=completion_book, fallback_taker_price=fallback,
        closed=True, closed_reason="unevaluable" if reason else "horizon_complete",
        unevaluable_reason=reason,
    )


def passive_measurement_sample(state: PassiveMeasurementState) -> PassiveEntrySample | None:
    """Return a normalized MODEL cost sample only after complete, evaluable coverage."""
    if state.closed_reason != "horizon_complete":
        return None
    spec = state.spec
    return PassiveEntrySample(
        client_order_id=spec.observation_id, side=spec.side,
        requested_quantity=spec.requested_quantity, filled_quantity=state.tape_state.filled_quantity,
        limit_price=spec.limit_price, worst_markout_bps=state.tape_state.worst_markout_bps,
        fallback_taker_price=state.fallback_taker_price,
        decision_mid_price=spec.decision_mid_price, initial_taker_price=state.initial_taker_price,
        taker_fee_rate=spec.taker_fee_rate,
    )


__all__ = [
    "PASSIVE_MEASUREMENT_MODEL_VERSION", "PASSIVE_MEASUREMENT_PROVENANCE",
    "PassiveMeasurementExpectation", "PassiveMeasurementSpec", "PassiveMeasurementState", "start_passive_measurement",
    "advance_passive_measurement", "passive_measurement_sample",
]
