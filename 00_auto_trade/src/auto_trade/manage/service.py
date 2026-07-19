"""Pure one-tick management orchestration: ``ManageFrame`` -> ``ManageTickPlan`` (Goal.md §8).

This is the first consumer of the 08 judgment spine (42a-42g). It composes, with **zero I/O**,
the already-built pure pieces into a single per-position tick plan:

    classify_hard_situations   (42b hard-fact subset: safety/invalidation/forced-reduce/profit)
      -> classify_lifecycle    (42a 7-state reducer, from the frame-derivable inputs)
      -> resolve_manage_action (42c/42f lattice: one action + MF5 route/geometry/idempotency)
      -> intent lane assembler (42f: the typed downstream directive, or a deferred ADD)

The output :class:`ManageTickPlan` is a frozen record the app-layer manage tick (a later slice)
executes: the resolved :class:`~auto_trade.manage.models.ManageDecision`, the assembled
risk-reducing directive (flatten / reduce / tighten / rearm), a structured journal line for
EVERY outcome (HOLD and a deferred ADD included — never a silent no-op), and the
``add_lane_deferred`` flag.

Scope (slice 42i-d soft facts + 42i-e thesis disqualifiers):

* The **five 42i-d soft facts** (BREAKEVEN_EARNED / EXHAUSTION_GIVEBACK / TREND_ALIVE /
  HEALTHY_PULLBACK / REGIME_TRANSITION) are classified from the caller-supplied payoff/context
  reads and concatenated onto the hard subset before the single-action resolve. A caller that
  supplies no soft data keeps the pre-42i-d hard-only path byte-identical (every soft fact
  abstains).
* The **42i-e thesis disqualifiers** (``declared_disqualifiers`` + the positioning/regime
  reads) are evaluated into a single P1 ``THESIS_DISQUALIFIER_FIRED`` (a hard invalidation the
  resolver maps to FULL_EXIT) and concatenated after the soft facts. An empty
  ``declared_disqualifiers`` (an existing caller) yields no disqualifier fact, so that path is
  byte-identical too. When a disqualifier co-fires with STRUCTURAL_INVALIDATION the resolver's
  ``situation.value`` tiebreak elects structural and preserves the disqualifier in
  ``suppressed_situations`` (both are P1 FULL_EXIT, so the action is invariant; M9 reads suppressed).
* Conviction is **consumed from the real 42i-c group-evidence producer** the caller synthesizes
  (no longer a hard neutral default): a live conviction (``n_groups > 0`` and alive) permits the
  resolver's 42d soft alternate; a neutral/absent one (``n_groups == 0``) keeps the conservative
  base action. The flag is derived from the passed ``conviction`` so the seam needs no further
  wiring.
* ``trend_aligned`` for the lifecycle reducer is **derived from the same momentum evidence** the
  TREND_ALIVE soft fact splits on (``momentum_value >= trend_align_min`` — one source, so a proven
  runner with aligned momentum reduces to ``TREND_ALIVE`` instead of a false ``EXHAUSTION``; a
  missing/non-finite momentum leaves it ``None`` and the reducer keeps its conservative fallback).
* The **ADD lane (RISK_INCREASE)** is NOT executed. ``P5`` fact producers (planned ladder /
  pyramid / secondary-signal) are not wired, so no fact resolves to ``ADD_PARTIAL`` — but should
  the route ever appear, this module emits a typed ``add_lane_deferred_42i`` journal skip (a
  visible no-op, never a dead branch or a crash) and a later slice builds the intent.
* ``candles`` must already be sliced to confirmed (closed) bars by the caller (42e contract);
  the service only VALIDATES that (last ``close_time <= frame.observed_at``) and fails closed on
  a violation — feeding an unclosed bar into the payoff/trail math would be a lookahead-class
  error. ``candles`` / ``level_book`` feed the payoff-stop (breakeven / structure-trail) routes
  the soft profit-protect facts reach.

The position ``leg_id`` is owned by the frame (``frame.position.leg_id`` — 42h moved it onto
:class:`~auto_trade.manage.ports.PositionSnapshot` so every downstream builder and journal reads
one identity SSOT). The directive TTL is the only value the frame does not carry (the management
protection window), so it is a required keyword the app-layer tick threads from its protection
expiry.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from auto_trade.levels.models import LevelBook
from auto_trade.manage.classifier import classify_hard_situations
from auto_trade.manage.conviction import Conviction
from auto_trade.manage.disqualifiers import (
    DisqualifierConfig,
    classify_disqualifier_situations,
)
from auto_trade.manage.intent import (
    REASON_ACCEPTED,
    ManageProtectiveDirective,
    build_flatten_directive,
    build_protect_or_exit_directive,
    build_rearm_directive,
    build_reduce_directive,
    build_tighten_directive,
)
from auto_trade.manage.lifecycle import classify_lifecycle
from auto_trade.manage.models import (
    DownstreamRoute,
    ManageAction,
    ManageDecision,
    ProposedGeometry,
    Situation,
)
from auto_trade.manage.payoff import (
    PayoffConfig,
    breakeven_stop,
    runner_trail_stop,
    tp1_scaleout_fraction,
)
from auto_trade.manage.ports import ManageFrame
from auto_trade.manage.priority import resolve_manage_action
from auto_trade.manage.soft_facts import SoftFactConfig, _finite, classify_soft_situations
from auto_trade.observe.models import CandleBar, MarketRegime
from auto_trade.strategy.models import Side

# The ADD lane is deferred to 42i (no P5 fact producer yet); a RISK_INCREASE route is journaled
# with this typed reason rather than dropped or crashed.
REASON_ADD_LANE_DEFERRED = "add_lane_deferred_42i"
# A HOLD / DEFER decision produces no order effect — journaled with this reason.
REASON_HOLD = "hold"
# A profit-protect TIGHTEN_STOP fired but no protective stop candidate could be computed / improved
# (no survived-bar count for BREAKEVEN, no structural anchor for the trail, or no no-retreat gain):
# a visible journaled skip, never a crash or a silent no-op.
REASON_NO_STOP_CANDIDATE = "no_stop_candidate"


@dataclass(frozen=True)
class ManageJournalEntry:
    """One structured journal line for a manage decision (HOLD / deferred ADD included).

    Every tick emits exactly one so the closed loop is observable end-to-end: a HOLD carries
    ``reason == "hold"``, a deferred ADD ``reason == "add_lane_deferred_42i"``, and a
    risk-reducing directive its assembler reason (``accepted`` / ``no_stop_source`` / ...).
    """

    position_id: str
    decision_id: str
    situation: str
    action: str
    route: str
    reason: str

    def __post_init__(self) -> None:
        for name in ("position_id", "decision_id", "situation", "action", "route", "reason"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")


@dataclass(frozen=True)
class ManageTickPlan:
    """The frozen plan the app-layer manage tick executes for one position on one tick.

    ``directive`` is the assembled risk-reducing directive (flatten / reduce / tighten / rearm)
    or ``None`` — for a HOLD, a deferred ADD, or a soft (CAS/routing) builder that abstained
    (``reason`` then carries WHY, e.g. ``stale_version`` / ``no_stop_source``). The 42c/42f
    resolver already guarantees exactly one decision per position per tick, so a plan is a
    single-position unit and ``position_id`` names it.
    """

    position_id: str
    decision: ManageDecision
    directive: Optional[ManageProtectiveDirective]
    reason: str
    add_lane_deferred: bool
    journal_entries: Tuple[ManageJournalEntry, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.decision, ManageDecision):
            raise ValueError("decision must be a ManageDecision")
        if not self.journal_entries:
            raise ValueError("a manage tick plan must carry at least one journal entry")


def _validate_closed_bars(candles: Sequence[CandleBar], observed_at: datetime) -> None:
    """Fail closed if the caller passed an unclosed bar (42e closed-bar contract).

    The service does not slice the series (the caller owns the coherent watermark); it only
    verifies the last bar has closed at or before the frame's observation instant, so a partial
    (repainting) bar can never reach the payoff/trail math downstream (a lookahead-class error).
    """
    if not candles:
        return
    last = candles[-1]
    if last.close_time > observed_at:
        raise ValueError(
            "candles must be sliced to closed bars: last close_time follows the frame "
            "observation instant"
        )


def run_manage_tick(
    frame: ManageFrame,
    *,
    candles: Sequence[CandleBar],
    level_book: LevelBook,
    conviction: Conviction,
    config: PayoffConfig,
    now: datetime,
    directive_ttl_sec: float,
    favorable_r: Optional[float] = None,
    max_favorable_r: Optional[float] = None,
    momentum_value: Optional[float] = None,
    structure_value: Optional[float] = None,
    current_regime: Optional[MarketRegime] = None,
    birth_regime: Optional[MarketRegime] = None,
    bars_held: Optional[int] = None,
    soft_config: Optional[SoftFactConfig] = None,
    declared_disqualifiers: Tuple[str, ...] = (),
    funding_rate: Optional[float] = None,
    long_short_ratio: Optional[float] = None,
    crowd_divergence_z: Optional[float] = None,
    disqualifier_config: Optional[DisqualifierConfig] = None,
) -> ManageTickPlan:
    """Compose one position's management decision + downstream directive for this tick (pure).

    Flow: classify the hard facts AND the soft facts (42i-d), concatenate them, reduce the lifecycle
    from the frame-derivable inputs, resolve the single action, stamp the geometry the selected
    action needs (TP1 scale-out fraction for a partial; a protective stop for a profit-protect
    TIGHTEN — the fee-aware breakeven for BREAKEVEN_EARNED, the structure-anchored trail otherwise),
    then assemble the typed downstream directive on the decision's route. A HOLD, a deferred ADD, or
    a TIGHTEN with no improvable stop candidate produces no directive but always a journal line.
    Raises ``ValueError`` on an unclosed bar or an unexpected risk-reducing action (fail-closed).

    The soft inputs are the already-computed 42i-a R/MFE reads (``favorable_r`` / ``max_favorable_r``)
    and 42i-c group evidence (``momentum_value`` / ``structure_value`` — the SAME evidence the caller
    feeds the conviction synthesizer, never recomputed here) plus the regime pair and the survived
    ``bars_held``. All default to ``None`` so a caller with no soft data (an existing hard-fact-only
    caller) keeps the pre-42i-d behavior: every soft fact abstains and only the hard subset resolves.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(conviction, Conviction):
        raise ValueError("conviction must be a Conviction")
    if not isinstance(config, PayoffConfig):
        raise ValueError("config must be a PayoffConfig")
    if not isinstance(level_book, LevelBook):
        raise ValueError("level_book must be a LevelBook")
    _validate_closed_bars(candles, frame.observed_at)

    position = frame.position
    # Concatenate the hard subset with the 42i-d soft facts (disjoint situation namespaces, so no
    # duplicate-situation conflict). classify_hard emits its NO_MATERIAL_CHANGE fallback ONLY when
    # no hard fact fired; when a soft fact then fires, "no material change" is no longer true, so the
    # fallback is dropped — otherwise it would tie a P4-HOLD soft fact (TREND_ALIVE / HEALTHY_PULLBACK)
    # and win the alphabetical tiebreak, mislabeling the journal as an empty tick. With no soft data
    # supplied, classify_soft returns () and the tuple is byte-identical to the pre-42i-d hard path.
    hard_facts = classify_hard_situations(frame)
    resolved_soft_config = soft_config or SoftFactConfig()
    soft_facts = classify_soft_situations(
        frame,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=momentum_value,
        structure_value=structure_value,
        current_regime=current_regime,
        birth_regime=birth_regime,
        config=resolved_soft_config,
    )
    # 42i-e: the scenario's declared thesis disqualifiers -> 0-or-1 P1 THESIS_DISQUALIFIER_FIRED
    # (a hard invalidation the resolver maps to FULL_EXIT, un-overridable by conviction). An empty
    # ``declared_disqualifiers`` (an existing caller) yields () so the pre-42i-e path is unchanged.
    disqualifier_facts = classify_disqualifier_situations(
        frame,
        declared_disqualifiers,
        current_regime=current_regime,
        birth_regime=birth_regime,
        funding_rate=funding_rate,
        long_short_ratio=long_short_ratio,
        crowd_divergence_z=crowd_divergence_z,
        bars_held=bars_held,
        config=disqualifier_config or DisqualifierConfig(),
    )
    if soft_facts or disqualifier_facts:
        # Any soft OR disqualifier fact firing means the tick is NOT "no material change", so the
        # hard classifier's fallback is dropped (else it would tie a P4-HOLD soft fact or, worse,
        # sit beside the P1 disqualifier and mislabel the journal as an empty tick).
        hard_facts = tuple(
            fact for fact in hard_facts if fact.situation is not Situation.NO_MATERIAL_CHANGE
        )
    facts = hard_facts + soft_facts + disqualifier_facts

    # Lifecycle from the frame-derivable inputs (Goal §5 "classified once, injected"): 42i-a
    # wires the real favorable-R / peak (from the R/MFE ledger), so a proven runner
    # (``favorable_r >= proof_r``) reduces past PROOF instead of being pinned there. 42i-d also
    # derives ``trend_aligned`` from the SAME momentum evidence the TREND_ALIVE soft fact splits on
    # (``momentum_value >= trend_align_min`` via the shared soft config) — a single source so the
    # lifecycle and the soft fact can never disagree: a proven runner with aligned momentum reduces
    # to TREND_ALIVE, not a false EXHAUSTION. A missing/non-finite momentum leaves ``trend_aligned``
    # ``None`` (unevaluable — the ``_finite`` SSOT the soft classifier uses), so the reducer keeps
    # its conservative EXHAUSTION fallback. The remaining process signals (unknown orders, in-flight
    # exit, fill grace) have no frame-derivable producer yet and stay conservatively unset — so an
    # unproven open position reduces to PROOF, a flattened one to CLOSED. ``favorable_r`` /
    # ``max_favorable_r`` are ``None`` when the risk denominator is unavailable (the reducer then
    # abstains to the pre-proof states). Stamped on the decision downstream.
    momentum = _finite(momentum_value)
    trend_aligned = (
        None if momentum is None else momentum >= resolved_soft_config.trend_align_min
    )
    lifecycle_after = classify_lifecycle(
        prior=None,
        is_closed=position.open_quantity <= 0,
        has_unknown_orders=False,
        exit_pending=False,
        within_grace=False,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        trend_aligned=trend_aligned,
    )

    # A neutral conviction (n_groups == 0) never permits the 42d soft alternate — the resolver
    # keeps the conservative base action. Deriving the flag from the conviction (rather than a
    # hard-coded False) means a future real conviction producer enables the seam untouched.
    conviction_permits_alternate = conviction.n_groups > 0 and conviction.is_alive()

    # First resolve (no geometry) to learn the selected action, then compute the geometry that
    # action needs and re-resolve so it is folded into the idempotency key. decision_id is invariant
    # across the two (it excludes geometry), so this never duplicates the lattice ranking logic.
    prelim = resolve_manage_action(
        position.position_id,
        frame.frame_id,
        position.position_version,
        facts,
        conviction_permits_alternate=conviction_permits_alternate,
        proposed_geometry=None,
        lifecycle_before=None,
        lifecycle_after=lifecycle_after,
    )
    proposed_geometry: Optional[ProposedGeometry] = None
    if prelim.action is ManageAction.PARTIAL_EXIT:
        proposed_geometry = ProposedGeometry(
            exit_fraction=tp1_scaleout_fraction(conviction, config)
        )
    elif prelim.action is ManageAction.TIGHTEN_STOP:
        # A profit-protect TIGHTEN needs a concrete stop level. BREAKEVEN_EARNED moves to the
        # fee-aware breakeven; every other profit-protect tighten (EXHAUSTION_GIVEBACK now, and
        # TREND_ALIVE once its P4 conviction seam is authorized) rides the structure-anchored trail.
        # A ``None`` candidate (no bar count / no anchor / no no-retreat gain) leaves the geometry
        # unset and the assembler journals a visible skip rather than fabricating a stop.
        stop_price = _tighten_stop_candidate(
            prelim.situation,
            frame,
            level_book=level_book,
            candles=candles,
            conviction=conviction,
            config=config,
            bars_held=bars_held,
            firing_situations=frozenset(fact.situation for fact in facts),
        )
        if stop_price is not None:
            proposed_geometry = ProposedGeometry(stop_price=stop_price)
    decision = (
        prelim
        if proposed_geometry is None
        else resolve_manage_action(
            position.position_id,
            frame.frame_id,
            position.position_version,
            facts,
            conviction_permits_alternate=conviction_permits_alternate,
            proposed_geometry=proposed_geometry,
            lifecycle_before=None,
            lifecycle_after=lifecycle_after,
        )
    )

    directive, reason, add_lane_deferred = _assemble_directive(
        decision, frame, now=now, directive_ttl_sec=directive_ttl_sec
    )

    journal = ManageJournalEntry(
        position_id=decision.position_id,
        decision_id=decision.decision_id,
        situation=decision.situation.value,
        action=decision.action.value,
        route=decision.required_downstream_route.value,
        reason=reason,
    )
    return ManageTickPlan(
        position_id=decision.position_id,
        decision=decision,
        directive=directive,
        reason=reason,
        add_lane_deferred=add_lane_deferred,
        journal_entries=(journal,),
    )


