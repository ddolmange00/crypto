"""Pure thesis-disqualifier evaluator: declared labels -> at most one P1 THESIS_DISQUALIFIER_FIRED.

Goal.md §3 #6 / §6: a *loser* is cut early ONLY through a pre-declared thesis disqualifier (never on
unrealized loss alone). Each weapon blueprint self-declares its thesis-death vocabulary on
``ThesisPlan.disqualifiers`` (18 blueprints, ~31 unique labels across four families). This slice
(42i-e) turns that declared *vocabulary* into an evaluable *predicate registry*: for one open
position on one coherent tick it reads the manage frame + already-observed positioning/regime
scalars and, when a declared predicate is satisfied, emits a single ``THESIS_DISQUALIFIER_FIRED``
fact — a P1 hard invalidation the resolver maps to ``FULL_EXIT`` (un-overridable by conviction/LLM).

Discipline (mirrors the hard/soft classifiers, `#`ordered by priority):

1. **P1 misfire prevention is paramount.** A P1 disqualifier full-exits the position and cannot be
   softened, so every predicate ABSTAINS (emits nothing) on a missing/non-finite input (결측=발화
   없음) and fires only on an unambiguous, weapon-declared threshold breach. When the faithful read
   would be a hair-trigger (a mean-oscillating field crossing its neutral band with no weapon noise
   margin) or would need an entry-time anchor the manage frame does not rehydrate, the label is left
   UNEVALUABLE rather than approximated — approximating a P1 predicate is the exact misfire this
   slice must avoid, and it also runs against "let winners run" (Goal §6).
2. **Faithful thresholds only (0-A).** Every evaluable predicate inverts the *weapon's own* entry
   gate (the value that admitted the trade), cited at the constant. No intuited magic numbers.
3. **Visible skip, never silent, never a false fact.** A declared label that is neither registered
   nor evaluable is surfaced as an ``unknown_disqualifier:`` / ``unevaluable:`` evidence annotation
   on a firing fact (so M9 sees which co-declared labels are paper tigers), and the drift-lock test
   (:func:`known_disqualifier_labels`) makes a *new* weapon's unmapped label fail at dev time. It is
   never turned into a P1 fact on its own — that would be a fabricated hard exit.

## Evaluable subset (this slice) — 5 labels, 2 families

* regime (2): ``trend_regime_started`` (current primary_regime == TREND with a RESOLVABLE non-trend
  birth), ``range_regime_ended`` (born RANGE, current DEFINITIVELY == TREND — a reversible TRANSITION
  waits, never a P1). primary_regime carries upstream hysteresis; birth_regime is the 42i-d live join.
* positioning-extreme-normalized (3): ``funding_extreme_normalized`` / ``lsr_extreme_normalized`` /
  ``crowd_divergence_normalized`` — the entry EXTREME that motivated the fade has decayed *deep* back
  inside the normal band. Two P1-hair-trigger guards (grok S1): a HYSTERESIS margin shrinks the fire
  band toward neutral (fire only on a confirmed deep normalization, not a boundary flutter), and a
  min-dwell-bars gate blocks a fire in the first bars after entry (missing bar count -> abstain).

## Unevaluable (this slice) — 26 labels, deferred honestly

See ``_UNEVALUABLE``: HTF-bias flips (need a dedicated bias boolean; soft-momentum conflation would
dualize + hair-trigger P1), two positioning hair-triggers (flat-pocket / taker fade-side), the whole
structure/geometry/volume family whose entry-time anchors (FVG far edge, projected trendline, session
POC, pattern boundary, impulse origin, RVOL baseline, …) are not rehydrated into the manage frame,
AND the four execution-cost-consumed aliases. The cost family is deferred (not approximated) because
a manage-time "remaining distance to ``targets[0]`` < round-trip fee" check preempts the DESIGNED
partial-then-runner flow (SIGNAL_DECAY / structure partials since S3; the runtime always banks only
a partial at the first target — ``tp1_scaleout ∈ [0.3, 0.7]``, payoff.py), so ``targets[0]`` is a
first target, not a terminal exit, and a P1
FULL_EXIT in the razor band just below it systematically caps every winner ~a round-trip before its
first target — the exact "let winners run" violation (Goal §6) discipline #1 forbids. Firing it
correctly needs a no-runner / terminal-target signal the frame does not carry (a follow-up slice).
Rehydrating the structural anchors + that terminal signal by scenario_id is future work; until then
these P1 predicates are honestly-visible paper tigers.

No I/O, no env, no order submission — this only reads the frame + already-computed scalars.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, List, Mapping, Optional, Tuple

from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.manage.ports import ManageFrame
from auto_trade.manage.soft_facts import _finite
from auto_trade.observe.models import MarketRegime
from auto_trade.strategy.models import Side


@dataclass(frozen=True)
class DisqualifierConfig:
    """Validated disqualifier thresholds (SoftFactConfig/ManageEvidenceConfig pattern).

    Every default is the *weapon's own entry-gate value* (0-A — the threshold each label inverts),
    cited at the field. All are forward-reweight/tuning targets (09 IC), NOT final constants.

    Latent coupling (§3-J, current-safe): each positioning threshold is a SINGLE global value that
    assumes the label's *sole current declarer* (funding→RF4, lsr→RF6, crowd_z→RF3 — verified) gated
    ENTRY on the matching extreme, so "normalized" = "the extreme that admitted the trade is gone".
    A FUTURE weapon that declares the same label without that inverse entry gate would fire on tick 1
    (already-normal at entry). The drift-lock test only asserts label membership; a per-declarer
    entry-gate assertion is the follow-up hardening.
    """

    # Funding "extreme" = RF4 ``rf4_funding_overheated`` (weapons/RF4_funding_fade_scalp/detectors.py
    # :150, manifest.py:78 = 0.0005). Entry required ``abs(funding) >= 0.0005``; the fade thesis is
    # complete once ``abs(funding) < 0.0005`` (the extreme decayed). NOT evidence.py's 0.003 soft
    # normalization scale — that is a different (soft-blend) anchor.
    funding_extreme: float = 0.0005
    # LSR "extreme" band = RF6 ``rf6_lsr_long_extreme`` / ``rf6_lsr_short_extreme``
    # (weapons/RF6_lsr_flat_funding_scalp/detectors.py:136-137, manifest.py:87-88 = 2.5 / 0.4). Entry
    # required ``lsr >= 2.5`` or ``lsr <= 0.4``; normalized once back strictly inside ``(0.4, 2.5)``.
    lsr_extreme_high: float = 2.5
    lsr_extreme_low: float = 0.4
    # Crowd/smart-money divergence z "extreme" = RF3 ``rf3_z_threshold``
    # (weapons/RF3_crowd_fade_scalp/detectors.py:167, manifest.py:76 = 2.0, the 2-sigma anchor). Entry
    # required ``abs(z) >= 2.0``; normalized once ``abs(z) < 2.0``.
    crowd_z_extreme: float = 2.0
    # Positioning-normalized HYSTERESIS margin (margin-of-safety, NOT a magic tuning value). The
    # positioning fields (funding/LSR/crowd-z) oscillate bar-to-bar, so firing a P1 the instant a
    # value crosses the entry-complement boundary is a single-tick hair-trigger. The fire band is
    # shrunk toward neutral by this factor so a disqualifier fires only on a CONFIRMED deep
    # normalization, not a boundary flutter: funding fires at ``|f| < 0.5·0.0005``, crowd at
    # ``|z| < 0.5·2.0``, and the LSR band ``(0.4, 2.5)`` is contracted half-way toward its 1.0
    # neutral -> ``(0.7, 1.75)``. Must be in ``(0, 1]`` (1.0 = the raw entry complement, no margin).
    # The exact 0.5 is a conservative safety margin whose precise value is a 09-IC forward-tuning
    # dial, not an intuited threshold.
    hysteresis_factor: float = 0.5
    # Minimum confirmed bars held before a positioning P1 may fire (post-entry flutter guard). A
    # position that just opened has not had time to prove the normalization is durable, so a
    # positioning disqualifier waits ``min_dwell_bars`` confirmed bars. Missing bar count (legacy /
    # unavailable) is treated as NOT-dwelled (conservative — a P1 waits). Forward-tuning dial.
    min_dwell_bars: int = 3

    def __post_init__(self) -> None:
        for name in ("funding_extreme", "lsr_extreme_low", "lsr_extreme_high", "crowd_z_extreme"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if self.lsr_extreme_low >= 1.0 or self.lsr_extreme_high <= 1.0:
            raise ValueError("lsr band must straddle the 1.0 neutral (low < 1 < high)")
        if self.lsr_extreme_low >= self.lsr_extreme_high:
            raise ValueError("lsr_extreme_low must be below lsr_extreme_high")
        # Upper bounds so a reweight/operator error cannot silently turn a P1 exit lane into a
        # mass-flatten (a huge threshold makes "normalized" true for nearly every open position).
        # Each cap is a generous multiple of the weapon's entry anchor, not a tuning target.
        if self.funding_extreme > 0.05:
            raise ValueError("funding_extreme too wide (> 0.05 would normalize almost every tick)")
        if self.crowd_z_extreme > 10.0:
            raise ValueError("crowd_z_extreme too wide (> 10 sigma)")
        if self.lsr_extreme_low < 0.05 or self.lsr_extreme_high > 20.0:
            raise ValueError("lsr band too wide (low < 0.05 or high > 20 would normalize any ratio)")
        if (
            isinstance(self.hysteresis_factor, bool)
            or not isinstance(self.hysteresis_factor, (int, float))
            or not math.isfinite(self.hysteresis_factor)
            or not 0 < self.hysteresis_factor <= 1
        ):
            raise ValueError("hysteresis_factor must be in (0, 1] (it may only shrink the fire band)")
        if isinstance(self.min_dwell_bars, bool) or not isinstance(self.min_dwell_bars, int) or self.min_dwell_bars < 0:
            raise ValueError("min_dwell_bars must be a non-negative integer")


@dataclass(frozen=True)
class _DisqInput:
    """One position's disqualifier evaluation context (already side-oriented / VALID-filtered)."""

    side: Side
    mark: float
    entry: float
    current_regime: Optional[MarketRegime]
    birth_regime: Optional[MarketRegime]
    funding_rate: Optional[float]
    long_short_ratio: Optional[float]
    crowd_divergence_z: Optional[float]
    bars_held: Optional[int]
    config: DisqualifierConfig


