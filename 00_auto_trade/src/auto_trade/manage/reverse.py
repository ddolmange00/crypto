"""Pure ``ReverseProposal`` state machine with TERMINAL PROOF (P2-M6 contracts 3-5).

An OPPOSITE fresh scenario on a symbol that already carries a position is a *reverse* candidate, not
an entry. In a one-way venue (this project's only venue mode) an opposite order while the position
is open is not a hedge — it silently nets, so a "reverse" that fires early either flattens by
accident or, worse, opens the new side on a residual it never proved gone. This module is the single
authority that decides WHEN that opposite entry may exist:

    CANDIDATE -> EXIT_REQUESTED -> EXIT_TERMINAL -> REVALIDATED -> CONSUMED | EXPIRED

``opposite_entry_permitted`` returns True in **exactly one state** (``REVALIDATED``) and re-checks the
kill epoch, the symbol's live position and the scenario's availability at CLAIM time. Every other
state, a stale version, an expired proposal, a kill re-trip, a re-appeared position, or a pre-exit
scenario returns False with a typed reason — the permission is fail-CLOSED by construction, so a
missing wire can only ever *block* a reverse, never leak one.

## What "terminal" means (contract 4)

``EXIT_TERMINAL`` is reached only on a **provable full flat**, all three at once:

1. ``residual_quantity == 0`` — no partial remains (a partial keeps the proposal in EXIT_REQUESTED);
2. no UNKNOWN orders for the position — an unresolved reconcile means the residual is not knowable
   (``lifecycle.UNKNOWN_RECONCILE`` dominance, same discipline);
3. no protective leg still open — the cancel/fill race can leave the reduce cancelled with a bracket
   live, and an un-reaped bracket on a "flat" position would be an orphan protective order sitting
   against the *new* side once the reverse fills.

Re-observing an already-terminal settlement is an idempotent FIXPOINT (no version churn, no second
terminal event), which is what makes crash-resume safe: a restart reloads the durable row and replays
the observation to arrive at the same proof exactly once.

## Freshness (contract 4: ``frame.available_at > exit.available_at``)

``REVALIDATED`` requires ``scenario_available_at > exit_terminal_at`` STRICTLY, and the same
comparison is re-run at claim time. So the only scenario that can reverse a position is one that
became readable AFTER the flat was proven — a pre-exit opposite thesis is retired
(:data:`REVERSE_REJECT_SCENARIO_NOT_FRESH`) instead of being consumed on stale evidence.

## What this module deliberately does NOT do

* it never blocks or delays a risk-REDUCING action. There is no API here a protective/exit lane
  consults; the proposal only ever gates the opposite ENTRY (구조확정 2 carve-out preserved);
* it never constructs an order, a quantity or an intent. A permitted reverse still re-enters through
  the ordinary ``03 -> 06 -> 07`` path with its own fresh scenario, edge, feasibility and risk
  approval — this module grants *permission*, not sizing;
* it holds no clock of its own: every instant is supplied by the caller and validated monotone, so
  the machine is deterministic and replayable from a durable row (M9/M10 discipline).

## Two contracts the PERSISTENCE slice must honour (§3-J, stated here so they cannot drift)

1. **Row key = (position_id, position_version), NOT ``proposal_id``.** ``proposal_id`` folds the kill
   epoch, so a kill trip+clear between two ticks would re-derive a DIFFERENT id. Keying the durable
   row on the position identity means that case surfaces as what it is — a kill re-trip on the
   existing proposal, which :func:`expire_reverse_proposal` retires — instead of silently minting a
   second CANDIDATE row that restarts the proof chain in parallel.
2. **Expiry gates PERMISSION, not BOOKKEEPING.** :func:`request_reverse_exit` and
   :func:`observe_exit_settlement` deliberately do NOT check ``expires_at``: they record events that
   really happened (an exit was issued, the position went flat) and a durable record must not lose a
   real event because a window lapsed. :func:`revalidate_reverse_proposal`,
   :func:`consume_reverse_proposal` and :func:`opposite_entry_permitted` — the three that could let
   an opposite order exist — all refuse past expiry. So the asymmetry is intentional and one-way
   safe: truth is always recorded, permission is always time-bounded.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Iterable, Optional, Protocol, Tuple

from auto_trade.strategy.models import Side

#: Accepted, nothing changed (an idempotent re-observation, or a granted permission).
REVERSE_UNCHANGED = "unchanged"
#: The caller's ``expected_version`` did not match the record — a concurrent writer won (CAS).
REVERSE_REJECT_STALE_VERSION = "stale_version"
#: The requested transition is not legal from the record's current state.
REVERSE_REJECT_ILLEGAL = "illegal_transition"
#: The exit is not provably terminal yet (suffixed with which proof is missing).
REVERSE_REJECT_NOT_TERMINAL = "exit_not_terminal"
#: The candidate scenario did not become available strictly after the terminal exit.
REVERSE_REJECT_SCENARIO_NOT_FRESH = "scenario_not_after_terminal_exit"
#: The kill authority epoch advanced since the proposal was stamped (a re-trip).
REVERSE_REJECT_KILL_RETRIP = "kill_epoch_changed"
#: A position is open on the symbol again — the flat this proposal proved no longer holds.
REVERSE_REJECT_POSITION_OPEN = "symbol_position_open"
#: The proposal outlived its window.
REVERSE_REJECT_EXPIRED = "expired"
#: The candidate scenario's availability instant could not be resolved (the row was reaped), so
#: "did it become available after the terminal exit" is UNPROVABLE. Contract 4 admits only a proven
#: post-terminal scenario, so this is a refusal, never a pass.
REVERSE_REJECT_SCENARIO_CLOCK_UNKNOWN = "scenario_availability_unknown"

# Accepted-advance reasons (stored verbatim in the append-only transition log, so these strings
# ARE the durable contract — a reader groups on them).
REVERSE_ADVANCE_EXIT_REQUESTED = "flatten_effect_issued"
REVERSE_ADVANCE_TERMINAL = "full_close_proven_flat"
REVERSE_ADVANCE_REVALIDATED = "post_terminal_scenario_accepted"
REVERSE_ADVANCE_CONSUMED = "opposite_intent_claimed"
REVERSE_ADVANCE_EXPIRED = "retired"
REVERSE_ADVANCE_REOPENED = "reversal_refired_after_retirement"
REVERSE_ADVANCE_CONSUMING = "opposite_entry_claiming"
REVERSE_ADVANCE_CONSUME_REVERTED = "opposite_entry_failed_permission_restored"
#: A permission is mid-claim (``CONSUMING``): it still BLOCKS, so no second opposite intent may pass.
REVERSE_REJECT_CONSUME_IN_FLIGHT = "opposite_entry_claim_in_flight"


class ReverseProposalState(str, Enum):
    CANDIDATE = "candidate"
    EXIT_REQUESTED = "exit_requested"
    EXIT_TERMINAL = "exit_terminal"
    REVALIDATED = "revalidated"
    # 3순위 (codex): the two-phase consume's intermediate state. NON-terminal and STILL BLOCKING, so it
    # is held across the prepare/claim window: a second opposite intent in the same tick cannot pass
    # (double reverse), and a failed entry does not leave a spent permission behind (an unproven PASS).
    CONSUMING = "consuming"
    CONSUMED = "consumed"
    EXPIRED = "expired"


#: States from which no transition is legal — the lifecycle is over.
TERMINAL_STATES = frozenset({ReverseProposalState.CONSUMED, ReverseProposalState.EXPIRED})


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _require_epoch(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int")
    return value


@dataclass(frozen=True)
class ReverseProposal:
    """The durable reverse record. Field presence is validated against ``state`` (no half rows).

    ``version`` is the CAS token every transition checks, so two concurrent writers cannot both
    advance the machine (winner <= 1). ``position_version`` / ``kill_epoch`` are the identity the
    proposal was stamped under: the claim-time gate re-compares the kill epoch, and the deterministic
    ``proposal_id`` folds the position version so a *new* position on the same symbol can never
    inherit a previous position's reverse permission.
    """

    proposal_id: str
    position_id: str
    symbol: str
    exiting_side: Side
    state: ReverseProposalState
    version: int
    position_version: int
    kill_epoch: int
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    evidence_refs: Tuple[str, ...]
    # The position's 4-tuple identity components (P2-M6 #1). ``position_id`` is their composite, but
    # splitting it back is unsafe (a scenario_id may itself contain ':'), and the terminal-proof sweep
    # must call the existing 4-tuple readers (``count_unknown_orders_for_position``). Carried
    # explicitly so the sweep never parses a composite. ``None`` = a pre-#1 row: the sweep then cannot
    # prove the unknown-order leg and leaves the proposal pending (fail-closed, never a false terminal).
    scenario_id: Optional[str] = None
    leg_id: Optional[str] = None
    # 1순위 (codex): True once the sweep OBSERVED a live protective leg blocking this proposal's
    # terminal proof. A TTL lapse must not release an UNRESOLVED RISK — an orphaned bracket left on a
    # flat position would sit against the NEW side once a reverse filled — so an expired proposal
    # carrying this flag keeps GOVERNING (fail-closed) instead of being dropped from the governing set.
    protection_unresolved: bool = False
    exit_effect_id: Optional[str] = None
    exit_requested_at: Optional[datetime] = None
    exit_terminal_at: Optional[datetime] = None
    revalidated_scenario_id: Optional[str] = None
    # The revalidating scenario's AVAILABILITY instant (not the write instant — ``updated_at`` is
    # that). It is the value the claim-time freshness re-check compares against
    # ``exit_terminal_at``, so storing the availability clock keeps that comparison replayable from
    # the durable row alone (PIT discipline).
    revalidated_at: Optional[datetime] = None
    consumed_intent_id: Optional[str] = None
    consumed_at: Optional[datetime] = None
    disposition_reason: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "proposal_id", _require_text(self.proposal_id, "proposal_id"))
        object.__setattr__(self, "position_id", _require_text(self.position_id, "position_id"))
        object.__setattr__(
            self, "symbol", _require_text(self.symbol, "symbol").upper()
        )
        if not isinstance(self.exiting_side, Side):
            raise ValueError("exiting_side must be a Side")
        if not isinstance(self.state, ReverseProposalState):
            raise ValueError("state must be a ReverseProposalState")
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            raise ValueError("version must be an int of at least one")
        object.__setattr__(
            self, "position_version", _require_epoch(self.position_version, "position_version")
        )
        object.__setattr__(self, "kill_epoch", _require_epoch(self.kill_epoch, "kill_epoch"))
        # S2-b (codex probe): normalize every instant to UTC. The durable layer compares expiry as an
        # ISO TEXT string (lexicographic), which only agrees with an absolute datetime comparison when
        # both sides share one offset — a mixed-offset row made the pure and durable expiry verdicts
        # disagree. Normalizing here makes the two definitionally identical (HF-2 item 3's class).
        for name in ("created_at", "updated_at", "expires_at"):
            value = getattr(self, name)
            _require_aware(value, name)
            object.__setattr__(self, name, value.astimezone(timezone.utc))
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at must follow created_at")
        refs = tuple(
            value.strip() for value in self.evidence_refs if isinstance(value, str) and value.strip()
        )
        if not refs or len(refs) != len(self.evidence_refs) or len(set(refs)) != len(refs):
            raise ValueError("evidence_refs must be non-empty and unique")
        object.__setattr__(self, "evidence_refs", refs)
        for name in (
            "exit_effect_id",
            "revalidated_scenario_id",
            "consumed_intent_id",
            "disposition_reason",
            "scenario_id",
            "leg_id",
        ):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _require_text(value, name))
        if not isinstance(self.protection_unresolved, bool):
            raise ValueError("protection_unresolved must be boolean")
        for name in ("exit_requested_at", "exit_terminal_at", "revalidated_at", "consumed_at"):
            value = getattr(self, name)
            if value is not None:
                _require_aware(value, name)
                object.__setattr__(self, name, value.astimezone(timezone.utc))
        self._validate_state_coherence()

    def _validate_state_coherence(self) -> None:
        """Reject a row claiming a state whose PROOF fields are absent (corrupt provenance).

        A restart loads these rows; a row that claims ``EXIT_TERMINAL`` without a terminal instant
        (or ``REVALIDATED`` without the scenario that revalidated it) would grant a permission it
        cannot evidence. Fail at the boundary instead.
        """
        state = self.state
        reached = _REACHED_BY[state]
        if ReverseProposalState.EXIT_REQUESTED in reached:
            if self.exit_effect_id is None or self.exit_requested_at is None:
                raise ValueError(
                    "exit_effect_id and exit_requested_at are required once an exit was requested"
                )
        if ReverseProposalState.EXIT_TERMINAL in reached and self.exit_terminal_at is None:
            raise ValueError("exit_terminal_at is required once the exit is terminal")
        if ReverseProposalState.REVALIDATED in reached:
            if self.revalidated_scenario_id is None or self.revalidated_at is None:
                raise ValueError(
                    "revalidated_scenario_id and revalidated_at are required once revalidated"
                )
        if state is ReverseProposalState.CONSUMED and (
            self.consumed_intent_id is None or self.consumed_at is None
        ):
            raise ValueError("consumed_intent_id and consumed_at are required once consumed")
        if state is ReverseProposalState.EXPIRED and self.disposition_reason is None:
            raise ValueError("disposition_reason is required once expired")


# Which states must ALREADY have been passed through to be in a given state. ``EXPIRED`` is
# reachable from any non-terminal state, so it asserts nothing about the forward proofs; every other
# state implies its whole prefix of the happy path.
_REACHED_BY = {
    ReverseProposalState.CANDIDATE: frozenset(),
    ReverseProposalState.EXIT_REQUESTED: frozenset({ReverseProposalState.EXIT_REQUESTED}),
    # 4순위 (codex): ``EXIT_REQUESTED`` is NOT required. The three terminal evidences (residual /
    # unknown / live protective legs) are observable from the store WITHOUT an exit effect, so a
    # CANDIDATE whose position is already flat can be proven terminal directly — which preserves the
    # reverse chain instead of retiring a legitimate reduce-commit crash.
    ReverseProposalState.EXIT_TERMINAL: frozenset({ReverseProposalState.EXIT_TERMINAL}),
    ReverseProposalState.REVALIDATED: frozenset(
        {ReverseProposalState.EXIT_TERMINAL, ReverseProposalState.REVALIDATED}
    ),
    ReverseProposalState.CONSUMING: frozenset(
        {ReverseProposalState.EXIT_TERMINAL, ReverseProposalState.REVALIDATED}
    ),
    ReverseProposalState.CONSUMED: frozenset(
        {
            ReverseProposalState.EXIT_TERMINAL,
            ReverseProposalState.REVALIDATED,
        }
    ),
    ReverseProposalState.EXPIRED: frozenset(),
}


@dataclass(frozen=True)
class ReverseTransition:
    """The outcome of one attempted transition. ``proposal`` is UNCHANGED when rejected."""

    before: ReverseProposalState
    proposal: ReverseProposal
    accepted: bool
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.before, ReverseProposalState):
            raise ValueError("before must be a ReverseProposalState")
        if not isinstance(self.proposal, ReverseProposal):
            raise ValueError("proposal must be a ReverseProposal")
        if not isinstance(self.accepted, bool):
            raise ValueError("accepted must be boolean")
        _require_text(self.reason, "reason")


def reverse_entry_side(proposal: ReverseProposal) -> Side:
    """The side a permitted reverse would enter — the mirror of the exiting position's side."""
    return Side.SHORT if proposal.exiting_side is Side.LONG else Side.LONG


