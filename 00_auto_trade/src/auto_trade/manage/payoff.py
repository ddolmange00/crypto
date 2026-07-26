"""Pure payoff calculators for winner/loser asymmetry (Goal.md §6, plan.md MF3).

Three side-effect-free candidate producers that shape "winner를 크게 / loser를 빨리":

* :func:`runner_trail_stop` — a **structure-anchored** volatility trail. The anchor is
  always a confirmed swing pivot (02 SWING math) or a VPVR *major* level (HVN/POC);
  ATR only sizes a noise buffer around that anchor, scaled continuously by soft
  conviction. The isolated ``k×ATR`` trail path is deliberately **unreachable** — in V2
  a lone ATR trail plus a bar-0 breakeven move stopped winners out on noise (registered
  anti-idea). If no structural anchor exists the function abstains (``None``); there is
  no ATR-only fallback.
* :func:`breakeven_stop` — move the stop to the NET-breakeven line (:func:`net_breakeven_price`
  — entry ± the round-trip fee, the SSOT both this producer and the BREAKEVEN_EARNED soft fact
  read) only after the position has survived ``min_bars_before_breakeven`` bars and is in
  unrealized profit past that line (Goal.md §6 "bar-0 BE 이동을 피하고" — the premature BE that
  gave back MFE in V2).
* :func:`tp1_scaleout_fraction` — the fraction taken at TP1; higher conviction keeps a
  bigger runner (smaller scale-out), lower conviction banks more.

Conviction is a *soft* input only (``delta ∈ [-1, +1]``): it modulates distance and
fraction, never overrides a hard fact. No I/O, no env, no order submission — this layer
only computes candidate numbers for the downstream resolver (42f-42h) to consume.

Wiring contract for 42f: every ``candles``/``series`` argument must be sliced to
confirmed (closed) bars only — ATR reads the last bar and swing pivots repaint on an
unclosed bar, so feeding a partial candle is a lookahead-class error. Every stop
candidate these functions return must be applied through
:func:`~auto_trade.manage.stops.apply_stop_update` (version CAS) — the CAS is the single
funnel that enforces no-retreat + stale-write rejection and must not be bypassed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from auto_trade.levels.models import LevelBook, LevelBookQuality, LevelKind
from auto_trade.levels.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    nearest_resistance,
    nearest_support,
)
from auto_trade.manage.conviction import Conviction
from auto_trade.manage.ports import ManageFrame
from auto_trade.observe.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    wilder_atr,
)
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

# Only VPVR high-volume nodes / point-of-control are "major" enough to anchor a trail;
# thinner structural kinds are ignored so the trail rests on real acceptance zones.
_MAJOR_ANCHOR_KINDS = frozenset({LevelKind.VPVR_HVN, LevelKind.VPVR_POC})

# ── Stop-candidate outcome vocabulary (F8, SL-1) ──────────────────────────────
# A stop candidate that comes back ``None`` used to collapse FOUR distinct states into one
# ``no_stop_candidate`` journal reason, which made "왜 스톱이 안 움직였나" unattributable (it is the
# most frequent manage outcome in production). Every producer below therefore reports WHY it
# abstained, using exactly these codes (mirrors ``manage.stops.StopUpdateOutcome``):
#
#   * ``below_proof``     — the advance was not EARNED yet: the peak is MEASURED but below
#     ``min_proven_r``, the position has not survived ``min_bars_before_breakeven`` bars, or the
#     mark has not crossed the net-BE line. Nothing is wrong; the position is simply too young.
#   * ``peak_unavailable`` — the earned-progress gate could not be EVALUATED at all: the peak R is
#     missing / non-finite (e.g. no risk denominator — ``initial_risk_cash`` absent on the position
#     row). Split from ``below_proof`` deliberately: "too young" is normal and self-resolving,
#     "unmeasurable" is a DATA defect that never resolves on its own, and a census that merges the
#     two would hide a stuck position behind a benign-looking bucket.
#   * ``no_anchor``       — no level could be COMPUTED: unusable level book / ATR, no confirmed
#     structural pivot on the protective side, a degenerate level (wrong side of the mark), an
#     unusable mark, or a flat position.
#   * ``no_improvement``  — a level WAS computed but it does not improve on ``current_stop``
#     (no-retreat); the existing wider stop stands.
#   * ``rung_preserved``  — the level was withheld to keep the stop OUT of a planned 2nd entry's
#     fill zone (``rung_preserving_stop``).
STOP_CANDIDATE_ACCEPTED = "accepted"
STOP_ABSTAIN_BELOW_PROOF = "below_proof"
STOP_ABSTAIN_PEAK_UNAVAILABLE = "peak_unavailable"
STOP_ABSTAIN_NO_ANCHOR = "no_anchor"
STOP_ABSTAIN_NO_IMPROVEMENT = "no_improvement"
STOP_ABSTAIN_RUNG_PRESERVED = "rung_preserved"

# Float-representation equivalence for stop-vs-line comparisons (``stop_at_or_beyond``). The net-BE
# line is RECOMPUTED per tick from ``entry x (1 +- fee)`` and the stop it produced makes a round trip
# through the effect store (float -> text -> float), so the two can differ in the last ulp. An exact
# ``>=`` then reads "not yet at breakeven" for a stop that IS the line, and the lane proposes the
# same level forever (cancel + re-arm churn on every tick). At crypto prices (1e2..1e5) this band is
# 1e-7..1e-4 — orders of magnitude BELOW any venue tick size, so it can never absorb a real one-tick
# gap; it only makes "the same price" compare equal. (A tick-size-aware equivalence would need the
# symbol filter and is a separate concern.)
_STOP_EQUIVALENCE_REL_TOL = 1e-9


@dataclass(frozen=True)
class StopCandidateOutcome:
    """A stop-candidate producer's result plus the reason it resolved that way.

    ``stop is None`` is never silent: ``reason`` is one of the ``STOP_ABSTAIN_*`` codes above. A
    present ``stop`` always carries ``STOP_CANDIDATE_ACCEPTED``. The plain ``Optional[float]``
    functions below are thin ``.stop`` wrappers over these, so the two can never disagree.
    """

    stop: Optional[float]
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        if self.stop is not None and self.reason != STOP_CANDIDATE_ACCEPTED:
            raise ValueError("a present stop must carry the accepted reason")
        if self.stop is None and self.reason == STOP_CANDIDATE_ACCEPTED:
            raise ValueError("an absent stop must carry an abstain reason")


@dataclass(frozen=True)
class PayoffConfig:
    """Validated, replayable payoff tuning (LevelConfig pattern). All bounds are checked
    at construction so a malformed config fails closed rather than distorting a stop."""

    atr_period: int = 14
    swing_pivot_k: int = 2
    trail_atr_buffer_mult: float = 0.5
    conviction_buffer_min: float = 0.6
    conviction_buffer_max: float = 1.4
    # S2 (2026-07-24) winner-runner slack: multiplies the trail's ATR noise buffer when the caller
    # sees a CONFIRMED live runner (TREND_ALIVE / HEALTHY_PULLBACK on a position past ``min_proven_r``).
    # >1 loosens the ratchet so a live winner is not choked by the micro-swing-tight trail on a normal
    # pullback (live missed_runner left up to +1.27R). 1.0 = pre-S2 (byte-identical). Paper-tunable knob.
    trail_runner_slack: float = 1.5
    # STRONG-trend runner slack (2026-07-25 missed_runner fix): the WIDE tier used only when the caller
    # sees a proven runner in a TREND regime with continuation structure intact (barrier room ahead) —
    # the "School A" trend-following doctrine (wider trail in a strong trend, tighten as it weakens /
    # structure breaks). This is the pullback-survival room the binary 1.0/1.5 lacked: live BNBUSDT short
    # rode +0.59R, the 1.5-slack trail cut it on a 0.26R pullback, then price ran +2.24R (captured ~10%).
    # 3.0 = the chandelier/supertrend literature default (ATRx3); anchored on our nearer micro-swing it
    # yields ~0.9-2.1xATR of buffer (vs 0.5-1.05x at 1.5). A forward-reweight (09 IC) paper-tune target,
    # NOT a turnkey crypto number (0-A). Giveback is BOUNDED-BUT-NOT-HARD-CAPPED (3렌즈 정정, §3-N): once a
    # runner gives back >0.5R the EXHAUSTION_GIVEBACK short-circuit switches the slack tier to 1.0 (starts
    # RE-tightening), so the wide tier only applies while the runner is NOT yet handing back its peak — but
    # the REALIZED peak-to-exit giveback is ~0.5R PLUS the still-standing wide buffer (the re-tighten only
    # ratchets on an improving structure anchor; the no-retreat CAS never yanks the stop in), so the wide
    # tier's realized-giveback distribution MUST be measured on paper, not assumed capped at 0.5R. Must be
    # >= trail_runner_slack (never tighter than the mid tier).
    trail_runner_slack_strong: float = 3.0
    min_bars_before_breakeven: int = 3
    # -- protective noise floor (2026-07-22 실사고) -------------------------------
    # A stop closer to the mark than the market's own noise is not protection: it is a
    # coin-flip exit that pays full fees. Live proof (BTCUSDT 01:09): the entry stop was
    # -1.027%, the trail crushed it to -0.032% within minutes -- INSIDE the 0.08% round-trip
    # fee -- and the position died at -0.04R with gross P&L POSITIVE and net negative.
    # Two independent floors, whichever binds harder:
    #   * fee: stop distance must be >= ``min_stop_fee_mult`` x round-trip fee. This is the SAME
    #     invariant the 06 entry gate enforces via ``RiskLimits.max_entry_cost_r`` (0.33): that gate
    #     denies when ``fee / stop_fraction > 0.33``, so the exactly-equivalent floor is ``1/0.33``,
    #     not a rounded 3.0 -- at 3.0 this floor would admit a stop the entry gate itself rejects
    #     (2-lens review finding #8). A stop that cannot pay for its own exit is not a stop.
    #   * volatility: >= ``min_stop_atr_mult`` x ATR, set to the SAME 0.5x the structure trail
    #     already uses for its own noise buffer (``trail_atr_buffer_mult``). Measuring that buffer
    #     from the MARK rather than from the anchor is the point: survivability is about distance
    #     from current price, not from whatever level justified the stop. Keeping the two multiples
    #     equal means the floor never overrides a legitimately anchored trail -- it only catches a
    #     stop that ended up closer to price than the trail's own buffer would ever place it.
    # The floor doubles as the condition-based grace 대표님 asked for (2026-07-21): a candidate
    # inside the floor is clamped, then fails no-retreat against the wide entry stop and abstains,
    # so the stop stays wide until price genuinely moves in favour. No timer involved.
    min_stop_atr_mult: float = 0.5
    min_stop_fee_mult: float = 1.0 / 0.33
    round_trip_fee_fraction: float = 0.0008
    # How much PEAK favourable excursion (in R) a position must have shown before its stop is
    # allowed to advance at all. 0.5R is not a new number: it is the same ``proof_r`` the giveback
    # soft facts already use to mean "a PROVEN runner" (manage/lifecycle), so the trail becomes
    # available exactly when the rest of the system already considers the position proven — and
    # therefore can never block ``EXHAUSTION_GIVEBACK``, whose own firing precondition is
    # ``peak >= proof_r``. See ``noise_floored_stop``.
    min_proven_r: float = 0.5
    tp1_scaleout_base: float = 0.5
    tp1_scaleout_min: float = 0.3
    tp1_scaleout_max: float = 0.7

    def __post_init__(self) -> None:
        # atr_period must satisfy the wilder_atr organ contract (>= 2) so the config can
        # never accept a value the organ rejects at runtime.
        if isinstance(self.atr_period, bool) or not isinstance(self.atr_period, int) or self.atr_period < 2:
            raise ValueError("atr_period must be an integer of at least two")
        for name in ("swing_pivot_k", "min_bars_before_breakeven"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")
        # bool is an int subclass -> reject it explicitly on every float field so True
        # cannot leak through the isfinite/positivity checks as 1.0.
        for name in (
            "trail_atr_buffer_mult",
            "conviction_buffer_min",
            "conviction_buffer_max",
            "trail_runner_slack",
            "trail_runner_slack_strong",
            "min_stop_atr_mult",
            "min_proven_r",
            "min_stop_fee_mult",
            "round_trip_fee_fraction",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if self.conviction_buffer_min >= self.conviction_buffer_max:
            raise ValueError("conviction_buffer_min must be below conviction_buffer_max")
        # A runner slack below 1.0 would TIGHTEN a confirmed winner's trail — the exact opposite of
        # S2's intent — so reject it; 1.0 disables the slack (byte-identical), >1.0 loosens.
        if self.trail_runner_slack < 1.0:
            raise ValueError("trail_runner_slack must be >= 1.0 (below 1 would tighten winners)")
        # The strong tier must never be TIGHTER than the mid tier — the trend dial only ever widens.
        if self.trail_runner_slack_strong < self.trail_runner_slack:
            raise ValueError("trail_runner_slack_strong must be >= trail_runner_slack")
        for name in ("tp1_scaleout_base", "tp1_scaleout_min", "tp1_scaleout_max"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not (
            0 < self.tp1_scaleout_min
            <= self.tp1_scaleout_base
            <= self.tp1_scaleout_max
            < 1
        ):
            raise ValueError("tp1 scaleout must satisfy 0 < min <= base <= max < 1")


def _clamp_unit(delta: float) -> float:
    return -1.0 if delta < -1.0 else 1.0 if delta > 1.0 else delta


def _conviction_scale(delta: float, config: PayoffConfig) -> float:
    """Map ``delta ∈ [-1, +1]`` linearly onto ``[buffer_min, buffer_max]``: ``delta=+1``
    (strong support) -> widest buffer so a winner runs; ``delta=-1`` -> tightest."""
    unit = _clamp_unit(delta)
    span = config.conviction_buffer_max - config.conviction_buffer_min
    return config.conviction_buffer_min + (unit + 1.0) / 2.0 * span


def _latest_swing_anchor(
    pivots: Sequence[tuple[int, float]], *, below: Optional[float], above: Optional[float]
) -> Optional[float]:
    """Most recent confirmed pivot on the protective side of ``mark`` (scan newest first)."""
    for _index, price in reversed(pivots):
        if below is not None and price < below:
            return price
        if above is not None and price > above:
            return price
    return None


def runner_trail_stop(
    frame: ManageFrame,
    book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
    *,
    runner_slack_mult: float = 1.0,
) -> Optional[float]:
    """The structure-anchored trail candidate only (see :func:`runner_trail_stop_outcome`)."""
    return runner_trail_stop_outcome(
        frame, book, candles, conviction, config, runner_slack_mult=runner_slack_mult
    ).stop


def runner_trail_stop_outcome(
    frame: ManageFrame,
    book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
    *,
    runner_slack_mult: float = 1.0,
) -> StopCandidateOutcome:
    """Structure-anchored volatility trail candidate, or an attributed abstain.

    ``runner_slack_mult`` (S2, 2026-07-24) widens the ATR noise buffer for a CONFIRMED live
    runner: when the caller sees TREND_ALIVE / HEALTHY_PULLBACK on a proven position it passes
    ``config.trail_runner_slack`` (>1), so each tighten proposes a LOOSER candidate and the
    no-retreat ratchet climbs more gently — a normal pullback in a live trend no longer tags the
    micro-swing-tight stop (live exit_reviews: missed_runner left up to +1.27R on the table). The
    default 1.0 is byte-identical to the pre-S2 trail. It only ever LOOSENS the profit trail, never
    the protective floor: ``noise_floored_stop`` still clamps out of the fee/ATR band, and the
    mechanical resting stop (a separate lane) remains the hard backstop.

    Anchor rule (deliberate, not a heuristic): the anchor is the **tightest protective
    structure** among two evidence sources — the latest confirmed swing pivot on the
    protective side (freshest structure) and the nearest VPVR *major* level (strongest
    volume acceptance, HVN/POC only). For a LONG the anchor is the ``max`` of the two
    (highest support below mark); for a SHORT the ``min`` (lowest resistance above mark).
    ATR then sizes a noise buffer *inside* that anchor, scaled continuously by soft
    conviction. There is no ATR-only path.

    The nearest support/resistance is filtered to major kinds via the ``kinds`` query
    argument, so a nearer *minor* structure never hides a valid major behind it (the
    trail looks past the minor to the nearest major). A deep, stale swing (e.g. a
    lower-low from a broken structure) cannot loosen the stop: the ``max``/``min``
    selection keeps the tighter major, and no-retreat blocks any backward move. Deciding
    that the *thesis* is broken is the classifier's job (STRUCTURAL_INVALIDATION), not
    the trail's.

    Closed-bar contract: ``candles`` must be sliced to confirmed bars (coherent
    watermark) — ATR reads the last bar and swing pivots repaint on unclosed bars.

    Abstains (``no_anchor``) when the position is flat, the level book is unusable, ATR is
    uncomputable, or no structural anchor exists on the protective side. Only proposes a stop that
    improves on ``current_stop`` in the no-retreat direction (else ``no_improvement``).
    """
    position = frame.position
    if position.open_quantity <= 0:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    if book.quality is LevelBookQuality.UNUSABLE:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    atr = wilder_atr(candles, config.atr_period)
    if atr is None:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    # Boundary guard (2-lens review): the slack only ever LOOSENS. A caller-supplied value below 1.0
    # would TIGHTEN a winner's trail — the opposite of intent — so neutralize it to 1.0 (no slack)
    # here too, not only in the config validator. A non-finite slack folds into the isfinite candidate
    # guard below.
    if not (runner_slack_mult >= 1.0):
        runner_slack_mult = 1.0

    mark = frame.mark_price
    side = position.side
    current_stop = position.current_stop
    buffer = (
        atr
        * config.trail_atr_buffer_mult
        * _conviction_scale(conviction.delta, config)
        * runner_slack_mult
    )

    if side is Side.LONG:
        anchors = []
        swing = _latest_swing_anchor(
            confirmed_swing_lows(candles, config.swing_pivot_k), below=mark, above=None
        )
        if swing is not None:
            anchors.append(swing)
        support = nearest_support(
            book, mark, kinds=_MAJOR_ANCHOR_KINDS, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
        )
        if support is not None:
            anchors.append(support.lo)  # band lower bound = conservative anchor
        if not anchors:
            # no ATR-only fallback (anti-idea)
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        candidate = max(anchors) - buffer
        if not (math.isfinite(candidate) and 0 < candidate < mark):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        if current_stop is not None and candidate <= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)

    if side is Side.SHORT:
        anchors = []
        swing = _latest_swing_anchor(
            confirmed_swing_highs(candles, config.swing_pivot_k), below=None, above=mark
        )
        if swing is not None:
            anchors.append(swing)
        resistance = nearest_resistance(
            book, mark, kinds=_MAJOR_ANCHOR_KINDS, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
        )
        if resistance is not None:
            anchors.append(resistance.hi)  # band upper bound = conservative anchor
        if not anchors:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        candidate = min(anchors) + buffer
        if not (math.isfinite(candidate) and candidate > mark):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        if current_stop is not None and candidate >= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)

    return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)


def noise_floor_distance(
    mark: float, candles: Sequence[CandleBar], config: PayoffConfig
) -> Optional[float]:
    """The minimum survivable stop distance from ``mark``, or ``None`` if ATR is uncomputable.

    ``max`` of the fee floor and the volatility floor — a stop must clear BOTH to be protection
    rather than a fee-paying coin flip. See ``PayoffConfig`` for the derivation of each.

    The FEE floor is always computable (it needs only the mark), so it is the load-bearing minimum
    and the incident (a fee violation) is caught even when candles are missing. The ATR floor is an
    ADDITIVE bonus: present when ATR is computable, silently zero otherwise. This is deliberately
    NOT fail-closed on a missing ATR — freezing all stop tightening on a transient candle gap would
    itself be a denial of protection; the fee floor still holds the line. Returns ``None`` only when
    the mark itself is unusable (there is then no reference to measure any distance from).
    """
    if not math.isfinite(mark) or mark <= 0:
        return None
    fee_floor = mark * config.round_trip_fee_fraction * config.min_stop_fee_mult
    atr = wilder_atr(candles, config.atr_period)
    atr_floor = atr * config.min_stop_atr_mult if atr is not None else 0.0
    return max(fee_floor, atr_floor)


def noise_floored_stop(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: PayoffConfig,
    candidate: Optional[float],
    peak_favorable_r: Optional[float],
) -> Optional[float]:
    """The floored stop only (see :func:`noise_floored_stop_outcome`)."""
    return noise_floored_stop_outcome(
        frame, candles, config, candidate, peak_favorable_r
    ).stop


def noise_floored_stop_outcome(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: PayoffConfig,
    candidate: Optional[float],
    peak_favorable_r: Optional[float],
) -> StopCandidateOutcome:
    """Clamp a tighten candidate out of the noise band, or abstain with a reason.

    THE INVARIANT (2026-07-22): no protective stop may sit closer to the mark than
    :func:`noise_floor_distance`. A candidate inside the band is pushed back OUT to the floor —
    never accepted as-is — and then re-checked against no-retreat: if the floored stop no longer
    improves on ``current_stop`` we return ``None`` (abstain, keep the existing wider stop) rather
    than loosening it. Loosening is impossible by construction, so this can only ever make the bot
    hold a stop it already had.

    A missing ATR does NOT block the tighten: ``noise_floor_distance`` degrades to the fee floor
    (always computable), which is the load-bearing half. Only an unusable MARK -- no reference to
    measure any distance from -- abstains.
    """
    if candidate is None:
        # Nothing to floor: the producer upstream already abstained (its own reason is the
        # attribution). Reported as ``no_anchor`` so this function is total.
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    position = frame.position
    mark = frame.mark_price
    floor = noise_floor_distance(mark, candles, config)
    if floor is None:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    current_stop = position.current_stop

    # THE EARNED-PROGRESS GATE (the condition-based grace, 대표님 2026-07-21). The clamp alone is
    # not enough: it would still let the first tick jump a 1% entry stop straight to the 0.24% floor
    # while the position has barely moved. A stop may only advance once the position has actually
    # earned it. Until then the wide entry stop stands untouched, so a position is never strangled
    # while its thesis is still merely young. In the 01:09 live case BTC peaked at ~0.03R, far short
    # of the requirement, so nothing would have tightened — the wide stop would have stood.
    #
    # KEYED ON THE PEAK (``max_favorable_r``), NOT CURRENT PROGRESS. This is the correction from the
    # 2-lens review of the first cut, which gated on ``mark - entry`` and thereby VOIDED
    # ``EXHAUSTION_GIVEBACK`` — the situation that fires precisely when a proven runner has given
    # back from its peak, i.e. exactly when current progress is low or negative. Gating on current
    # progress would have blocked the one trail designed to lock in a fading winner. The honest
    # question is "has this position EVER proven itself?", and once the answer is yes the trail must
    # be allowed to protect, most of all while price is falling back. Because the peak arrives in R
    # (risk-normalized), the requirement is also style-invariant: the first cut's price-fraction
    # threshold silently meant 0.48R for a day stop but 0.96R for a scalp.
    #
    # An UNEVALUABLE peak (None / non-finite) abstains rather than tightening: the same
    # 결측=발화없음 discipline the giveback soft facts already use for a missing peak.
    if peak_favorable_r is None or not math.isfinite(peak_favorable_r):
        # UNMEASURABLE, not "too young" (S3 census split): the R denominator is missing, so this
        # position's stop can never advance until the data defect is fixed — a state that must not
        # hide inside the benign, self-resolving ``below_proof`` bucket.
        return StopCandidateOutcome(None, STOP_ABSTAIN_PEAK_UNAVAILABLE)
    if peak_favorable_r < config.min_proven_r:
        return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)

    if position.side is Side.LONG:
        floored = min(candidate, mark - floor)
        if not (math.isfinite(floored) and floored > 0):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        if current_stop is not None and floored <= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(floored, STOP_CANDIDATE_ACCEPTED)

    if position.side is Side.SHORT:
        floored = max(candidate, mark + floor)
        if not math.isfinite(floored):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        if current_stop is not None and floored >= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(floored, STOP_CANDIDATE_ACCEPTED)

    return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)


def scaling_cap_active(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: PayoffConfig,
    rung_planned: bool,
) -> bool:
    """Whether the stop must stay capped at the invalidation because a 2nd entry is in play.

    TWO phases, and the second is the one 대표님 flagged (2026-07-22: *"2차 체결하고나서 뭐 바로
    0.001퍼만에 손절나가지 않도록 잘해"*):

    1. **Rung still planned** — the pullback has not been bought yet; raising the stop into the
       pullback would stop the position out on the very dip it is waiting for.
    2. **Rung just filled and the enlarged position has not re-proved itself** — the dangerous phase.
       The position's R/MFE anchor stays pinned to the ORIGINAL entry order, so leg 1's high-water
       mark still reads as "proven" for a position that just doubled at a WORSE-for-now price. With
       the rung consumed the phase-1 cap disappears, and nothing else stops the trail from leaping
       from the invalidation up to just under the mark — i.e. to within a noise band of the price the
       2nd entry just filled at. One wiggle then takes out BOTH legs. Live geometry makes this
       concrete: add at 99 with the invalidation at 96, and the stop could jump 96 → ~98.8.

    So while the position is LARGER than it opened, the cap stays until the enlarged position is
    genuinely in profit at its NEW average entry by at least the noise floor — 대표님's own
    "안정적 수익권" test, measured against the average the 2nd entry created rather than against
    leg 1's stale peak. After that the normal breakeven/profit management resumes.

    Unknown ``initial_quantity`` (an older snapshot) is treated as "no add" so behaviour is unchanged.
    """
    if rung_planned:
        return True
    position = frame.position
    initial = getattr(position, "initial_quantity", None)
    if initial is None or not math.isfinite(initial) or initial <= 0:
        return False
    if position.open_quantity <= initial * (1.0 + 1e-9):
        return False  # never added — normal management

    floor = noise_floor_distance(frame.mark_price, candles, config)
    if floor is None:
        return True  # cannot measure "safely in profit" → stay capped (fail-safe)
    average_entry = position.entry_price
    gain = (
        frame.mark_price - average_entry
        if position.side is Side.LONG
        else average_entry - frame.mark_price
    )
    return gain < floor


def rung_preserving_stop(
    side: Side,
    candidate: Optional[float],
    current_stop: Optional[float],
    rung_planned: bool,
    invalidation_price: Optional[float],
) -> Optional[float]:
    """The rung-capped stop only (see :func:`rung_preserving_stop_outcome`)."""
    return rung_preserving_stop_outcome(
        side, candidate, current_stop, rung_planned, invalidation_price
    ).stop


def rung_preserving_stop_outcome(
    side: Side,
    candidate: Optional[float],
    current_stop: Optional[float],
    rung_planned: bool,
    invalidation_price: Optional[float],
) -> StopCandidateOutcome:
    """Hold the stop OUT of the zone where a planned 2nd entry fills (대표님 2026-07-22).

    THE CONTRADICTION THIS RESOLVES. A ladder plans to buy a pullback into its rung, while profit
    protection wants to ratchet the stop up as soon as the position gains. Run together, the stop
    reaches the pullback first and the position is closed by its own stop on the very dip the plan was
    waiting to buy — so the 2nd entry can NEVER fill. The two features silently cancelled each other,
    and nothing in the stop lane referenced the rung at all.

    대표님's formulation: *"바로 본절 나가게 스탑 가격을 바로 올리는 게 아니라 2차 가격 구간 밑으로만
    스탑 올려두고 ..."* — while a 2nd entry is still planned, do not raise the stop into the pullback
    zone; resume full breakeven/profit management once the plan is gone (``rung_planned`` False).

    WHY THE CAP IS THE INVALIDATION, NOT THE RUNG BAND. The rung fill is confirmed by a *closed* bar
    (dip-hold-resume), and that bar's WICK routinely pierces below the rung's own low — a live sample
    dipped to 98.9 to confirm a rung whose band floor was 99.0. So a stop parked at the rung floor
    would be taken out by the exact bar that fills the 2nd entry. The only level a legitimate pullback
    never breaches is the scenario's invalidation boundary — below it the thesis is dead and stopping
    out is CORRECT. So the stop may rise only up to (never past) the invalidation while a rung is
    planned. This still lets the stop climb toward the invalidation from a wider start; it just cannot
    enter the fill zone.

    Fail-safe: when a rung is planned but no invalidation price is available, we cannot prove any
    raised level is clear of the fill zone, so we ABSTAIN (``None`` → the existing protective stop
    stands) rather than guess a cap. Loosening is impossible either way — a capped level that does not
    improve on ``current_stop`` also abstains, never retreats.

    Every abstain here is attributed ``rung_preserved`` (F8): the caller only reaches this stage
    with a candidate that ALREADY cleared the noise floor and no-retreat, so any ``None`` out of
    this function was caused by the rung cap itself.
    """
    if candidate is None:
        # Nothing to cap (the upstream producer's own reason is the attribution).
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    if not rung_planned:
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)
    if invalidation_price is None or not math.isfinite(invalidation_price):
        # cannot prove the raise clears the fill zone → keep the existing stop
        return StopCandidateOutcome(None, STOP_ABSTAIN_RUNG_PRESERVED)
    # (rung_planned already encodes "a 2nd entry is pending OR one just filled and is unproven" —
    # see ``scaling_cap_active``.)

    if side is Side.LONG:
        capped = min(candidate, invalidation_price)
    elif side is Side.SHORT:
        capped = max(candidate, invalidation_price)
    else:
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)
    if not (math.isfinite(capped) and capped > 0):
        return StopCandidateOutcome(None, STOP_ABSTAIN_RUNG_PRESERVED)
    if current_stop is not None:
        improves = capped > current_stop if side is Side.LONG else capped < current_stop
        if not improves:
            return StopCandidateOutcome(None, STOP_ABSTAIN_RUNG_PRESERVED)
    return StopCandidateOutcome(capped, STOP_CANDIDATE_ACCEPTED)


def net_breakeven_price(side: Side, entry_price: float, config: PayoffConfig) -> float:
    """THE net-breakeven line for a position: exiting here nets ~0 after the round-trip fee.

    Single source of truth (F10, SL-1) for "where is breakeven?". Both the producer that MOVES the
    stop there (:func:`breakeven_stop`) and the soft fact that decides the stop is ALREADY there
    (``manage.soft_facts._already_breakeven``) call this, so the two can never disagree. They used to:
    the fact compared against RAW entry while the stop was placed at entry ± fee, so for a stop inside
    the band ``[entry, net_BE)`` the fact read "already breakeven" and the upgrade to the fee-covering
    line was suppressed. SCOPE OF THAT DEFECT (measured band, not "forever"): it persisted only while
    the stop stayed in that band — any other advance (the structure trail, once it has an anchor and
    clears the noise floor) lifts the stop past ``net_BE`` on its own; the BE fact's own re-fire was
    the only path that was blocked.

    ``entry_price`` is a validated positive price (``PositionSnapshot``), so the line is always finite.
    """
    fee = config.round_trip_fee_fraction
    return entry_price * (1.0 + fee) if side is Side.LONG else entry_price * (1.0 - fee)


def stop_at_or_beyond(side: Side, stop: float, line: float) -> bool:
    """Is ``stop`` already AT (within float-representation tolerance) or beyond ``line``?

    THE single predicate for "the stop has already reached this level" (S2 latent-coupling fix). Both
    consumers of the net-BE line — the BREAKEVEN_EARNED fact (``soft_facts._already_breakeven``: is
    there anything to add?) and :func:`breakeven_stop_outcome` (would the move improve?) — ask exactly
    this question, so they share one implementation and one tolerance rather than two hand-written
    float comparisons that could answer differently at the boundary (fact says "not yet" while the
    producer says "no improvement" = a stop lane that proposes and rejects the same level every tick).
    See ``_STOP_EQUIVALENCE_REL_TOL`` for what the tolerance does and does not cover.
    """
    if math.isclose(stop, line, rel_tol=_STOP_EQUIVALENCE_REL_TOL, abs_tol=0.0):
        return True
    return stop > line if side is Side.LONG else stop < line


def breakeven_stop(
    frame: ManageFrame, bars_held: int, config: PayoffConfig
) -> Optional[float]:
    """The net-breakeven stop only (see :func:`breakeven_stop_outcome`)."""
    return breakeven_stop_outcome(frame, bars_held, config).stop


def breakeven_stop_outcome(
    frame: ManageFrame, bars_held: int, config: PayoffConfig
) -> StopCandidateOutcome:
    """NET-breakeven stop (entry + round-trip fee) once the position survived enough bars and is
    in profit past the net-BE line.

    2026-07-23 (#3 자를 때 — codex+grok): moves to entry ± the round-trip fee, NOT raw entry. Raw
    entry is a LOSS after costs (you paid a taker fee in and pay one out), so a raw-entry "breakeven"
    exit still bleeds ``round_trip_fee``. The net-BE line ``entry·(1 ± round_trip_fee_fraction)`` is the
    price at which exiting nets ~0 after both fees — a genuine risk-free floor. (The comment that a
    fee-buffered BE was "a 09-IC decision" — service.py — is now that decision.) The line covers FEES
    ONLY: adverse-move/latency cost is NOT folded in here. That is a scope boundary, not an absence of
    a source — the runtime already carries a ``latency_adverse_move_bps`` dial through this same manage
    pipeline (``app/manage_execution``) — and widening the BE line by it is deferred to the fee slice
    rather than decided inside this producer.

    Abstains before ``min_bars_before_breakeven`` bars or while the mark is not yet beyond the
    net-BE line (``below_proof`` — the BE move is not earned yet, and the stop would otherwise sit on
    the wrong side of the mark), and when the stop is already at/beyond net-BE (``no_improvement``).
    Negative ``bars_held`` is invalid.
    """
    if bars_held < 0:
        raise ValueError("bars_held must be non-negative")
    if bars_held < config.min_bars_before_breakeven:
        return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)
    position = frame.position
    if position.open_quantity <= 0:
        # nothing left to protect (parity with runner_trail_stop)
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    mark = frame.mark_price
    current_stop = position.current_stop
    net_be = net_breakeven_price(position.side, position.entry_price, config)
    # The improvement test is the SHARED ``stop_at_or_beyond`` predicate — the same one the
    # BREAKEVEN_EARNED fact uses to decide there is nothing to add — so the fact and this producer can
    # never disagree at the boundary (S2: an exact float compare made "not yet BE" and "no improvement"
    # both true for a stop that IS the line, i.e. propose-and-reject churn every tick).
    if position.side is Side.LONG:
        if not mark > net_be:
            return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)
        if current_stop is not None and stop_at_or_beyond(Side.LONG, current_stop, net_be):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(net_be, STOP_CANDIDATE_ACCEPTED)
    if position.side is Side.SHORT:
        if not mark < net_be:
            return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)
        if current_stop is not None and stop_at_or_beyond(Side.SHORT, current_stop, net_be):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(net_be, STOP_CANDIDATE_ACCEPTED)
    return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)


def tp1_scaleout_fraction(conviction: Conviction, config: PayoffConfig) -> float:
    """Fraction taken at TP1. Higher conviction -> smaller scale-out (bigger runner);
    lower conviction -> larger scale-out (bank more). ``delta=0`` -> ``base``."""
    unit = _clamp_unit(conviction.delta)
    base = config.tp1_scaleout_base
    if unit >= 0:
        fraction = base + unit * (config.tp1_scaleout_min - base)
    else:
        fraction = base + (-unit) * (config.tp1_scaleout_max - base)
    return max(config.tp1_scaleout_min, min(config.tp1_scaleout_max, fraction))


__all__ = [
    "PayoffConfig",
    "STOP_ABSTAIN_BELOW_PROOF",
    "STOP_ABSTAIN_NO_ANCHOR",
    "STOP_ABSTAIN_NO_IMPROVEMENT",
    "STOP_ABSTAIN_PEAK_UNAVAILABLE",
    "STOP_ABSTAIN_RUNG_PRESERVED",
    "STOP_CANDIDATE_ACCEPTED",
    "StopCandidateOutcome",
    "breakeven_stop",
    "breakeven_stop_outcome",
    "net_breakeven_price",
    "noise_floor_distance",
    "noise_floored_stop",
    "noise_floored_stop_outcome",
    "stop_at_or_beyond",
    "rung_preserving_stop",
    "rung_preserving_stop_outcome",
    "scaling_cap_active",
    "runner_trail_stop",
    "runner_trail_stop_outcome",
    "tp1_scaleout_fraction",
]