def _fmt(value: float) -> str:
    return f"{value:.6g}"


def _resolvable(regime: Optional[MarketRegime]) -> bool:
    return regime is not None and regime is not MarketRegime.UNKNOWN


def _dwell_ok(ctx: "_DisqInput") -> bool:
    """True when the position has survived >= min_dwell_bars confirmed bars (positioning P1 gate).

    A missing bar count (legacy row / first-fill instant unavailable) is treated as NOT-dwelled: a
    P1 full-exit waits for confirmation rather than fires on an unverifiable freshness.
    """
    bars = ctx.bars_held
    if bars is None:
        return False
    return bars >= ctx.config.min_dwell_bars


# --------------------------------------------------------------- predicates
# Each returns an evidence-detail string when the disqualifier FIRES, else ``None`` (covers both
# "evaluated, not fired" and "missing input -> abstain" — both emit no annotation, 결측=발화 없음).


def _trend_regime_started(ctx: _DisqInput) -> Optional[str]:
    cur = ctx.current_regime
    if not _resolvable(cur) or cur is not MarketRegime.TREND:
        return None
    # Genuine "started" requires a RESOLVABLE birth regime that is not already TREND: a legacy /
    # absent / UNKNOWN birth stamp cannot confirm the trend began mid-trade, so abstain (결측=발화
    # 없음, symmetric with the soft REGIME_TRANSITION which requires _is_resolvable_regime on BOTH
    # regimes). A resolvable non-TREND birth (RANGE/TRANSITION) + current TREND = a real trend start.
    birth = ctx.birth_regime
    if not _resolvable(birth) or birth is MarketRegime.TREND:
        return None
    return f"regime={cur.value},birth={birth.value}"