def open_reverse_proposal(
    *,
    position_id: str,
    symbol: str,
    exiting_side: Side,
    position_version: int,
    kill_epoch: int,
    created_at: datetime,
    expires_at: datetime,
    evidence_refs: Tuple[str, ...],
    scenario_id: Optional[str] = None,
    leg_id: Optional[str] = None,
    exit_effect_id: Optional[str] = None,
) -> ReverseProposal:
    """Open a CANDIDATE proposal for one (position, position_version) reverse opportunity.

    ``proposal_id`` is deterministic over the position identity + version + kill epoch, so the same
    opportunity re-derives the same id (idempotent durable upsert) while a *different* position
    version — i.e. a materially changed position — is a different opportunity and cannot inherit the
    previous permission. ``expires_at`` is supplied by the caller (no clock or TTL constant lives
    here): the window is the caller's existing scenario/edge freshness bound.
    """
    position_id = _require_text(position_id, "position_id")
    symbol = _require_text(symbol, "symbol").upper()
    identity = "|".join(
        (
            position_id,
            symbol,
            exiting_side.value if isinstance(exiting_side, Side) else str(exiting_side),
            str(position_version),
            str(kill_epoch),
        )
    )
    proposal_id = f"reverse-{hashlib.sha256(identity.encode()).hexdigest()[:24]}"
    return ReverseProposal(
        proposal_id=proposal_id,
        position_id=position_id,
        symbol=symbol,
        exiting_side=exiting_side,
        state=ReverseProposalState.CANDIDATE,
        version=1,
        position_version=position_version,
        kill_epoch=kill_epoch,
        created_at=created_at,
        updated_at=created_at,
        expires_at=expires_at,
        evidence_refs=evidence_refs,
        scenario_id=scenario_id,
        leg_id=leg_id,
        # 4순위: the EXPECTED reduce effect id may be stamped at OPEN (the id is deterministic from the
        # deciding tick), which is what lets the sweep later PROVE that this reversal's own reduce
        # committed rather than inferring causation from a bare flat position.
        exit_effect_id=exit_effect_id,
    )


