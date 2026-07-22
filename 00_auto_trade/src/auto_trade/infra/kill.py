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


# 리스크 일 경계 = KST 00:00 (대표님 2026-07-23 — 텔레그램·대시보드와 통일). 봇이 실제로 트레이딩하는
# 시간대의 하루로 일일 손실한도(daily_loss)를 리셋한다(UTC 00:00 = KST 09:00 아님). KST 는 DST 없는
# 고정 +9h 오프셋이므로 상수. effect_store._daily_realized_pnl(관측)·dashboard 도 이미 KST 로 통일됨.
_KST = timezone(timedelta(hours=9))
_SINGLETON_ID = 1
_UNAVAILABLE_VERSION = "unavailable"
_UNREADABLE_REASON = "authority_store_unreadable"
_UNINITIALIZED_REASON = "authority_uninitialized"

# Operator (대표님) manual-kill reason namespace (건의 2026-07-20 판정: the manual channel is the ONLY
# reason that flattens every open position on demand — the kill-exit allowlist default). Kept here as
# the single source of truth so the trip helper, the reason-scoped clear, and the manage kill-exit
# allowlist (``app/manage_execution.py``) all key on ONE string.
MANUAL_KILL_REASON_PREFIX = "manual:"

# ── Operational (non-financial) METRIC reason namespaces ──────────────────────────────────────
# 대표님 2026-07-21 판정 ("섀도우에서 보수적으로 갈 필요 없다"): a kill tripped by an OPERATIONAL
# failure (the durable portfolio read, a recovery escalation, a dead worker) must be RELEASABLE —
# by the producer that observes the condition resolved, or by the operator CLI. Before this the
# reducer axis had NO release path at all: ``KillPolicy.release_prefix`` only releases
# ``daily_loss:``/``entry_rate:``, ``apply_recovery_kill`` only ``recovery:``, and the CLI only the
# ``manual:`` axis — so a single transient reducer failure latched entries off FOREVER (실측
# 2026-07-20~21: 19h latch, 4,534/4,535 gate judgments denied on ``kill_entries``).
#
# The namespaced form (``reducer:unavailable``) mirrors the existing ``recovery:<state>`` /
# ``worker_critical:<name>`` convention so the ONE reason-prefix release primitive
# (:meth:`AuthorityVersionStore.clear_if_reason`, which requires a namespace ending in ``:``)
# applies uniformly. FINANCIAL axes are deliberately NOT in this set: ``daily_loss:`` /
# ``drawdown:`` / ``entry_rate:`` / ``authority_facts_invalid:`` keep their existing
# release rules untouched and are never operator-clearable.
REDUCER_KILL_REASON_PREFIX = "reducer:"
REDUCER_UNAVAILABLE_REASON = "reducer:unavailable"
# Pre-namespace form written by the runtime that shipped before this change. It is un-releasable by
# construction (no ``:`` namespace), so the one-time construction migration below rewrites it onto
# the namespaced axis — that is what makes an ALREADY-LATCHED live store recoverable without hand
# editing SQL. Rewriting the reason is behaviour-preserving: the kill stays tripped, the epoch is
# untouched, only the reason string becomes releasable.
_LEGACY_REDUCER_UNAVAILABLE_REASON = "reducer_unavailable"

# Metric namespaces the operator (대표님) may release from the CLI (``kill-clear --metric``).
# Restricted to the OPERATIONAL axes above: each one denotes a system/plumbing failure whose
# producer re-trips it on the very next tick if the condition is still breaching (kill tick cadence
# = 10s), so an operator release can never durably mask a live failure. A financial breach is NOT
# operator-clearable — it is released only by its own policy rule (a new UTC day, a drained entry
# window), which is why ``daily_loss:``/``drawdown:``/``entry_rate:`` are absent here.
OPERATOR_CLEARABLE_METRIC_PREFIXES = frozenset(
    {
        REDUCER_KILL_REASON_PREFIX,
        "recovery:",
        "worker_critical:",
    }
)


