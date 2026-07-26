"""Durable ``ReverseProposal`` plane (P2-M6 ④) — same sqlite file, separate module.

Implements :class:`~auto_trade.manage.reverse.ReverseProposalPort` over two tables that live in the
**same sqlite file as the effect store**, so a terminal-proof observation (residual / unknown orders /
protective legs, all effect-store facts) and the resulting reverse state write can share one
transaction boundary when the manage lane needs it. The precedent for a second store class bound to
one file is :class:`~auto_trade.infra.kill.AuthorityVersionStore` (``effect_store.authority_store()``
hands out exactly that), and this module follows its construction discipline: ``PRAGMA journal_mode``
outside any transaction, then ``BEGIN IMMEDIATE`` with an ``in_transaction``-guarded ROLLBACK.

It is a SEPARATE module rather than two more tables inside the 5000-line ``effect_store`` (lead
판정 2026-07-26): atomicity only needs the same *file*, while a separate module shrinks the
concurrent-edit surface of the highest-traffic durable SSOT.

## The two contracts from ``manage/reverse.py`` are enforced here, not merely documented

1. **Row key = ``(position_id, position_version)``, never ``proposal_id``.** ``proposal_id`` folds the
   kill epoch, so a kill trip+clear between two ticks re-derives a DIFFERENT id for the SAME
   opportunity. Keying the row on the position identity makes that case surface as
   :meth:`open_reverse_proposal` returning ``False`` on an existing row (the caller then EXPIRES it
   through the state machine) instead of silently minting a second CANDIDATE row that would restart
   the proof chain in parallel. :meth:`open_reverse_proposal` therefore never overwrites.
2. **Append-only transition log.** The current row advances by CAS (``version``), and every ACCEPTED
   advance also appends one immutable row to ``reverse_proposal_transitions``. Nothing in this module
   UPDATEs or DELETEs that log, so "why is this proposal in this state" is answerable after the fact
   and a replay can reconstruct the whole machine. A rejected transition is never persisted at all
   (:meth:`apply_reverse_transition` raises on one) — a rejection is not a state change.

Validation is NOT duplicated: every row is rehydrated through the :class:`ReverseProposal`
constructor, so a corrupt/half-written row (a state claiming a proof whose fields are absent) raises
at the read boundary exactly as it would in memory. There is one validation SSOT.

No network, no order path, no clock of its own: every instant is supplied by the caller and stored
verbatim (PIT discipline — the availability clocks the freshness re-checks compare must survive a
restart byte-identically).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

from auto_trade.manage.reverse import (
    REVERSE_UNCHANGED,
    TERMINAL_STATES,
    ReverseProposal,
    ReverseProposalState,
    ReverseTransition,
)
from auto_trade.strategy.models import Side

logger = logging.getLogger(__name__)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS reverse_proposals (
    position_id TEXT NOT NULL,
    position_version INTEGER NOT NULL CHECK (position_version >= 0),
    proposal_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    exiting_side TEXT NOT NULL,
    state TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    kill_epoch INTEGER NOT NULL CHECK (kill_epoch >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    evidence_refs TEXT NOT NULL,
    exit_effect_id TEXT,
    exit_requested_at TEXT,
    exit_terminal_at TEXT,
    revalidated_scenario_id TEXT,
    revalidated_at TEXT,
    consumed_intent_id TEXT,
    consumed_at TEXT,
    disposition_reason TEXT,
    scenario_id TEXT,
    leg_id TEXT,
    protection_unresolved INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (position_id, position_version)
);
CREATE TABLE IF NOT EXISTS reverse_proposal_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    position_version INTEGER NOT NULL,
    from_version INTEGER NOT NULL,
    to_version INTEGER NOT NULL,
    before_state TEXT NOT NULL,
    after_state TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    kill_epoch INTEGER,
    attempt_created_at TEXT,
    evidence_refs TEXT
);
"""

# Per-read indices. The entry lane runs ``read_active_reverse_proposals`` for a symbol on EVERY entry
# tick, and the replay/attribution reads walk one proposal's log — both would otherwise be O(rows)
# scans as the append-only log grows without bound (the degradation class that stalled the bot through
# scenario_store on 2026-07-25 and that HF-2's ``idx_order_facts_position`` addresses for order facts).
# Pure additive DDL: no row is rewritten and no query semantics change.
_INDICES = (
    """
    CREATE INDEX IF NOT EXISTS idx_reverse_proposals_symbol_state
        ON reverse_proposals (symbol, state)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_reverse_transitions_proposal
        ON reverse_proposal_transitions (proposal_id, to_version)
    """,
)

