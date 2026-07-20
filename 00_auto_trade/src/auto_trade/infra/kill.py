"""Durable entry-authority versions shared by risk and effect claim."""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from auto_trade.infra.recovery import (
    RecoveryAction,
    RecoveryDecision,
    RecoveryState,
)
from auto_trade.risk.models import RiskLimits


_SINGLETON_ID = 1
_UNAVAILABLE_VERSION = "unavailable"
_UNREADABLE_REASON = "authority_store_unreadable"
_UNINITIALIZED_REASON = "authority_uninitialized"

# Operator (대표님) manual-kill reason namespace (건의 2026-07-20 판정: the manual channel is the ONLY
# reason that flattens every open position on demand — the kill-exit allowlist default). Kept here as
# the single source of truth so the trip helper, the reason-scoped clear, and the manage kill-exit
# allowlist (``app/manage_execution.py``) all key on ONE string.
MANUAL_KILL_REASON_PREFIX = "manual:"


class AuthorityStoreUnavailable(RuntimeError):
    """The durable authority row could not be safely read or mutated."""


@dataclass(frozen=True)
class AuthorityVersionSnapshot:
    # Two INDEPENDENT kill axes are stored durably (#1): ``kill_reason`` is the METRIC/system axis
    # (daily_loss / drawdown / entry_rate / recovery / worker_critical / uninitialized / unreadable)
    # and ``manual_reason`` is the operator MANUAL axis (``manual:<note>``). ``kill_entries`` is the
    # EFFECTIVE flag = (metric axis active) OR (manual axis active). Splitting them removes the
    # one-tick re-entry window: a manual trip no longer OVERWRITES an active metric reason (so a
    # manual clear can never zero a still-breaching metric kill), and a manual clear touches ONLY the
    # manual axis. Each axis holds an empty string when clear.
    kill_entries: bool
    kill_epoch: int
    portfolio_version: int
    bracket_version: str
    health_version: str
    kill_reason: str
    manual_reason: str = ""


@dataclass(frozen=True)
class KillFacts:
    daily_pnl: float
    equity: float
    drawdown_fraction: float
    claims_in_window: int
    now: datetime

    def __post_init__(self) -> None:
        if self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")


@dataclass(frozen=True)
class KillPolicyTuning:
    window_minutes: int = 10
    count: int = 5

    def __post_init__(self) -> None:
        if type(self.window_minutes) is not int or self.window_minutes <= 0:
            raise ValueError("window_minutes must be a positive integer")
        if type(self.count) is not int or self.count <= 0:
            raise ValueError("count must be a positive integer")


