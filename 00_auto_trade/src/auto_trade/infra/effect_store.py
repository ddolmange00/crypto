"""Atomic reservation, approval, and effect-outbox persistence."""

from __future__ import annotations

import sqlite3
import json
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from auto_trade.execute.approval import (
    ApprovalConflict,
    ApprovalContext,
)
from auto_trade.execute.models import ApprovedOrder, OrderAction
from auto_trade.execute.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    apply_execution_event,
    apply_protection_event,
)
from auto_trade.infra.kill import AuthorityVersionSnapshot, AuthorityVersionStore
from auto_trade.infra.ownership import OwnerLease, OwnershipConflict
from auto_trade.risk.models import ReservationState, RiskReservation


class EffectState(str, Enum):
    READY = "ready"
    CLAIMED = "claimed"
    DENIED = "denied"
    UNKNOWN_RECONCILE = "unknown_reconcile"
    TERMINAL = "terminal"


@dataclass(frozen=True)
class EffectOutcome:
    acquired: bool
    state: EffectState
    reason: str


class SqliteEffectStore:
    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def authority_store(self) -> AuthorityVersionStore:
        """Return the authority store bound to this effect store's SQLite file."""

        return AuthorityVersionStore(self._path)

    def _initialize(self) -> None:
        with self._connect() as connection:
            # WAL conversion needs a moment of exclusive access; a concurrent
            # initializer holding a transaction returns SQLITE_BUSY without
            # honoring the busy handler, so retry briefly before failing loud.
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS risk_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    group_id TEXT NOT NULL,
                    group_risk_cap_cash REAL NOT NULL,
                    portfolio_risk_cap_cash REAL NOT NULL,
                    cluster_risk_cap_cash REAL NOT NULL,
                    portfolio_margin_cap_cash REAL NOT NULL,
                    intent_id TEXT NOT NULL,
                    intent_payload_digest TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    correlation_cluster TEXT NOT NULL,
                    risk_cash REAL NOT NULL,
                    notional REAL NOT NULL,
                    initial_margin REAL NOT NULL,
                    state TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS effect_approvals (
                    approval_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL UNIQUE,
                    payload_digest TEXT NOT NULL,
                    reservation_id TEXT UNIQUE,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    FOREIGN KEY (reservation_id) REFERENCES risk_reservations(reservation_id)
                );
                CREATE TABLE IF NOT EXISTS effect_outbox (
                    effect_id TEXT PRIMARY KEY,
                    approval_id TEXT NOT NULL UNIQUE,
                    client_order_id TEXT NOT NULL UNIQUE,
                    payload_digest TEXT NOT NULL,
                    state TEXT NOT NULL,
                    owner_fencing_token INTEGER,
                    claimed_at TEXT,
                    reason TEXT NOT NULL,
                    FOREIGN KEY (approval_id) REFERENCES effect_approvals(approval_id)
                );
                CREATE TABLE IF NOT EXISTS execution_projections (
                    client_order_id TEXT PRIMARY KEY,
                    requested_quantity REAL NOT NULL,
                    exchange_order_id TEXT,
                    status TEXT NOT NULL,
                    cumulative_filled_quantity REAL NOT NULL,
                    average_fill_price REAL,
                    protected_quantity REAL NOT NULL,
                    last_source_sequence INTEGER NOT NULL,
                    execution_event_digests TEXT NOT NULL,
                    protection_event_digests TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_events (
                    event_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    event_digest TEXT NOT NULL,
                    event_kind TEXT NOT NULL
                );
                """
            )
            connection.execute("BEGIN IMMEDIATE")
            try:
                columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(effect_outbox)"
                    )
                }
                if "claimed_at" not in columns:
                    connection.execute(
                        "ALTER TABLE effect_outbox ADD COLUMN claimed_at TEXT"
                    )
                approval_columns = {
                    row["name"]: row
                    for row in connection.execute(
                        "PRAGMA table_info(effect_approvals)"
                    )
                }
                if approval_columns["reservation_id"]["notnull"]:
                    # Legacy schema pinned reservation_id NOT NULL; the management
                    # lane stores NULL, and SQLite cannot drop the constraint in
                    # place — rebuild the table. The drop/rename requires FK
                    # enforcement off; pin it rather than rely on the default.
                    connection.execute("PRAGMA foreign_keys=OFF")
                    connection.execute(
                        """
                        CREATE TABLE effect_approvals_migrated (
                            approval_id TEXT PRIMARY KEY,
                            client_order_id TEXT NOT NULL UNIQUE,
                            payload_digest TEXT NOT NULL,
                            reservation_id TEXT UNIQUE,
                            state TEXT NOT NULL,
                            reason TEXT NOT NULL,
                            FOREIGN KEY (reservation_id) REFERENCES risk_reservations(reservation_id)
                        )
                        """
                    )
                    connection.execute(
                        """
                        INSERT INTO effect_approvals_migrated (
                            approval_id, client_order_id, payload_digest,
                            reservation_id, state, reason
                        )
                        SELECT approval_id, client_order_id, payload_digest,
                               reservation_id, state, reason
                        FROM effect_approvals
                        """
                    )
                    connection.execute("DROP TABLE effect_approvals")
                    connection.execute(
                        "ALTER TABLE effect_approvals_migrated RENAME TO effect_approvals"
                    )
                AuthorityVersionStore.initialize_schema(connection)
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _active_reservation_filter() -> tuple[str, str]:
        return (ReservationState.RELEASED.value, ReservationState.CONSUMED.value)

    def prepare(
        self,
        order: ApprovedOrder,
        reservation: RiskReservation,
        *,
        fail_after_statement: int | None = None,
    ) -> EffectOutcome:
        if order.action not in (OrderAction.ENTRY, OrderAction.ADD):
            raise ValueError(
                "prepare accepts only risk-increasing orders; use prepare_management"
            )
        self._validate_binding(order, reservation)
        connection = self._connect()
        statements = 0
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT a.*, o.state AS outbox_state
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                WHERE a.approval_id = ? OR a.client_order_id = ?
                """,
                (order.approval_id, order.client_order_id),
            ).fetchone()
            if row is not None:
                if (
                    row["approval_id"] != order.approval_id
                    or row["client_order_id"] != order.client_order_id
                    or row["payload_digest"] != order.payload_digest
                    or row["reservation_id"] != reservation.reservation_id
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                connection.execute("COMMIT")
                return EffectOutcome(False, EffectState(row["outbox_state"]), "replay")

            existing_reservation = connection.execute(
                "SELECT * FROM risk_reservations WHERE reservation_id = ?",
                (reservation.reservation_id,),
            ).fetchone()
            if existing_reservation is not None:
                raise ApprovalConflict("reservation is already bound to another effect")

            group_row = connection.execute(
                """
                SELECT COALESCE(SUM(risk_cash), 0) AS reserved_risk_cash,
                       MIN(group_risk_cap_cash) AS existing_group_cap
                FROM risk_reservations
                WHERE group_id = ? AND state NOT IN (?, ?)
                """,
                (
                    reservation.group_id,
                    ReservationState.RELEASED.value,
                    ReservationState.CONSUMED.value,
                ),
            ).fetchone()
            existing_group_cap = group_row["existing_group_cap"]
            effective_group_cap = reservation.group_risk_cap_cash
            if existing_group_cap is not None:
                effective_group_cap = min(
                    effective_group_cap, float(existing_group_cap)
                )
            projected_group_risk = (
                float(group_row["reserved_risk_cash"]) + reservation.risk_cash
            )
            if projected_group_risk > effective_group_cap + 1e-9:
                raise ApprovalConflict("reservation group risk cap exceeded")

            inactive = self._active_reservation_filter()
            portfolio_row = connection.execute(
                """
                SELECT COALESCE(SUM(risk_cash), 0) AS reserved_risk_cash,
                       MIN(portfolio_risk_cap_cash) AS existing_risk_cap,
                       MIN(portfolio_margin_cap_cash) AS existing_margin_cap,
                       COALESCE(SUM(initial_margin), 0) AS reserved_margin_cash
                FROM risk_reservations
                WHERE state NOT IN (?, ?)
                """,
                inactive,
            ).fetchone()
            effective_portfolio_cap = reservation.portfolio_risk_cap_cash
            if portfolio_row["existing_risk_cap"] is not None:
                effective_portfolio_cap = min(
                    effective_portfolio_cap,
                    float(portfolio_row["existing_risk_cap"]),
                )
            if (
                float(portfolio_row["reserved_risk_cash"]) + reservation.risk_cash
                > effective_portfolio_cap + 1e-9
            ):
                raise ApprovalConflict("reservation portfolio risk cap exceeded")
            effective_margin_cap = reservation.portfolio_margin_cap_cash
            if portfolio_row["existing_margin_cap"] is not None:
                effective_margin_cap = min(
                    effective_margin_cap,
                    float(portfolio_row["existing_margin_cap"]),
                )
            if (
                float(portfolio_row["reserved_margin_cash"])
                + reservation.initial_margin
                > effective_margin_cap + 1e-9
            ):
                raise ApprovalConflict("reservation portfolio margin cap exceeded")

            cluster_row = connection.execute(
                """
                SELECT COALESCE(SUM(risk_cash), 0) AS reserved_risk_cash,
                       MIN(cluster_risk_cap_cash) AS existing_cluster_cap
                FROM risk_reservations
                WHERE correlation_cluster = ? AND state NOT IN (?, ?)
                """,
                (reservation.correlation_cluster, *inactive),
            ).fetchone()
            effective_cluster_cap = reservation.cluster_risk_cap_cash
            if cluster_row["existing_cluster_cap"] is not None:
                effective_cluster_cap = min(
                    effective_cluster_cap,
                    float(cluster_row["existing_cluster_cap"]),
                )
            if (
                float(cluster_row["reserved_risk_cash"]) + reservation.risk_cash
                > effective_cluster_cap + 1e-9
            ):
                raise ApprovalConflict("reservation cluster risk cap exceeded")

            connection.execute(
                """
                INSERT INTO risk_reservations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reservation.reservation_id,
                    reservation.version,
                    reservation.group_id,
                    reservation.group_risk_cap_cash,
                    reservation.portfolio_risk_cap_cash,
                    reservation.cluster_risk_cap_cash,
                    reservation.portfolio_margin_cap_cash,
                    reservation.intent_id,
                    reservation.intent_payload_digest,
                    reservation.symbol,
                    reservation.side.value,
                    reservation.correlation_cluster,
                    reservation.risk_cash,
                    reservation.notional,
                    reservation.initial_margin,
                    reservation.state.value,
                ),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            connection.execute(
                "INSERT INTO effect_approvals VALUES (?, ?, ?, ?, ?, ?)",
                (
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    reservation.reservation_id,
                    EffectState.READY.value,
                    "ready",
                ),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            connection.execute(
                """
                INSERT INTO effect_outbox (
                    effect_id, approval_id, client_order_id, payload_digest,
                    state, owner_fencing_token, claimed_at, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"effect:{order.approval_id}",
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    EffectState.READY.value,
                    None,
                    None,
                    "ready",
                ),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            projection = ExecutionProjection.new(
                order.client_order_id,
                requested_quantity=order.quantity,
            )
            connection.execute(
                "INSERT INTO execution_projections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self._projection_values(projection),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            connection.execute("COMMIT")
            return EffectOutcome(True, EffectState.READY, "prepared")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def prepare_management(self, order: ApprovedOrder) -> EffectOutcome:
        if order.action not in (OrderAction.PROTECT, OrderAction.REDUCE):
            raise ValueError("management prepare requires PROTECT or REDUCE action")
        connection = self._connect()
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT a.*, o.state AS outbox_state
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                WHERE a.approval_id = ? OR a.client_order_id = ?
                """,
                (order.approval_id, order.client_order_id),
            ).fetchone()
            if row is not None:
                if (
                    row["approval_id"] != order.approval_id
                    or row["client_order_id"] != order.client_order_id
                    or row["payload_digest"] != order.payload_digest
                    or row["reservation_id"] is not None
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                connection.execute("COMMIT")
                return EffectOutcome(False, EffectState(row["outbox_state"]), "replay")

            connection.execute(
                """
                INSERT INTO effect_approvals (
                    approval_id, client_order_id, payload_digest,
                    reservation_id, state, reason
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    None,
                    EffectState.READY.value,
                    "ready",
                ),
            )
            connection.execute(
                """
                INSERT INTO effect_outbox (
                    effect_id, approval_id, client_order_id, payload_digest,
                    state, owner_fencing_token, claimed_at, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"effect:{order.approval_id}",
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    EffectState.READY.value,
                    None,
                    None,
                    "ready",
                ),
            )
            projection = ExecutionProjection.new(
                order.client_order_id,
                requested_quantity=order.quantity,
            )
            connection.execute(
                "INSERT INTO execution_projections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self._projection_values(projection),
            )
            connection.execute("COMMIT")
            return EffectOutcome(True, EffectState.READY, "prepared")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def claim(
        self,
        order: ApprovedOrder,
        context: ApprovalContext,
        lease: OwnerLease,
    ) -> EffectOutcome:
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
                (lease.aggregate_key,),
            ).fetchone()
            if (
                owner is None
                or owner["owner_id"] != lease.owner_id
                or int(owner["fencing_token"]) != lease.fencing_token
                or datetime.fromisoformat(owner["expires_at"]) < context.now
            ):
                raise OwnershipConflict("stale fencing token")

            row = connection.execute(
                """
                SELECT a.*, o.state AS outbox_state,
                       r.version AS durable_reservation_version,
                       r.state AS durable_reservation_state
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                WHERE a.approval_id = ?
                """,
                (order.approval_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("effect was not prepared")
            if (
                row["client_order_id"] != order.client_order_id
                or row["payload_digest"] != order.payload_digest
            ):
                raise ApprovalConflict("approval payload conflict")
            if order.action in (OrderAction.ENTRY, OrderAction.ADD) and (
                row["durable_reservation_version"] is None
                or row["durable_reservation_state"] is None
            ):
                raise ApprovalConflict("effect was not prepared")
            state = EffectState(row["outbox_state"])
            if state is not EffectState.READY:
                connection.execute("COMMIT")
                return EffectOutcome(False, state, "already_claimed")

            authority = AuthorityVersionStore.read_from_connection(connection)
            reason = self._durable_denial_reason(order, context.now, row, authority)
            next_state = EffectState.DENIED if reason else EffectState.CLAIMED
            next_reason = reason or "claimed"
            updated = connection.execute(
                """
                UPDATE effect_outbox
                SET state = ?, owner_fencing_token = ?, claimed_at = ?, reason = ?
                WHERE approval_id = ? AND state = ?
                """,
                (
                    next_state.value,
                    lease.fencing_token,
                    # claimed_at feeds only the entry-rate kill metric; protective
                    # re-arms must never count toward (or trip) the entry freq kill.
                    (
                        context.now.isoformat()
                        if reason is None
                        and order.action in (OrderAction.ENTRY, OrderAction.ADD)
                        else None
                    ),
                    next_reason,
                    order.approval_id,
                    EffectState.READY.value,
                ),
            ).rowcount
            if updated != 1:
                raise RuntimeError("effect outbox CAS did not update exactly one row")
            connection.execute(
                "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                (next_state.value, next_reason, order.approval_id),
            )
            connection.execute("COMMIT")
            return EffectOutcome(reason is None, next_state, next_reason)
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def count_claims_since(self, cutoff: datetime) -> int:
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("cutoff must be timezone-aware")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*)
                FROM effect_outbox
                WHERE claimed_at IS NOT NULL
                  AND (
                    julianday(claimed_at) >= julianday(?)
                    OR julianday(claimed_at) IS NULL
                  )
                """,
                (cutoff.isoformat(),),
            ).fetchone()
        return int(row[0])

    def counts(self) -> dict[str, int]:
        with self._connect() as connection:
            return {
                "reservations": connection.execute(
                    "SELECT COUNT(*) FROM risk_reservations"
                ).fetchone()[0],
                "approvals": connection.execute(
                    "SELECT COUNT(*) FROM effect_approvals"
                ).fetchone()[0],
                "outbox": connection.execute(
                    "SELECT COUNT(*) FROM effect_outbox"
                ).fetchone()[0],
            }

    def record_execution(
        self,
        event: ExecutionEvent,
        lease: OwnerLease,
    ) -> ExecutionProjection:
        return self._record_lifecycle_event(event, lease, protection=False)

    def record_protection(
        self,
        event: ProtectionEvent,
        lease: OwnerLease,
    ) -> ExecutionProjection:
        return self._record_lifecycle_event(event, lease, protection=True)

    def read_projection(self, client_order_id: str) -> ExecutionProjection:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM execution_projections WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"unknown client_order_id: {client_order_id}")
        return self._projection_from_row(row)

    def total_protection_debt_quantity(self) -> float:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM execution_projections").fetchall()
        return sum(
            self._projection_from_row(row).protection_debt_quantity for row in rows
        )

    def _record_lifecycle_event(
        self,
        event: ExecutionEvent | ProtectionEvent,
        lease: OwnerLease,
        *,
        protection: bool,
    ) -> ExecutionProjection:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, event.observed_at)
            row = connection.execute(
                "SELECT * FROM execution_projections WHERE client_order_id = ?",
                (event.client_order_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("execution projection was not prepared")
            projection = self._projection_from_row(row)
            updated = (
                apply_protection_event(projection, event)
                if protection
                else apply_execution_event(projection, event)
            )
            existing = connection.execute(
                "SELECT * FROM execution_events WHERE event_id = ?",
                (event.event_id,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["client_order_id"] != event.client_order_id
                    or existing["event_digest"] != event.digest
                ):
                    raise ApprovalConflict("execution event id payload conflict")
                connection.execute("COMMIT")
                return projection
            connection.execute(
                "INSERT INTO execution_events VALUES (?, ?, ?, ?)",
                (
                    event.event_id,
                    event.client_order_id,
                    event.digest,
                    "protection" if protection else "execution",
                ),
            )
            connection.execute(
                """
                UPDATE execution_projections SET
                    requested_quantity = ?, exchange_order_id = ?, status = ?,
                    cumulative_filled_quantity = ?, average_fill_price = ?,
                    protected_quantity = ?, last_source_sequence = ?,
                    execution_event_digests = ?, protection_event_digests = ?
                WHERE client_order_id = ?
                """,
                self._projection_values(updated)[1:] + (updated.client_order_id,),
            )
            connection.execute("COMMIT")
            return updated
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _assert_effect_fence(
        connection: sqlite3.Connection,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        row = connection.execute(
            "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
            (lease.aggregate_key,),
        ).fetchone()
        if (
            row is None
            or row["owner_id"] != lease.owner_id
            or int(row["fencing_token"]) != lease.fencing_token
            or datetime.fromisoformat(row["expires_at"]) < now
        ):
            raise OwnershipConflict("stale fencing token")

    @staticmethod
    def _projection_values(projection: ExecutionProjection) -> tuple[object, ...]:
        return (
            projection.client_order_id,
            projection.requested_quantity,
            projection.exchange_order_id,
            projection.status.value,
            projection.cumulative_filled_quantity,
            projection.average_fill_price,
            projection.protected_quantity,
            projection.last_source_sequence,
            json.dumps(projection.execution_event_digests, separators=(",", ":")),
            json.dumps(projection.protection_event_digests, separators=(",", ":")),
        )

    @staticmethod
    def _projection_from_row(row: sqlite3.Row) -> ExecutionProjection:
        return ExecutionProjection(
            client_order_id=row["client_order_id"],
            requested_quantity=float(row["requested_quantity"]),
            exchange_order_id=row["exchange_order_id"],
            status=ExecutionStatus(row["status"]),
            cumulative_filled_quantity=float(row["cumulative_filled_quantity"]),
            average_fill_price=(
                None
                if row["average_fill_price"] is None
                else float(row["average_fill_price"])
            ),
            protected_quantity=float(row["protected_quantity"]),
            last_source_sequence=int(row["last_source_sequence"]),
            execution_event_digests=tuple(
                tuple(item) for item in json.loads(row["execution_event_digests"])
            ),
            protection_event_digests=tuple(
                tuple(item) for item in json.loads(row["protection_event_digests"])
            ),
        )

    @staticmethod
    def _durable_denial_reason(
        order: ApprovedOrder,
        now: datetime,
        row: sqlite3.Row,
        authority: AuthorityVersionSnapshot,
    ) -> str | None:
        if now > order.expires_at:
            return "approval_expired"
        if order.action in (OrderAction.PROTECT, OrderAction.REDUCE):
            return None
        if authority.kill_entries:
            return "kill_entries"
        if authority.kill_epoch != order.kill_epoch:
            return "kill_epoch_changed"
        if authority.portfolio_version != order.portfolio_version:
            return "portfolio_version_changed"
        if int(row["durable_reservation_version"]) != order.reservation_version:
            return "reservation_version_changed"
        if row["durable_reservation_state"] != ReservationState.RESERVED.value:
            return "reservation_not_active"
        if authority.bracket_version != order.bracket_version:
            return "bracket_version_changed"
        if authority.health_version != order.health_version:
            return "health_version_changed"
        return None

    @staticmethod
    def _validate_binding(order: ApprovedOrder, reservation: RiskReservation) -> None:
        if reservation.state is not ReservationState.RESERVED:
            raise ValueError("new effect requires a reserved risk reservation")
        expected = (
            order.reservation_id == reservation.reservation_id
            and order.reservation_version == reservation.version
            and order.intent_id == reservation.intent_id
            and order.intent_payload_digest == reservation.intent_payload_digest
            and order.symbol == reservation.symbol
            and order.side is reservation.side
            and order.notional <= reservation.notional
            and order.risk_cash <= reservation.risk_cash
        )
        if not expected:
            raise ValueError("order and reservation binding mismatch")

    @staticmethod
    def _inject_failure(statement: int, fail_after_statement: int | None) -> None:
        if fail_after_statement is not None and statement == fail_after_statement:
            raise RuntimeError("injected crash")