_TERMINAL_VALUES = tuple(sorted(state.value for state in TERMINAL_STATES))

_OPTIONAL_TEXT_COLUMNS = (
    "scenario_id",
    "leg_id",
    "exit_effect_id",
    "revalidated_scenario_id",
    "consumed_intent_id",
    "disposition_reason",
)
_OPTIONAL_INSTANT_COLUMNS = (
    "exit_requested_at",
    "exit_terminal_at",
    "revalidated_at",
    "consumed_at",
)


def _instant(value: object) -> Optional[datetime]:
    if value is None:
        return None
    return datetime.fromisoformat(str(value))


def _row_to_proposal(row: sqlite3.Row) -> ReverseProposal:
    """Rehydrate one row through the dataclass constructor (single validation SSOT)."""
    optional = {name: row[name] for name in _OPTIONAL_TEXT_COLUMNS}
    optional.update(
        {name: _instant(row[name]) for name in _OPTIONAL_INSTANT_COLUMNS}
    )
    return ReverseProposal(
        proposal_id=str(row["proposal_id"]),
        position_id=str(row["position_id"]),
        symbol=str(row["symbol"]),
        exiting_side=Side(str(row["exiting_side"])),
        state=ReverseProposalState(str(row["state"])),
        version=int(row["version"]),
        position_version=int(row["position_version"]),
        kill_epoch=int(row["kill_epoch"]),
        created_at=datetime.fromisoformat(str(row["created_at"])),
        updated_at=datetime.fromisoformat(str(row["updated_at"])),
        expires_at=datetime.fromisoformat(str(row["expires_at"])),
        evidence_refs=tuple(json.loads(str(row["evidence_refs"]))),
        protection_unresolved=bool(row["protection_unresolved"]),
        **optional,
    )


def _proposal_values(proposal: ReverseProposal) -> tuple:
    return (
        proposal.position_id,
        proposal.position_version,
        proposal.proposal_id,
        proposal.symbol,
        proposal.exiting_side.value,
        proposal.state.value,
        proposal.version,
        proposal.kill_epoch,
        proposal.created_at.isoformat(),
        proposal.updated_at.isoformat(),
        proposal.expires_at.isoformat(),
        json.dumps(list(proposal.evidence_refs), separators=(",", ":")),
        proposal.exit_effect_id,
        None if proposal.exit_requested_at is None else proposal.exit_requested_at.isoformat(),
        None if proposal.exit_terminal_at is None else proposal.exit_terminal_at.isoformat(),
        proposal.revalidated_scenario_id,
        None if proposal.revalidated_at is None else proposal.revalidated_at.isoformat(),
        proposal.consumed_intent_id,
        None if proposal.consumed_at is None else proposal.consumed_at.isoformat(),
        proposal.disposition_reason,
        proposal.scenario_id,
        proposal.leg_id,
        1 if proposal.protection_unresolved else 0,
    )


def _is_fixpoint(transition: ReverseTransition) -> bool:
    """True when an accepted transition changed nothing (the idempotent re-observation)."""
    return (
        transition.reason == REVERSE_UNCHANGED
        and transition.before is transition.proposal.state
    )


def _rehydrate_isolated(rows) -> Tuple[ReverseProposal, ...]:
    """Rehydrate rows one-by-one, SKIPPING (and logging) any that fail validation.

    S2-c (codex): the batch readers feed a sweep that runs on EVERY manage tick. A single corrupt row
    raising inside a comprehension starved the whole sweep forever — every OTHER proposal stopped being
    observed because of one bad neighbour. Per-row isolation bounds the damage to the bad row, and the
    skip is logged rather than silent. Validation still happens (the constructor is the SSOT), so a
    corrupt row is never silently "repaired" into a usable proposal.
    """
    healthy: list[ReverseProposal] = []
    for row in rows:
        try:
            healthy.append(_row_to_proposal(row))
        except Exception as exc:
            logger.warning(
                "skipping a corrupt reverse_proposals row position=%s version=%s: %s: %s",
                row["position_id"],
                row["position_version"],
                type(exc).__name__,
                exc,
            )
    return tuple(healthy)