def _guard(
    proposal: ReverseProposal,
    expected_version: int,
    legal_from: frozenset,
) -> Optional[ReverseTransition]:
    """Shared CAS + legality guard. Returns a rejecting transition, or ``None`` to proceed."""
    if not isinstance(proposal, ReverseProposal):
        raise ValueError("proposal must be a ReverseProposal")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int):
        raise ValueError("expected_version must be an int")
    if expected_version != proposal.version:
        return ReverseTransition(
            before=proposal.state,
            proposal=proposal,
            accepted=False,
            reason=REVERSE_REJECT_STALE_VERSION,
        )
    if proposal.state not in legal_from:
        return ReverseTransition(
            before=proposal.state,
            proposal=proposal,
            accepted=False,
            reason=REVERSE_REJECT_ILLEGAL,
        )
    return None


def _reject(proposal: ReverseProposal, reason: str) -> ReverseTransition:
    return ReverseTransition(
        before=proposal.state, proposal=proposal, accepted=False, reason=reason
    )


def _advance(
    proposal: ReverseProposal, *, at: datetime, reason: str, **changes
) -> ReverseTransition:
    """Build an accepted transition one version forward, carrying a DESCRIPTIVE reason.

    The reason is the per-transition narrative that the durable append-only log stores verbatim
    (``reverse_proposal_transitions.reason``). It is deliberately NOT the after-state name: the log
    already has an ``after_state`` column, so restating it there would waste the only free-text field
    on the row and leave "why did this advance happen" unanswerable (lead 승인 2026-07-26). A
    disposition's operator text stays additionally on the row's ``disposition_reason``.
    """
    updated = replace(proposal, version=proposal.version + 1, updated_at=at, **changes)
    return ReverseTransition(
        before=proposal.state, proposal=updated, accepted=True, reason=reason
    )