def _range_regime_ended(ctx: _DisqInput) -> Optional[str]:
    # "ended" requires the position to have been BORN in RANGE (else we cannot claim its range
    # ended). Fires ONLY when the tape has definitively resolved to TREND — the confirmed point where
    # "the range ended and a trend started", at which the RANGE-only thesis is unambiguously dead.
    # TRANSITION is a REVERSIBLE intermediate (it may revert to RANGE), so a P1 (unsoftenable full
    # exit) must NOT fire on it; None/UNKNOWN/RANGE likewise abstain (only TREND is definitive).
    if ctx.birth_regime is not MarketRegime.RANGE:
        return None
    if ctx.current_regime is not MarketRegime.TREND:
        return None
    return f"birth=range,regime=trend"


# The positioning predicates fire only when the position has DWELLED (min_dwell_bars) AND the value
# is inside the HYSTERESIS-shrunk band (confirmed deep normalization) — not a single-tick boundary
# flutter. Both gates are the P1-hair-trigger fix (grok S1); missing dwell -> abstain.


def _funding_extreme_normalized(ctx: _DisqInput) -> Optional[str]:
    f = _finite(ctx.funding_rate)
    if f is None or not _dwell_ok(ctx):
        return None
    thresh = ctx.config.hysteresis_factor * ctx.config.funding_extreme
    if abs(f) < thresh:
        return f"funding={_fmt(f)},thresh={_fmt(thresh)},bars={ctx.bars_held}"
    return None