class SqliteReverseProposalStore:
    """Durable :class:`ReverseProposalPort` implementation (see module docstring)."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    #: 2순위 (codex). A 10s busy timeout meant a locked reverse table could DELAY a risk-reducing
    #: flatten by up to 10s even though the exception was swallowed — 구조확정 2 requires the exit not to
    #: WAIT on an observation plane either. 0.2s mirrors the ``risk_decisions`` verdict-plane precedent:
    #: give up almost immediately and lose the bookkeeping (a lost row blocks nothing — it is an
    #: opportunity cost, never a safety one).
    _BUSY_TIMEOUT_SECONDS = 0.2

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._BUSY_TIMEOUT_SECONDS, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            # PRAGMA journal_mode must run OUTSIDE a transaction (AuthorityVersionStore discipline).
            connection.execute("PRAGMA journal_mode=WAL")
            # ``executescript`` also runs outside the transaction, and NOT by accident: sqlite3
            # implicitly COMMITs any pending transaction before executing a script, so opening
            # BEGIN IMMEDIATE first would silently end it and the COMMIT below would raise
            # "cannot commit - no transaction is active". ``effect_store._initialize`` has the same
            # ordering (CREATE TABLE script, then BEGIN IMMEDIATE for the migration/index work);
            # ``CREATE TABLE IF NOT EXISTS`` is individually atomic, so nothing is at risk.
            connection.executescript(_SCHEMA)
            connection.execute("BEGIN IMMEDIATE")
            try:
                # #1 identity columns. Additive + idempotent (the column check makes re-running safe);
                # pre-#1 rows stay NULL, which the sweep reads as "cannot prove the unknown-order leg"
                # and therefore leaves pending — never a fabricated terminal.
                existing_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(reverse_proposals)")
                }
                for column in ("scenario_id", "leg_id"):
                    if column not in existing_columns:
                        connection.execute(
                            f"ALTER TABLE reverse_proposals ADD COLUMN {column} TEXT"
                        )
                # S2 (codex): attempt-level authority in the append-only log. A re-open OVERWRITES
                # ``kill_epoch`` / ``created_at`` / ``evidence_refs`` on the current row, so without
                # these the first attempt's authority was unrecoverable from the audit trail.
                log_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(reverse_proposal_transitions)"
                    )
                }
                for column, decl in (
                    ("kill_epoch", "INTEGER"),
                    ("attempt_created_at", "TEXT"),
                    ("evidence_refs", "TEXT"),
                ):
                    if column not in log_columns:
                        connection.execute(
                            f"ALTER TABLE reverse_proposal_transitions ADD COLUMN {column} {decl}"
                        )
                if "protection_unresolved" not in existing_columns:
                    connection.execute(
                        "ALTER TABLE reverse_proposals "
                        "ADD COLUMN protection_unresolved INTEGER NOT NULL DEFAULT 0"
                    )
                for statement in _INDICES:
                    connection.execute(statement)
                connection.execute("COMMIT")
            except Exception:
                # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
                # (SQLITE_BUSY) an unconditional ROLLBACK raises "cannot rollback - no transaction is
                # active" and masks the real "database is locked".
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ writes

    def open_reverse_proposal(self, proposal: ReverseProposal) -> bool:
        """Insert a CANDIDATE row. ``False`` when the ``(position_id, position_version)`` row exists.

        NEVER overwrites (contract 1). ``False`` covers both benign re-opens (the same opportunity
        re-derived on a later tick — idempotent) and the kill trip+clear case where ``proposal_id``
        differs for the same row key: the caller must then advance the EXISTING row through the state
        machine (expire it) rather than mint a parallel proof chain. A differing id is logged so the
        case is visible instead of silently swallowed.
        """
        if not isinstance(proposal, ReverseProposal):
            raise ValueError("proposal must be a ReverseProposal")
        if proposal.state is not ReverseProposalState.CANDIDATE or proposal.version != 1:
            raise ValueError("open accepts a fresh CANDIDATE proposal at version 1")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT proposal_id, state FROM reverse_proposals
                WHERE position_id = ? AND position_version = ?
                """,
                (proposal.position_id, proposal.position_version),
            ).fetchone()
            if existing is not None:
                connection.execute("COMMIT")
                if str(existing["proposal_id"]) != proposal.proposal_id:
                    logger.info(
                        "reverse proposal row already exists with a different id "
                        "(position=%s version=%s stored=%s derived=%s state=%s) — the existing row "
                        "must be advanced through the state machine, not replaced",
                        proposal.position_id,
                        proposal.position_version,
                        existing["proposal_id"],
                        proposal.proposal_id,
                        existing["state"],
                    )
                return False
            connection.execute(
                """
                INSERT INTO reverse_proposals (
                    position_id, position_version, proposal_id, symbol, exiting_side,
                    state, version, kill_epoch, created_at, updated_at, expires_at,
                    evidence_refs, exit_effect_id, exit_requested_at, exit_terminal_at,
                    revalidated_scenario_id, revalidated_at, consumed_intent_id,
                    consumed_at, disposition_reason, scenario_id, leg_id,
                    protection_unresolved
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _proposal_values(proposal),
            )
            connection.execute(
                """
                INSERT INTO reverse_proposal_transitions (
                    proposal_id, position_id, position_version, from_version, to_version,
                    before_state, after_state, reason, recorded_at,
                    kill_epoch, attempt_created_at, evidence_refs
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.proposal_id,
                    proposal.position_id,
                    proposal.position_version,
                    0,
                    proposal.version,
                    ReverseProposalState.CANDIDATE.value,
                    ReverseProposalState.CANDIDATE.value,
                    "opened",
                    proposal.created_at.isoformat(),
                    proposal.kill_epoch,
                    proposal.created_at.isoformat(),
                    json.dumps(list(proposal.evidence_refs), separators=(",", ":")),
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def apply_reverse_transition(self, transition: ReverseTransition) -> bool:
        """CAS-write an ACCEPTED transition and append its log row. ``False`` on a lost race.

        The CAS is ``WHERE position_id = ? AND position_version = ? AND version = from_version``,
        where ``from_version = proposal.version - 1`` (the state machine bumps by exactly one), so two
        concurrent writers cannot both advance the machine — the loser gets ``False`` and re-reads.

        A REJECTED transition raises: a rejection is not a state change and must never be persisted as
        one. An accepted FIXPOINT (the idempotent terminal re-observation, ``REVERSE_UNCHANGED`` with
        an unchanged state) is a no-op that returns ``True`` without touching the row or the log — so
        replaying settlement on every tick cannot churn the version or inflate the append-only log.
        """
        if not isinstance(transition, ReverseTransition):
            raise ValueError("transition must be a ReverseTransition")
        if not transition.accepted:
            raise ValueError(
                "a rejected transition is not a state change and must not be persisted"
            )
        if _is_fixpoint(transition):
            return True
        proposal = transition.proposal
        from_version = proposal.version - 1
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE reverse_proposals
                SET proposal_id = ?, symbol = ?, exiting_side = ?, state = ?, version = ?,
                    kill_epoch = ?, created_at = ?, updated_at = ?, expires_at = ?,
                    evidence_refs = ?,
                    exit_effect_id = ?, exit_requested_at = ?, exit_terminal_at = ?,
                    revalidated_scenario_id = ?, revalidated_at = ?, consumed_intent_id = ?,
                    consumed_at = ?, disposition_reason = ?, scenario_id = ?, leg_id = ?,
                    protection_unresolved = ?
                WHERE position_id = ? AND position_version = ? AND version = ?
                """,
                (
                    proposal.proposal_id,
                    proposal.symbol,
                    proposal.exiting_side.value,
                    proposal.state.value,
                    proposal.version,
                    proposal.kill_epoch,
                    # ``created_at`` IS mutable — the S2-a re-open stamps a fresh attempt instant.
                    # Omitting it here let the durable row keep the OLD instant while the in-memory
                    # record carried the new one: a silent read-back drift (the class of defect where a
                    # writer persists only some of a record's mutable fields).
                    proposal.created_at.isoformat(),
                    proposal.updated_at.isoformat(),
                    proposal.expires_at.isoformat(),
                    json.dumps(list(proposal.evidence_refs), separators=(",", ":")),
                    proposal.exit_effect_id,
                    None
                    if proposal.exit_requested_at is None
                    else proposal.exit_requested_at.isoformat(),
                    None
                    if proposal.exit_terminal_at is None
                    else proposal.exit_terminal_at.isoformat(),
                    proposal.revalidated_scenario_id,
                    None if proposal.revalidated_at is None else proposal.revalidated_at.isoformat(),
                    proposal.consumed_intent_id,
                    None if proposal.consumed_at is None else proposal.consumed_at.isoformat(),
                    proposal.disposition_reason,
                    proposal.scenario_id,
                    proposal.leg_id,
                    1 if proposal.protection_unresolved else 0,
                    proposal.position_id,
                    proposal.position_version,
                    from_version,
                ),
            ).rowcount
            if not updated:
                connection.execute("COMMIT")
                return False  # a concurrent writer advanced the version — caller re-reads
            connection.execute(
                """
                INSERT INTO reverse_proposal_transitions (
                    proposal_id, position_id, position_version, from_version, to_version,
                    before_state, after_state, reason, recorded_at,
                    kill_epoch, attempt_created_at, evidence_refs
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.proposal_id,
                    proposal.position_id,
                    proposal.position_version,
                    from_version,
                    proposal.version,
                    transition.before.value,
                    proposal.state.value,
                    transition.reason,
                    proposal.updated_at.isoformat(),
                    proposal.kill_epoch,
                    proposal.created_at.isoformat(),
                    json.dumps(list(proposal.evidence_refs), separators=(",", ":")),
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    # ------------------------------------------------------------------- reads

    def read_reverse_proposal(
        self, position_id: str, position_version: int
    ) -> Optional[ReverseProposal]:
        """The durable row for one reverse opportunity, or ``None``."""
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM reverse_proposals
                WHERE position_id = ? AND position_version = ?
                """,
                (position_id, position_version),
            ).fetchone()
        return None if row is None else _row_to_proposal(row)

    def read_active_reverse_proposals(self, symbol: str) -> Tuple[ReverseProposal, ...]:
        """Every NON-terminal proposal for the symbol (the entry lane's per-tick read).

        Ordered oldest-first for a deterministic return; the gate resolver does its own election, so
        this ordering is provenance stability only, never policy.
        """
        placeholders = ",".join("?" for _ in _TERMINAL_VALUES)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM reverse_proposals
                WHERE symbol = ? AND state NOT IN ({placeholders})
                ORDER BY created_at, proposal_id
                """,
                (symbol.strip().upper(), *_TERMINAL_VALUES),
            ).fetchall()
        return _rehydrate_isolated(rows)

    def read_pending_terminal_proposals(self) -> Tuple[ReverseProposal, ...]:
        """Every proposal awaiting its terminal proof (``EXIT_REQUESTED`` or ``CANDIDATE``), oldest first.

        The tick-level sweep's input (#1). It is deliberately NOT scoped to open positions: a proposal
        reaches its terminal exactly when its position STOPS being open, so a position-scoped read
        could never observe it (``read_open_protective_positions`` joins the live position row).
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM reverse_proposals
                WHERE state IN (?, ?)
                ORDER BY created_at, proposal_id
                """,
                (
                    ReverseProposalState.EXIT_REQUESTED.value,
                    # codex 3순위: a crash between the reduce COMMIT and the EXIT_REQUESTED write
                    # leaves a CANDIDATE whose position row is already gone — the manage loop can
                    # never revisit it (no live position) so, queried on EXIT_REQUESTED alone, it
                    # stuck forever and RETIRED every later opposite intent. It must be swept too.
                    ReverseProposalState.CANDIDATE.value,
                ),
            ).fetchall()
        return tuple(_row_to_proposal(row) for row in rows)

    def read_expired_proposals(self, now: datetime) -> Tuple[ReverseProposal, ...]:
        """Non-terminal proposals whose window has lapsed (``expires_at < now``), oldest first.

        S1-2 housekeeping input: the pure gate already refuses to let an expired proposal GOVERN, so
        this only retires the durable row (keeping the active set small and the disposition auditable).
        """
        placeholders = ",".join("?" for _ in _TERMINAL_VALUES)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM reverse_proposals
                WHERE state NOT IN ({placeholders}) AND expires_at < ?
                ORDER BY created_at, proposal_id
                """,
                # S2-b: the stored instants are UTC-normalized by ``ReverseProposal``, so the bound must
                # be too — an ISO TEXT (lexicographic) comparison only agrees with an absolute datetime
                # comparison when both sides carry the same offset.
                (*_TERMINAL_VALUES, now.astimezone(timezone.utc).isoformat()),
            ).fetchall()
        return _rehydrate_isolated(rows)

    def read_consuming_proposals(self) -> Tuple[ReverseProposal, ...]:
        """Permissions stranded mid-claim (state ``CONSUMING``), oldest first (codex #1).

        ``CONSUMING`` BLOCKS, so a row left here by a process death would block that symbol's opposite
        side indefinitely — it needs an explicit reconciliation producer, which is what reads this.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM reverse_proposals
                WHERE state = ?
                ORDER BY created_at, proposal_id
                """,
                (ReverseProposalState.CONSUMING.value,),
            ).fetchall()
        return _rehydrate_isolated(rows)

    def read_transition_log(self, proposal_id: str) -> Tuple[dict, ...]:
        """The append-only transition log for one proposal, oldest first (replay/attribution)."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT from_version, to_version, before_state, after_state, reason, recorded_at,
                       kill_epoch, attempt_created_at, evidence_refs
                FROM reverse_proposal_transitions
                WHERE proposal_id = ?
                ORDER BY to_version, id
                """,
                (proposal_id,),
            ).fetchall()
        return tuple(dict(row) for row in rows)


__all__ = ["SqliteReverseProposalStore"]
