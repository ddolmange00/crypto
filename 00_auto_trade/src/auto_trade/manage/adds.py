"""Pure P5 add-precondition classifier: ``ManageFrame`` + reads -> ADD ``SituationFact`` (42i-f).

Goal.md §3 lists two P5 planned-add situations; this module is their producer:

* ``PLANNED_LADDER_READY``  — the scenario's planned (unconsumed) add leg's price band was reached
                              AND a shallow-pullback-then-resume was confirmed (터치≠확정, 확인봉 필요).
* ``PYRAMID_PROOF_READY``   — a *proven winner* (favorable_r past the proof threshold) with
                              thesis-aligned momentum gave back only a shallow retrace and resumed.

Both consume the SAME scenario add leg (a candidate carries at most one ``LegRole.ADD`` leg —
roles are unique, scenario/models.py), so they are two *triggers* for one planned add; the resolver
selects one ``ADD_PARTIAL`` action either way. The add is a **conditional split, never a martingale**
(feedback_scale_in_conditional_not_martingale): every fire requires a PRE-PLANNED unconsumed leg,
an intact thesis, and a CONFIRMED resume bar — an unplanned average-down, a bare level touch, or a
loser add can structurally never produce a fact here.

## Lattice reachability (2-lens finding — documented, not silent)

Under the Goal §2 lattice (P3/P4 > P5 ADD), ``PYRAMID_PROOF_READY`` is currently **suppressed as the
RESOLVED action**: whenever it would fire (``favorable_r >= pyramid_proof_r`` = 1.0R, momentum
aligned, shallow retrace) the SAME reads force a strictly higher-priority soft fact. The PRIMARY
suppressor is ``BREAKEVEN_EARNED`` (P3) — it fires at ``favorable_r >= be_earn_r`` (1.0R, the SAME
threshold as ``pyramid_proof_r``) whenever the stop has not yet ratcheted to breakeven; additionally
a retrace in ``[0.2, 0.5]`` fires ``TREND_ALIVE`` (P4) and a retrace in ``(0.5, 1.0]`` fires
``EXHAUSTION_GIVEBACK`` (P3). Any of these outranks P5, so the resolver elects it and demotes PYRAMID
into ``suppressed_situations`` (still M9-visible telemetry). This is FAIL-SAFE (a winner is
held/protected, never force-added) and by design for now: adding to a winner is deferred to the
``SECONDARY_SIGNAL_SUPPORTS`` (#20) conviction-upgrade path (M6). ``PLANNED_LADDER_READY`` IS
reachable in its intended regime — an underwater pullback rung (``favorable_r <= 0`` so no payoff
soft fact competes). Making the pyramid path *selectable* is a lattice-reordering / conviction-seam
decision (owner + independent-stack call), out of this slice's producer scope; the producer is kept
correct and ready for that decision.

## Goal §4.3 preconditions (ALL required — a miss ABSTAINS, 결측=발화 없음)

1. an unconsumed planned add leg exists (``planned_add_leg is not None`` — the caller passes the
   scenario's ``LegRole.ADD`` leg only when its durable leg runtime is not yet FILLED);
2. thesis intact — NO hard fact fired this tick (``hard_fact_present`` is False). A hard fact means
   liquidation / kill / structural-invalidation / protection-debt / scenario-expiry / tp1 / time
   budget — any of which the lattice would rank above a P5 add anyway, but the producer abstains
   *outright* so an add fact is never even journaled beside a hard exit (Goal §4.3-2/4);
3. no unknown orders (``has_unknown_orders`` is False — Goal §4.3-4, risk increase forbidden while a
   reconcile is pending);
4. the trigger: LADDER = the leg band reached + a confirmed dip-hold-resume bar; PYRAMID = winner
   proof + momentum proof + a shallow peak retrace + a confirmed resume bar.

## 05 / 08 boundary (judgment 3)

Pre-fill multi-leg entry (LEG1 + a planned LEG2/ADD scale-in filled during the ENTRY phase) is owned
by **05 (entry lane)** — those legs open their own positions. This module owns only the **post-fill
08 ADD lane**: growing an ALREADY-OPEN position by consuming the scenario's reserved ``LegRole.ADD``
leg (the physical order + effect-store blend re-parent to the PARENT position, judgment 2). The P5
add here is a fresh 06 re-approval (Goal §4.3-5), not a resting-leg fill.

**L4 JUDGMENT (42i-g review — DORMANT latent coupling, no code change):** the 05 entry lane routes a
``LegRole.ADD`` intent to ``evaluate_entry_intent`` (isolated sizing, ``app/entry_service.py``), NOT
the R4'' blended re-check ``evaluate_management_intent`` this 08 lane uses. This is NOT a live gap:
(a) no producer currently emits a ``LegRole.ADD`` ENTRY intent (the 05 LEG2 path is unwired); and
(b) a 05 LEG2 carries its OWN ``leg_id`` -> a DISTINCT position_id -> the effect-store blend (keyed on
``leg_id``) opens a SEPARATE isolated position (its own liquidation buffer), never a blend into LEG1.
So there is no blended-buffer bypass today. **Lock when a 05 LEG2 producer is wired**: if that producer
is ever meant to BLEND into the parent (reuse LEG1's ``leg_id``), it MUST route through
``evaluate_management_intent`` (the blended R4'' gate), not ``evaluate_entry_intent`` — else it forks
the blended-liquidation SSOT. Fixing it now would be dead code (no producer to gate).

## Not price-move-alone (대표님 2026-07-17: "레벨 터치 즉시 매수 금지")

A bare touch of the add level never fires. LADDER requires the last CLOSED bar to have dipped INTO
the band, closed back on the thesis side of the band floor (held), AND closed in the thesis
direction (a resume bar). PYRAMID additionally requires the R-space retrace from the peak to sit
inside ``[rebound_retrace_min_r, rebound_retrace_max_r]`` (a *shallow* pullback — not a new high, not
a trend-breaking collapse) — the V2 ``pyramiding_engine.is_rebound_confirmed`` 4-condition rebound
prior (``trade/manage/pyramiding_engine.py`` reference only, never imported), re-expressed in the V3
price-based R unit the manage tick already computes.

No I/O, no env, no order submission — only reads the frame + already-computed scalars + closed bars.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import List, Optional, Tuple

from auto_trade.manage.ports import ManageFrame
from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.soft_facts import _finite
from auto_trade.observe.indicators import confirmed_swing_highs, confirmed_swing_lows
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side


@dataclass(frozen=True)
class AddConfig:
    """Validated P5 add-precondition thresholds (SoftFactConfig/PayoffConfig pattern).

    Every default cites a documented basis (0-A: not intuited constants) and is a forward-reweight /
    tuning target (09 IC), the same discipline as the conviction/soft-fact priors.
    """

    # PYRAMID winner-proof threshold in the price-based R unit. V2 Turtle lineage = add to a winner
    # once it is +1R (``trade/manage/breakeven_r.py`` trigger_multiple default 1.0R, reference only).
    # Strictly above the lifecycle proof gate (0.5) so a pyramid needs a *strong* proof, not the mere
    # PROOF the runner reaches at 0.5R.
    pyramid_proof_r: float = 1.0
    # PYRAMID 끝물 upper cap (대표님 실패① "끝물에 불타기 금지"): a pyramid abstains once favorable_r is
    # ABOVE this — the easy move is already spent, an add here chases the exhausted tail. 2.0R = TWICE
    # the proof gain = the Turtle "add only in the early trend" window (adds happen in the first ~2 units
    # of a move, not at its tail); beyond it the reward-vs-remaining-runway inverts ("don't chase
    # extended moves"). Lowered 3.0->2.0 on the 2-lens review (a 2.9R add is a late-tail chase). The
    # STRUCTURAL 끝물 guards (barrier-room + adverse-context exclusion + the continuation forward-barrier
    # requirement, threaded by the caller) are the primary defense; this absolute cap is the backstop.
    # A forward-reweight (09 IC) paper-tune target.
    pyramid_favorable_max_r: float = 2.0
    # PYRAMID shallow-retrace band (peak - current, in R). V2 rebound band
    # ``CRYPTO_ADDON_REBOUND_RETRACE_MIN_R`` / ``..._MAX_R`` defaults 0.2 / 1.0
    # (``trade/manage/pyramiding_engine.py::_rebound_retrace_band``, reference only): below the min is
    # "no pullback / new high" (do not chase), above the max is "trend broken" (do not add).
    rebound_retrace_min_r: float = 0.2
    rebound_retrace_max_r: float = 1.0
    # Confirmed-swing half-window for the PYRAMID dynamic add band anchor — V2/PayoffConfig
    # swing_pivot_k = 2 (parity with the trail's structure anchor, no new constant).
    swing_pivot_k: int = 2
    # --- Dynamic composite add-favorability (대표님 2026-07-21: "실제 트레이더처럼 ... 진짜 동적으로") ---
    # The band-reach + dip-hold-resume structural precondition is only the "consider this add" trigger;
    # whether to actually add is a DYNAMIC composite of the-moment reads (thesis signal strength /
    # trend regime / US-macro), blended CONTINUOUSLY — not one fixed threshold on one factor. The blend
    # (:func:`add_favorability`) must clear ``favorability_floor`` for a rung to fire; below it the add
    # ABSTAINS (애매/나쁨 = 스킵) and setup COLLAPSE is handled upstream by the <=P2 blocking-fact gate
    # (붕괴 = 청산). ``0.0`` floor = block a NET-ADVERSE composite (the martingale guard: "동적 판단이
    # 나쁘면 add 안 함"); an absent composite (no evaluable read at all) FAIL-CLOSES the add (판단
    # 불가 = add 안 함 — a 2nd entry needs a the-moment judgment; with none, don't add). Weights grade
    # the reads by evidence strength, mirroring the
    # conviction group-weight hierarchy: the strategy's own multi-group conviction is primary, the
    # trend-continuation regime secondary, the US-macro a tertiary nudge (risk_score.py docstring).
    # Floor + weights are documented forward-reweight targets (09 IC), tightened on paper data, not
    # intuited constants (feedback_run_on_paper_not_kill_on_offline: start permissive, tune live).
    favorability_floor: float = 0.0
    favor_weight_conviction: float = 1.0
    favor_weight_regime: float = 0.5
    favor_weight_macro: float = 0.3

    def __post_init__(self) -> None:
        if (
            isinstance(self.pyramid_proof_r, bool)
            or not isinstance(self.pyramid_proof_r, (int, float))
            or not math.isfinite(self.pyramid_proof_r)
            or self.pyramid_proof_r <= 0
        ):
            raise ValueError("pyramid_proof_r must be finite and positive")
        if (
            isinstance(self.pyramid_favorable_max_r, bool)
            or not isinstance(self.pyramid_favorable_max_r, (int, float))
            or not math.isfinite(self.pyramid_favorable_max_r)
            or self.pyramid_favorable_max_r <= self.pyramid_proof_r
        ):
            raise ValueError("pyramid_favorable_max_r must be finite and above pyramid_proof_r")
        for name in ("rebound_retrace_min_r", "rebound_retrace_max_r"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be finite and non-negative")
        if self.rebound_retrace_min_r >= self.rebound_retrace_max_r:
            raise ValueError("rebound_retrace_min_r must be below rebound_retrace_max_r")
        if isinstance(self.swing_pivot_k, bool) or not isinstance(self.swing_pivot_k, int) or self.swing_pivot_k < 1:
            raise ValueError("swing_pivot_k must be an integer of at least one")
        if (
            isinstance(self.favorability_floor, bool)
            or not isinstance(self.favorability_floor, (int, float))
            or not math.isfinite(self.favorability_floor)
            or not -1.0 <= float(self.favorability_floor) <= 1.0
        ):
            raise ValueError("favorability_floor must be finite in [-1, 1]")
        for name in ("favor_weight_conviction", "favor_weight_regime", "favor_weight_macro"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be finite and non-negative")
        if self.favor_weight_conviction + self.favor_weight_regime + self.favor_weight_macro <= 0:
            raise ValueError("favor weights must sum to a positive total")


@dataclass(frozen=True)
class PlannedAddLeg:
    """An unconsumed ADD permission (its identity + OPTIONAL ladder band).

    ``leg_id`` is the consumption-bookkeeping identity — 06's ``leg_already_consumed`` keys on it
    (a plain set membership, NOT a scenario-store lookup — judgment 2), NOT the parent position leg.

    ``band`` (2026-07-23 #1-body — PYRAMID 부활): the planned LADDER rung's ``(low, high)`` when the
    scenario carries a fee-covered ``LegRole.ADD`` rung; **``None`` = a PERMISSION-ONLY add plan** — the
    weapon is PYRAMID-eligible (MOMENTUM/CONTINUATION) but has NO fee-covered ladder rung. A
    permission-only plan gates PYRAMID_PROOF_READY (which anchors its OWN dynamic band, ``pyramid_add_band``)
    but NOT PLANNED_LADDER_READY (a pullback rung needs a real fee-covered band — and the ladder rung is
    adverse-selected, ladder.py:121-134, so it is deliberately NOT synthesized). The mere presence of a
    ``PlannedAddLeg`` (band or permission) IS the "unconsumed plan exists" precondition (Goal §4.3-1).
    """

    leg_id: str
    band: Optional[Tuple[float, float]]
    # Persisted fixed reward coordinate for this plan, already reduced to the conservative
    # band edge nearest entry (LONG low / SHORT high). ``None`` is legal for a genuine
    # open-runway/signal-only plan. It travels with the rung so TP1-consumption display state
    # cannot silently erase the ADD's own payoff proof.
    target_near_edge: Optional[float] = None
    # Birth-plan LEG1 edge used by the ladder's marginal fee-benefit proof (LONG low / SHORT
    # high). None marks a permission-only PYRAMID plan, whose economics are target/proof driven.
    ladder_entry_near_edge: Optional[float] = None

    def __post_init__(self) -> None:
        leg_id = self.leg_id.strip()
        if not leg_id:
            raise ValueError("planned_add_leg_id must be non-empty")
        object.__setattr__(self, "leg_id", leg_id)
        band = self.band
        if band is not None:
            if not isinstance(band, tuple) or len(band) != 2:
                raise ValueError("band must be a (low, high) tuple or None")
            low, high = band
            for value in (low, high):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or value <= 0
                ):
                    raise ValueError("band bounds must be finite and positive")
            if not low < high:
                raise ValueError("band low must be below high")
            object.__setattr__(self, "band", (float(low), float(high)))
        target = self.target_near_edge
        if target is not None:
            if (
                isinstance(target, bool)
                or not isinstance(target, (int, float))
                or not math.isfinite(target)
                or target <= 0
            ):
                raise ValueError("target_near_edge must be finite and positive")
            object.__setattr__(self, "target_near_edge", float(target))
        ladder_entry = self.ladder_entry_near_edge
        if ladder_entry is not None:
            if (
                isinstance(ladder_entry, bool)
                or not isinstance(ladder_entry, (int, float))
                or not math.isfinite(ladder_entry)
                or ladder_entry <= 0
            ):
                raise ValueError("ladder_entry_near_edge must be finite and positive")
            if self.band is None:
                raise ValueError("ladder_entry_near_edge requires a concrete ladder band")
            object.__setattr__(self, "ladder_entry_near_edge", float(ladder_entry))


def _resume_bar(side: Side, candle: CandleBar) -> bool:
    """A confirmed bar closing in the thesis direction (a resume bar, not a bare touch).

    LONG = a bullish close (``close > open``); SHORT = a bearish close. This is the '확인봉' the
    pullback-resume requires so a level touch alone never fires an add.
    """
    if side is Side.LONG:
        return candle.close > candle.open
    return candle.close < candle.open


# Float-boundary tolerance so a retrace at exactly ``min_r`` (e.g. ``1.2 - 1.0`` = 0.19999… in IEEE
# float) is not rejected by the comparison (grok S3).
_RETRACE_EPS = 1e-9


def _ladder_dip_hold_resume(
    side: Side, band: Tuple[float, float], candle: CandleBar
) -> bool:
    """LADDER confirmation: the last closed bar dipped INTO the rung, CLOSED INSIDE it, and resumed.

    LONG: the bar's low reached at/through the band top (``low <= high`` — a dip into the rung), its
    close sits INSIDE the band (``low <= close <= high``), and it closed bullish (resume). SHORT
    mirrors. A price that merely touched the rung without a holding resume bar does NOT confirm
    (터치≠확정).

    Stale-retouch guard (grok S2-2): requiring the close INSIDE the band (not merely ``>= low``) makes
    the confirmation stateless-stale-safe — if price dipped, resumed, then EXITED the band, the next
    bar to close does so OUTSIDE the band, so the latest confirmed bar's close is no longer in-band
    and a bare live-mark re-entry cannot reuse the old confirmed bar. A fresh in-band-close bar is
    required to re-confirm. Trade-off: a strong bar that reclaims ABOVE the band (close > high) is
    treated as a breakout, not a rung resume — conservative for a risk increase (deliberate).
    """
    low, high = band
    close_in_band = low <= candle.close <= high
    if side is Side.LONG:
        dipped = candle.low <= high
    else:
        dipped = candle.high >= low
    return dipped and close_in_band and _resume_bar(side, candle)


def _pyramid_retrace_ok(
    favorable_r: Optional[float], max_favorable_r: Optional[float], config: AddConfig
) -> bool:
    """A shallow peak retrace inside ``[min_r, max_r]`` (V2 rebound band), else False.

    Peak is normalized against the current read (``peak = max(peak, fav)``) exactly as the lifecycle
    reducer / soft giveback do, so observation lag never manufactures a negative retrace. The band
    comparison carries a small float epsilon so a retrace at exactly the min/max boundary is not
    rejected by IEEE rounding (grok S3). False when either R read is missing/non-finite (unevaluable
    — the pyramid then abstains, 결측=발화 없음).
    """
    fav = _finite(favorable_r)
    peak_raw = _finite(max_favorable_r)
    if fav is None or peak_raw is None:
        return False
    peak = max(peak_raw, fav)
    retrace = peak - fav
    return (
        config.rebound_retrace_min_r - _RETRACE_EPS
        <= retrace
        <= config.rebound_retrace_max_r + _RETRACE_EPS
    )


def add_favorability(
    conviction_delta: Optional[float],
    regime_alignment: Optional[float],
    macro_bias: Optional[float],
    config: AddConfig,
) -> Optional[float]:
    """The dynamic composite add-favorability ∈ [-1, +1] (present-only weighted mean), or None.

    Blends the-moment thesis reads the way a discretionary trader weighs a scale-in — signal strength
    (``conviction_delta``, the strategy's own multi-group conviction), trend context
    (``regime_alignment``: +1 trend-aligned continuation, -1 a regime in transition, 0 range) and the
    US-macro nudge (``macro_bias`` ∈ {-1, 0, +1}). Each is oriented so ``+`` favors the add. Missing
    reads (``None`` / non-finite) are DROPPED and the remaining weights renormalized (a neutral 0 IS a
    present read, an absent one is not — same missingness discipline as the conviction synthesizer).
    All-missing -> ``None`` (unevaluable: the caller then FAIL-CLOSES the add — no 2nd entry without a
    dynamic read). This is a CONTINUOUS blend of multiple factors, never one fixed threshold on one
    factor (대표님: "뭐 하나
    정해서 하는 게 아니라 진짜 동적으로").
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    pairs = (
        (_finite(conviction_delta), config.favor_weight_conviction),
        (_finite(regime_alignment), config.favor_weight_regime),
        (_finite(macro_bias), config.favor_weight_macro),
    )
    acc = 0.0
    wsum = 0.0
    for value, weight in pairs:
        if value is None or weight <= 0:
            continue
        v = -1.0 if value < -1.0 else 1.0 if value > 1.0 else value
        acc += v * weight
        wsum += weight
    if wsum <= 0:
        return None
    blended = acc / wsum
    return -1.0 if blended < -1.0 else 1.0 if blended > 1.0 else blended


def _favorability_permits_add(favorability: Optional[float], config: AddConfig) -> bool:
    """The composite gate (FAIL-CLOSED): an unevaluable composite blocks; a present one must clear the floor.

    대표님 2026-07-21 ("판단 불가면 2차 add 안 함"): the 2nd entry IS a discretionary the-moment
    judgment, so with NO evaluable dynamic read (``None`` — conviction, regime, AND macro all absent)
    the conservative default is to NOT add (fail-CLOSED), never a permissive fall-through. A present
    composite BELOW the floor also abstains (애매/나쁨 = 스킵 — the martingale guard "동적 판단이
    나쁘면 add 안 함"); at/above the floor it is permitted. This gate is layered ON TOP of the
    structural preconditions (planned leg / pullback band / dip-hold-resume / thesis-intact), which
    still gate independently — fail-closed here means "no add without a dynamic score", it does NOT
    replace or weaken the structure.
    """
    fav = _finite(favorability)
    if fav is None:
        return False  # unevaluable dynamic judgment -> fail-closed (대표님: 판단 불가면 add 안 함)
    return fav >= config.favorability_floor


def _is_pullback_band(side: Side, band: Tuple[float, float], entry: float) -> bool:
    """A LADDER rung must be a PULLBACK zone relative to the average entry (grok S2-1).

    LONG: the rung reaches at/below entry (``band_low <= entry``). SHORT: the rung reaches at/above
    entry (``band_high >= entry``). This is an early structural classifier only; the 06/current-fill
    fee gate prices the conservative whole-band edge against the actual average and rejects any
    straddling zone whose loss-side fill would worsen it.
    """
    band_low, band_high = band
    if side is Side.LONG:
        return band_low <= entry
    return band_high >= entry


def classify_add_situations(
    frame: ManageFrame,
    *,
    planned_add_leg: Optional[PlannedAddLeg],
    has_unknown_orders: bool,
    blocking_fact_present: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    momentum_value: Optional[float],
    candles: Sequence[CandleBar],
    config: AddConfig,
    favorability: Optional[float] = None,
    continuation_break: bool = False,
    barrier_room_ok: bool = False,
    forward_barrier: bool = False,
    pyramid_blocked_by_adverse_context: bool = False,
) -> Tuple[SituationFact, ...]:
    """Emit the concurrent P5 add situation facts for one position on one tick (pure, no I/O).

    Returns an empty tuple unless every Goal §4.3 precondition holds (unconsumed planned leg, intact
    thesis, no unknown orders) AND a trigger confirms with a resume bar. LADDER and PYRAMID are not
    mutually exclusive; the resolver selects the single ``ADD_PARTIAL`` action. The caller
    concatenates these onto the hard/soft/disqualifier facts before resolving.

    ``blocking_fact_present`` is the generalized thesis-intact gate (grok S1-2): the caller sets it
    when ANY fact of priority <= P2 (forced-reduce-and-above — a hard fact OR a P1 thesis
    disqualifier OR any future adverse producer) fired this tick, so an add is never even PRODUCED
    beside a compromised thesis (not merely lattice-suppressed at execution). P3+ facts (TP1 /
    exhaustion / hold) do not block production — the lattice ranks them ahead at resolve time.

    ``favorability`` (대표님 2026-07-21) is the-moment DYNAMIC composite read (:func:`add_favorability`
    of conviction / regime / macro) the caller computes. Band-reach + dip-hold-resume is only the
    "consider" trigger; a NET-ADVERSE composite (below ``config.favorability_floor``) ABSTAINS both
    triggers (애매/나쁨 = 스킵; the martingale guard is this dynamic judgment, not a separate gate).
    ``None`` (unevaluable — no dynamic read at all) FAIL-CLOSES: the add abstains (대표님: 판단 불가면
    2차 add 안 함). The structural preconditions above still gate independently.

    ``continuation_break`` / ``barrier_room_ok`` / ``forward_barrier`` / ``pyramid_blocked_by_adverse_
    context`` (B1, the caller computes them from the structure engine
    :func:`~auto_trade.manage.barrier_facts.pyramid_structure_reads` + the firing fact set) gate the
    PYRAMID trigger ONLY (LADDER is untouched). ALL default to the SAFE (fail-closed) value so a caller
    that omits them can never fire a pyramid it did not vet:
    * ``continuation_break`` (default ``False``) — a decisive thesis-direction close through a major
      level: a SECOND structure-confirmed fire mode beside pullback-resume (§3.3).
    * ``barrier_room_ok`` (default ``False`` = fail-closed) — the nearest opposing major barrier ahead
      has ≥ the ATR runway (or is clear); the caller fails it closed on an unusable book. Required by BOTH
      modes.
    * ``forward_barrier`` (default ``False``) — there IS a defined next objective ahead. Required by the
      CONTINUATION mode only (no blue-sky blow-off chase, 2-lens review); the pullback mode ignores it.
    * ``pyramid_blocked_by_adverse_context`` (default ``False``) — a P3 caution/adverse fact that reaches
      the augmentation lane (``EXHAUSTION_GIVEBACK`` / ``PROFIT_BARRIER_REJECTION`` / ``REGIME_TRANSITION``
      / ``TIME_BUDGET_EXHAUSTED`` / ``EVENT_WINDOW_APPROACHING`` — all P3, so NOT caught by the ≤P2
      ``blocking_fact_present`` gate, yet each can soften to a benign TIGHTEN elect the pyramid would ride
      beside) fired this tick; a pyramid abstains so it never adds into an exhausting / reversing / regime-
      shifting / time-spent / event-approaching context (반전·끝물 신호).
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    # Goal §4.3 common gate: an unconsumed planned add leg, an intact thesis (no <=P2 blocking fact
    # this tick), and no unknown orders. A martingale (no planned leg) is blocked here outright.
    if planned_add_leg is None or has_unknown_orders or blocking_fact_present:
        return ()
    # Dynamic composite gate (FAIL-CLOSED): a net-adverse the-moment read abstains outright (the add is
    # never even produced beside an unfavorable dynamic judgment), AND an unevaluable composite (None —
    # no conviction/regime/macro read at all) also abstains here (판단 불가 = add 안 함). The
    # LADDER/PYRAMID structural triggers below only decide WHEN the composite is evaluable and non-adverse.
    if not _favorability_permits_add(favorability, config):
        return ()
    if not candles:
        return ()  # no confirmed bar -> no resume can be proven -> abstain (never a touch-fire)

    position = frame.position
    side = position.side
    last = candles[-1]
    observed_at = frame.observed_at
    frame_ref = f"frame:{frame.frame_id}"
    leg_ref = f"planned_add_leg:{planned_add_leg.leg_id}"
    facts: List[SituationFact] = []

    def _emit(situation: Situation, *evidence: str) -> None:
        facts.append(
            SituationFact(
                situation=situation,
                observed_at=observed_at,
                evidence_refs=(frame_ref, leg_ref, *evidence),
            )
        )

    # PLANNED_LADDER_READY — the mark is at/within the planned rung band, the rung is a PULLBACK zone
    # (not an upward chase, S2-1), AND the last closed bar dipped in, closed inside, and resumed.
    # A PERMISSION-ONLY plan (band None — PYRAMID-eligible, no fee-covered ladder rung) fires no LADDER:
    # a pullback rung needs a real band, and the ladder rung is adverse-selected (ladder.py:121-134).
    mark = frame.mark_price
    if planned_add_leg.band is not None:
        band_low, band_high = planned_add_leg.band
        in_band = band_low <= mark <= band_high
        if (
            in_band
            and _is_pullback_band(side, planned_add_leg.band, position.entry_price)
            and _ladder_dip_hold_resume(side, planned_add_leg.band, last)
        ):
            _emit(
                Situation.PLANNED_LADDER_READY,
                f"mark:{mark}",
                f"band:({band_low},{band_high})",
                "resume_bar:confirmed",
            )

    # PYRAMID_PROOF_READY (B1 structure-confirmed pyramid) — a proven winner (favorable_r AT/past the
    # proof gate, NOT past the 끝물 upper cap) with thesis-aligned momentum, structure CONFIRMED via
    # EITHER (a) a shallow pullback-then-resume OR (b) a decisive thesis-direction continuation break,
    # a resume 확인봉, RUNWAY to the next opposing barrier, and NOT in an exhaustion / opposing-rejection
    # tick. The 끝물 upper cap + exhaustion exclusion + barrier-room gate are 대표님 실패① (끝물 불타기)
    # defenses; the structure-behind stop is 대표님 실패② and lives in the trail (payoff), not here.
    fav = _finite(favorable_r)
    momentum = _finite(momentum_value)
    # §3.3 structure, gated so a blow-off can never masquerade as a continuation (2-lens review):
    #   (a) pullback-resume — a shallow retrace + resume 확인봉 in an ESTABLISHED trend. Clear runway
    #       ahead (no forward barrier) is fine here (a resuming trend runs to new highs), so it needs
    #       only ``barrier_room_ok``.
    #   (b) continuation break — a decisive close through a major level. This REQUIRES a DEFINED forward
    #       objective (``forward_barrier``): breaking the TOP-MOST level into blue sky is a climax /
    #       blow-off at the moment of the break, so a continuation add fires only as a MEASURED move
    #       toward a real next node (``forward_barrier`` AND ``barrier_room_ok``).
    # Both still require the thesis-direction resume 확인봉 (a continuation-break bar is a resume bar by
    # construction, so the gate is a redundant belt for (b) and the sole confirm for (a)).
    pullback_resume = _pyramid_retrace_ok(favorable_r, max_favorable_r, config)
    structure_and_room_ok = (
        (pullback_resume and barrier_room_ok)
        or (continuation_break and forward_barrier and barrier_room_ok)
    )
    if (
        fav is not None
        and config.pyramid_proof_r <= fav <= config.pyramid_favorable_max_r  # §3.2 proof .. 끝물 cap
        and momentum is not None
        and momentum > 0
        and not pyramid_blocked_by_adverse_context  # §3.2 소진/반전/전환/시간소진 배제 (반전 신호에 불타지 않음)
        and structure_and_room_ok                    # §3.2 배리어 여유 + §3.3 (a)|(b) 구조 확인
        and _resume_bar(side, last)                  # 확인봉 필수 (both modes: thesis-direction close)
    ):
        _emit(
            Situation.PYRAMID_PROOF_READY,
            f"favorable_r:{fav}",
            f"max_favorable_r:{_finite(max_favorable_r)}",
            f"momentum_value:{momentum}",
            f"trigger:{'pullback' if pullback_resume else 'continuation'}",
            "resume_bar:confirmed",
        )

    return tuple(facts)


def pyramid_add_band(
    frame: ManageFrame, candles: Sequence[CandleBar], config: AddConfig
) -> Optional[Tuple[float, float]]:
    """The PYRAMID dynamic add band = the recent pullback zone between structure and the mark.

    LONG: ``(latest confirmed swing low below mark, mark)`` — the add fills on a pullback toward the
    freshest support, worst-filling at the current mark (06 F2). SHORT mirrors: ``(mark, latest swing
    high above mark)``. Structure-anchored (no intuited magic): if no confirmed swing sits on the
    protective side, or the resulting band is degenerate, returns ``None`` (the service then journals
    a visible add-band skip rather than fabricating a band). ``candles`` must be closed bars.
    """
    if not candles:
        return None
    mark = frame.mark_price
    side = frame.position.side
    if side is Side.LONG:
        lows = confirmed_swing_lows(candles, config.swing_pivot_k)
        anchor = _latest_on_side(lows, below=mark)
        if anchor is None:
            return None
        low, high = anchor, mark
    else:
        highs = confirmed_swing_highs(candles, config.swing_pivot_k)
        anchor = _latest_on_side(highs, above=mark)
        if anchor is None:
            return None
        low, high = mark, anchor
    if not (math.isfinite(low) and math.isfinite(high) and 0 < low < high):
        return None
    return (float(low), float(high))


def _latest_on_side(
    pivots: Sequence[Tuple[int, float]], *, below: Optional[float] = None, above: Optional[float] = None
) -> Optional[float]:
    """Most recent confirmed pivot strictly on the requested side of the reference (newest first)."""
    for _index, price in reversed(pivots):
        if below is not None and price < below:
            return price
        if above is not None and price > above:
            return price
    return None


__all__ = [
    "AddConfig",
    "PlannedAddLeg",
    "add_favorability",
    "classify_add_situations",
    "pyramid_add_band",
]