def _lsr_extreme_normalized(ctx: _DisqInput) -> Optional[str]:
    lsr = _finite(ctx.long_short_ratio)
    if lsr is None or lsr <= 0 or not _dwell_ok(ctx):
        return None
    # Contract the (low, high) entry-complement band half-way (hysteresis_factor) toward the 1.0
    # neutral so only a confirmed deep de-crowding fires: default (0.4, 2.5) -> (0.7, 1.75).
    hf = ctx.config.hysteresis_factor
    low = 1.0 - hf * (1.0 - ctx.config.lsr_extreme_low)
    high = 1.0 + hf * (ctx.config.lsr_extreme_high - 1.0)
    if low < lsr < high:
        return f"lsr={_fmt(lsr)},band=({_fmt(low)},{_fmt(high)}),bars={ctx.bars_held}"
    return None


def _crowd_divergence_normalized(ctx: _DisqInput) -> Optional[str]:
    z = _finite(ctx.crowd_divergence_z)
    if z is None or not _dwell_ok(ctx):
        return None
    thresh = ctx.config.hysteresis_factor * ctx.config.crowd_z_extreme
    if abs(z) < thresh:
        return f"crowd_z={_fmt(z)},thresh={_fmt(thresh)},bars={ctx.bars_held}"
    return None


# ----------------------------------------------------------------- registry

_REGISTERED: Mapping[str, Callable[[_DisqInput], Optional[str]]] = {
    "trend_regime_started": _trend_regime_started,
    "range_regime_ended": _range_regime_ended,
    "funding_extreme_normalized": _funding_extreme_normalized,
    "lsr_extreme_normalized": _lsr_extreme_normalized,
    "crowd_divergence_normalized": _crowd_divergence_normalized,
}