def request_reverse_exit(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    exit_effect_id: str,
    at: datetime,
) -> ReverseTransition:
    """CANDIDATE -> EXIT_REQUESTED: the flatten effect for the current position was issued.

    This records WHICH durable effect the proposal is waiting on, so a restart knows what to observe
    instead of re-issuing an exit. It does not itself submit anything — the exit is the ordinary
    risk-reducing 08 directive lane (this is bookkeeping beside it).
    """
    _require_aware(at, "at")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.CANDIDATE})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_EXIT_REQUESTED,
        state=ReverseProposalState.EXIT_REQUESTED,
        exit_effect_id=_require_text(exit_effect_id, "exit_effect_id"),
        exit_requested_at=at,
    )


def observe_exit_settlement(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    residual_quantity: float,
    has_unknown_orders: bool,
    protective_legs_open: int,
    available_at: datetime,
) -> ReverseTransition:
    """EXIT_REQUESTED -> EXIT_TERMINAL, but ONLY on a provable full flat (see module docstring).

    A missing proof is a REJECT that leaves the proposal in ``EXIT_REQUESTED`` (never an exception):
    a partial fill, an unresolved UNKNOWN order, or an un-reaped protective leg is the *normal*
    intermediate state of an exit in flight, and the caller simply re-observes on the next tick. The
    reason is suffixed with which proof failed so the journal attributes the wait.

    Re-observing an already-terminal proposal is an idempotent fixpoint: accepted, unchanged, no
    version bump, no second terminal instant (crash-resume replays this safely).
    """
    _require_aware(available_at, "available_at")
    if (
        isinstance(residual_quantity, bool)
        or not isinstance(residual_quantity, (int, float))
        or not math.isfinite(residual_quantity)
        or residual_quantity < 0
    ):
        raise ValueError("residual_quantity must be finite and non-negative")
    if not isinstance(has_unknown_orders, bool):
        raise ValueError("has_unknown_orders must be boolean")
    if (
        isinstance(protective_legs_open, bool)
        or not isinstance(protective_legs_open, int)
        or protective_legs_open < 0
    ):
        raise ValueError("protective_legs_open must be a non-negative int")
    if not isinstance(proposal, ReverseProposal):
        raise ValueError("proposal must be a ReverseProposal")
    if proposal.state is ReverseProposalState.EXIT_TERMINAL and expected_version == proposal.version:
        # Already proven terminal — an idempotent re-observation, not a second event.
        if residual_quantity == 0 and not has_unknown_orders and protective_legs_open == 0:
            return ReverseTransition(
                before=proposal.state,
                proposal=proposal,
                accepted=True,
                reason=REVERSE_UNCHANGED,
            )
    rejected = _guard(
        proposal,
        expected_version,
        # 4순위 (codex): CANDIDATE is legal here too. The three evidences are store-observable WITHOUT
        # an exit effect, so a reduce-commit crash (CANDIDATE + already-flat position) is PROVEN
        # terminal and keeps its reverse chain instead of being retired as "out-of-band".
        frozenset(
            {ReverseProposalState.CANDIDATE, ReverseProposalState.EXIT_REQUESTED}
        ),
    )
    if rejected is not None:
        return rejected
    if available_at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    if residual_quantity > 0:
        return _reject(proposal, f"{REVERSE_REJECT_NOT_TERMINAL}:residual")
    if has_unknown_orders:
        return _reject(proposal, f"{REVERSE_REJECT_NOT_TERMINAL}:unknown_orders")
    if protective_legs_open > 0:
        return _reject(proposal, f"{REVERSE_REJECT_NOT_TERMINAL}:protection_open")
    return _advance(
        proposal,
        at=available_at,
        reason=REVERSE_ADVANCE_TERMINAL,
        state=ReverseProposalState.EXIT_TERMINAL,
        exit_terminal_at=available_at,
    )


def revalidate_reverse_proposal(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    scenario_id: str,
    scenario_available_at: datetime,
    kill_epoch: int,
    at: datetime,
) -> ReverseTransition:
    """EXIT_TERMINAL -> REVALIDATED for a scenario available STRICTLY after the terminal exit.

    This is contract 4's freshness rule. A scenario whose availability is at or before
    ``exit_terminal_at`` is a PRE-EXIT thesis: it was formed while the old position was still open,
    so consuming it would reverse on evidence that never saw the flat. It is refused
    (:data:`REVERSE_REJECT_SCENARIO_NOT_FRESH`), not silently accepted.
    """
    _require_aware(at, "at")
    _require_aware(scenario_available_at, "scenario_available_at")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.EXIT_TERMINAL})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    if at > proposal.expires_at:
        return _reject(proposal, REVERSE_REJECT_EXPIRED)
    if _require_epoch(kill_epoch, "kill_epoch") != proposal.kill_epoch:
        return _reject(proposal, REVERSE_REJECT_KILL_RETRIP)
    terminal_at = proposal.exit_terminal_at
    if terminal_at is None or scenario_available_at <= terminal_at:
        return _reject(proposal, REVERSE_REJECT_SCENARIO_NOT_FRESH)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_REVALIDATED,
        state=ReverseProposalState.REVALIDATED,
        revalidated_scenario_id=_require_text(scenario_id, "scenario_id"),
        revalidated_at=scenario_available_at,
    )


