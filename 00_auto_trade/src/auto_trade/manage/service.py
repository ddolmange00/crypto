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

Scope (slice 42h — hard-fact closed loop only):

* Conviction is a **neutral default** (``Conviction(delta=0, n_groups=0)``): no conviction
  evidence producer exists yet, so the resolver's 42d soft alternate is never permitted here
  (``n_groups == 0`` ⇒ conservative base action). When a real conviction producer lands it
  enables the seam without touching this module.
* The **ADD lane (RISK_INCREASE)** is NOT executed. ``P5`` fact producers (planned ladder /
  pyramid / secondary-signal) are not wired, so no hard fact resolves to ``ADD_PARTIAL`` — but
  should the route ever appear, this module emits a typed ``add_lane_deferred_42i`` journal skip
  (a visible no-op, never a dead branch or a crash) and 42i builds the intent.
* ``candles`` must already be sliced to confirmed (closed) bars by the caller (42e contract);
  the service only VALIDATES that (last ``close_time <= frame.observed_at``) and fails closed on
  a violation — feeding an unclosed bar into the payoff/trail math would be a lookahead-class
  error. ``candles`` / ``level_book`` feed the payoff-stop routes reached by soft facts in a
  later slice; the hard-fact subset here consumes only conviction + config (the TP1 scale-out
  fraction).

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
)
from auto_trade.manage.payoff import PayoffConfig, tp1_scaleout_fraction
from auto_trade.manage.ports import ManageFrame
from auto_trade.manage.priority import resolve_manage_action
from auto_trade.observe.models import CandleBar

# The ADD lane is deferred to 42i (no P5 fact producer yet); a RISK_INCREASE route is journaled
# with this typed reason rather than dropped or crashed.
REASON_ADD_LANE_DEFERRED = "add_lane_deferred_42i"
# A HOLD / DEFER decision produces no order effect — journaled with this reason.
REASON_HOLD = "hold"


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
) -> ManageTickPlan:
    """Compose one position's management decision + downstream directive for this tick (pure).

    Flow: classify the hard facts, reduce the lifecycle from the frame-derivable inputs, resolve
    the single action (stamping the TP1 scale-out geometry when a partial is selected), then
    assemble the typed downstream directive on the decision's route. A HOLD or a deferred ADD
    produces no directive but always a journal line. Raises ``ValueError`` on an unclosed bar or
    an unexpected risk-reducing action (fail-closed).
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
    facts = classify_hard_situations(frame)

    # Lifecycle from the frame-derivable inputs (Goal §5 "classified once, injected"): 42i-a
    # wires the real favorable-R / peak (from the R/MFE ledger), so a proven runner
    # (``favorable_r >= proof_r``) reduces past PROOF instead of being pinned there. The remaining
    # process signals (unknown orders, in-flight exit, fill grace, trend alignment) have no
    # frame-derivable producer yet and stay conservatively unset — so a proven-but-trend-unknown
    # position reduces to EXHAUSTION, an unproven open one to PROOF, a flattened one to CLOSED.
    # ``favorable_r`` / ``max_favorable_r`` are ``None`` when the risk denominator is unavailable
    # (the reducer then abstains to the pre-proof states). Stamped on the decision downstream.
    lifecycle_after = classify_lifecycle(
        prior=None,
        is_closed=position.open_quantity <= 0,
        has_unknown_orders=False,
        exit_pending=False,
        within_grace=False,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        trend_aligned=None,
    )

    # A neutral conviction (n_groups == 0) never permits the 42d soft alternate — the resolver
    # keeps the conservative base action. Deriving the flag from the conviction (rather than a
    # hard-coded False) means a future real conviction producer enables the seam untouched.
    conviction_permits_alternate = conviction.n_groups > 0 and conviction.is_alive()

    # First resolve (no geometry) to learn the selected action, then, only for a partial exit,
    # compute the TP1 scale-out fraction and re-resolve so it is folded into the idempotency key.
    # decision_id is invariant across the two (it excludes geometry), so this never duplicates the
    # lattice ranking logic.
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


__all__ = ["ManageJournalEntry", "ManageTickPlan", "run_manage_tick"]