# Declared labels that are intentionally NOT evaluated this slice, each with the honest reason. They
# are known (so the drift-lock test passes) but never fire — the P1 lane is a visible paper tiger for
# the weapons that declare only these, until a follow-up slice rehydrates the missing anchors.
_UNEVALUABLE: Mapping[str, str] = {
    # HTF-bias flips — need a dedicated bias boolean; the only manage-time proxy is the continuous
    # soft-momentum evidence (a P3 conviction read), and driving a P1 hard exit from it would both
    # dualize that soft signal and hair-trigger P1 on a healthy pullback.
    "htf_trend_bias_flipped": "needs an HTF trend-bias boolean (soft-momentum conflation = P1 misfire)",
    "downtrend_bias_flipped": "needs an HTF trend-bias boolean (soft-momentum conflation = P1 misfire)",
    "trend_alignment_ended": "needs an HTF trend-alignment boolean (soft-momentum conflation = P1 misfire)",
    # Positioning hair-triggers — cross a near-neutral band of a mean-oscillating field with no
    # weapon-provided noise margin; a bare crossing would hair-trigger a P1 full-exit.
    "funding_left_flat_pocket": "crossing a near-zero funding flat band is a P1 hair-trigger (no hysteresis)",
    "taker_flow_left_fade_side": "crossing the ~1.0 taker mean is a P1 hair-trigger (no noise margin)",
    # Structure/geometry — need an entry-time anchor price/pattern (geometry_ref) that the manage
    # frame does not rehydrate.
    "closed_bar_invalidates_structure": "swing-geometry rule not rehydrated; the boundary breach is now owned by STRUCTURAL_INVALIDATION with CLOSED-BAR confirmation (2026-07-23), which subsumes the closed-bar boundary check",
    "closed_bar_traverses_fvg_far_edge": "needs the FVG far-edge price (entry geometry_ref, not rehydrated)",
    "closed_bar_loses_projected_trendline": "needs the projected (time-varying) trendline price (not rehydrated)",
    "session_poc_touched": "needs the session-POC anchor price (entry geometry_ref, not rehydrated)",
    "reversal_structure_failed": "needs the entry reversal-structure anchor (not rehydrated)",
    "pullback_swing_failed": "needs the entry pullback-swing anchor (not rehydrated)",
    "rejection_extreme_failed": "needs the entry rejection-extreme anchor (not rehydrated)",
    # Options-pin thesis (R_gex_reversal_scalp) — both need inputs that live OUTSIDE the manage
    # frame: the option expiry instant and the pin coordinate are read at scan time from the GEX
    # observation plane (``app/gamma_pin.py``), and neither the frame nor the charter rehydrates
    # them. Approximating either would be worse than deferring: a wrong expiry would FULL_EXIT a
    # live thesis, and "the pin moved" cannot be judged at all without the entry-time coordinate.
    "expiry_passed": "needs the entry option-expiry instant (scan-time GEX fact, not rehydrated)",
    "pin_coordinate_moved": "needs the entry max-pain coordinate + a manage-time re-read (not rehydrated)",
    "band_extreme_failed": "needs the entry channel-band edge (Keltner/VWAP band, not rehydrated)",
    "squeeze_break_failed": "needs the entry squeeze-break anchor (not rehydrated)",
    "supertrend_flip_reversed": "needs the entry supertrend state (not rehydrated)",
    "pattern_invalidation_boundary_recovered": "needs the pattern-retest boundary anchor (not rehydrated)",
    "level_target_became_unavailable": "needs the pattern-retest level anchors (not rehydrated)",
    "impulse_origin_failed": "needs the entry impulse-origin anchor (not rehydrated)",
    "dead_cat_bounce_reclaimed_ema20": "needs the entry EMA20 reference (not rehydrated)",
    # Volume — need the entry relative-volume baseline (the RVOL reference at detection).
    "relative_volume_faded": "needs the entry relative-volume baseline (not rehydrated)",
    "flip_relative_volume_faded": "needs the entry relative-volume baseline (not rehydrated)",
    "relative_volume_became_climax_like": "needs the entry relative-volume baseline (not rehydrated)",
    # Execution-cost consumed — a "remaining distance to targets[0] < round-trip fee" check would
    # FULL_EXIT in the razor band just below the first target, preempting the DESIGNED TP1 partial +
    # runner (the runtime always leaves a residual runner, tp1_scaleout in [0.3, 0.7]) and thus
    # capping every winner ~a round-trip before its first target — a "let winners run" violation
    # (Goal §6). Firing it correctly needs a no-runner / terminal-target signal the frame lacks.
    "target_distance_consumed_by_execution_cost": "remaining-to-targets[0] check preempts the TP1 partial+runner (needs a terminal/no-runner signal)",
    "mean_distance_consumed_by_execution_cost": "remaining-to-targets[0] check preempts the TP1 partial+runner (needs a terminal/no-runner signal)",
    "fade_distance_consumed_by_execution_cost": "remaining-to-targets[0] check preempts the TP1 partial+runner (needs a terminal/no-runner signal)",
    "execution_cost_consumed_measured_move": "remaining-to-targets[0] check preempts the TP1 partial+runner (needs a terminal/no-runner signal)",
}