def consume_reverse_proposal(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    intent_id: str,
    kill_epoch: int,
    symbol_position_open: bool,
    at: datetime,
) -> ReverseTransition:
    """REVALIDATED -> CONSUMED exactly once, re-checking kill + symbol flatness at claim time.

    The re-checks are deliberately repeated here even though :func:`opposite_entry_permitted` already
    ran them: between the permission read and the claim the kill authority can trip and a position
    can appear (another lane, a recovery sweep). The consume is the last write before the opposite
    intent is claimed, so it is the correct place for the final read (구조확정: claim 직전 재검).
    """
    _require_aware(at, "at")
    if not isinstance(symbol_position_open, bool):
        raise ValueError("symbol_position_open must be boolean")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.REVALIDATED})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    if at > proposal.expires_at:
        return _reject(proposal, REVERSE_REJECT_EXPIRED)
    if _require_epoch(kill_epoch, "kill_epoch") != proposal.kill_epoch:
        return _reject(proposal, REVERSE_REJECT_KILL_RETRIP)
    if symbol_position_open:
        return _reject(proposal, REVERSE_REJECT_POSITION_OPEN)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_CONSUMED,
        state=ReverseProposalState.CONSUMED,
        consumed_intent_id=_require_text(intent_id, "intent_id"),
        consumed_at=at,
    )


def begin_consume_reverse_proposal(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    intent_id: str,
    kill_epoch: int,
    symbol_position_open: bool,
    at: datetime,
) -> ReverseTransition:
    """REVALIDATED -> CONSUMING: claim the permission for the duration of the entry attempt (3순위).

    Phase 1 of 2. ``CONSUMING`` is NON-terminal and STILL BLOCKS, which is what makes both failure
    modes impossible at once: a second opposite intent in the same tick is refused (no double reverse,
    the reason the consume happens BEFORE the claim), and a permission is never spent on an entry that
    never became durable (the pre-fix hole: proposal CONSUMED + no entry effect left ``active == 0``,
    so the NEXT pre-exit intent passed with no proof at all).
    """
    _require_aware(at, "at")
    if not isinstance(symbol_position_open, bool):
        raise ValueError("symbol_position_open must be boolean")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.REVALIDATED})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    if at > proposal.expires_at:
        return _reject(proposal, REVERSE_REJECT_EXPIRED)
    if _require_epoch(kill_epoch, "kill_epoch") != proposal.kill_epoch:
        return _reject(proposal, REVERSE_REJECT_KILL_RETRIP)
    if symbol_position_open:
        return _reject(proposal, REVERSE_REJECT_POSITION_OPEN)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_CONSUMING,
        state=ReverseProposalState.CONSUMING,
        consumed_intent_id=_require_text(intent_id, "intent_id"),
    )


def finalize_consume_reverse_proposal(
    proposal: ReverseProposal, *, expected_version: int, at: datetime
) -> ReverseTransition:
    """CONSUMING -> CONSUMED once the opposite entry's effect is DURABLE (phase 2 of 2)."""
    _require_aware(at, "at")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.CONSUMING})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_CONSUMED,
        state=ReverseProposalState.CONSUMED,
        consumed_at=at,
    )


def revert_consume_reverse_proposal(
    proposal: ReverseProposal, *, expected_version: int, at: datetime
) -> ReverseTransition:
    """CONSUMING -> REVALIDATED when the entry attempt failed (risk deny / claim deny / store error).

    The permission is RESTORED rather than burned, so a transient 06/07 refusal does not cost the
    reverse. The window (``expires_at``) is unchanged, so the restored permission cannot outlive its
    original opportunity.
    """
    _require_aware(at, "at")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.CONSUMING})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_CONSUME_REVERTED,
        state=ReverseProposalState.REVALIDATED,
        consumed_intent_id=None,
    )


def expire_reverse_proposal(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    reason: str,
    at: datetime,
) -> ReverseTransition:
    """Retire a proposal from any NON-terminal state (TTL lapse, scenario retired, kill re-trip).

    Legal from CANDIDATE / EXIT_REQUESTED / EXIT_TERMINAL / REVALIDATED; illegal from CONSUMED or
    EXPIRED (the lifecycle is over). Expiring never affects the position — the exit that may already
    be in flight is owned by the protective lane, and retiring the reverse only removes the *entry*
    permission.
    """
    _require_aware(at, "at")
    legal_from = frozenset(set(ReverseProposalState) - TERMINAL_STATES)
    rejected = _guard(proposal, expected_version, legal_from)
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_EXPIRED,
        state=ReverseProposalState.EXPIRED,
        disposition_reason=_require_text(reason, "reason"),
    )


