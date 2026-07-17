"""Atomic reservation, approval, and effect-outbox persistence."""

from __future__ import annotations

import sqlite3
import json
import math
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
from auto_trade.strategy.models import Side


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


@dataclass(frozen=True)
class ShadowOpenPosition:
    position_id: str
    symbol: str
    side: Side
    quantity: float
    average_entry_price: float


@dataclass(frozen=True)
class ShadowAccountState:
    seed_equity: float
    cash_balance: float
    realized_pnl: float
    fees_paid: float
    funding_pnl: float
    equity_peak: float
    peak_sanity_max: float
    peak_guard_reason: str
    utc_day: str | None
    daily_start_equity: float | None
    open_positions: tuple[ShadowOpenPosition, ...]


def current_open_protection_debt_quantity(
    connection: sqlite3.Connection,
    *,
    forced_unprotected_position_ids: frozenset[str] = frozenset(),
) -> float:
    """Return uncovered current open quantity from one shared debt formula."""

    open_rows = connection.execute(
        "SELECT position_id, quantity FROM shadow_account_positions"
    ).fetchall()
    credit_rows = connection.execute(
        """
        SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side,
               SUM(p.protected_quantity) AS protected_quantity
        FROM execution_order_facts f
        JOIN effect_outbox o ON o.client_order_id = f.client_order_id
        JOIN execution_projections p ON p.client_order_id = f.client_order_id
        WHERE o.action IN (?, ?)
        GROUP BY f.scenario_id, f.leg_id, f.symbol, f.position_side
        """,
        (OrderAction.ENTRY.value, OrderAction.ADD.value),
    ).fetchall()
    credited_by_position: dict[str, float] = {}
    for row in credit_rows:
        position_id = (
            f"{row['scenario_id']}:{row['leg_id']}:{row['symbol']}:"
            f"{row['position_side']}"
        )
        protected = float(row["protected_quantity"])
        if not math.isfinite(protected) or protected < 0:
            raise ValueError("credited protection quantity must be finite and non-negative")
        credited_by_position[position_id] = protected

    total = 0.0
    for row in open_rows:
        position_id = str(row["position_id"])
        open_quantity = float(row["quantity"])
        if not math.isfinite(open_quantity) or open_quantity <= 0:
            raise ValueError("open position quantity must be finite and positive")
        credited = credited_by_position.get(position_id, 0.0)
        effective_protected = (
            0.0
            if position_id in forced_unprotected_position_ids
            else min(open_quantity, credited)
        )
        uncovered = open_quantity - effective_protected
        if math.isclose(uncovered, 0.0, rel_tol=1e-12, abs_tol=1e-12):
            uncovered = 0.0
        total += max(0.0, uncovered)
    if not math.isfinite(total):
        raise ValueError("protection debt must be finite")
    return total