def known_disqualifier_labels() -> frozenset[str]:
    """Every disqualifier label this module knows (registered ∪ explicitly-unevaluable).

    The drift-lock test asserts every label declared across the weapon blueprints + geometry
    primitives is a member, so a NEW weapon that adds an unmapped label fails the test rather than
    silently becoming an ``unknown_disqualifier`` paper tiger at runtime.
    """
    return frozenset(_REGISTERED) | frozenset(_UNEVALUABLE)


def unevaluable_disqualifier_labels() -> Mapping[str, str]:
    """The declared-but-unevaluable P1 labels (paper tigers) with their honest deferral reason.

    Read-only view of :data:`_UNEVALUABLE`. This is the BUILD-level paper-tiger surface M9-c
    attribution reports: a label here is in the disqualifier vocabulary but structurally cannot fire
    in this build (its entry-time anchor is not rehydrated at manage time). Per-decision skip traces
    (which of these a specific tick co-declared) are NOT durable — the M9-a decision record carries
    situation values only, not the ``unevaluable:`` evidence annotation — so attribution surfaces the
    build-global set here rather than per position. Rehydrating the anchors (42i-e follow-up ②) is
    what shrinks this set; a future record-expansion slice would make it per-decision.
    """
    return dict(_UNEVALUABLE)


def _registered_missing_reason(label: str, ctx: _DisqInput) -> Optional[str]:
    if label == "trend_regime_started":
        if not _resolvable(ctx.current_regime):
            return "current_regime_unavailable"
        if not _resolvable(ctx.birth_regime):
            return "birth_regime_unavailable"
    elif label == "range_regime_ended":
        if not _resolvable(ctx.birth_regime):
            return "birth_regime_unavailable"
        if not _resolvable(ctx.current_regime):
            return "current_regime_unavailable"
    elif label == "funding_extreme_normalized":
        if _finite(ctx.funding_rate) is None:
            return "funding_rate_unavailable"
        if ctx.bars_held is None:
            return "bars_held_unavailable"
    elif label == "lsr_extreme_normalized":
        lsr = _finite(ctx.long_short_ratio)
        if lsr is None or lsr <= 0:
            return "long_short_ratio_unavailable"
        if ctx.bars_held is None:
            return "bars_held_unavailable"
    elif label == "crowd_divergence_normalized":
        if _finite(ctx.crowd_divergence_z) is None:
            return "crowd_divergence_unavailable"
        if ctx.bars_held is None:
            return "bars_held_unavailable"
    return None