def reopen_reverse_proposal(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    expires_at: datetime,
    at: datetime,
    kill_epoch: int,
    evidence_refs: Tuple[str, ...],
    exit_effect_id: Optional[str] = None,
    allowed_reasons: frozenset = frozenset({"exit_denied"}),
) -> ReverseTransition:
    """EXPIRED -> CANDIDATE for a re-fired reversal on the SAME position version (codex #4).

    WHY THIS EXISTS. Retiring a proposal whose exit was DENIED is right (an un-retired CANDIDATE would
    keep blocking legitimate opposite intents for its whole window), but the durable row key is
    ``(position_id, position_version)`` and a denial does NOT bump the position version — so without a
    re-open the next tick's re-elected reversal could not record itself at all, and a later successful
    reduce would find a non-CANDIDATE proposal and silently skip its ``EXIT_REQUESTED`` bookkeeping.
    Re-opening restores the chain instead.

    Legal ONLY from ``EXPIRED``. ``CONSUMED`` is deliberately NOT re-openable: that reverse already
    took its permission for this position version, and re-opening it would mint a second one. The
    version still advances monotonically (no reset), so the CAS and the append-only log stay intact,
    and a fresh ``expires_at`` is required — a re-open earns a NEW window rather than inheriting a
    lapsed one.
    """
    _require_aware(at, "at")
    _require_aware(expires_at, "expires_at")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.EXPIRED})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    if expires_at <= at:
        return _reject(proposal, REVERSE_REJECT_EXPIRED)
    # S2-a (codex): only a retirement whose CAUSE was a transient exit failure may be re-opened. A
    # ``ttl_lapsed`` / ``candidate_position_closed_out_of_band`` retirement is a real end-of-opportunity
    # and re-opening it would resurrect a chain whose premise is gone.
    if (proposal.disposition_reason or "") not in allowed_reasons:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    return _advance(
        proposal,
        at=at,
        reason=REVERSE_ADVANCE_REOPENED,
        state=ReverseProposalState.CANDIDATE,
        expires_at=expires_at,
        # FRESH attempt authority. Without a new ``kill_epoch`` a re-open made after a kill trip was
        # permanently blocked by its own stale stamp (``kill_epoch_changed`` forever), and reusing the
        # old ``created_at`` / ``evidence_refs`` attributed the new attempt to the old one's provenance.
        kill_epoch=_require_epoch(kill_epoch, "kill_epoch"),
        created_at=at,
        evidence_refs=evidence_refs,
        protection_unresolved=False,
        # The prior attempt's proof is cleared, but the NEW attempt's EXPECTED reduce id is stamped
        # immediately ([b], grok final): leaving it ``None`` until ``request`` left a window in which a
        # flat position had no causation stamp to check at all.
        exit_effect_id=exit_effect_id,
        exit_requested_at=None,
        exit_terminal_at=None,
        revalidated_scenario_id=None,
        revalidated_at=None,
        disposition_reason=None,
    )


def restamp_expected_exit_effect(
    proposal: ReverseProposal,
    *,
    expected_version: int,
    exit_effect_id: str,
    at: datetime,
) -> ReverseTransition:
    """Refresh a CANDIDATE's EXPECTED reduce-effect id to the current deciding tick's ([b]).

    The stamp is derived from the electing decision's ``idempotency_key``, which changes as the frame /
    geometry changes. A CANDIDATE that survives several ticks (its reduce kept failing before commit)
    therefore holds a STALE stamp while the real reduce mints a different id — so the causation check
    would look for an effect that was never going to exist and the chain could never be proven.
    Re-stamping on every re-election keeps the expectation aligned with what the reduce will actually
    write. Legal from CANDIDATE only (once ``request`` has recorded the REAL effect id, the stamp is
    evidence and must not be rewritten); a no-op when the id already matches, so it costs no version
    churn on a stable frame.
    """
    _require_aware(at, "at")
    exit_effect_id = _require_text(exit_effect_id, "exit_effect_id")
    rejected = _guard(
        proposal, expected_version, frozenset({ReverseProposalState.CANDIDATE})
    )
    if rejected is not None:
        return rejected
    if at < proposal.updated_at:
        return _reject(proposal, REVERSE_REJECT_ILLEGAL)
    if proposal.exit_effect_id == exit_effect_id:
        return ReverseTransition(
            before=proposal.state,
            proposal=proposal,
            accepted=True,
            reason=REVERSE_UNCHANGED,
        )
    return _advance(
        proposal,
        at=at,
        reason="expected_exit_effect_restamped",
        state=ReverseProposalState.CANDIDATE,
        exit_effect_id=exit_effect_id,
    )


def opposite_entry_permitted(
    proposal: ReverseProposal,
    *,
    now: datetime,
    kill_epoch: int,
    symbol_position_open: bool,
    scenario_available_at: Optional[datetime],
) -> Tuple[bool, str]:
    """``(permitted, reason)`` for the opposite entry — True in REVALIDATED only.

    Order of checks is deliberate (most-fundamental first) so the reason a caller journals is the
    most informative one: expiry, then state, then the claim-time re-reads (kill epoch, symbol
    flatness, scenario freshness). Everything else is a closed gate with a typed reason, so
    "opposite intent = 0 until terminal" is a property of the default path, not of a wire.
    """
    if not isinstance(proposal, ReverseProposal):
        raise ValueError("proposal must be a ReverseProposal")
    _require_aware(now, "now")
    if scenario_available_at is not None:
        _require_aware(scenario_available_at, "scenario_available_at")
    if not isinstance(symbol_position_open, bool):
        raise ValueError("symbol_position_open must be boolean")
    if now > proposal.expires_at:
        return False, REVERSE_REJECT_EXPIRED
    if proposal.state is not ReverseProposalState.REVALIDATED:
        return False, REVERSE_REJECT_ILLEGAL
    if _require_epoch(kill_epoch, "kill_epoch") != proposal.kill_epoch:
        return False, REVERSE_REJECT_KILL_RETRIP
    if symbol_position_open:
        return False, REVERSE_REJECT_POSITION_OPEN
    if scenario_available_at is None:
        return False, REVERSE_REJECT_SCENARIO_CLOCK_UNKNOWN
    terminal_at = proposal.exit_terminal_at
    if terminal_at is None or scenario_available_at <= terminal_at:
        return False, REVERSE_REJECT_SCENARIO_NOT_FRESH
    return True, REVERSE_UNCHANGED


#: A proposal in one of these states has NOT yet earned an opposite entry: the exit is not proven
#: flat (CANDIDATE / EXIT_REQUESTED) or it is flat but no post-terminal scenario has revalidated it
#: (EXIT_TERMINAL). Any opposite intent seen while a governing proposal sits here was necessarily
#: built from a PRE-EXIT scenario, so it is retired rather than held (contract 4).
PRE_PERMISSION_STATES = frozenset(
    {
        ReverseProposalState.CANDIDATE,
        ReverseProposalState.EXIT_REQUESTED,
        ReverseProposalState.EXIT_TERMINAL,
    }
)

#: The subset of :data:`PRE_PERMISSION_STATES` where the exit is NOT YET PROVEN FLAT. An opposite
#: intent seen here is unconditionally retired: in a one-way venue it could only net against a
#: residual.
NOT_FLAT_STATES = frozenset(
    {ReverseProposalState.CANDIDATE, ReverseProposalState.EXIT_REQUESTED}
)

#: No active proposal governs this intent — the entry lane behaves exactly as before (see
#: :func:`resolve_opposite_entry_gate` for why this default is the safe one).
REVERSE_GATE_NO_PROPOSAL = "no_governing_reverse_proposal"