class SqliteEffectStore:
    def __init__(
        self,
        path: str | Path,
        *,
        shadow_seed_equity: float = 10_000.0,
        shadow_fee_rate: float = 0.0004,
        shadow_peak_sanity_max: float = 0.25,
    ) -> None:
        self._path = str(path)
        self._shadow_seed_equity = self._positive_config(
            shadow_seed_equity, "shadow_seed_equity"
        )
        self._shadow_fee_rate = self._fraction_config(
            shadow_fee_rate, "shadow_fee_rate", allow_zero=True
        )
        self._shadow_peak_sanity_max = self._fraction_config(
            shadow_peak_sanity_max, "shadow_peak_sanity_max", allow_zero=False
        )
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
            # LIVE-PAPER ONLY: shadow account state and fills are operational
            # execution truth, not replay/learning inputs. Any future reuse must
            # first filter every folded fact to observed_at <= coherent watermark.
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
                    action TEXT,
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
                CREATE TABLE IF NOT EXISTS execution_order_facts (
                    client_order_id TEXT PRIMARY KEY,
                    scenario_id TEXT NOT NULL,
                    leg_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    position_side TEXT NOT NULL,
                    leverage INTEGER NOT NULL,
                    order_kind TEXT NOT NULL,
                    stop_price REAL,
                    take_profit_price REAL,
                    correlation_cluster TEXT
                );
                CREATE TABLE IF NOT EXISTS shadow_account_state (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    seed_equity REAL NOT NULL,
                    cash_balance REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    fees_paid REAL NOT NULL,
                    funding_pnl REAL NOT NULL,
                    equity_peak REAL NOT NULL,
                    peak_sanity_max REAL NOT NULL,
                    peak_guard_reason TEXT NOT NULL,
                    utc_day TEXT,
                    daily_start_equity REAL,
                    last_equity REAL,
                    last_reduced_at TEXT
                );
                CREATE TABLE IF NOT EXISTS shadow_account_positions (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    average_entry_price REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_account_fills (
                    event_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    position_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    price REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    fee_quote REAL NOT NULL,
                    observed_at TEXT NOT NULL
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
                if "action" not in columns:
                    connection.execute(
                        "ALTER TABLE effect_outbox ADD COLUMN action TEXT"
                    )
                shadow_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(shadow_account_state)"
                    )
                }
                if "last_equity" not in shadow_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_state ADD COLUMN last_equity REAL"
                    )
                if "last_reduced_at" not in shadow_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_state ADD COLUMN last_reduced_at TEXT"
                    )
                if "peak_sanity_max" not in shadow_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_state ADD COLUMN peak_sanity_max REAL"
                    )
                    connection.execute(
                        "UPDATE shadow_account_state SET peak_sanity_max = ? "
                        "WHERE peak_sanity_max IS NULL",
                        (self._shadow_peak_sanity_max,),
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
                # A legacy reservation-bound effect can only be risk-increasing.
                # ENTRY and ADD share all three current action consumers, so ENTRY
                # is a lossless conservative backfill for rows created before the
                # action column existed. Reservation-free management rows remain
                # unknown until their ApprovedOrder replays or claims them.
                connection.execute(
                    """
                    UPDATE effect_outbox
                    SET action = ?
                    WHERE action IS NULL
                      AND approval_id IN (
                          SELECT approval_id FROM effect_approvals
                          WHERE reservation_id IS NOT NULL
                      )
                    """,
                    (OrderAction.ENTRY.value,),
                )
                AuthorityVersionStore.initialize_schema(connection)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO shadow_account_state (
                        singleton_id, seed_equity, cash_balance, realized_pnl,
                        fees_paid, funding_pnl, equity_peak, peak_sanity_max,
                        peak_guard_reason, utc_day, daily_start_equity
                    ) VALUES (1, ?, ?, 0, 0, 0, ?, ?, '', NULL, NULL)
                    """,
                    (
                        self._shadow_seed_equity,
                        self._shadow_seed_equity,
                        self._shadow_seed_equity,
                        self._shadow_peak_sanity_max,
                    ),
                )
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
                SELECT a.*, o.state AS outbox_state, o.action AS outbox_action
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
                    or row["outbox_action"] not in (None, order.action.value)
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                if row["outbox_action"] is None:
                    connection.execute(
                        "UPDATE effect_outbox SET action = ? WHERE approval_id = ?",
                        (order.action.value, order.approval_id),
                    )
                self._ensure_order_facts(
                    connection,
                    order,
                    correlation_cluster=reservation.correlation_cluster,
                )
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
            self._ensure_order_facts(
                connection,
                order,
                correlation_cluster=reservation.correlation_cluster,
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
                    state, owner_fencing_token, claimed_at, action, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"effect:{order.approval_id}",
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    EffectState.READY.value,
                    None,
                    None,
                    order.action.value,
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
                SELECT a.*, o.state AS outbox_state, o.action AS outbox_action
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
                    or row["outbox_action"] not in (None, order.action.value)
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                if row["outbox_action"] is None:
                    connection.execute(
                        "UPDATE effect_outbox SET action = ? WHERE approval_id = ?",
                        (order.action.value, order.approval_id),
                    )
                self._ensure_order_facts(connection, order, correlation_cluster=None)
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
                    state, owner_fencing_token, claimed_at, action, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"effect:{order.approval_id}",
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    EffectState.READY.value,
                    None,
                    None,
                    order.action.value,
                    "ready",
                ),
            )
            self._ensure_order_facts(connection, order, correlation_cluster=None)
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
                SELECT a.*, o.state AS outbox_state, o.action AS outbox_action,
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
                or row["outbox_action"] not in (None, order.action.value)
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
                SET state = ?, owner_fencing_token = ?, claimed_at = ?,
                    action = COALESCE(action, ?), reason = ?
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
                    order.action.value,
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
                  AND action IN (?, ?)
                  AND (
                    julianday(claimed_at) >= julianday(?)
                    OR julianday(claimed_at) IS NULL
                  )
                """,
                (
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    cutoff.isoformat(),
                ),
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

    def read_shadow_account(self) -> ShadowAccountState:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()
            positions = connection.execute(
                "SELECT * FROM shadow_account_positions ORDER BY position_id"
            ).fetchall()
        if row is None:
            raise RuntimeError("shadow account state is unavailable")
        return ShadowAccountState(
            seed_equity=float(row["seed_equity"]),
            cash_balance=float(row["cash_balance"]),
            realized_pnl=float(row["realized_pnl"]),
            fees_paid=float(row["fees_paid"]),
            funding_pnl=float(row["funding_pnl"]),
            equity_peak=float(row["equity_peak"]),
            peak_sanity_max=float(row["peak_sanity_max"]),
            peak_guard_reason=row["peak_guard_reason"],
            utc_day=row["utc_day"],
            daily_start_equity=(
                None
                if row["daily_start_equity"] is None
                else float(row["daily_start_equity"])
            ),
            open_positions=tuple(
                ShadowOpenPosition(
                    position_id=item["position_id"],
                    symbol=item["symbol"],
                    side=Side(item["side"]),
                    quantity=float(item["quantity"]),
                    average_entry_price=float(item["average_entry_price"]),
                )
                for item in positions
            ),
        )

    def total_protection_debt_quantity(self) -> float:
        with self._connect() as connection:
            connection.execute("BEGIN")
            return current_open_protection_debt_quantity(connection)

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
            if not protection:
                self._record_shadow_fill(
                    connection,
                    event,
                    before=projection,
                    after=updated,
                )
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

    def _record_shadow_fill(
        self,
        connection: sqlite3.Connection,
        event: ExecutionEvent | ProtectionEvent,
        *,
        before: ExecutionProjection,
        after: ExecutionProjection,
    ) -> None:
        # LIVE-PAPER ONLY: this operational accounting journal is not a
        # replay/learning input. Reuse requires observed_at <= watermark filtering.
        if not isinstance(event, ExecutionEvent):
            return
        delta_quantity = (
            after.cumulative_filled_quantity - before.cumulative_filled_quantity
        )
        if delta_quantity <= 0:
            return
        if after.average_fill_price is None:
            raise RuntimeError("filled projection is missing average price")
        before_notional = (
            0.0
            if before.average_fill_price is None
            else before.cumulative_filled_quantity * before.average_fill_price
        )
        after_notional = after.cumulative_filled_quantity * after.average_fill_price
        delta_notional = after_notional - before_notional
        if not math.isfinite(delta_notional) or delta_notional <= 0:
            raise ValueError("incremental fill notional must be finite and positive")
        fill_price = delta_notional / delta_quantity
        fee_quote = delta_notional * self._shadow_fee_rate
        order = connection.execute(
            """
            SELECT o.action, f.*
            FROM effect_outbox o
            JOIN execution_order_facts f
              ON f.client_order_id = o.client_order_id
            WHERE o.client_order_id = ?
            """,
            (event.client_order_id,),
        ).fetchone()
        if order is None or order["action"] is None:
            raise RuntimeError("execution order facts are unavailable")
        action = OrderAction(order["action"])
        position_id = self._position_id_from_row(order)
        position = connection.execute(
            "SELECT * FROM shadow_account_positions WHERE position_id = ?",
            (position_id,),
        ).fetchone()
        realized_pnl = 0.0
        if action in (OrderAction.ENTRY, OrderAction.ADD):
            if position is None:
                connection.execute(
                    """
                    INSERT INTO shadow_account_positions (
                        position_id, symbol, side, quantity, average_entry_price
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        position_id,
                        order["symbol"],
                        order["position_side"],
                        delta_quantity,
                        fill_price,
                    ),
                )
            else:
                current_quantity = float(position["quantity"])
                next_quantity = current_quantity + delta_quantity
                weighted_entry = (
                    float(position["average_entry_price"]) * current_quantity
                    + fill_price * delta_quantity
                ) / next_quantity
                connection.execute(
                    """
                    UPDATE shadow_account_positions
                    SET quantity = ?, average_entry_price = ?
                    WHERE position_id = ?
                    """,
                    (next_quantity, weighted_entry, position_id),
                )
        else:
            if position is None:
                raise ValueError("risk-reducing fill has no open shadow position")
            current_quantity = float(position["quantity"])
            if delta_quantity > current_quantity + 1e-12:
                raise ValueError("risk-reducing fill exceeds the open shadow position")
            entry_price = float(position["average_entry_price"])
            position_side = Side(position["side"])
            realized_pnl = (
                (fill_price - entry_price) * delta_quantity
                if position_side is Side.LONG
                else (entry_price - fill_price) * delta_quantity
            )
            remaining = current_quantity - delta_quantity
            if remaining <= 1e-12:
                connection.execute(
                    "DELETE FROM shadow_account_positions WHERE position_id = ?",
                    (position_id,),
                )
            else:
                connection.execute(
                    "UPDATE shadow_account_positions SET quantity = ? WHERE position_id = ?",
                    (remaining, position_id),
                )
        connection.execute(
            """
            INSERT INTO shadow_account_fills (
                event_id, client_order_id, position_id, action, side, quantity,
                price, realized_pnl, fee_quote, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.client_order_id,
                position_id,
                action.value,
                order["position_side"],
                delta_quantity,
                fill_price,
                realized_pnl,
                fee_quote,
                event.observed_at.isoformat(),
            ),
        )
        connection.execute(
            """
            UPDATE shadow_account_state
            SET cash_balance = cash_balance + ? - ?,
                realized_pnl = realized_pnl + ?,
                fees_paid = fees_paid + ?
            WHERE singleton_id = 1
            """,
            (realized_pnl, fee_quote, realized_pnl, fee_quote),
        )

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
    def _position_side(order: ApprovedOrder) -> Side:
        if order.action in (OrderAction.ENTRY, OrderAction.ADD):
            return order.side
        return Side.SHORT if order.side is Side.LONG else Side.LONG

    @classmethod
    def _position_id(cls, order: ApprovedOrder) -> str:
        return (
            f"{order.scenario_id}:{order.leg_id}:{order.symbol}:"
            f"{cls._position_side(order).value}"
        )

    @staticmethod
    def _position_id_from_row(row: sqlite3.Row) -> str:
        return (
            f"{row['scenario_id']}:{row['leg_id']}:{row['symbol']}:"
            f"{row['position_side']}"
        )

    @classmethod
    def _ensure_order_facts(
        cls,
        connection: sqlite3.Connection,
        order: ApprovedOrder,
        *,
        correlation_cluster: str | None,
    ) -> None:
        values = (
            order.client_order_id,
            order.scenario_id,
            order.leg_id,
            order.symbol,
            cls._position_side(order).value,
            order.leverage,
            order.order_kind.value,
            order.stop_price,
            order.take_profit_price,
            correlation_cluster,
        )
        existing = connection.execute(
            "SELECT * FROM execution_order_facts WHERE client_order_id = ?",
            (order.client_order_id,),
        ).fetchone()
        if existing is None:
            connection.execute(
                "INSERT INTO execution_order_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                values,
            )
            return
        actual = tuple(existing[key] for key in existing.keys())
        if actual != values:
            raise ApprovalConflict("execution order facts conflict")

    @staticmethod
    def _positive_config(value: float, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be numeric")
        normalized = float(value)
        if not math.isfinite(normalized) or normalized <= 0:
            raise ValueError(f"{name} must be finite and positive")
        return normalized

    @staticmethod
    def _fraction_config(value: float, name: str, *, allow_zero: bool) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be numeric")
        normalized = float(value)
        lower_ok = normalized >= 0 if allow_zero else normalized > 0
        if not math.isfinite(normalized) or not lower_ok or normalized >= 1:
            boundary = "[0, 1)" if allow_zero else "(0, 1)"
            raise ValueError(f"{name} must be in {boundary}")
        return normalized

    @staticmethod
    def _inject_failure(statement: int, fail_after_statement: int | None) -> None:
        if fail_after_statement is not None and statement == fail_after_statement:
            raise RuntimeError("injected crash")