def evaluate_disqualifier_situations(
    frame: ManageFrame,
    declared_labels: Tuple[str, ...],
    *,
    current_regime: Optional[MarketRegime],
    birth_regime: Optional[MarketRegime],
    funding_rate: Optional[float] = None,
    long_short_ratio: Optional[float] = None,
    crowd_divergence_z: Optional[float] = None,
    bars_held: Optional[int] = None,
    config: Optional[DisqualifierConfig] = None,
) -> ProducerEvaluationBatchV1:
    """Evaluate every declared disqualifier and its aggregate without collapsing missing to false.

    Returns a single-element tuple (the P1 fact) when at least one *registered, evaluable* predicate
    fires, else an empty tuple. The fact's ``evidence_refs`` list every fired label with its input
    value AND annotate every co-declared skipped label (``unevaluable:`` / ``unknown_disqualifier:``)
    so M9 attribution sees which of the weapon's declared kills are paper tigers. A declared label
    that is neither registered nor known is a visible ``unknown_disqualifier`` skip, never a fact.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    resolved_config = config or DisqualifierConfig()
    position = frame.position
    ctx = _DisqInput(
        side=position.side,
        mark=frame.mark_price,
        entry=position.entry_price,
        current_regime=current_regime,
        birth_regime=birth_regime,
        funding_rate=funding_rate,
        long_short_ratio=long_short_ratio,
        crowd_divergence_z=crowd_divergence_z,
        bars_held=bars_held,
        config=resolved_config,
    )

    fired_refs: List[str] = []
    skip_refs: List[str] = []
    rows = []
    seen: set[str] = set()
    for label in declared_labels:
        name = label.strip()
        if not name or name in seen:
            continue  # a blueprint would never duplicate, but keep evidence_refs unique defensively
        seen.add(name)
        predicate = _REGISTERED.get(name)
        if predicate is not None:
            detail = predicate(ctx)
            if detail is not None:
                ref = f"disqualifier:{name}:{detail}"
                fired_refs.append(ref)
                rows.append((f"label:{name}", None, PredicateState.FIRED, "predicate_true", (ref,)))
            else:
                missing = _registered_missing_reason(name, ctx)
                rows.append((
                    f"label:{name}",
                    None,
                    PredicateState.UNEVALUABLE if missing else PredicateState.NOT_FIRED,
                    missing or "predicate_false",
                    (),
                ))
        elif name in _UNEVALUABLE:
            skip_refs.append(f"unevaluable:{name}")
            rows.append((f"label:{name}", None, PredicateState.UNEVALUABLE, _UNEVALUABLE[name], ()))
        else:
            skip_refs.append(f"unknown_disqualifier:{name}")
            rows.append((f"label:{name}", None, PredicateState.UNEVALUABLE, "unknown_disqualifier", ()))

    aggregate_state = (
        PredicateState.FIRED
        if fired_refs
        else (
            PredicateState.UNEVALUABLE
            if rows and any(row[2] is PredicateState.UNEVALUABLE for row in rows)
            else PredicateState.NOT_FIRED
        )
    )
    evidence = (f"frame:{frame.frame_id}", *fired_refs, *skip_refs) if fired_refs else ()
    rows.append((
        "thesis_disqualifier_fired",
        Situation.THESIS_DISQUALIFIER_FIRED,
        aggregate_state,
        "one_or_more_declared_predicates_fired" if fired_refs else (
            "declared_predicate_unevaluable"
            if aggregate_state is PredicateState.UNEVALUABLE
            else ("no_declared_predicates" if not rows else "all_declared_predicates_false")
        ),
        evidence,
    ))
    return build_producer_batch(
        producer_id="manage.disqualifier",
        producer_version="disqualifier.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "declared_labels": declared_labels,
            "current_regime": current_regime,
            "birth_regime": birth_regime,
            "funding_rate": funding_rate,
            "long_short_ratio": long_short_ratio,
            "crowd_divergence_z": crowd_divergence_z,
            "bars_held": bars_held,
            "config": resolved_config,
        },
        rows=rows,
    )


def classify_disqualifier_situations(
    frame: ManageFrame,
    declared_labels: Tuple[str, ...],
    **kwargs,
) -> Tuple[SituationFact, ...]:
    """Compatibility fact projection of :func:`evaluate_disqualifier_situations`."""

    return evaluate_disqualifier_situations(frame, declared_labels, **kwargs).facts


__all__ = [
    "DisqualifierConfig",
    "classify_disqualifier_situations",
    "evaluate_disqualifier_situations",
    "known_disqualifier_labels",
]