def _more_protective_stop(
    side: Side, a: Optional[float], b: Optional[float]
) -> Optional[float]:
    """The more protective of two candidate stops (the sole non-``None``, or ``None`` for neither).

    Side-aware in the no-retreat direction the CAS enforces: for a LONG a HIGHER stop locks more
    profit (``max``); for a SHORT a LOWER stop (``min``). So the elected candidate is always the
    tighter protection, never an alphabetical accident.
    """
    candidates = [c for c in (a, b) if c is not None]
    if not candidates:
        return None
    return max(candidates) if side is Side.LONG else min(candidates)


def _tighten_stop_candidate(
    situation: Situation,
    frame: ManageFrame,
    *,
    level_book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
    bars_held: Optional[int],
    firing_situations: frozenset[Situation] = frozenset(),
) -> Optional[float]:
    """The protective stop a TIGHTEN_STOP decision proposes, or ``None`` to abstain.

    BREAKEVEN_EARNED -> :func:`~auto_trade.manage.payoff.breakeven_stop` (needs the survived-bar
    count; ``None`` when it is unavailable so a bar-0 breakeven can never sneak in). Every other
    profit-protect tighten -> :func:`~auto_trade.manage.payoff.runner_trail_stop`, the structure-
    anchored volatility trail (EXHAUSTION_GIVEBACK now; TREND_ALIVE once its P4 conviction seam is
    authorized). Both payoff producers already abstain (``None``) on a missing anchor / no-retreat
    non-improvement, so this is a thin dispatch, not a second policy.

    BE∩EXHAUSTION policy (S1 fix, not an alphabetical accident): BREAKEVEN_EARNED and
    EXHAUSTION_GIVEBACK share ``P3 + TIGHTEN_STOP``, so the resolver's ``situation.value`` tiebreak
    always ELECTS BREAKEVEN_EARNED. But when EXHAUSTION_GIVEBACK co-fires the runner is giving back
    its peak, and the BE-to-entry stop can be LOOSER (further from price) than the exhaustion trail
    — electing BE's geometry alone would install the weaker protection. So when both fire, compute
    BOTH candidates and keep the MORE protective one (side-aware), the same protection the CAS would
    ratchet to.
    """
    if situation is Situation.BREAKEVEN_EARNED:
        be_stop = None if bars_held is None else breakeven_stop(frame, bars_held, config)
        if Situation.EXHAUSTION_GIVEBACK in firing_situations:
            trail_stop = runner_trail_stop(frame, level_book, candles, conviction, config)
            return _more_protective_stop(frame.position.side, be_stop, trail_stop)
        return be_stop
    return runner_trail_stop(frame, level_book, candles, conviction, config)