class KillPolicy:
    """Pure, deterministic authority-kill policy."""

    @staticmethod
    def trip_reason(
        facts: KillFacts,
        limits: RiskLimits,
        tuning: KillPolicyTuning,
    ) -> str | None:
        invalid_field = KillPolicy._invalid_field(facts)
        if invalid_field is not None:
            return f"authority_facts_invalid:{invalid_field}"
        utc_day = facts.now.astimezone(timezone.utc).date().isoformat()
        if facts.daily_pnl <= -(facts.equity * limits.max_daily_loss_fraction):
            return f"daily_loss:{utc_day}"
        if facts.drawdown_fraction >= limits.max_drawdown_fraction:
            return "drawdown:limit"
        if facts.claims_in_window >= tuning.count:
            return f"entry_rate:{facts.claims_in_window}/{tuning.window_minutes}m"
        return None

    @staticmethod
    def release_prefix(reason: str, facts: KillFacts) -> str | None:
        if reason.startswith("daily_loss:"):
            reason_day = reason.removeprefix("daily_loss:")
            try:
                parsed_day = date.fromisoformat(reason_day)
            except ValueError:
                return None
            if parsed_day != facts.now.astimezone(timezone.utc).date():
                return "daily_loss:"
        if reason.startswith("entry_rate:") and facts.claims_in_window == 0:
            return "entry_rate:"
        return None

    @staticmethod
    def _invalid_field(facts: KillFacts) -> str | None:
        for name in ("daily_pnl", "equity", "drawdown_fraction"):
            value = getattr(facts, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return name
            if not math.isfinite(value):
                return name
        if facts.equity <= 0:
            return "equity"
        if not 0 <= facts.drawdown_fraction <= 1:
            return "drawdown_fraction"
        if (
            type(facts.claims_in_window) is not int
            or facts.claims_in_window < 0
        ):
            return "claims_in_window"
        return None


class AuthorityVersionStore:
    """Single-row SQLite authority store for entry claim CAS checks."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        try:
            with self._connect() as connection:
                connection.execute("PRAGMA journal_mode=WAL")
                # #6 atomicity: the schema migration (ALTER + reason MOVE) must be all-or-nothing so a
                # crash cannot strand a half-migrated row. The mutation callers already wrap
                # ``initialize_schema`` in BEGIN IMMEDIATE; this autocommit construction path did not,
                # so wrap it here (PRAGMA journal_mode must run OUTSIDE a transaction, hence before).
                connection.execute("BEGIN IMMEDIATE")
                try:
                    self.initialize_schema(connection)
                    self._migrate_manual_reason_axis(connection)
                    connection.execute("COMMIT")
                except Exception:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        except (OSError, sqlite3.Error):
            # Construction must remain usable so boot/read can return fail-closed state.
            return

    @staticmethod
    def initialize_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS authority_versions (
                singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                kill_entries INTEGER NOT NULL CHECK (kill_entries IN (0, 1)),
                kill_epoch INTEGER NOT NULL CHECK (kill_epoch >= 0),
                portfolio_version INTEGER NOT NULL CHECK (portfolio_version >= 0),
                bracket_version TEXT NOT NULL CHECK (length(trim(bracket_version)) > 0),
                health_version TEXT NOT NULL CHECK (length(trim(health_version)) > 0),
                kill_reason TEXT NOT NULL,
                manual_reason TEXT NOT NULL DEFAULT ''
            )
            """
        )
        # #1 axis-split DDL: a pre-split db has no ``manual_reason`` column. Add it (the column check
        # keeps this ALTER idempotent — safe to run inside every mutation transaction). The DATA
        # migration (relocating a legacy ``manual:`` reason off the metric axis) is NOT done here — it
        # runs ONCE at construction in ``_initialize`` via ``_migrate_manual_reason_axis``. A mutation
        # must never relocate a reason (an in-flight ``manual:``-prefixed metric trip would be moved).
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(authority_versions)")
        }
        if "manual_reason" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN manual_reason TEXT NOT NULL DEFAULT ''"
            )

    @staticmethod
    def _migrate_manual_reason_axis(connection: sqlite3.Connection) -> None:
        # #1/#6 one-time data migration (crash-safe, construction-only): MOVE any legacy ``manual:``
        # reason still lodged in the metric ``kill_reason`` slot onto its own ``manual_reason`` axis.
        # Idempotent — the ``manual_reason = ''`` guard makes it a no-op once moved and on a clean db —
        # so a crash between the axis-split ALTER and this move (which strands a half-migrated row →
        # ``clear_manual_kill`` a permanent no-op) is repaired on the NEXT construction. Runs only from
        # ``_initialize`` (inside its BEGIN IMMEDIATE), never in a mutation's ``initialize_schema``.
        #
        # CASE-SENSITIVE match (GLOB, not LIKE): SQLite ``LIKE`` is ASCII case-insensitive, so a legacy
        # metric reason ``MANUAL:x`` (an UPPER-cased near-collision that is NOT the reserved lowercase
        # operator axis) would be wrongly relocated onto the manual axis, where an operator
        # ``clear_manual`` could then release a genuine metric kill. The trip guard
        # (:meth:`_reject_reserved_manual_reason`) now rejects the reserved prefix case-INSENSITIVELY so
        # no such reason can be created going forward; this migration matches only the EXACT lowercase
        # ``manual:`` prefix (GLOB is case-sensitive) so it relocates only genuine legacy manual reasons.
        connection.execute(
            f"UPDATE authority_versions "
            f"SET manual_reason = kill_reason, kill_reason = '' "
            f"WHERE kill_reason GLOB '{MANUAL_KILL_REASON_PREFIX}*' AND manual_reason = ''"
        )

    def _reject_reserved_manual_reason(self, reason: str) -> str:
        """Normalize a METRIC-axis reason and REJECT the reserved ``manual:`` prefix (#1/#6 guard).

        The ``manual:`` prefix is the OPERATOR MANUAL axis (``set_manual_kill`` / ``trip_manual``); the
        one-time construction migration relocates any ``manual:`` reason found in the metric slot onto
        that axis. If a metric producer were ever allowed to trip with a ``manual:`` reason, the next
        construction would silently re-classify that genuine metric kill onto the manual axis (an
        operator ``clear_manual`` could then release it). Rejecting it here keeps the migration facing
        only genuine legacy rows and keeps the two axes disjoint at the source.
        """
        normalized = self._text(reason, "reason")
        # Case-INSENSITIVE reject: the construction migration matches the reserved prefix with SQLite's
        # ASCII-case-insensitive collation (historically ``LIKE``), so a metric trip with a differently
        # cased ``MANUAL:``/``Manual:`` reason would be accepted here yet later relocated onto the
        # operator manual axis (where a ``clear_manual`` could release a genuine metric kill). Reject
        # every casing at the source so the two axes stay disjoint (matches the migration's GLOB).
        if normalized.lower().startswith(MANUAL_KILL_REASON_PREFIX):
            raise ValueError(
                f"metric trip reason must not use the reserved "
                f"'{MANUAL_KILL_REASON_PREFIX}' prefix (that is the operator manual kill axis — "
                "use set_manual_kill/trip_manual)"
            )
        return normalized

    def initialize(
        self,
        *,
        kill_epoch: int,
        portfolio_version: int,
        bracket_version: str,
        health_version: str,
    ) -> AuthorityVersionSnapshot:
        """Create the first row killed; an explicit clear is required to allow entries."""

        epoch = self._version(kill_epoch, "kill_epoch")
        portfolio = self._version(portfolio_version, "portfolio_version")
        bracket = self._text(bracket_version, "bracket_version")
        health = self._text(health_version, "health_version")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            connection.execute(
                """
                INSERT OR IGNORE INTO authority_versions (
                    singleton_id, kill_entries, kill_epoch, portfolio_version,
                    bracket_version, health_version, kill_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _SINGLETON_ID,
                    1,
                    epoch,
                    portfolio,
                    bracket,
                    health,
                    _UNINITIALIZED_REASON,
                ),
            )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def publish_versions(
        self,
        *,
        portfolio_version: int,
        bracket_version: str,
        health_version: str,
    ) -> AuthorityVersionSnapshot:
        """Atomically publish non-kill authority versions without clearing kill."""

        portfolio = self._version(portfolio_version, "portfolio_version")
        bracket = self._text(bracket_version, "bracket_version")
        health = self._text(health_version, "health_version")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        0,
                        portfolio,
                        bracket,
                        health,
                        _UNINITIALIZED_REASON,
                    ),
                )
            else:
                current = self._snapshot(rows)
                if portfolio < current.portfolio_version:
                    raise ValueError("portfolio_version cannot decrease")
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET portfolio_version = ?, bracket_version = ?, health_version = ?
                    WHERE singleton_id = ?
                    """,
                    (portfolio, bracket, health, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def trip(self, reason: str) -> AuthorityVersionSnapshot:
        """Block new entries on the METRIC/system axis and advance the monotonic kill epoch.

        Writes the METRIC axis (``kill_reason``) only; the operator MANUAL axis is untouched.
        ``kill_entries`` is the effective OR of the two axes (metric is now active, so it is 1).
        """

        normalized_reason = self._reject_reserved_manual_reason(reason)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                    ),
                )
            else:
                current = self._snapshot(rows)
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?
                    WHERE singleton_id = ?
                    """,
                    (current.kill_epoch + 1, normalized_reason, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def trip_if_clear(self, reason: str) -> AuthorityVersionSnapshot:
        """Trip the METRIC axis only when it is clear, without replacing an active metric kill.

        Gates on the METRIC axis (``kill_reason`` empty), NOT the effective ``kill_entries``: a
        metric condition (recovery / worker / reducer) must be able to trip its own axis even while
        an operator manual kill is independently active. The manual axis is never touched here.
        """

        normalized_reason = self._reject_reserved_manual_reason(reason)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                    ),
                )
            else:
                current = self._snapshot(rows)
                if current.kill_reason:
                    connection.execute("COMMIT")
                    return current  # a metric kill already holds the axis — do not replace it
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?
                    WHERE singleton_id = ?
                    """,
                    (current.kill_epoch + 1, normalized_reason, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear_if_reason(self, prefix: str) -> bool:
        """Clear only an active METRIC kill owned by the requested reason prefix.

        Touches the METRIC axis (``kill_reason``) ONLY — an operator manual kill on the independent
        manual axis is never cleared here, so ``kill_entries`` stays 1 while a manual kill persists.
        """

        normalized_prefix = self._text(prefix, "prefix")
        if not normalized_prefix.endswith(":"):
            raise ValueError("prefix must be a full reason namespace ending with ':'")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return False
            current = self._snapshot(rows)
            if (
                not current.kill_reason
                or not current.kill_reason.startswith(normalized_prefix)
                or current.bracket_version == _UNAVAILABLE_VERSION
                or current.health_version == _UNAVAILABLE_VERSION
            ):
                connection.execute("COMMIT")
                return False
            # Effective flag stays 1 if the independent manual axis is still active.
            residual = 1 if current.manual_reason else 0
            updated = connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = ?, kill_reason = ''
                WHERE singleton_id = ?
                """,
                (residual, _SINGLETON_ID),
            ).rowcount
            if updated != 1:
                raise AuthorityStoreUnavailable(_UNREADABLE_REASON)
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear(self) -> AuthorityVersionSnapshot:
        """Clear the METRIC axis without changing any authority version or kill epoch.

        Clears ``kill_reason`` only; an active operator manual kill keeps ``kill_entries`` at 1.
        """

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return self.fail_closed_snapshot()
            current = self._snapshot(rows)
            if (
                current.bracket_version == _UNAVAILABLE_VERSION
                or current.health_version == _UNAVAILABLE_VERSION
            ):
                connection.execute("COMMIT")
                return current
            residual = 1 if current.manual_reason else 0
            connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = ?, kill_reason = ''
                WHERE singleton_id = ?
                """,
                (residual, _SINGLETON_ID),
            )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def set_manual_kill(self, reason: str) -> AuthorityVersionSnapshot:
        """Trip the operator MANUAL axis (``manual_reason``) and advance the kill epoch.

        The MANUAL axis is INDEPENDENT of the metric axis: a manual trip never overwrites an active
        ``kill_reason`` (so a manual clear can never later zero a still-breaching metric kill — the
        one-tick re-entry window is removed). ``kill_entries`` is the effective OR, so it is 1. The
        epoch advances so the exit axis treats it as a fresh manual episode.
        """

        normalized_reason = self._text(reason, "reason")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, manual_reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        "",
                        normalized_reason,
                    ),
                )
            else:
                current = self._snapshot(rows)
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, manual_reason = ?
                    WHERE singleton_id = ?
                    """,
                    (current.kill_epoch + 1, normalized_reason, _SINGLETON_ID),
                )
            state = self._require_readable(connection)
            connection.execute("COMMIT")
            return state
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def clear_manual_kill(self) -> bool:
        """Release ONLY the operator MANUAL axis; the metric axis is never touched.

        Returns False (no-op) when no manual kill is active. ``kill_entries`` stays 1 when a metric
        kill is independently active, so clearing a manual halt can never re-enable entries while a
        metric condition is still breaching (the removed one-tick window).
        """

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute("COMMIT")
                return False
            current = self._snapshot(rows)
            if not current.manual_reason:
                connection.execute("COMMIT")
                return False
            # Effective flag stays 1 if the independent metric axis is still active.
            residual = 1 if current.kill_reason else 0
            updated = connection.execute(
                """
                UPDATE authority_versions
                SET kill_entries = ?, manual_reason = ''
                WHERE singleton_id = ?
                """,
                (residual, _SINGLETON_ID),
            ).rowcount
            if updated != 1:
                raise AuthorityStoreUnavailable(_UNREADABLE_REASON)
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def is_uninitialized(self) -> bool:
        """True ONLY when the durable authority row is genuinely absent (first boot).

        Row existence is queried DIRECTLY, so this is distinct from a fail-closed
        ``read()``: a corrupt/unreadable store — or an invalid/duplicate row — raises
        :class:`AuthorityStoreUnavailable`, and a valid present row returns ``False``,
        even when that row is a real durable kill whose ``bracket_version`` is still the
        pre-publish ``unavailable`` placeholder (the same value ``fail_closed_snapshot``
        carries). Callers must not infer "fresh init" from the fail-closed marker: a
        marker check would misread a corrupt read (or a kill tripped before publish) as a
        first boot and clear a real kill (정책3). Only genuine row absence is fresh here.
        """
        try:
            with self._connect() as connection:
                rows = self._rows(connection)
        except (OSError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error
        if not rows:
            return True
        try:
            self._snapshot(rows)
        except (KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error
        return False

    def read(self) -> AuthorityVersionSnapshot:
        try:
            with self._connect() as connection:
                return self.read_from_connection(connection)
        except (OSError, sqlite3.Error):
            return self.fail_closed_snapshot()

    @classmethod
    def read_from_connection(
        cls, connection: sqlite3.Connection
    ) -> AuthorityVersionSnapshot:
        """Read through a caller-owned transaction; failures are entry-killed."""

        try:
            return cls._snapshot(cls._rows(connection))
        except (KeyError, TypeError, ValueError, sqlite3.Error):
            return cls.fail_closed_snapshot()

    @classmethod
    def _require_readable(
        cls, connection: sqlite3.Connection
    ) -> AuthorityVersionSnapshot:
        try:
            return cls._snapshot(cls._rows(connection))
        except (KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise AuthorityStoreUnavailable(_UNREADABLE_REASON) from error

    @staticmethod
    def _rows(connection: sqlite3.Connection) -> list[sqlite3.Row]:
        return connection.execute("SELECT * FROM authority_versions").fetchall()

    @classmethod
    def _snapshot(cls, rows: list[sqlite3.Row]) -> AuthorityVersionSnapshot:
        if len(rows) != 1:
            raise ValueError("authority store must contain exactly one row")
        row = rows[0]
        if type(row["singleton_id"]) is not int or row["singleton_id"] != _SINGLETON_ID:
            raise ValueError("authority singleton id is invalid")
        raw_kill = row["kill_entries"]
        if type(raw_kill) is not int or raw_kill not in (0, 1):
            raise ValueError("kill_entries must be a SQLite boolean")
        epoch = cls._version(row["kill_epoch"], "kill_epoch")
        portfolio = cls._version(row["portfolio_version"], "portfolio_version")
        bracket = cls._text(row["bracket_version"], "bracket_version")
        health = cls._text(row["health_version"], "health_version")
        reason = row["kill_reason"]
        if not isinstance(reason, str):
            raise ValueError("kill_reason must be text")
        manual_reason = row["manual_reason"]
        if not isinstance(manual_reason, str):
            raise ValueError("manual_reason must be text")
        # DERIVE the effective flag from the two axes so it can never drift from the reasons (the
        # stored column is validated for integrity but the reasons are the SSOT): entries are killed
        # iff the metric axis OR the manual axis is active.
        kill_entries = bool(reason) or bool(manual_reason)
        return AuthorityVersionSnapshot(
            kill_entries=kill_entries,
            kill_epoch=epoch,
            portfolio_version=portfolio,
            bracket_version=bracket,
            health_version=health,
            kill_reason=reason,
            manual_reason=manual_reason,
        )

    @staticmethod
    def _version(value: object, name: str) -> int:
        if type(value) is not int or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
        return value

    @staticmethod
    def _text(value: object, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be non-empty text")
        return value.strip()

    @staticmethod
    def fail_closed_snapshot() -> AuthorityVersionSnapshot:
        return AuthorityVersionSnapshot(
            kill_entries=True,
            kill_epoch=0,
            portfolio_version=0,
            bracket_version=_UNAVAILABLE_VERSION,
            health_version=_UNAVAILABLE_VERSION,
            kill_reason=_UNREADABLE_REASON,
            manual_reason="",
        )


class KillProducer:
    """Apply policy decisions through reason-preserving atomic store operations."""

    @staticmethod
    def evaluate_and_apply(
        store: AuthorityVersionStore,
        facts: KillFacts,
        limits: RiskLimits,
        tuning: KillPolicyTuning,
    ) -> AuthorityVersionSnapshot:
        reason = KillPolicy.trip_reason(facts, limits, tuning)
        if reason is not None:
            return store.trip_if_clear(reason)

        current = store.read()
        # Metric-release considers the METRIC axis only (``kill_reason``); an independently active
        # manual kill is never auto-released by the metric producer.
        if not current.kill_reason:
            return current
        prefix = KillPolicy.release_prefix(current.kill_reason, facts)
        if prefix is not None:
            store.clear_if_reason(prefix)
            return store.read()
        return current


def apply_recovery_kill(
    decision: RecoveryDecision,
    store: AuthorityVersionStore,
    *,
    health_ready: bool,
) -> None:
    """Bridge recovery decisions into the durable kill authority.

    health_ready must be the same health.ready that produced the decision:
    an active recovery kill feeds kill_entries back into decide_recovery, so
    ready health yields HALT_NEW (never READY) and the kill could never
    self-release on decision.state alone.
    """

    if (
        decision.state is RecoveryState.FAILED
        or RecoveryAction.ESCALATE in decision.actions
    ):
        store.trip_if_clear(f"recovery:{decision.state.value}")
    elif decision.state is RecoveryState.READY or (
        decision.state is RecoveryState.HALT_NEW and health_ready
    ):
        store.clear_if_reason("recovery:")


def claims_in_window(
    claim_counter,
    *,
    now: datetime,
    tuning: KillPolicyTuning,
) -> int:
    """Derive the entry-rate count with the cutoff pinned to tuning.window_minutes.

    Single derivation point so the entry_rate trip threshold and the counted
    window can never desynchronize across assemblies.
    """

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    count = claim_counter.count_claims_since(now - timedelta(minutes=tuning.window_minutes))
    if type(count) is not int or count < 0:
        raise ValueError("claim counter must return a non-negative integer")
    return count


def run_kill_producers(
    store: AuthorityVersionStore,
    *,
    decision: RecoveryDecision,
    health_ready: bool,
    facts: KillFacts,
    limits: RiskLimits,
    tuning: KillPolicyTuning,
) -> AuthorityVersionSnapshot:
    """Apply the recovery bridge, then metric policy — in that order, one call.

    The order is load-bearing: a recovery clear must be followed by metric
    re-evaluation in the same tick so a still-breaching metric condition
    (masked while the recovery reason held the single kill slot) re-trips
    before any claim can observe the cleared flag.
    """

    apply_recovery_kill(decision, store, health_ready=health_ready)
    return KillProducer.evaluate_and_apply(store, facts, limits, tuning)


def trip_manual(store: AuthorityVersionStore, note: str) -> AuthorityVersionSnapshot:
    """Operator-initiated (대표님) manual kill trip — the manual FULL-EXIT channel.

    건의 2026-07-20 판정: a manual trip is the ONLY reason approved to flatten every open position on
    demand (it is the manage kill-exit allowlist default). It writes the INDEPENDENT manual axis
    (:meth:`AuthorityVersionStore.set_manual_kill`), namespaced under ``manual:`` so
    :func:`clear_manual` and the kill-exit allowlist match it and no metric-release prefix ever
    auto-clears it — a manual halt persists until an explicit :func:`clear_manual`.

    #1 axis split (removes the one-tick re-entry window): the manual trip NO LONGER overwrites an
    active metric/system ``kill_reason``. Both axes coexist and ``kill_entries`` is their OR, so a
    subsequent :func:`clear_manual` releases ONLY the manual axis and can never re-enable entries
    while a metric condition is still breaching. The exit axis reads the manual reason on its own
    axis (``manual_reason``) to flatten.

    Operator note: a manual trip flattens even DURING a system-degradation kill (``recovery:`` /
    ``authority_facts_invalid:`` / …) that the code-hard veto blocks for AUTOMATED reasons — that
    guard exists because a blind auto-flatten mid-degradation is dangerous, whereas a MANUAL flatten
    is the operator's explicit, informed choice (reduce-only shadow), so it is intentionally not
    vetoed; the metric axis keeps blocking new entries throughout.
    """
    normalized = note.strip()
    if not normalized:
        raise ValueError("manual kill note must be non-empty")
    return store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}{normalized}")


def clear_manual(store: AuthorityVersionStore) -> bool:
    """Release ONLY the active manual kill axis (never the independent metric axis).

    Returns False (no-op) when no manual kill is active. A concurrent metric/system kill keeps
    ``kill_entries`` at 1, so entries stay blocked until the metric condition itself clears — there
    is no window where a manual clear re-enables entries over a still-breaching metric kill.
    """
    return store.clear_manual_kill()


__all__ = [
    "MANUAL_KILL_REASON_PREFIX",
    "AuthorityStoreUnavailable",
    "AuthorityVersionSnapshot",
    "AuthorityVersionStore",
    "KillFacts",
    "KillPolicy",
    "KillPolicyTuning",
    "KillProducer",
    "apply_recovery_kill",
    "claims_in_window",
    "clear_manual",
    "run_kill_producers",
    "trip_manual",
]