class ReverseProposalPort(Protocol):
    """The durable seam the entry lane consults. Implemented by the effect store (P2-M6 ④).

    Declared HERE, beside the state machine whose invariants it persists, so the app layer depends
    on this Protocol and never on a concrete store type — and so the two contracts stated in the
    module docstring (row key, expiry semantics) live in the same file as the interface that must
    honour them.
    """

    def read_active_reverse_proposals(
        self, symbol: str
    ) -> Tuple[ReverseProposal, ...]:
        """Every NON-terminal proposal for the symbol (``CONSUMED``/``EXPIRED`` excluded)."""
        ...

    def apply_reverse_transition(self, transition: ReverseTransition) -> bool:
        """CAS-write an accepted transition; ``False`` when a concurrent writer won the version."""
        ...


class ReverseGateVerdict(str, Enum):
    """What the entry lane must do with one ready intent."""

    #: Nothing governs it — claim exactly as before (byte-identical to the pre-M6 path).
    PASS = "pass"
    #: A governing proposal has not earned permission — retire this pre-exit opposite intent.
    RETIRE = "retire"
    #: The exit is PROVEN FLAT and this candidate's scenario became available AFTER that terminal, so
    #: the proposal may advance ``EXIT_TERMINAL -> REVALIDATED`` and then be consumed. This is the
    #: verdict that actually OPENS a reverse (S1-1): without it the chain dead-ended at EXIT_TERMINAL
    #: and the lane only ever blocked the opposite side harder and longer.
    REVALIDATE = "revalidate"
    #: Permission holds at claim time — claim it and CONSUME the proposal in the same lane.
    CONSUME = "consume"
    #: Governed and revalidated, but a claim-time re-read failed (kill re-trip / position back /
    #: stale scenario / expiry). Skip this tick WITHOUT retiring — it is retryable.
    BLOCK = "block"


@dataclass(frozen=True)
class ReverseGateDecision:
    """The verdict for one intent plus the typed reason and the electing proposal (if any)."""

    verdict: ReverseGateVerdict
    reason: str
    proposal: Optional[ReverseProposal] = None

    def __post_init__(self) -> None:
        if not isinstance(self.verdict, ReverseGateVerdict):
            raise ValueError("verdict must be a ReverseGateVerdict")
        _require_text(self.reason, "reason")
        if self.proposal is not None and not isinstance(self.proposal, ReverseProposal):
            raise ValueError("proposal must be a ReverseProposal or None")
        if self.verdict is ReverseGateVerdict.PASS and self.proposal is not None:
            raise ValueError("a PASS verdict is by definition ungoverned")
        if self.verdict is not ReverseGateVerdict.PASS and self.proposal is None:
            raise ValueError("a governed verdict must name its proposal")


