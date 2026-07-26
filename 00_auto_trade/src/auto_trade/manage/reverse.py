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
from datetime import datetime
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


class ReverseProposalState(str, Enum):
    CANDIDATE = "candidate"
    EXIT_REQUESTED = "exit_requested"
    EXIT_TERMINAL = "exit_terminal"
    REVALIDATED = "revalidated"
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
        for name in ("created_at", "updated_at", "expires_at"):
            _require_aware(getattr(self, name), name)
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
        ):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _require_text(value, name))
        for name in ("exit_requested_at", "exit_terminal_at", "revalidated_at", "consumed_at"):
            value = getattr(self, name)
            if value is not None:
                _require_aware(value, name)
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
    ReverseProposalState.EXIT_TERMINAL: frozenset(
        {ReverseProposalState.EXIT_REQUESTED, ReverseProposalState.EXIT_TERMINAL}
    ),
    ReverseProposalState.REVALIDATED: frozenset(
        {
            ReverseProposalState.EXIT_REQUESTED,
            ReverseProposalState.EXIT_TERMINAL,
            ReverseProposalState.REVALIDATED,
        }
    ),
    ReverseProposalState.CONSUMED: frozenset(
        {
            ReverseProposalState.EXIT_REQUESTED,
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


def _advance(proposal: ReverseProposal, *, at: datetime, **changes) -> ReverseTransition:
    updated = replace(proposal, version=proposal.version + 1, updated_at=at, **changes)
    return ReverseTransition(
        before=proposal.state, proposal=updated, accepted=True, reason=updated.state.value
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
        proposal, expected_version, frozenset({ReverseProposalState.EXIT_REQUESTED})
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
        state=ReverseProposalState.CONSUMED,
        consumed_intent_id=_require_text(intent_id, "intent_id"),
        consumed_at=at,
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
        state=ReverseProposalState.EXPIRED,
        disposition_reason=_require_text(reason, "reason"),
    )


def opposite_entry_permitted(
    proposal: ReverseProposal,
    *,
    now: datetime,
    kill_epoch: int,
    symbol_position_open: bool,
    scenario_available_at: datetime,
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
    scenario_available_at: datetime,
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
    _require_aware(scenario_available_at, "scenario_available_at")
    if not isinstance(symbol_position_open, bool):
        raise ValueError("symbol_position_open must be boolean")
    governing = [
        proposal
        for proposal in proposals
        if proposal.symbol == symbol
        and proposal.state not in TERMINAL_STATES
        and reverse_entry_side(proposal) is side
    ]
    if not governing:
        return ReverseGateDecision(
            verdict=ReverseGateVerdict.PASS, reason=REVERSE_GATE_NO_PROPOSAL
        )
    pre_permission = [
        proposal for proposal in governing if proposal.state in PRE_PERMISSION_STATES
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
    elected = sorted(
        governing, key=lambda item: (item.created_at, item.proposal_id), reverse=True
    )[0]
    permitted, reason = opposite_entry_permitted(
        elected,
        now=now,
        kill_epoch=kill_epoch,
        symbol_position_open=symbol_position_open,
        scenario_available_at=scenario_available_at,
    )
    return ReverseGateDecision(
        verdict=ReverseGateVerdict.CONSUME if permitted else ReverseGateVerdict.BLOCK,
        reason=reason,
        proposal=elected,
    )


__all__ = [
    "PRE_PERMISSION_STATES",
    "REVERSE_GATE_NO_PROPOSAL",
    "REVERSE_REJECT_EXPIRED",
    "REVERSE_REJECT_ILLEGAL",
    "REVERSE_REJECT_KILL_RETRIP",
    "REVERSE_REJECT_NOT_TERMINAL",
    "REVERSE_REJECT_POSITION_OPEN",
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
    "request_reverse_exit",
    "resolve_opposite_entry_gate",
    "revalidate_reverse_proposal",
    "reverse_entry_side",
]
