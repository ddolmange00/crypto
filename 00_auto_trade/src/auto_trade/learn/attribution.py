"""M9-c decision attribution + deterministic replay (offline learning core).

This module JOINS what 08 manage *decided* each tick (the durable M9-a
:class:`~auto_trade.manage.journal.ManageDecisionRecord` stream, per position) with what the
LIVE-PAPER account actually *realized* (the effect store's
:class:`~auto_trade.infra.effect_store.ShadowFillRecord` fills, per position) — keyed on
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
  by only its own risk slice). ``tests/auto_trade/learn/test_attribution.py`` locks byte-parity with
  the calibration store on shared fills so the two never drift (a future refactor may hoist the
  shared helper; the parity test is the drift-lock until then — §3-J latent coupling made explicit).
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Mapping, Optional, Sequence, Tuple

from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import ShadowFillRecord
from auto_trade.manage.disqualifiers import unevaluable_disqualifier_labels
from auto_trade.manage.journal import (
    DecisionContextSnapshotV1,
    ManageDecisionRecord,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

if TYPE_CHECKING:  # annotation-only (ruff F821 sweep 2026-09-05)
    from auto_trade.learn.semantic_replay import SemanticReplayResult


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


def _peak_favorable_r(records: Sequence[ManageDecisionRecord]) -> Optional[float]:
    """보유 중 도달했던 최대 유리 이동(EntryR). 기록이 없거나 전부 결측이면 ``None``.

    각 결정 레코드의 ``max_favorable_r``은 그 시점까지의 running peak 이므로 최댓값이 곧 포지션
    전체의 MFE 다. 유한값만 취해 NaN/inf 가 분모로 새는 것을 막는다.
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
            from auto_trade.learn.semantic_replay import (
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
        from auto_trade.learn.semantic_replay import SemanticReplayScope, SemanticReplayStatus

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
    "RegretKind",
    "aggregate_realized_economics",
    "attribute_position",
    "classify_exit_regret",
    "compute_markout",
    "paper_tiger_disqualifier_labels",
    "replay_decision_journal",
]