def _require_trip_now(now: "datetime | None") -> datetime:
    """Normalize the axis trip wall-clock: default to now (UTC), require tz-awareness (Slice-9)."""
    stamp = datetime.now(timezone.utc) if now is None else now
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("kill trip now must be timezone-aware")
    return stamp


def _encode_stamp(stamp: datetime) -> str:
    """Durable TEXT form of an axis trip instant (UTC ISO8601 — round-trips via _decode_stamp)."""
    return stamp.astimezone(timezone.utc).isoformat()


def _decode_stamp(value: object) -> "datetime | None":
    """Parse a durable axis trip stamp back to an aware datetime, or None (clear / unparseable).

    Fail-soft: a NULL / malformed column yields None so the kill-exit lane falls back to the frame
    watermark (the pre-Slice-9 behavior) rather than raising — a missing provenance stamp must never
    break a risk-reducing flatten.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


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
    # Slice-9 (S0 PIT provenance): the durable wall-clock at which EACH axis was last tripped, or
    # None when that axis is clear (or a legacy pre-migration row for which no stamp was recorded and
    # the construction backfill did not apply). ``kill_tripped_at`` stamps the metric axis, and
    # ``manual_tripped_at`` the operator manual axis. The kill-exit lane (app/manage_execution.py)
    # stamps a KILL_EXIT flatten's 09 event ``available_at`` at ``max(frame watermark, axis
    # tripped_at)`` so a flatten fired on a STALE frame can never be replayed as available BEFORE the
    # kill actually tripped (the ledger no-lookahead contract). Durable + immutable within one kill
    # episode, so a crash-retry reproduces the SAME ``available_at`` (event_id fold stays idempotent).
    kill_tripped_at: "datetime | None" = None
    manual_tripped_at: "datetime | None" = None
    # Slice-11 (S0 epoch/clock pairing): the durable wall-clock at which ``kill_epoch`` was last
    # BUMPED. The epoch is a single account-wide counter shared by both axes, but the per-axis
    # ``*_tripped_at`` stamps are CLEARED with their axis while the epoch is deliberately NOT — so
    # after a clear the surviving axis's stamp can be far EARLIER than the epoch the payload carries
    # (manual t1 -> metric t2 -> metric clear leaves epoch=E2 paired with t1, exposing kill knowledge
    # over [t1, t2)). Deriving the epoch and its instant from the SAME event closes that: every bump
    # writes this stamp, and no clear touches it (the epoch it dates is likewise untouched). ``None``
    # only on a legacy pre-Slice-11 row whose construction backfill did not apply.
    epoch_bumped_at: "datetime | None" = None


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
        kst_day = facts.now.astimezone(_KST).date().isoformat()  # 리스크 일 경계 = KST 00:00
        if facts.daily_pnl <= -(facts.equity * limits.max_daily_loss_fraction):
            return f"daily_loss:{kst_day}"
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
            if parsed_day != facts.now.astimezone(_KST).date():  # 리스크 일 경계 = KST 00:00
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
                    self._migrate_legacy_metric_reasons(connection)
                    self._backfill_tripped_at(connection)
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
                manual_reason TEXT NOT NULL DEFAULT '',
                kill_tripped_at TEXT,
                manual_tripped_at TEXT,
                epoch_bumped_at TEXT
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
        # Slice-9 axis trip-time DDL: a pre-Slice-9 db has no ``*_tripped_at`` columns. Add them
        # (nullable — NULL == that axis clear, OR a legacy active axis whose stamp the construction
        # backfill fills). Idempotent (the column-presence check), so it is safe inside every mutation
        # transaction. The BACKFILL of legacy active rows runs ONCE at construction
        # (``_backfill_tripped_at``), never in a mutation's ``initialize_schema``.
        if "kill_tripped_at" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN kill_tripped_at TEXT"
            )
        if "manual_tripped_at" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN manual_tripped_at TEXT"
            )
        # Slice-11 epoch-bump-time DDL (same idempotent, mutation-safe shape as the axis stamps above).
        if "epoch_bumped_at" not in columns:
            connection.execute(
                "ALTER TABLE authority_versions ADD COLUMN epoch_bumped_at TEXT"
            )

    @staticmethod
    def _backfill_tripped_at(connection: sqlite3.Connection) -> None:
        # Slice-9 one-time construction backfill (crash-safe, idempotent): a legacy row carrying an
        # active axis reason from before the trip-time columns existed has a NULL ``*_tripped_at``. A
        # kill-exit flatten on such a row would fall back to the frame watermark (a potential backdated
        # availability). Stamp the CONSTRUCTION wall-clock as a CONSERVATIVE provenance: it is never
        # EARLIER than the real (pre-migration) trip, so the derived ``available_at`` can only be later
        # than the true availability — the safe direction (under-claims availability, never a lookahead).
        # Runs after the manual-axis MOVE so a relocated manual reason is stamped on its own axis. The
        # ``IS NULL AND reason present`` guard makes it a no-op once stamped and on a clean/clear db.
        stamp = _encode_stamp(datetime.now(timezone.utc))
        connection.execute(
            "UPDATE authority_versions "
            "SET kill_tripped_at = ? "
            "WHERE kill_tripped_at IS NULL AND kill_reason <> ''",
            (stamp,),
        )
        connection.execute(
            "UPDATE authority_versions "
            "SET manual_tripped_at = ? "
            "WHERE manual_tripped_at IS NULL AND manual_reason <> ''",
            (stamp,),
        )
        # Slice-11: seed the epoch-bump instant for a legacy row whose kill is ACTIVE but whose bump
        # time was never recorded. PREFER the row's own axis stamps over the construction wall-clock:
        # for a Slice-9-era row those stamps already hold the real trip times, and defaulting to NOW
        # would jump the anchor from the true trip to process-start — safe in DIRECTION (never a
        # lookahead) but it would defer every decision in a live kill episode to the upgrade instant
        # and perturb the attribution ordering. The stamps are UTC ISO8601 with a fixed ``+00:00``
        # offset, so ``max()`` over them is chronological. The construction stamp is the last resort
        # (a pre-Slice-9 row that has no axis stamp either — the ones being backfilled just above).
        #
        # The gate mirrors the snapshot's DERIVED activity (reason strings are the SSOT — see
        # ``_snapshot``) rather than the stored ``kill_entries`` column, so a drifted column can never
        # skip a row the anchor considers active. A cleared row is left NULL: it carries no kill
        # knowledge to anchor, so stamping it would only push innocent availabilities forward.
        # Idempotent via the IS NULL guard.
        connection.execute(
            "UPDATE authority_versions "
            "SET epoch_bumped_at = COALESCE("
            "    max(kill_tripped_at, manual_tripped_at), kill_tripped_at, manual_tripped_at, ?) "
            "WHERE epoch_bumped_at IS NULL AND (kill_reason <> '' OR manual_reason <> '')",
            (stamp,),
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

    @staticmethod
    def _migrate_legacy_metric_reasons(connection: sqlite3.Connection) -> None:
        """Rewrite un-releasable legacy metric reasons onto their ``<namespace>:`` form.

        One-time, construction-only, idempotent (the equality guard makes it a no-op once
        rewritten and on a clean db), and crash-safe (it runs inside ``_initialize``'s BEGIN
        IMMEDIATE). Today it repairs exactly one legacy value: ``reducer_unavailable``, written by
        the pre-namespace runtime, which no release path could ever match — a live store carrying
        it stays killed forever. The rewrite is CONSERVATIVE: the kill remains TRIPPED
        (``kill_entries``/``kill_epoch``/``kill_tripped_at`` untouched), it merely becomes
        addressable by the ``reducer:`` release primitive, so the next healthy reducer observation
        (or the operator CLI) can release it. It never clears a kill and never touches the manual
        axis or any financial reason.
        """
        connection.execute(
            "UPDATE authority_versions SET kill_reason = ? WHERE kill_reason = ?",
            (REDUCER_UNAVAILABLE_REASON, _LEGACY_REDUCER_UNAVAILABLE_REASON),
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

    def trip(self, reason: str, *, now: "datetime | None" = None) -> AuthorityVersionSnapshot:
        """Block new entries on the METRIC/system axis and advance the monotonic kill epoch.

        Writes the METRIC axis (``kill_reason``) only; the operator MANUAL axis is untouched.
        ``kill_entries`` is the effective OR of the two axes (metric is now active, so it is 1).
        ``now`` (default = wall-clock UTC) stamps ``kill_tripped_at`` — the durable Slice-9 provenance
        the kill-exit lane uses to anchor a flatten's 09 ``available_at`` (only consumed when a metric
        prefix is operator-allowlisted to flatten; forbidden/observe metric reasons never read it).
        """

        normalized_reason = self._reject_reserved_manual_reason(reason)
        stamp = _encode_stamp(_require_trip_now(now))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, kill_tripped_at, "
                    "epoch_bumped_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                        stamp,
                        stamp,
                    ),
                )
            else:
                current = self._snapshot(rows)
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?, kill_tripped_at = ?,
                        epoch_bumped_at = ?
                    WHERE singleton_id = ?
                    """,
                    (
                        current.kill_epoch + 1,
                        normalized_reason,
                        stamp,
                        stamp,
                        _SINGLETON_ID,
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

    def trip_if_clear(
        self, reason: str, *, now: "datetime | None" = None
    ) -> AuthorityVersionSnapshot:
        """Trip the METRIC axis only when it is clear, without replacing an active metric kill.

        Gates on the METRIC axis (``kill_reason`` empty), NOT the effective ``kill_entries``: a
        metric condition (recovery / worker / reducer) must be able to trip its own axis even while
        an operator manual kill is independently active. The manual axis is never touched here.
        ``now`` (default = wall-clock UTC) stamps ``kill_tripped_at`` on the trip branch (Slice-9).
        """

        normalized_reason = self._reject_reserved_manual_reason(reason)
        stamp = _encode_stamp(_require_trip_now(now))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, kill_tripped_at, "
                    "epoch_bumped_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        normalized_reason,
                        stamp,
                        stamp,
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
                    SET kill_entries = 1, kill_epoch = ?, kill_reason = ?, kill_tripped_at = ?,
                        epoch_bumped_at = ?
                    WHERE singleton_id = ?
                    """,
                    (
                        current.kill_epoch + 1,
                        normalized_reason,
                        stamp,
                        stamp,
                        _SINGLETON_ID,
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
                SET kill_entries = ?, kill_reason = '', kill_tripped_at = NULL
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
                SET kill_entries = ?, kill_reason = '', kill_tripped_at = NULL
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

    def set_manual_kill(
        self, reason: str, *, now: "datetime | None" = None
    ) -> AuthorityVersionSnapshot:
        """Trip the operator MANUAL axis (``manual_reason``) and advance the kill epoch.

        The MANUAL axis is INDEPENDENT of the metric axis: a manual trip never overwrites an active
        ``kill_reason`` (so a manual clear can never later zero a still-breaching metric kill — the
        one-tick re-entry window is removed). ``kill_entries`` is the effective OR, so it is 1. The
        epoch advances so the exit axis treats it as a fresh manual episode.
        ``now`` (default = wall-clock UTC) stamps ``manual_tripped_at`` — the durable Slice-9
        provenance the kill-exit lane anchors a manual flatten's 09 ``available_at`` to (the manual
        axis is the DEFAULT flatten channel, so this stamp is load-bearing for the no-lookahead fix).
        """

        normalized_reason = self._text(reason, "reason")
        stamp = _encode_stamp(_require_trip_now(now))
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self.initialize_schema(connection)
            rows = self._rows(connection)
            if not rows:
                connection.execute(
                    "INSERT INTO authority_versions ("
                    "singleton_id, kill_entries, kill_epoch, portfolio_version, "
                    "bracket_version, health_version, kill_reason, manual_reason, "
                    "manual_tripped_at, epoch_bumped_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        _SINGLETON_ID,
                        1,
                        1,
                        0,
                        _UNAVAILABLE_VERSION,
                        _UNAVAILABLE_VERSION,
                        "",
                        normalized_reason,
                        stamp,
                        stamp,
                    ),
                )
            else:
                current = self._snapshot(rows)
                connection.execute(
                    """
                    UPDATE authority_versions
                    SET kill_entries = 1, kill_epoch = ?, manual_reason = ?,
                        manual_tripped_at = ?, epoch_bumped_at = ?
                    WHERE singleton_id = ?
                    """,
                    (
                        current.kill_epoch + 1,
                        normalized_reason,
                        stamp,
                        stamp,
                        _SINGLETON_ID,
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
                SET kill_entries = ?, manual_reason = '', manual_tripped_at = NULL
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
        # Slice-9 durable trip provenance: parse per-axis stamps (fail-soft to None on NULL/malformed,
        # or a legacy column absent on an older row). ``_rows`` uses ``SELECT *`` so a pre-Slice-9
        # in-memory row (schema not migrated) may lack the keys — read defensively via ``keys()``.
        row_keys = row.keys()
        kill_tripped_at = (
            _decode_stamp(row["kill_tripped_at"]) if "kill_tripped_at" in row_keys else None
        )
        manual_tripped_at = (
            _decode_stamp(row["manual_tripped_at"]) if "manual_tripped_at" in row_keys else None
        )
        # Slice-11: the epoch's own bump instant, read with the same defensive/fail-soft discipline.
        epoch_bumped_at = (
            _decode_stamp(row["epoch_bumped_at"]) if "epoch_bumped_at" in row_keys else None
        )
        return AuthorityVersionSnapshot(
            kill_entries=kill_entries,
            kill_epoch=epoch,
            portfolio_version=portfolio,
            bracket_version=bracket,
            health_version=health,
            kill_reason=reason,
            manual_reason=manual_reason,
            kill_tripped_at=kill_tripped_at,
            manual_tripped_at=manual_tripped_at,
            epoch_bumped_at=epoch_bumped_at,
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
            # ONE TIMELINE: stamp the trip with the DECISION instant (``facts.now`` — the tick
            # watermark, read from the offset-corrected exchange clock), not a raw local
            # ``datetime.now``. ``manage_execution`` compares ``kill_tripped_at > watermark`` to
            # derive a kill-exit event's ``available_at``; if the stamp came from a local clock
            # running behind the exchange, that comparison would under-fire and backdate
            # ``available_at`` — the unsafe direction (a lookahead in the 09 ledger).
            return store.trip_if_clear(reason, now=facts.now)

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
    escalation_confirmed: bool = True,
    now: "datetime | None" = None,
) -> None:
    """Bridge recovery decisions into the durable kill authority.

    health_ready must be the same health.ready that produced the decision:
    an active recovery kill feeds kill_entries back into decide_recovery, so
    ready health yields HALT_NEW (never READY) and the kill could never
    self-release on decision.state alone.

    ``escalation_confirmed`` is the caller's trip-side debounce verdict (default True =
    previous behaviour). When an escalating decision (a FAILED state or an ESCALATE action)
    arrives with ``escalation_confirmed=False``, the durable kill is NOT tripped this tick —
    the escalation has not yet persisted long enough to be treated as sustained rather than a
    self-healing transient (``app/ticks.py`` mints this verdict and NEVER passes False for a
    fail-closed cause: a FAILED state or an effect-truth loss is confirmed on the first tick).
    An unconfirmed escalation still returns WITHOUT touching the clear path, so an already-active
    recovery kill is left exactly as it is (neither re-tripped nor released). Metric (financial)
    re-evaluation is unaffected — it runs in ``run_kill_producers`` after this bridge.
    """

    if (
        decision.state is RecoveryState.FAILED
        or RecoveryAction.ESCALATE in decision.actions
    ):
        if escalation_confirmed:
            store.trip_if_clear(f"recovery:{decision.state.value}", now=now)
        return
    if decision.state is RecoveryState.READY or (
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
    escalation_confirmed: bool = True,
) -> AuthorityVersionSnapshot:
    """Apply the recovery bridge, then metric policy — in that order, one call.

    The order is load-bearing: a recovery clear must be followed by metric
    re-evaluation in the same tick so a still-breaching metric condition
    (masked while the recovery reason held the single kill slot) re-trips
    before any claim can observe the cleared flag.

    ``escalation_confirmed`` (default True = previous behaviour) is forwarded to the recovery
    bridge as the trip-side debounce verdict: a not-yet-sustained recovery escalation is not
    tripped this tick. The metric policy pass below is NOT gated by it — financial breaches
    (daily_loss / drawdown / entry_rate) and their re-trip-after-recovery-clear contract are
    untouched.
    """

    apply_recovery_kill(
        decision,
        store,
        health_ready=health_ready,
        escalation_confirmed=escalation_confirmed,
        now=facts.now,
    )
    return KillProducer.evaluate_and_apply(store, facts, limits, tuning)


def trip_manual(
    store: AuthorityVersionStore, note: str, *, now: "datetime | None" = None
) -> AuthorityVersionSnapshot:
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
    return store.set_manual_kill(f"{MANUAL_KILL_REASON_PREFIX}{normalized}", now=now)


def clear_metric_reason(store: AuthorityVersionStore, prefix: str) -> bool:
    """Operator escape hatch: release an OPERATIONAL metric kill by reason namespace.

    Returns True only when an active metric kill owned by ``prefix`` was actually released; False
    when no such kill is active (or the store is still pre-publish, which
    :meth:`AuthorityVersionStore.clear_if_reason` refuses fail-closed). The MANUAL axis is never
    touched, so a manual halt survives this call.

    ``prefix`` is normalized to a ``<namespace>:`` form and must be in
    :data:`OPERATOR_CLEARABLE_METRIC_PREFIXES` — the operational axes whose producer re-trips on
    the next tick if the condition still holds. A FINANCIAL breach (``daily_loss:`` /
    ``drawdown:`` / ``entry_rate:``) is rejected here: those are released only by their own policy
    rule, and letting an operator zero them would be a 정책3 (kill-switch) bypass.
    """
    normalized = prefix.strip()
    if not normalized:
        raise ValueError("metric kill prefix must be non-empty")
    if not normalized.endswith(":"):
        normalized = f"{normalized}:"
    if normalized not in OPERATOR_CLEARABLE_METRIC_PREFIXES:
        allowed = ", ".join(sorted(OPERATOR_CLEARABLE_METRIC_PREFIXES))
        raise ValueError(
            f"'{normalized}' is not an operator-clearable metric kill namespace "
            f"(allowed: {allowed}) — financial breaches release only by their own policy rule"
        )
    return store.clear_if_reason(normalized)


def clear_manual(store: AuthorityVersionStore) -> bool:
    """Release ONLY the active manual kill axis (never the independent metric axis).

    Returns False (no-op) when no manual kill is active. A concurrent metric/system kill keeps
    ``kill_entries`` at 1, so entries stay blocked until the metric condition itself clears — there
    is no window where a manual clear re-enables entries over a still-breaching metric kill.
    """
    return store.clear_manual_kill()


__all__ = [
    "MANUAL_KILL_REASON_PREFIX",
    "OPERATOR_CLEARABLE_METRIC_PREFIXES",
    "REDUCER_KILL_REASON_PREFIX",
    "REDUCER_UNAVAILABLE_REASON",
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
    "clear_metric_reason",
    "run_kill_producers",
    "trip_manual",
]
