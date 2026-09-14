"""M9-c decision attribution + deterministic replay (offline learning core).

This module JOINS what 08 manage *decided* each tick (the durable M9-a
:class:`~auto_trade.position.journal.ManageDecisionRecord` stream, per position) with what the
LIVE-PAPER account actually *realized* (the effect store's
:class:`~auto_trade.storage.effect_store.ShadowFillRecord` fills, per position) — keyed on
``position_id`` — into ONE per-position attribution record. It is the 09 evidence producer for
elected/suppressed distribution, realized R, costs, post-exit markout, and exit-regret; the Stage 4
profit gate and the (out-of-scope here) cell-local early-cut arming read from it.

Discipline (mirrors ``manage.journal`` purity):

* **Pure, no I/O.** The durable reads (``SqliteDecisionJournal.records_for_position`` /
  ``SqliteEffectStore.read_shadow_fills``) happen in the caller; every function here takes
  already-read records + fills and derives scalars — nothing recomputes a level or opens a store.
* **Lookahead RED LINE.** Markout deliberately uses candles AFTER the exit — that is a *post-hoc*
  attribution measurement, never fed back into any decision. The guard is structural: (1) this
  module is imported by NO decision/entry path (arch test), (2) :func:`compute_markout` accepts only
  candles strictly after the close instant (``close_time > closed_at``), (3) the attribution record
  is a separate object from the point-in-time decision journal. So a markout number can never leak
  into a record the decision consumed.
* **Net-R SSOT (no dualization).** The realized position net-R here is the SAME formula the
  calibration store applies (``learn/calibration.py`` ``refresh_from_shadow_fills``): realized P&L
  summed over the exit fills, divided by the SUM of those exits' immutable ``initial_risk_cash`` —
  NOT the sum of per-fill ``net_r`` (which would double-count a multi-fill close, each fill dividing
  by only its own risk slice). ``tests/auto_trade/research/learn/test_attribution.py`` locks byte-parity with
  the calibration store on shared fills so the two never drift (a future refactor may hoist the
  shared helper; the parity test is the drift-lock until then — §3-J latent coupling made explicit).
"""

from __future__ import annotations

import math
import json
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Mapping, Optional, Sequence, Tuple