def resolve_opposite_entry_gate(
    *,
    symbol: str,
    side: Side,
    proposals: Iterable[ReverseProposal],
    now: datetime,
    kill_epoch: int,
    symbol_position_open: bool,
    scenario_available_at: Optional[datetime],
) -> ReverseGateDecision:
    """Decide one ready intent against the symbol's active reverse proposals (pure).

    A proposal GOVERNS an intent only when the symbol matches AND the intent's side is the
    proposal's reverse side (:func:`reverse_entry_side`). A SAME-side intent on that symbol is not a
    reverse: while the old position is open 06's ``symbol_position_exists`` already denies it, and
    after the flat it is an ordinary re-entry this gate has no business touching.

    **Why PASS-when-ungoverned is the safe default.** With no governing proposal the verdict is
    ``PASS``, i.e. the entry lane is byte-identical to its pre-M6 behaviour. That direction is
    deliberate: this gate can only ever TIGHTEN (a proposal's existence adds a requirement), never
    loosen, so a missing/failed producer wire degrades to today's behaviour instead of inventing a
    permission. The complementary half — creating the proposal when a REVERSAL_EVIDENCE exit fires —
    is seam ⑤; until it lands no proposal exists and this resolver is a provable no-op on live
    traffic (locked by test).

    **Fail-closed conjunction.** If ANY governing proposal is still in
    :data:`PRE_PERMISSION_STATES` the verdict is ``RETIRE``, even when another governing proposal
    would permit: one un-proven flat is enough to forbid an opposite order in a one-way venue. Only
    when every governing proposal is ``REVALIDATED`` is the freshest elected and re-checked through
    :func:`opposite_entry_permitted`.
    """
    symbol = _require_text(symbol, "symbol").upper()
    if not isinstance(side, Side):
        raise ValueError("side must be a Side")
    _require_aware(now, "now")
    if scenario_available_at is not None:
        _require_aware(scenario_available_at, "scenario_available_at")
    if not isinstance(symbol_position_open, bool):
        raise ValueError("symbol_position_open must be boolean")
    governing = [
        proposal
        for proposal in proposals
        if proposal.symbol == symbol
        and proposal.state not in TERMINAL_STATES
        and reverse_entry_side(proposal) is side
        # S1-2 (grok): an EXPIRED proposal must stop governing. Without this an expired CANDIDATE kept
        # RETIRING every opposite intent for the symbol FOREVER (the expiry check lived only inside
        # ``opposite_entry_permitted``, which the pre-permission branch never reached) — a permanent
        # burn of legitimate opportunities. The durable row is retired separately by the manage sweep;
        # this makes the JUDGMENT immune to that housekeeping having not run yet.
        # 1순위 (codex): TTL expresses "the OPPORTUNITY lapsed", never "an unresolved RISK is
        # released". A proposal whose terminal proof is blocked by a LIVE protective leg keeps
        # governing past its expiry — otherwise the gate would let a reverse fill while an orphaned
        # bracket still sits on the position, and that bracket would then act against the NEW side.
        and (now <= proposal.expires_at or proposal.protection_unresolved)
    ]
    if not governing:
        return ReverseGateDecision(
            verdict=ReverseGateVerdict.PASS, reason=REVERSE_GATE_NO_PROPOSAL
        )
    # S1-1: the exit is not yet PROVEN FLAT -> unconditional retire (a one-way venue would net against
    # the residual). EXIT_TERMINAL is deliberately NOT here any more: a proven-flat proposal is exactly
    # the case a post-terminal scenario may REVALIDATE.
    pre_permission = [
        proposal for proposal in governing if proposal.state in NOT_FLAT_STATES
    ]
    if pre_permission:
        # Deterministic election among several (newest first, id tiebreak) so the journalled
        # provenance is stable across store ordering.
        elected = sorted(
            pre_permission,
            key=lambda item: (item.created_at, item.proposal_id),
            reverse=True,
        )[0]
        return ReverseGateDecision(
            verdict=ReverseGateVerdict.RETIRE,
            reason=f"reverse_pre_permission:{elected.state.value}",
            proposal=elected,
        )
    # 3순위 (codex): the CONSUMING block is a FAIL-CLOSED CONJUNCTION over the whole governing set,
    # exactly like the not-yet-flat check above — not a property of the elected row. Applying it only
    # to the election let a NEWER REVALIDATED proposal out-sort an older CONSUMING one and consume a
    # second permission for the same symbol (the double reverse the two-phase consume exists to stop).
    consuming = [
        proposal
        for proposal in governing
        if proposal.state is ReverseProposalState.CONSUMING
    ]
    if consuming:
        return ReverseGateDecision(
            verdict=ReverseGateVerdict.BLOCK,
            reason=REVERSE_REJECT_CONSUME_IN_FLIGHT,
            proposal=sorted(
                consuming, key=lambda item: (item.created_at, item.proposal_id), reverse=True
            )[0],
        )
    elected = sorted(
        governing, key=lambda item: (item.created_at, item.proposal_id), reverse=True
    )[0]
    if elected.state is ReverseProposalState.EXIT_TERMINAL:
        # S1-1 THE OPENING GATE. The flat is proven; the only remaining question is contract 4's
        # freshness: did THIS candidate's scenario become available strictly AFTER the terminal exit?
        # If yes the caller advances the proposal to REVALIDATED and consumes it (the reverse opens).
        # If not, this candidate is a PRE-EXIT thesis and is retired — the proposal itself stays
        # EXIT_TERMINAL so a genuinely fresh scenario can still revalidate it later.
        terminal_at = elected.exit_terminal_at
        if scenario_available_at is None:
            return ReverseGateDecision(
                verdict=ReverseGateVerdict.RETIRE,
                reason=REVERSE_REJECT_SCENARIO_CLOCK_UNKNOWN,
                proposal=elected,
            )
        if terminal_at is None or scenario_available_at <= terminal_at:
            return ReverseGateDecision(
                verdict=ReverseGateVerdict.RETIRE,
                reason=REVERSE_REJECT_SCENARIO_NOT_FRESH,
                proposal=elected,
            )
        if kill_epoch != elected.kill_epoch:
            return ReverseGateDecision(
                verdict=ReverseGateVerdict.BLOCK,
                reason=REVERSE_REJECT_KILL_RETRIP,
                proposal=elected,
            )
        if symbol_position_open:
            return ReverseGateDecision(
                verdict=ReverseGateVerdict.BLOCK,
                reason=REVERSE_REJECT_POSITION_OPEN,
                proposal=elected,
            )
        return ReverseGateDecision(
            verdict=ReverseGateVerdict.REVALIDATE,
            reason=REVERSE_ADVANCE_REVALIDATED,
            proposal=elected,
        )
    permitted, reason = opposite_entry_permitted(
        elected,
        now=now,
        kill_epoch=kill_epoch,
        symbol_position_open=symbol_position_open,
        scenario_available_at=scenario_available_at,
    )
    if permitted:
        return ReverseGateDecision(
            verdict=ReverseGateVerdict.CONSUME, reason=reason, proposal=elected
        )
    # An UNPROVABLE scenario clock is permanent (the row was reaped and never returns), so BLOCKing
    # would retry the same refusal every tick until the proposal expired. Retire the intent instead;
    # every OTHER refusal (kill re-trip, position back, stale-but-known clock, expiry) is transient in
    # principle and stays retryable.
    verdict = (
        ReverseGateVerdict.RETIRE
        if reason == REVERSE_REJECT_SCENARIO_CLOCK_UNKNOWN
        else ReverseGateVerdict.BLOCK
    )
    return ReverseGateDecision(verdict=verdict, reason=reason, proposal=elected)


__all__ = [
    "revert_consume_reverse_proposal",
    "finalize_consume_reverse_proposal",
    "begin_consume_reverse_proposal",
    "REVERSE_REJECT_CONSUME_IN_FLIGHT",
    "REVERSE_ADVANCE_CONSUME_REVERTED",
    "REVERSE_ADVANCE_CONSUMING",
    "NOT_FLAT_STATES",
    "PRE_PERMISSION_STATES",
    "REVERSE_ADVANCE_CONSUMED",
    "REVERSE_ADVANCE_EXIT_REQUESTED",
    "REVERSE_ADVANCE_EXPIRED",
    "REVERSE_ADVANCE_REOPENED",
    "REVERSE_ADVANCE_REVALIDATED",
    "REVERSE_ADVANCE_TERMINAL",
    "REVERSE_GATE_NO_PROPOSAL",
    "REVERSE_REJECT_EXPIRED",
    "REVERSE_REJECT_ILLEGAL",
    "REVERSE_REJECT_KILL_RETRIP",
    "REVERSE_REJECT_NOT_TERMINAL",
    "REVERSE_REJECT_POSITION_OPEN",
    "REVERSE_REJECT_SCENARIO_CLOCK_UNKNOWN",
    "REVERSE_REJECT_SCENARIO_NOT_FRESH",
    "REVERSE_REJECT_STALE_VERSION",
    "REVERSE_UNCHANGED",
    "TERMINAL_STATES",
    "ReverseGateDecision",
    "ReverseGateVerdict",
    "ReverseProposal",
    "ReverseProposalPort",
    "ReverseProposalState",
    "ReverseTransition",
    "consume_reverse_proposal",
    "expire_reverse_proposal",
    "observe_exit_settlement",
    "open_reverse_proposal",
    "opposite_entry_permitted",
    "reopen_reverse_proposal",
    "request_reverse_exit",
    "restamp_expected_exit_effect",
    "resolve_opposite_entry_gate",
    "revalidate_reverse_proposal",
    "reverse_entry_side",
]