def _assemble_directive(
    decision: ManageDecision,
    frame: ManageFrame,
    *,
    now: datetime,
    directive_ttl_sec: float,
) -> tuple[Optional[ManageProtectiveDirective], str, bool]:
    """Route the resolved decision to the matching 42f assembler; return (directive, reason, add_deferred)."""
    route = decision.required_downstream_route
    if route is DownstreamRoute.NONE:
        return None, REASON_HOLD, False
    if route is DownstreamRoute.RISK_INCREASE:
        # ADD lane deferred to 42i (no P5 fact producer wired): a visible typed skip, not a
        # dead branch or a crash — the intent is NOT built here.
        return None, REASON_ADD_LANE_DEFERRED, True

    action = decision.action
    if action in (ManageAction.FULL_EXIT, ManageAction.EXIT_ONLY):
        directive = build_flatten_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return directive, REASON_ACCEPTED, False
    if action is ManageAction.PARTIAL_EXIT:
        directive = build_reduce_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return directive, REASON_ACCEPTED, False
    if action is ManageAction.TIGHTEN_STOP:
        geometry = decision.proposed_geometry
        if geometry is None or geometry.stop_price is None:
            # A profit-protect TIGHTEN fired but no protective stop candidate could be computed /
            # improved: journal a visible skip (never crash build_tighten_directive on a None stop).
            return None, REASON_NO_STOP_CANDIDATE, False
        outcome = build_tighten_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return outcome.directive, outcome.reason, False
    if action is ManageAction.REARM_PROTECTION:
        outcome = build_rearm_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return outcome.directive, outcome.reason, False
    if action is ManageAction.PROTECT_OR_EXIT:
        outcome = build_protect_or_exit_directive(
            decision, frame, issued_at=now, ttl_sec=directive_ttl_sec
        )
        return outcome.directive, outcome.reason, False
    # CANCEL_RESTING (MF6) has no hard-fact producer and its assembler is 42j — an unexpected
    # risk-reducing action here is a wiring defect, so fail closed rather than silently no-op.
    raise ValueError(
        f"unsupported risk-reducing action for the hard-fact manage tick: {action.value}"
    )


__all__ = [
    "REASON_ADD_LANE_DEFERRED",
    "REASON_HOLD",
    "REASON_NO_STOP_CANDIDATE",
    "ManageJournalEntry",
    "ManageTickPlan",
    "run_manage_tick",
]