from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord, CashPathRead, cash_path_digest
from auto_trade.execution.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill
from auto_trade.position.disqualifiers import unevaluable_disqualifier_labels
from auto_trade.position.journal import (
    DecisionContextSnapshotV1,
    ManageDecisionRecord,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side

if TYPE_CHECKING:  # annotation-only (ruff F821 sweep 2026-09-05)
    from auto_trade.research.learn.semantic_replay import SemanticReplayResult


# The favorable post-exit excursion (in R) a closed position's price must exceed for the exit to be
# judged regretful. This is an ARITHMETIC dial, NOT a literature prior: it is the noise margin above
# which "the price kept going our way after we left" counts as a real missed move rather than drift.
# Its calibration is a 09-IC forward-tuning target (like the trail/early-cut dials), not a fixed
# constant of the domain. The default is a conservative quarter-R; nothing downstream hardcodes it.
DEFAULT_REGRET_THRESHOLD_R = 0.25

# Default number of post-exit OBSERVED MARKS to trace for markout when the caller does not specify.
#
# 2026-07-22 (대표님: "팔고나서 몇분 찔금 관찰하고 복기하는게 매매 복기냐"). These are marks, not
# real candles — ``exit_review.marks_to_post_exit_candles`` wraps each observed mark as a degenerate
# one-microsecond bar. At the observe cadence 6 marks is on the order of MINUTES, so a swing position
# was being graded on a few minutes of tape while its own thesis played out over hours. That is not a
# review, it is a coin flip with a label. The horizon is widened to cover a materially longer window,
# and ``Markout.span_seconds`` now records what the window ACTUALLY covered so a short read can never
# again masquerade as a settled verdict.
#
# This remains a count rather than a duration because the reviewer's maturity gate is written in
# marks; the honest duration is reported alongside. A style-aware horizon (swing far longer than day)
# is the next step and needs ``trade_style`` plumbed into the review lane — not available here yet.
DEFAULT_MARKOUT_HORIZON_BARS = 240

_EXIT_ACTIONS = (OrderAction.REDUCE, OrderAction.PROTECT)
_ENTRY_ACTIONS = (OrderAction.ENTRY, OrderAction.ADD)

# The SINGLE quantity-closure reconciliation tolerance shared by this attribution join and the
# calibration store (learn/calibration.py::refresh_from_shadow_fills). Hoisted here (the module the
# docstring's §3-J note anticipated) so a boundary residual can never make one plane treat a position
# as closed while the other rejects it — previously 1e-9 ``isclose`` here vs an additive ±1e-12 in
# calibration, which disagreed on residuals in that gap.
QUANTITY_RECONCILE_TOLERANCE = 1e-9


def quantity_reconciles(exit_quantity: float, entry_quantity: float) -> bool:
    """True when total exit quantity reconciles to total entry quantity within the shared closure
    tolerance. Symmetric: rejects both under-exit and over-exit (an over-exit is an inconsistent
    lifecycle that must never bias statistics on either plane)."""
    return math.isclose(
        exit_quantity,
        entry_quantity,
        rel_tol=QUANTITY_RECONCILE_TOLERANCE,
        abs_tol=QUANTITY_RECONCILE_TOLERANCE,
    )

# Documentation type aliases making the TWO R units explicit (Stage-4 confusion guard). Both are the
# same runtime type (``float``); the names disambiguate WHICH risk denominator an R is measured
# against — mixing them is a real attribution error, so every R-valued field/param below is annotated
# with the intended unit.
#   * BlendedR — the 09 LEARNING unit: realized P&L / SUM(entry+add ``initial_risk_cash``). What an
#     ADD blends across all funded legs (the calibration/attribution net-R).
#   * EntryR — the DECISION-time unit: excursion / the ORIGINAL entry's per-unit risk. The manage
#     ``favorable_r`` / ``max_favorable_r`` the M9-a record carries stay in THIS unit even after an
#     ADD. Do NOT compare an EntryR to a BlendedR directly.
BlendedR = float
EntryR = float


@dataclass(frozen=True)
class CashCapture:
    """Versioned evidence for terminal net cash / peak liquidatable net cash.

    The current fill reader proves terminal economics only. Neither decision EntryR extrema nor
    post-exit marks carry the held quantity, executable depth and settled/accrued costs at each
    in-trade instant. Consequently this producer cannot claim an available path ratio, even without
    ADD. Terminal cash remains useful evidence; it must not stand in for an unobserved path maximum.
    """

    reason: str
    terminal_net_pnl: Optional[float] = None
    coverage: str = "unavailable"
    metric_version: str = "cash_capture.v1"
    basis: str = "position_lifecycle_net_cash_quote"
    status: str = "unavailable"
    ratio: Optional[float] = None
    peak_net_pnl: Optional[float] = None
    path_basis: Optional[str] = None
    knowledge_basis: Optional[str] = None
    sample_count: Optional[int] = None
    expected_sample_count: Optional[int] = None
    max_gap_seconds: Optional[float] = None
    source_digest: Optional[str] = None
    quote_asset: Optional[str] = None


CASH_CAPTURE_KEYS = tuple("capture_" + name for name in (
    "metric_version", "status", "basis", "coverage", "reason", "terminal_net_pnl", "ratio",
    "peak_net_pnl", "path_basis", "knowledge_basis", "sample_count", "expected_sample_count",
    "max_gap_seconds", "source_digest", "quote_asset",
))

CASH_CAPTURE_V2_REASONS = frozenset({
    "reconciled_sample_grid", "nonpositive_cash_peak", "cash_path_gap",
    "sampling_policy_mismatch", "cash_path_source_invalid", "cash_path_economics_mismatch",
    "book_depth_incomplete", "book_cross_vintage", "book_future", "book_unavailable",
    "economic_vintage_unavailable", "position_not_open", "quote_currency_unavailable",
    "liquidatable_cash_path_not_recorded", "position_not_closed", "fill_identity_invalid",
    "fill_quantity_invalid", "funding_incomplete", "terminal_cash_missing",
    "terminal_cash_does_not_reconcile",
})


def cash_capture_payload(capture: CashCapture) -> dict:
    return {key: getattr(capture, key.removeprefix("capture_")) for key in CASH_CAPTURE_KEYS}


def validate_cash_capture_v2(payload: Mapping) -> None:
    """Strict numeric eligibility shared by review storage and read-only consumers."""
    if (
        payload.get("capture_metric_version") != "cash_capture.v2"
        or payload.get("capture_basis") != "position_lifecycle_net_cash_quote"
        or payload.get("capture_path_basis") != "observed_book_taker_samples"
        or payload.get("capture_knowledge_basis") != "reconciled_as_of"
        or payload.get("capture_status") not in {"available", "unavailable"}
        or payload.get("capture_coverage") not in {
            "sample_grid_complete", "sampled_incomplete", "terminal_only", "unavailable",
        }
        or payload.get("capture_reason") not in CASH_CAPTURE_V2_REASONS
        or not isinstance(payload.get("capture_source_digest"), str)
        or len(payload["capture_source_digest"]) != 64
        or any(c not in "0123456789abcdef" for c in payload["capture_source_digest"])
    ):
        raise ValueError("invalid cash_capture.v2 evidence contract")
    for key in ("capture_sample_count", "capture_expected_sample_count"):
        value = payload.get(key)
        if type(value) is not int or value < 0:
            raise ValueError("cash sample counts must be nonnegative integers")
    for key in ("capture_terminal_net_pnl", "capture_peak_net_pnl", "capture_max_gap_seconds"):
        value = payload.get(key)
        if value is not None and not _finite(value):
            raise ValueError("cash values must be finite, never bool")
    gap = payload.get("capture_max_gap_seconds")
    if gap is not None and gap < 0:
        raise ValueError("negative cash sampling gap")
    ratio = payload.get("capture_ratio")
    if payload["capture_status"] == "available":
        terminal, peak = payload.get("capture_terminal_net_pnl"), payload.get("capture_peak_net_pnl")
        if (
            payload["capture_coverage"] != "sample_grid_complete"
            or payload["capture_reason"] != "reconciled_sample_grid"
            or not _finite(terminal) or not _finite(peak) or peak <= 0 or peak < terminal
            or not _finite(ratio) or not math.isclose(ratio, terminal / peak, rel_tol=1e-12, abs_tol=1e-12)
            or payload["capture_sample_count"] < 1
            or payload["capture_expected_sample_count"] < 1
            or payload["capture_sample_count"] < payload["capture_expected_sample_count"]
            or gap is None
            or payload.get("capture_quote_asset") not in {"USDT", "USDC"}
        ):
            raise ValueError("cash_capture.v2 ratio lacks comparable sampled cash")
    elif ratio is not None:
        raise ValueError("unavailable cash capture requires null ratio")
    elif (payload["capture_reason"] == "reconciled_sample_grid"
          or (payload["capture_coverage"] == "sample_grid_complete"
              and payload["capture_reason"] != "nonpositive_cash_peak")):
        raise ValueError("unavailable capture contradicts its coverage/reason")
    if payload["capture_coverage"] == "terminal_only" and (
        payload["capture_reason"] != "liquidatable_cash_path_not_recorded"
        or not _finite(payload.get("capture_terminal_net_pnl"))
        or payload.get("capture_peak_net_pnl") is not None
        or payload["capture_sample_count"] != 0
        or payload["capture_expected_sample_count"] != 0
    ):
        raise ValueError("terminal-only capture cannot attest book samples")


def derive_cash_path_capture(fills: Sequence[ShadowFillRecord], path: CashPathRead) -> CashCapture:
    """Reconcile saved book samples with lifecycle cash, as revised at the caller's cutoff.

    A complete UTC sampling grid is NOT a continuous-market maximum. Terminal cash belongs
    to the peak set but cannot, by itself, establish path coverage.
    Metric availability requires both a valid sample in every UTC slot and consistency
    of every saved attempt; this is a metric definition, not a trading gate.
    """
    terminal = derive_cash_capture(fills)
    # Currency comes from the saved execution-order facts, not a parsed position identifier.
    currencies = {
        (o.get("symbol"), o.get("quote_asset")) for o in path.observations
        if fills and o.get("position_id") == fills[0].position_id
    }
    quote_asset = None
    if len(currencies) == 1:
        symbol, quote = next(iter(currencies))
        if isinstance(symbol, str) and quote in {"USDT", "USDC"} and symbol.endswith(quote):
            quote_asset = quote
    source_digest = cash_path_digest({
        "fills": [[f.event_id, f.economics_digest, f.quantity, f.price, f.fee_quote,
                   f.net_pnl, f.allocated_funding_quote, f.funding_complete] for f in fills],
        "observations": [o["payload_digest"] for o in path.observations],
        "settlements": list(path.settlements), "schedule": path.funding_schedule,
    })
    result = replace(
        terminal, metric_version="cash_capture.v2", path_basis="observed_book_taker_samples",
        knowledge_basis="reconciled_as_of", source_digest=source_digest,
        sample_count=0, expected_sample_count=0,
        quote_asset=quote_asset,
    )
    if terminal.terminal_net_pnl is None:
        return result
    if not path.observations:
        return result
    if quote_asset is None:
        return replace(result, coverage="unavailable", reason="quote_currency_unavailable")
    if len({o["observation_id"] for o in path.observations}) != len(path.observations):
        return replace(result, coverage="unavailable", reason="cash_path_source_invalid")
    opened = min(f.observed_at for f in fills if f.action in _ENTRY_ACTIONS)
    closed = max(f.observed_at for f in fills if f.action in _EXIT_ACTIONS)
    observations = [o for o in path.observations
                    if opened <= datetime.fromisoformat(o["attempted_at"]) < closed]
    if not observations:
        return result
    intervals = {o["sampling_interval_seconds"] for o in observations}
    if len(intervals) != 1:
        return replace(result, coverage="sampled_incomplete", reason="sampling_policy_mismatch")
    interval = intervals.pop()
    if not _finite(interval) or interval <= 0:
        return replace(result, coverage="unavailable", reason="cash_path_source_invalid")
    first_slot = math.floor(opened.timestamp() / interval)
    last_slot = math.ceil(closed.timestamp() / interval) - 1
    # Every slot intersecting [open, close) needs a book. Terminal is an additional cash endpoint.
    expected = last_slot - first_slot + 1
    samples = []
    covered_slots = set()
    failure = None
    side = next(f.side for f in fills if f.action in _ENTRY_ACTIONS)
    sign = 1 if side.value == "long" else -1
    funding = {int(s["settlement_grid"]): s for s in path.settlements}
    schedule = path.funding_schedule
    expected_funding = set() if schedule is None else set(json.loads(schedule["expected_grids_json"]))
    if (schedule is None or schedule["complete"] != 1
            or datetime.fromisoformat(schedule["checked_through"]) < closed
            or datetime.fromisoformat(schedule["opened_at"]) > opened):
        failure = "funding_incomplete"
    for observation in observations:
        slot = math.floor(datetime.fromisoformat(observation["attempted_at"]).timestamp() / interval)
        if observation["status"] != "recorded":
            failure = failure or observation["reason"]
            continue
        try:
            raw = observation["book"]
            if (observation.get("position_id") != fills[0].position_id
                    or observation.get("position_side") != side.value
                    or observation.get("quote_asset") != quote_asset):
                failure = failure or "cash_path_economics_mismatch"
                continue
            at = datetime.fromisoformat(raw["as_of"])
            if (at < datetime.fromisoformat(observation["last_effect_at"])
                    or math.floor(at.timestamp() / interval) != slot):
                failure = failure or "book_cross_vintage"
                continue
            prefix = sorted((f for f in fills if f.observed_at <= at),
                            key=lambda f: (f.observed_at, f.event_id))
            refs = [[f.event_id, f.action.value, f.quantity, f.price, f.fee_quote,
                     f.observed_at.isoformat()] for f in prefix]
            if refs != observation["fill_refs"]:
                failure = failure or "cash_path_economics_mismatch"
                continue
            q = math.fsum(f.quantity if f.action in _ENTRY_ACTIONS else -f.quantity for f in prefix)
            if q <= 0 or not quantity_reconciles(q, observation["open_quantity"]):
                failure = failure or "cash_path_economics_mismatch"
                continue
            grids = {g for g in expected_funding if opened.timestamp() <= g <= at.timestamp()}
            if schedule is None or not grids <= funding.keys():
                failure = failure or "funding_incomplete"
                continue
            book = ShadowBook(
                bids=tuple(ShadowLevel(*level) for level in raw["bids"]),
                asks=tuple(ShadowLevel(*level) for level in raw["asks"]),
                source_frame_id=raw["source_frame_id"], as_of=at,
            )
            if book.content_digest != raw["digest"]:
                failure = failure or "cash_path_source_invalid"
                continue
            close_side = Side.SHORT if sign == 1 else Side.LONG
            liquidation = simulate_aggressive_fill(
                side=close_side, requested_quantity=q,
                reference_price=(book.bids[0].price + book.asks[0].price) / 2,
                book=book, accepted_at=at, taker_fee_rate=observation["taker_fee_rate"],
                latency_adverse_move_bps=observation["latency_adverse_move_bps"],
            )
            if not quantity_reconciles(liquidation.filled_quantity, q):
                failure = failure or "book_depth_incomplete"
                continue
            cash = math.fsum(
                [-sign * (f.quantity if f.action in _ENTRY_ACTIONS else -f.quantity) * f.price
                 - f.fee_quote for f in prefix]
                + [float(funding[g]["funding_amount"]) for g in grids]
                + [sign * liquidation.filled_notional, -liquidation.fee_quote]
            )
            if not _finite(cash):
                raise ValueError("nonfinite liquidation cash")
            samples.append((at, cash))
            covered_slots.add(slot)
        except (ValueError, TypeError, KeyError, OverflowError):
            failure = failure or "cash_path_source_invalid"
    # Preserve backdated-close reversal: retained post-close settlements do NOT enter cash.
    terminal_grids = {g for g in expected_funding if opened.timestamp() <= g <= closed.timestamp()}
    if not terminal_grids <= funding.keys():
        failure = "funding_incomplete"
    else:
        terminal_cash = math.fsum(
            [-sign * (f.quantity if f.action in _ENTRY_ACTIONS else -f.quantity) * f.price
             - f.fee_quote for f in fills]
            + [float(funding[g]["funding_amount"]) for g in terminal_grids]
        )
        if not math.isclose(terminal_cash, terminal.terminal_net_pnl, rel_tol=1e-9, abs_tol=1e-9):
            failure = "terminal_cash_does_not_reconcile"
    times = [opened] + sorted(at for at, _ in samples) + [closed]
    peak = max([terminal.terminal_net_pnl] + [cash for _, cash in samples])
    result = replace(result, peak_net_pnl=peak, sample_count=len(samples),
                     expected_sample_count=expected,
                     max_gap_seconds=max((b - a).total_seconds() for a, b in zip(times, times[1:])))
    if failure or len(covered_slots) != expected or not samples:
        return replace(result, coverage="sampled_incomplete", reason=failure or "cash_path_gap")
    if peak <= 0:
        return replace(result, coverage="sample_grid_complete", reason="nonpositive_cash_peak")
    return replace(result, status="available", coverage="sample_grid_complete",
                   reason="reconciled_sample_grid", ratio=terminal.terminal_net_pnl / peak)


def derive_cash_capture(fills: Sequence[ShadowFillRecord]) -> CashCapture:
    """Audit the existing lifecycle cash contract without manufacturing an executable price path.

    Terminal cash is sum(exit net_pnl), including allocated funding and signed fees/rebates once,
    independent of R availability. Verify closure, unique source identity and the fill accounting
    equation (effect_store's allocation contract). No mutation, historical recomputation or policy
    input. An actual path producer would require a new metric version and its own coverage proof.
    """
    if not fills:
        return CashCapture("position_not_closed")
    if (len({f.position_id for f in fills}) != 1
            or len({f.event_id for f in fills}) != len(fills)
            or any(not f.event_id or not f.position_id for f in fills)):
        return CashCapture("fill_identity_invalid")
    if any(f.action not in _ENTRY_ACTIONS + _EXIT_ACTIONS
           or not _finite(f.quantity) or f.quantity <= 0 for f in fills):
        return CashCapture("fill_quantity_invalid")
    entries = tuple(f for f in fills if f.action in _ENTRY_ACTIONS)
    exits = tuple(f for f in fills if f.action in _EXIT_ACTIONS)
    entry_quantity = sum(f.quantity for f in entries)
    exit_quantity = sum(f.quantity for f in exits)
    if not _finite(entry_quantity) or not _finite(exit_quantity):
        return CashCapture("fill_quantity_invalid")
    if not entries or not exits or not quantity_reconciles(exit_quantity, entry_quantity):
        return CashCapture("position_not_closed")
    if not all(f.funding_complete is True for f in exits):
        return CashCapture("funding_incomplete")
    if (any(not _finite(f.fee_quote) for f in fills)
            or any(not _finite(value) for f in exits for value in (
                f.realized_pnl, f.net_pnl, f.allocated_entry_fee_quote, f.allocated_funding_quote,
            ))):
        return CashCapture("terminal_cash_missing")
    # Same-currency arithmetic only; tolerances admit floating-point allocation noise, not a
    # mismatched risk denominator. Signed entry fees may be rebates and must not be clipped.
    try:
        if not math.isclose(
            math.fsum(f.fee_quote for f in entries),
            math.fsum(f.allocated_entry_fee_quote for f in exits), rel_tol=1e-9, abs_tol=1e-9,
        ) or any(not math.isclose(
            float(f.net_pnl),
            math.fsum((f.realized_pnl, -f.fee_quote, -f.allocated_entry_fee_quote,
                       f.allocated_funding_quote)), rel_tol=1e-9, abs_tol=1e-9,
        ) for f in exits):
            return CashCapture("terminal_cash_does_not_reconcile")
        terminal = math.fsum(float(f.net_pnl) for f in exits)
    except OverflowError:
        return CashCapture("terminal_cash_missing")
    if not _finite(terminal):
        return CashCapture("terminal_cash_missing")
    return CashCapture(
        reason="liquidatable_cash_path_not_recorded", terminal_net_pnl=terminal,
        coverage="terminal_only",
    )


# --------------------------------------------------------------------------- realized economics


@dataclass(frozen=True)
class RealizedEconomics:
    """The realized R/cost accounting of one position, aggregated from its exit fills.

    ``realized_net_r`` is the position-level net-R in the BLENDED-R unit (calibration-parity: summed
    exit ``net_pnl`` over summed exit ``initial_risk_cash``) — ``None`` when the position is not fully
    closed OR any exit fill lacks a reconstructable net-R (a pre-X4b legacy fill), so a missing datum
    is never faked as zero. It is a DIFFERENT unit from the M9-a record's ``favorable_r`` (EntryR) —
    do not compare them directly. ``cost_r`` is the round-trip fee drag in the same BlendedR unit (the
    "execution_cost" regret axis, covered as a cost field rather than a mutually-exclusive regret
    bucket). ``per_unit_risk_price`` is the price distance of one BlendedR (blended initial stop
    distance) — the markout denominator.
    """

    is_closed: bool
    entry_quantity: float
    exit_quantity: float
    total_initial_risk_cash: float
    realized_net_pnl: float
    total_fees: float
    realized_net_r: Optional[BlendedR]
    cost_r: Optional[BlendedR]
    per_unit_risk_price: Optional[float]


def _finite(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def aggregate_realized_economics(
    fills: Sequence[ShadowFillRecord],
) -> RealizedEconomics:
    """Aggregate one position's fills into realized R/cost (calibration-parity net-R formula).

    ``fills`` must all share a ``position_id`` (the caller groups them). Entry/ADD fills fund the
    position; REDUCE/PROTECT fills realize it. A position is CLOSED when the exit quantity reconciles
    to the entry quantity (within tolerance) and both sides exist. When closed AND every exit fill
    carries a net-R, ``realized_net_r`` = ``sum(exit net_pnl) / sum(exit initial_risk_cash)`` (the
    exact calibration-store aggregation); otherwise it is ``None`` (honest, never zero-filled).
    """
    entries = tuple(f for f in fills if f.action in _ENTRY_ACTIONS)
    exits = tuple(f for f in fills if f.action in _EXIT_ACTIONS)
    entry_quantity = float(sum(f.quantity for f in entries))
    exit_quantity = float(sum(f.quantity for f in exits))
    # Actual cash fees = every fill's own ``fee_quote`` (entry + exit). The exits' separate
    # ``allocated_entry_fee_quote`` is NOT added here: it is the entry fee RE-ATTRIBUTED onto the
    # exits for the net-P&L basis (it sums back to the entry fills' own ``fee_quote``), so adding
    # both would double-count the entry fee. ``cost_r`` below uses that re-attributed basis (its
    # numerator sums to the same total) to stay byte-parity with the calibration store.
    total_fees = float(sum(f.fee_quote for f in fills))

    # Closed iff funded, exited, and the exit quantity reconciles to the entry quantity (the same
    # over-/under-exit reconciliation the calibration store applies before it trusts a cohort).
    is_closed = bool(
        entries
        and exits
        and entry_quantity > 0
        and quantity_reconciles(exit_quantity, entry_quantity)
    )

    if not is_closed:
        return RealizedEconomics(
            is_closed=False,
            entry_quantity=entry_quantity,
            exit_quantity=exit_quantity,
            total_initial_risk_cash=0.0,
            realized_net_pnl=float(sum(f.realized_pnl for f in exits)),
            total_fees=total_fees,
            realized_net_r=None,
            cost_r=None,
            per_unit_risk_price=None,
        )

    total_risk_cash = float(sum(f.initial_risk_cash for f in exits))
    realized_net_pnl = float(sum(f.realized_pnl for f in exits))
    net_pnl_available = all(f.net_pnl is not None and f.net_r is not None for f in exits)
    risk_positive = _finite(total_risk_cash) and total_risk_cash > 0

    realized_net_r: Optional[float] = None
    cost_r: Optional[float] = None
    if net_pnl_available and risk_positive:
        net_pnl_sum = float(sum(float(f.net_pnl) for f in exits))  # type: ignore[arg-type]
        realized_net_r = net_pnl_sum / total_risk_cash
        cost_r = (
            float(sum(f.fee_quote + f.allocated_entry_fee_quote for f in exits))
            / total_risk_cash
        )

    # One R in price = risk_cash per unit = |entry - initial_stop|. The exit-summed risk cash equals
    # the entry-funded total (exits partition it), so entry_quantity is the coherent unit base.
    per_unit_risk_price = (
        total_risk_cash / entry_quantity
        if risk_positive and entry_quantity > 0
        else None
    )

    return RealizedEconomics(
        is_closed=True,
        entry_quantity=entry_quantity,
        exit_quantity=exit_quantity,
        total_initial_risk_cash=total_risk_cash,
        realized_net_pnl=realized_net_pnl,
        total_fees=total_fees,
        realized_net_r=realized_net_r,
        cost_r=cost_r,
        per_unit_risk_price=per_unit_risk_price,
    )


# --------------------------------------------------------------------------- markout (post-exit)


@dataclass(frozen=True)
class Markout:
    """Post-exit price continuation of a closed position, measured in R from the exit price.

    ``series`` is the per-bar markout (favorable-direction R move from the exit price) over the first
    ``horizon_bars`` candles strictly AFTER the close instant. ``final_r`` is the last bar's value
    (the horizon markout). ``evaluable`` is ``False`` (with ``reason``) when there are no post-exit
    candles or the R denominator is missing — markout is then honestly absent, never fabricated.
    """

    evaluable: bool
    reason: str
    horizon_bars: int
    series: Tuple[float, ...]
    final_r: Optional[float]
    # -- THE PATH (2026-07-22) --------------------------------------------------
    # 대표님: "팔고나서 몇분 찔금 관찰하고 복기하는게 매매 복기냐 ... 몇분 더 들고있었을때
    # 최대수익 왜 더 안들고있었는지 왜 너무 일찍 팔았는지 그게 매매복기지."
    # ``series`` (the whole post-exit path) was already computed and then THROWN AWAY — only
    # ``final_r`` reached the verdict. So a position that ran +2R after the exit and came back
    # was judged on the round trip and pronounced a good cut. The endpoint is the one number
    # that cannot answer "얼마나 더 벌 수 있었나"; the PEAK is.
    #   peak_r    — the best the position would have reached had it been held (최대 수익)
    #   trough_r  — the worst it would have suffered (손절이 실제로 피해준 손실)
    #   *_offset_seconds — WHEN, measured from the exit, so "몇 분 뒤"를 정직히 말할 수 있다
    #   span_seconds     — how long the observation window ACTUALLY covered. Without this the
    #                      verdict silently hides that a swing was judged on ~3 minutes of tape.
    peak_r: Optional[float] = None
    peak_offset_seconds: Optional[float] = None
    trough_r: Optional[float] = None
    trough_offset_seconds: Optional[float] = None
    span_seconds: Optional[float] = None


def compute_markout(
    *,
    exit_price: Optional[float],
    position_side: Optional[Side],
    per_unit_risk_price: Optional[float],
    closed_at: Optional[datetime],
    post_exit_candles: Sequence[CandleBar],
    horizon_bars: int = DEFAULT_MARKOUT_HORIZON_BARS,
) -> Markout:
    """Trace favorable-direction price continuation (in R) over the bars AFTER the exit.

    Lookahead-safe by construction: only bars that OPEN strictly after the exit
    (``open_time > closed_at``) are used — this excludes the STRADDLE bar (opened before the exit,
    closed after), so every measured bar is a fully post-exit confirmed candle. It is a post-hoc
    measurement never routed into a decision. A LONG position's markout at bar k is
    ``(close_k - exit_price) / per_unit_risk_price`` (SHORT negates), so a POSITIVE value means the
    price kept moving the way the position would have profited (money left on the table). Returns an
    inevaluable :class:`Markout` when the inputs are insufficient.
    """
    if (
        exit_price is None
        or position_side is None
        or per_unit_risk_price is None
        or closed_at is None
    ):
        return Markout(False, "missing exit price / side / risk / close instant", 0, (), None)
    if not (_finite(exit_price) and exit_price > 0):
        return Markout(False, "exit price is not finite-positive", 0, (), None)
    if not (_finite(per_unit_risk_price) and per_unit_risk_price > 0):
        return Markout(False, "per-unit risk price is not finite-positive", 0, (), None)
    if horizon_bars <= 0:
        return Markout(False, "horizon must be positive", 0, (), None)

    future = sorted(
        (c for c in post_exit_candles if c.open_time > closed_at),
        key=lambda c: c.open_time,
    )
    if not future:
        return Markout(False, "no post-exit candle available", 0, (), None)

    used = future[:horizon_bars]
    sign = 1.0 if position_side is Side.LONG else -1.0
    series = tuple(
        sign * (candle.close - exit_price) / per_unit_risk_price for candle in used
    )
    peak_index = max(range(len(series)), key=series.__getitem__)
    trough_index = min(range(len(series)), key=series.__getitem__)
    return Markout(
        evaluable=True,
        reason="ok",
        horizon_bars=len(series),
        series=series,
        final_r=series[-1],
        peak_r=series[peak_index],
        peak_offset_seconds=(used[peak_index].open_time - closed_at).total_seconds(),
        trough_r=series[trough_index],
        trough_offset_seconds=(used[trough_index].open_time - closed_at).total_seconds(),
        span_seconds=(used[-1].open_time - closed_at).total_seconds(),
    )


# --------------------------------------------------------------------------- exit-regret


class RegretKind(str, Enum):
    """Counterfactual exit-regret buckets (records only — NO parallel execution path, plan §M9).

    Only the buckets decidable from realized net-R sign and post-exit markout are produced; the
    ``execution_cost`` axis is carried as :attr:`RealizedEconomics.cost_r` (a cost field), not a
    mutually-exclusive bucket. ``UNEVALUABLE`` when markout or net-R is absent.
    """

    CORRECT_INVALIDATION = "correct_invalidation"  # exited a loss; price kept going meaningfully against
    INDECISIVE = "indecisive"  # exited a loss; price barely moved after — the cut is UNPROVEN, not good
    PREMATURE_STOP = "premature_stop"  # exited at a loss, then price recovered favorably (regret)
    MISSED_RUNNER = "missed_runner"  # exited a winner; a lot more was available after (regret)
    CAPTURED = "captured"  # exited a winner; little more was available (no regret)
    UNEVALUABLE = "unevaluable"


@dataclass(frozen=True)
class ExitRegret:
    """One position's exit-regret classification + the arithmetic that produced it."""

    kind: RegretKind
    realized_net_r: Optional[float]
    markout_final_r: Optional[float]
    regret_threshold_r: float
    reason: str


def classify_exit_regret(
    *,
    realized_net_r: Optional[float],
    markout: Markout,
    regret_threshold_r: float = DEFAULT_REGRET_THRESHOLD_R,
) -> ExitRegret:
    """Bucket the exit purely arithmetically from net-R sign and post-exit markout.

    Rules (``m`` = ``markout.final_r``, ``tau`` = ``regret_threshold_r``):

    * loser/scratch (``net_r <= 0``): ``m > tau`` -> PREMATURE_STOP (recovered after the cut),
      ``m < -tau`` -> CORRECT_INVALIDATION (price kept going against — the cut demonstrably
      avoided further loss), otherwise INDECISIVE (the post-exit drift was noise, so the cut is
      simply UNPROVEN).
    * winner (``net_r > 0``): ``m > tau`` -> MISSED_RUNNER (left a runner on the table),
      else CAPTURED.

    UNEVALUABLE when net-R or markout is absent (never guessed).

    WHY THE LOSER SIDE HAS A NEUTRAL BAND AND THE WINNER SIDE DOES NOT (2026-07-22, 대표님 지적).
    The first cut made CORRECT_INVALIDATION the *else* branch, so ANY loss whose price did not
    rebound past tau was labelled 옳은 손절 / "잘한 매매" — including a live case that drifted only
    **-0.03R** after the exit. That is a causal claim ("cutting here saved me") asserted on a
    noise-sized observation, and it is exactly the failure mode PRINCIPLES §3-N forbids: speaking
    большой before confirming. A booked LOSS is only vindicated by loss that actually followed, so
    the claim needs positive evidence and gets the same evidence bar (``tau``) the regret verdict
    needs in the other direction — symmetric, and no new invented constant.

    A booked PROFIT needs no such proof: the money is realized regardless of what price does next,
    so the only open question for a winner is whether a runner followed (MISSED_RUNNER). That is
    why CAPTURED legitimately remains the else branch and the asymmetry is deliberate, not an
    oversight.
    """
    if not (_finite(regret_threshold_r) and regret_threshold_r >= 0):
        raise ValueError("regret_threshold_r must be finite and non-negative")
    if realized_net_r is None:
        return ExitRegret(RegretKind.UNEVALUABLE, None, markout.final_r, regret_threshold_r,
                          "realized net-R unavailable")
    if not markout.evaluable or markout.final_r is None:
        return ExitRegret(RegretKind.UNEVALUABLE, realized_net_r, markout.final_r,
                          regret_threshold_r, f"markout unavailable: {markout.reason}")

    m = markout.final_r
    # JUDGE THE PATH, NOT THE ENDPOINT (2026-07-22). ``peak`` is what the position would have been
    # worth at its best after the exit — the only number that answers "더 들고 있었으면 얼마?".
    # ``trough`` is the loss the cut actually avoided. Falling back to ``m`` keeps older Markout
    # values (peak/trough unset) working unchanged.
    peak = markout.peak_r if markout.peak_r is not None else m
    trough = markout.trough_r if markout.trough_r is not None else m

    if realized_net_r > 0:
        # A booked winner: did a runner follow? Measured at the PEAK — a runner that spiked and
        # retraced still means we left the runner on the table.
        kind = RegretKind.MISSED_RUNNER if peak > regret_threshold_r else RegretKind.CAPTURED
    elif peak > regret_threshold_r:
        # A booked LOSS that would have recovered by ``tau`` at any point = sold too early.
        # This is the case the endpoint rule silently absolved when price came back down.
        kind = RegretKind.PREMATURE_STOP
    elif trough < -regret_threshold_r:
        # It never recovered AND it kept dropping — the cut is demonstrably right.
        kind = RegretKind.CORRECT_INVALIDATION
    else:
        # Neither meaningful recovery nor meaningful further loss: the cut is simply unproven.
        kind = RegretKind.INDECISIVE
    return ExitRegret(kind, realized_net_r, m, regret_threshold_r, "classified from net-R x markout path")


# --------------------------------------------------------------------------- position attribution


class ExitChannel(str, Enum):
    """The physical channel the terminal exit fill came through."""

    OPEN = "open"  # position not fully closed
    MANAGE_REDUCE = "manage_reduce"  # 08 manager actively reduced/flattened it
    PROTECTIVE_LEG = "protective_leg"  # a resting STOP/TP protective leg filled passively


@dataclass(frozen=True)
class PositionAttribution:
    """One position's joined decision->outcome attribution (the M9-c core output).

    Carries the elected-situation timeline + the aggregated ``suppressed_consumption`` distribution
    (the "alternatives pressed down this tick" the calibration attribution-skew correction reads),
    the realized economics, the terminal elected decision (the exit attribution), the post-exit
    markout and exit-regret bucket.

    ELECTED vs REALIZED (consumer discipline — do not conflate): ``terminal_situation`` /
    ``terminal_action`` are the last INTENT the manager ELECTED, NOT proof the position realized that
    outcome. The realized truth is ``economics`` + ``exit_channel``: a passive stop/TP fill has no
    same-tick manage decision, so on ``exit_channel is PROTECTIVE_LEG`` the terminal decision is
    context, not cause; ``exit_channel is OPEN`` means the manager recorded intents but the position
    is not (yet) closed — attribute realized R only on ``economics.is_closed``.

    ``suppressed_consumption`` is a RAW co-fire count across every tick, so a long-held position
    inflates its labels purely by dwell. Normalize by ``decision_count`` (per-tick suppression rate)
    before comparing positions; ``suppressed_unique`` (the DISTINCT labels ever suppressed) is kept
    alongside so a "which alternatives were ever pressed" question is dwell-invariant.
    """

    position_id: str
    opened_at: Optional[datetime]
    closed_at: Optional[datetime]
    holding_seconds: Optional[float]
    decision_count: int
    exit_channel: ExitChannel
    economics: RealizedEconomics
    elected_situations: Tuple[str, ...]
    elected_situation_counts: Mapping[str, int]
    suppressed_consumption: Mapping[str, int]
    suppressed_unique: Tuple[str, ...]
    terminal_situation: Optional[str]
    terminal_action: Optional[str]
    terminal_route: Optional[str]
    terminal_reason: Optional[str]
    markout: Markout
    regret: ExitRegret
    # IN-TRADE 최대 유리 이동 (2026-07-26 포획률 계측). ``markout``은 청산 *이후* 경로이고, 이것은
    # 보유 *중* 도달했던 최고점이다 — "벌 수 있었던 것"의 분모. 결정 저널의 ``max_favorable_r``
    # (EntryR 단위, ADD 이후에도 최초 진입 리스크에 고정)의 최댓값으로, 새로 계산하지 않고 봇이
    # 그 순간 실제로 본 값을 그대로 집계한다(재계산은 lookahead·단위 드리프트를 부른다).
    # ``None`` = R 분모 미가용(기록 전무) → 포획률 계산 자체를 건너뛴다(0으로 위장 금지).
    peak_favorable_r: Optional[float] = None


def _exit_vwap(exits: Sequence[ShadowFillRecord]) -> Optional[float]:
    """Quantity-weighted average price of the exit fills — the effective full-close reference price.

    A multi-fill close (a TP1 partial then a final stop) exits at several prices; the VWAP is the
    blended price the position actually became flat at (a single terminal fill's price would misstate
    a staged exit). ``None`` when there is no exit quantity.
    """
    total_qty = float(sum(f.quantity for f in exits))
    if not (_finite(total_qty) and total_qty > 0):
        return None
    return float(sum(f.price * f.quantity for f in exits)) / total_qty


def _terminal_exit_channel(exits: Sequence[ShadowFillRecord], is_closed: bool) -> ExitChannel:
    if not is_closed or not exits:
        return ExitChannel.OPEN
    terminal = max(exits, key=lambda f: (f.observed_at, f.event_id))
    return (
        ExitChannel.PROTECTIVE_LEG
        if terminal.action is OrderAction.PROTECT
        else ExitChannel.MANAGE_REDUCE
    )


def attribute_position(
    *,
    position_id: str,
    records: Sequence[ManageDecisionRecord],
    fills: Sequence[ShadowFillRecord],
    post_exit_candles: Sequence[CandleBar] = (),
    horizon_bars: int = DEFAULT_MARKOUT_HORIZON_BARS,
    regret_threshold_r: float = DEFAULT_REGRET_THRESHOLD_R,
) -> PositionAttribution:
    """Join one position's decision records (M9-a) with its fills (effect store) into attribution.

    ``records`` and ``fills`` must all belong to ``position_id`` (the caller reads them per position:
    ``records_for_position`` / grouped ``read_shadow_fills``). Pure — derives scalars only.
    """
    mism_records = [r for r in records if r.position_id != position_id]
    mism_fills = [f for f in fills if f.position_id != position_id]
    if mism_records or mism_fills:
        raise ValueError("attribute_position received rows for a different position_id")

    # Slice-10: order by AVAILABILITY (no-lookahead), not the raw watermark. A KILL_EXIT flatten (or a
    # suppressed KILL_EXIT_REQUIRED) fired on a STALE frame backdates ``observed_at`` to the watermark,
    # but its ``available_at`` = max(watermark, kill tripped_at) is when the kill knowledge was durable;
    # sorting on it keeps the terminal-decision / elected-order attribution point-in-time honest. For a
    # non-kill decision ``available_at == observed_at``, so the key is byte-identical to the prior order.
    ordered_records = sorted(
        records, key=lambda r: (r.available_at, r.observed_at, r.decision_id)
    )
    entries = tuple(f for f in fills if f.action in _ENTRY_ACTIONS)
    exits = tuple(f for f in fills if f.action in _EXIT_ACTIONS)

    economics = aggregate_realized_economics(fills)
    opened_at = min((f.observed_at for f in entries), default=None)
    closed_at = (
        max((f.observed_at for f in exits), default=None) if economics.is_closed else None
    )
    holding_seconds = (
        (closed_at - opened_at).total_seconds()
        if opened_at is not None and closed_at is not None
        else None
    )

    elected_situations = tuple(r.situation for r in ordered_records)
    elected_counts = dict(Counter(elected_situations))
    suppressed_counter: Counter[str] = Counter()
    for r in ordered_records:
        suppressed_counter.update(r.suppressed_situations)
    suppressed_consumption = dict(suppressed_counter)
    # Dwell-invariant DISTINCT set (first-seen order) alongside the raw dwell-weighted counts.
    suppressed_unique = tuple(suppressed_counter.keys())

    terminal = ordered_records[-1] if ordered_records else None
    exit_channel = _terminal_exit_channel(exits, economics.is_closed)

    # Effective full-close price = quantity-weighted VWAP of the exit fills (a staged exit blends).
    exit_price = _exit_vwap(exits)
    position_side = entries[0].position_side if entries else None
    markout = compute_markout(
        exit_price=exit_price if economics.is_closed else None,
        position_side=position_side,
        per_unit_risk_price=economics.per_unit_risk_price,
        closed_at=closed_at,
        post_exit_candles=post_exit_candles,
        horizon_bars=horizon_bars,
    )
    regret = classify_exit_regret(
        realized_net_r=economics.realized_net_r,
        markout=markout,
        regret_threshold_r=regret_threshold_r,
    )

    return PositionAttribution(
        position_id=position_id,
        opened_at=opened_at,
        closed_at=closed_at,
        holding_seconds=holding_seconds,
        decision_count=len(ordered_records),
        exit_channel=exit_channel,
        economics=economics,
        elected_situations=elected_situations,
        elected_situation_counts=elected_counts,
        suppressed_consumption=suppressed_consumption,
        suppressed_unique=suppressed_unique,
        terminal_situation=terminal.situation if terminal else None,
        terminal_action=terminal.action if terminal else None,
        terminal_route=terminal.route if terminal else None,
        terminal_reason=terminal.reason if terminal else None,
        markout=markout,
        regret=regret,
        peak_favorable_r=_peak_favorable_r(ordered_records),
    )


@dataclass(frozen=True)
class TradeCampaignLayerAttribution:
    layer_id: str
    parent_position_id: str
    fill_ids: Tuple[str, ...]
    remaining_quantity: Optional[float]
    funded_initial_risk_cash: Optional[float]
    allocated_initial_risk_cash: Optional[float]
    remaining_initial_risk_cash: Optional[float]
    remaining_accounting_basis_price: Optional[float]
    remaining_accounting_cost_cash: Optional[float]
    realized_pnl_cash: Optional[float]
    paid_fee_cash: Optional[float]
    closed_slice_net_pnl: Optional[float]


@dataclass(frozen=True)
class TradeCampaignAttribution:
    """One actual campaign at one caller-read cutoff; never a calibration input.

    campaign_net_r is realized-to-date *cash* / unique funded ENTRY+ADD risk,
    including fees/funding already paid on still-open inventory. It is not the
    closed-slice R or a sum/mean of layer R. Only a fully covered, physically
    closed, settled campaign contributes one sample; rungs contribute none.
    """

    trade_campaign_id: str
    thesis_root_id: str
    as_of: datetime
    position_ids: Tuple[str, ...]
    entry_fill_ids: Tuple[str, ...]
    exit_fill_ids: Tuple[str, ...]
    layers: Tuple[TradeCampaignLayerAttribution, ...]
    state: str
    coverage: str
    reasons: Tuple[str, ...]
    position_count: int
    layer_count: int
    entry_fill_count: int
    exit_fill_count: int
    sample_count: int
    is_win: Optional[bool]
    realized_pnl_cash: Optional[float]
    paid_fee_cash: Optional[float]
    signed_funding_cash: Optional[float]
    net_cash: Optional[float]
    deployed_initial_risk_cash: Optional[float]
    allocated_initial_risk_cash: Optional[float]
    remaining_initial_risk_cash: Optional[float]
    remaining_quantity: Optional[float]
    remaining_accounting_cost_cash: Optional[float]
    campaign_net_r: Optional[float]
    closed_slice_net_pnl: Optional[float]
    closed_slice_net_r: Optional[float]
    slippage_cash: Optional[float]
    funding_complete: Optional[bool]
    layer_allocation_complete: bool
    order_coverage_complete: bool


def aggregate_trade_campaign_economics(
    position_attributions: Sequence[PositionAttribution],
    layer_allocations: Sequence[Mapping],
    *,
    campaign: Mapping,
    fills: Sequence[ShadowFillRecord],
    as_of: datetime,
) -> TradeCampaignAttribution:
    """Join one campaign_projection row, its layers, and same-as_of physical fills.

    The caller reads both durable producers at exactly as_of and groups fills
    by the recorded physical parent IDs, never symbol/scenario-name similarity.
    No I/O or visibility fabrication occurs here. Conflicting identity/source
    inputs raise ValueError; absent economic/coverage metadata remains unknown.
    Legacy projection net_pnl (which skips NULL exits) is deliberately not used.
    Exact duplicate fill deliveries are idempotent; conflicting duplicates fail.

    Optional projection extensions are campaign signed_funding_cash,
    funding_complete, order_coverage_complete and pending_order_ids, and each
    layer's fill_allocations ({event_id, share, signed_quantity}). The current
    producer may omit them: known cash/deployed R remains reportable, but a
    settled sample is unavailable. Original fill receipts do not attest late
    economics revisions; reading both producers at as_of is the caller's
    contract, not something this reducer can prove from a naked fill tuple.
    Consumers replace snapshots by campaign identity; never sum sample_count
    across repeated reads of the same campaign.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("campaign attribution cutoff must be timezone-aware")
    if datetime.fromisoformat(campaign["as_of"]) != as_of:
        raise ValueError("campaign and fill read cutoffs must match")
    campaign_id, root_id = campaign["trade_campaign_id"], campaign["thesis_root_id"]
    if not all(isinstance(value, str) and value.strip() for value in (campaign_id, root_id)):
        raise ValueError("campaign attribution requires recorded root identity")
    if campaign.get("provenance") != "recorded":
        raise ValueError("campaign attribution requires recorded provenance")
    reasons = set()

    def number(value):
        return float(value) if _finite(value) else None

    def total(values):
        values = tuple(values)
        if any(not _finite(value) for value in values):
            return None
        try:
            return number(math.fsum(values))
        except OverflowError:
            return None

    def reconciles(actual, expected, reason):
        if actual is None or expected is None:
            reasons.add(reason + "_unknown")
        elif not math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError(reason + " mismatch")

    def receipt(row):
        for key in ("written_at", "visible_at"):
            value = row.get(key)
            if not _finite(value):
                reasons.add("source_receipt_unknown")
            elif value > as_of.timestamp():
                raise ValueError("campaign attribution source is from the future")

    receipt(campaign)
    layers = tuple(layer_allocations)
    indexed_layers = {row["layer_id"]: row for row in layers}
    if len(indexed_layers) != len(layers) or any(not isinstance(key, str) or not key for key in indexed_layers):
        raise ValueError("duplicate or invalid campaign layer identity")
    if len({row["layer_id"] for row in campaign["layers"]}) != len(campaign["layers"]):
        raise ValueError("duplicate recorded campaign layer identity")
    if indexed_layers != {row["layer_id"]: row for row in campaign["layers"]}:
        raise ValueError("layer selection must cover the exact recorded campaign")
    parents = {row["parent_position_id"] for row in layers}
    if any(not isinstance(parent, str) or not parent for parent in parents):
        raise ValueError("campaign requires physical parent identities")
    membership = {}
    for layer in layers:
        receipt(layer)
        if layer["trade_campaign_id"] != campaign_id:
            raise ValueError("layer belongs to another campaign")
        for name in ("open_qty", "funded_initial_risk_cash", "allocated_initial_risk_cash", "remaining_initial_risk_cash"):
            if _finite(layer.get(name)) and layer[name] < -1e-9:
                raise ValueError("negative layer inventory or risk")
        ids = tuple(layer["fill_ids"])
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate fill within one layer")
        for event_id in ids:
            membership.setdefault(event_id, []).append(layer)

    unique = {}
    for fill in fills:
        if not fill.event_id or fill.position_id not in parents:
            raise ValueError("fill belongs to another physical parent")
        if fill.action not in _ENTRY_ACTIONS + _EXIT_ACTIONS or not _finite(fill.quantity) or fill.quantity <= 0:
            raise ValueError("invalid campaign fill action or quantity")
        if (fill.observed_at.tzinfo is None or fill.observed_at.utcoffset() is None
                or fill.observed_at > as_of):
            raise ValueError("campaign fill is from the future or has no timezone")
        if fill.available_at is None:
            reasons.add("fill_receipt_unknown")
        elif (fill.available_at.tzinfo is None or fill.available_at.utcoffset() is None
              or fill.available_at > as_of):
            raise ValueError("campaign fill receipt is from the future or has no timezone")
        if fill.event_id in unique and unique[fill.event_id] != fill:
            raise ValueError("conflicting duplicate campaign fill")
        unique[fill.event_id] = fill
    if set(unique) != set(membership):
        raise ValueError("campaign layer/fill coverage differs")
    for event_id, owners in membership.items():
        fill = unique[event_id]
        if any(row["parent_position_id"] != fill.position_id for row in owners):
            raise ValueError("layer fill crosses physical parents")
        if fill.action in _ENTRY_ACTIONS and len(owners) != 1:
            raise ValueError("funded entry fill has more than one origin layer")

    positions = {}
    for position in position_attributions:
        if position.position_id in positions:
            raise ValueError("duplicate campaign position attribution")
        positions[position.position_id] = position
    if set(positions) != parents:
        raise ValueError("position attributions must cover exact campaign parents")
    for parent, attribution in positions.items():
        own = tuple(fill for fill in unique.values() if fill.position_id == parent)
        if attribution.economics != aggregate_realized_economics(own):
            raise ValueError("position attribution differs from the supplied fill vintage")
        if any(value is not None and value > as_of for value in (attribution.opened_at, attribution.closed_at)):
            raise ValueError("position attribution is from the future")

    entries = tuple(fill for fill in unique.values() if fill.action in _ENTRY_ACTIONS)
    exits = tuple(fill for fill in unique.values() if fill.action in _EXIT_ACTIONS)
    gross = total(fill.realized_pnl for fill in unique.values())
    fees = total(fill.fee_quote for fill in unique.values())
    deployed = total(fill.initial_risk_cash for fill in entries)
    allocated = total(fill.initial_risk_cash for fill in exits)
    remaining = total(row.get("remaining_initial_risk_cash") for row in layers)
    quantity = total(row.get("open_qty") for row in layers)
    for label, value in (("deployed_risk", deployed), ("allocated_risk", allocated),
                         ("remaining_risk", remaining), ("remaining_quantity", quantity)):
        if value is None:
            reasons.add(label + "_unknown")
        elif value < -1e-9:
            raise ValueError(label + " is negative")
    reconciles(number(campaign.get("realized_pnl")), gross, "campaign_realized_cash")
    reconciles(number(campaign.get("fee_cash")), fees, "campaign_paid_fees")
    for parent in parents:
        own_fills = tuple(fill for fill in unique.values() if fill.position_id == parent)
        own_layers = tuple(row for row in layers if row["parent_position_id"] == parent)
        funded = total(fill.initial_risk_cash for fill in own_fills if fill.action in _ENTRY_ACTIONS)
        closed = total(fill.initial_risk_cash for fill in own_fills if fill.action in _EXIT_ACTIONS)
        residual = total(row.get("remaining_initial_risk_cash") for row in own_layers)
        reconciles(total(row.get("funded_initial_risk_cash") for row in own_layers), funded, "parent_funded_risk")
        reconciles(total(row.get("allocated_initial_risk_cash") for row in own_layers), closed, "parent_allocated_risk")
        reconciles(total((closed, residual)), funded, "parent_risk_partition")
        reconciles(total(row.get("open_qty") for row in own_layers), total(
            fill.quantity if fill.action in _ENTRY_ACTIONS else -fill.quantity for fill in own_fills), "parent_inventory")

    allocation_complete = all(isinstance(row.get("fill_allocations"), (list, tuple)) for row in layers)
    contributions = {}
    if allocation_complete:
        shares = {}
        for layer in layers:
            rows = layer["fill_allocations"]
            if {row["event_id"] for row in rows} != set(layer["fill_ids"]) or len(rows) != len(layer["fill_ids"]):
                raise ValueError("layer allocation identities differ")
            for row in rows:
                fill = unique[row["event_id"]]
                share, signed = number(row.get("share")), number(row.get("signed_quantity"))
                if share is None or not 0 < share <= 1 or signed is None:
                    raise ValueError("invalid layer allocation share")
                expected = fill.quantity * share * (1 if fill.action in _ENTRY_ACTIONS else -1)
                reconciles(signed, expected, "layer_signed_quantity")
                shares.setdefault(fill.event_id, []).append(share)
            contributions[layer["layer_id"]] = rows
        for values in shares.values():
            reconciles(total(values), 1.0, "physical_fill_allocation")
    else:
        reasons.add("layer_allocation_shares_unknown")

    layer_results = []
    for layer in sorted(layers, key=lambda row: row["layer_id"]):
        rows = contributions.get(layer["layer_id"])
        layer_net = None
        if rows is not None:
            def weighted(field, selected_rows):
                return total(getattr(unique[row["event_id"]], field) * row["share"]
                    if _finite(getattr(unique[row["event_id"]], field)) else None for row in selected_rows)

            reconciles(number(layer.get("open_qty")), total(row["signed_quantity"] for row in rows), "layer_inventory")
            for key, actions in (("funded_initial_risk_cash", _ENTRY_ACTIONS), ("allocated_initial_risk_cash", _EXIT_ACTIONS)):
                reconciles(number(layer.get(key)), weighted("initial_risk_cash", (
                    row for row in rows if unique[row["event_id"]].action in actions)), "layer_" + key)
            closed_rows = [(unique[row["event_id"]], row["share"]) for row in rows
                           if unique[row["event_id"]].action in _EXIT_ACTIONS]
            if all(fill.funding_complete is True for fill, _ in closed_rows):
                layer_net = total(None if fill.net_pnl is None else fill.net_pnl * share for fill, share in closed_rows)
            for key, field in (("realized_pnl", "realized_pnl"), ("fee_cash", "fee_quote")):
                reconciles(number(layer.get(key)), weighted(field, rows), "layer_" + key)
        layer_results.append(TradeCampaignLayerAttribution(layer["layer_id"], layer["parent_position_id"],
            tuple(sorted(layer["fill_ids"])), number(layer.get("open_qty")), number(layer.get("funded_initial_risk_cash")),
            number(layer.get("allocated_initial_risk_cash")), number(layer.get("remaining_initial_risk_cash")),
            number(layer.get("remaining_accounting_basis_price")), number(layer.get("remaining_accounting_cost_cash")),
            number(layer.get("realized_pnl")), number(layer.get("fee_cash")), layer_net))

    funding_complete = campaign.get("funding_complete")
    if type(funding_complete) is not bool:
        funding_complete = None
        reasons.add("campaign_funding_coverage_unknown")
    elif not funding_complete:
        reasons.add("campaign_funding_incomplete")
    exit_funding_complete = all(fill.funding_complete is True for fill in exits)
    if not exit_funding_complete:
        reasons.add("exit_funding_incomplete")
    closed_net = total(fill.net_pnl for fill in exits) if exit_funding_complete else None
    if closed_net is None:
        reasons.add("closed_slice_net_unknown")
    for fill in exits:
        if _finite(fill.net_pnl):
            reconciles(number(fill.net_pnl), total((fill.realized_pnl, -fill.fee_quote,
                -fill.allocated_entry_fee_quote, fill.allocated_funding_quote)), "exit_cash_equation")
    cash, funding = number(campaign.get("cumulative_net_cash")), number(campaign.get("signed_funding_cash"))
    if cash is None:
        reasons.add("actual_campaign_cash_unknown")
    if funding is None:
        reasons.add("actual_funding_cash_unknown")
    else:
        reconciles(cash, total((gross, None if fees is None else -fees, funding)), "actual_cash_equation")
    order_complete = campaign.get("order_coverage_complete") is True and isinstance(campaign.get("pending_order_ids"), (list, tuple))
    if not order_complete:
        reasons.add("order_coverage_unknown")
    pending = bool(campaign.get("pending_order_ids")) if order_complete else None
    funded_parents = {fill.position_id for fill in entries}
    physically_closed = (bool(entries) and quantity is not None and quantity_reconciles(quantity, 0.0)
                         and remaining == 0.0
                         and all(positions[parent].economics.is_closed for parent in funded_parents))
    if physically_closed and exit_funding_complete:
        reconciles(cash, closed_net, "closed_campaign_cash")
    state = ("failed_birth" if not entries and order_complete and not pending else "unfunded" if not entries else
             "closed" if physically_closed else "partial" if exits else "open")
    if pending:
        reasons.add("orders_pending")
    positive_risk = deployed is not None and deployed > 0 and all(
        _finite(fill.initial_risk_cash) and fill.initial_risk_cash > 0 for fill in entries)
    if not positive_risk:
        reasons.add("initial_risk_zero_or_unknown")
    known_source = not ({"source_receipt_unknown", "fill_receipt_unknown"} & reasons)
    campaign_r = number(cash / deployed) if cash is not None and positive_risk and known_source else None
    slice_r = number(closed_net / allocated) if closed_net is not None and allocated is not None and allocated > 0 and known_source else None
    slippage = total((fill.price - fill.benchmark_price) * fill.quantity * (1 if fill.side is Side.LONG else -1)
        if _finite(fill.benchmark_price) and fill.benchmark_price > 0 and _finite(fill.price) else None
        for fill in unique.values())
    sample = int(physically_closed and not reasons and campaign_r is not None)
    return TradeCampaignAttribution(campaign_id, root_id, as_of, tuple(sorted(parents)),
        tuple(sorted(fill.event_id for fill in entries)), tuple(sorted(fill.event_id for fill in exits)),
        tuple(layer_results), state, "complete" if not reasons else "partial" if cash is not None else "unavailable",
        tuple(sorted(reasons)), len(parents), len(layers), len(entries), len(exits), sample,
        campaign_r > 0 if sample else None, gross, fees, funding, cash, deployed, allocated, remaining, quantity,
        total(row.get("remaining_accounting_cost_cash") for row in layers), campaign_r, closed_net, slice_r,
        slippage, funding_complete, allocation_complete, order_complete)


def _peak_favorable_r(records: Sequence[ManageDecisionRecord]) -> Optional[float]:
    """보유 중 도달했던 최대 유리 이동(EntryR). 기록이 없거나 전부 결측이면 ``None``.

    각 결정 레코드의 ``max_favorable_r``은 그 시점까지의 running peak 이다. 저장된 표본의 최댓값이며
    압축/관측 공백을 포함한 시장 전체 극값이나 실행 가능한 현금 최고점을 증명하지 않는다.
    유한값만 취해 NaN/inf 가 분모로 새는 것을 막는다.
    """
    values = [
        float(r.max_favorable_r)
        for r in records
        if r.max_favorable_r is not None and math.isfinite(float(r.max_favorable_r))
    ]
    return max(values) if values else None


# --------------------------------------------------------------------------- deterministic replay


@dataclass(frozen=True)
class JournalReplayResult:
    """Result of replaying a decision-journal sequence for integrity (M9-a digest recomputation).

    ``digests`` is the recomputed per-record digest tuple (in the replayed order); a deterministic
    codec makes it byte-stable across replays. ``is_consistent`` is ``True`` iff every record
    round-trips byte-identically AND no ``decision_id`` appears twice with a conflicting digest (a
    crash-replay divergence, the same failure the durable journal rejects). ``divergences`` lists any
    breach.
    """

    digests: Tuple[str, ...]
    is_consistent: bool
    divergences: Tuple[str, ...]
    semantic_results: Tuple["SemanticReplayResult", ...] = ()
    semantic_complete: bool = False
    resolver_projection_complete: bool = False


def replay_decision_journal(
    records: Sequence[ManageDecisionRecord],
    *,
    contexts: Optional[Mapping[str, "DecisionContextSnapshotV1 | None"]] = None,
) -> JournalReplayResult:
    """Deterministically replay a decision-journal sequence and verify its integrity (pure).

    For each record: recompute its digest and assert ``deserialize(serialize(record)) == record``
    (the codec round-trip). Then assert no ``decision_id`` recurs with a DIFFERENT digest — the
    crash-replay divergence the append-only journal fails closed on. Determinism (same digests on a
    re-run) is a property the caller can assert by comparing two results. No I/O; the durable store
    (``SqliteDecisionJournal``) is the source of ``records``.
    """
    digests: list[str] = []
    divergences: list[str] = []
    seen: dict[str, str] = {}
    semantic_results = []
    for index, record in enumerate(records):
        digest = decision_record_digest(record)
        digests.append(digest)
        round_tripped = deserialize_decision_record(serialize_decision_record(record))
        if round_tripped != record:
            divergences.append(
                f"record[{index}] decision_id={record.decision_id} round-trip mismatch"
            )
        prior = seen.get(record.decision_id)
        if prior is not None and prior != digest:
            divergences.append(
                f"decision_id={record.decision_id} replayed with a conflicting digest"
            )
        seen.setdefault(record.decision_id, digest)
        if contexts is not None:
            from auto_trade.research.learn.semantic_replay import (
                SemanticReplayStatus,
                replay_manage_decision,
            )

            semantic = replay_manage_decision(record, contexts.get(record.decision_id))
            semantic_results.append(semantic)
            if semantic.status in (
                SemanticReplayStatus.DIVERGED,
                SemanticReplayStatus.CORRUPT,
            ):
                divergences.append(
                    f"decision_id={record.decision_id} semantic replay {semantic.status.value}: "
                    f"{semantic.reason or ';'.join(semantic.divergences)}"
                )
    resolver_projection_complete = contexts is not None and bool(semantic_results)
    semantic_complete = contexts is not None and bool(semantic_results)
    if resolver_projection_complete:
        from auto_trade.research.learn.semantic_replay import SemanticReplayScope, SemanticReplayStatus

        resolver_projection_complete = all(
            item.status is SemanticReplayStatus.PARITY for item in semantic_results
        )
        semantic_complete = all(
            item.status is SemanticReplayStatus.PARITY
            and item.scope is SemanticReplayScope.FULL_PIPELINE
            for item in semantic_results
        )
    return JournalReplayResult(
        digests=tuple(digests),
        is_consistent=not divergences,
        divergences=tuple(divergences),
        semantic_results=tuple(semantic_results),
        semantic_complete=semantic_complete,
        resolver_projection_complete=resolver_projection_complete,
    )


# --------------------------------------------------------------------------- paper-tiger visibility


def paper_tiger_disqualifier_labels() -> Mapping[str, str]:
    """Build-level paper-tiger P1 labels (declared disqualifiers that structurally cannot fire).

    42i-e follow-up ① visibility: a re-export of the disqualifier module's unevaluable registry. The
    per-decision skip trace (which of these a specific tick co-declared) is NOT durable — the M9-a
    record carries situation values only, not the ``unevaluable:`` evidence annotation — so this is
    the honest available granularity. Rehydrating the entry-time anchors (42i-e follow-up ②) shrinks
    this set; a future record-expansion slice would make it per-decision.
    """
    return unevaluable_disqualifier_labels()


# NOTE (scope, plan §M9 / MF3): active early-cut ARMING (the cell-local disqualifier early-cut whose
# arming gate is 09-IC maturity, NOT an env toggle) and the runner-survival CURVE fit are Stage 4
# work — they require accumulated runtime attribution this module PRODUCES but does not itself
# consume. The markout ``series`` here is the raw survival material; fitting a curve / arming a cut
# from it is downstream. This module stays a pure records-only producer (no parallel execution path).


__all__ = [
    "DEFAULT_MARKOUT_HORIZON_BARS",
    "DEFAULT_REGRET_THRESHOLD_R",
    "ExitChannel",
    "ExitRegret",
    "JournalReplayResult",
    "Markout",
    "PositionAttribution",
    "RealizedEconomics",
    "TradeCampaignAttribution",
    "TradeCampaignLayerAttribution",
    "RegretKind",
    "aggregate_realized_economics",
    "aggregate_trade_campaign_economics",
    "attribute_position",
    "classify_exit_regret",
    "compute_markout",
    "paper_tiger_disqualifier_labels",
    "replay_decision_journal",
]
