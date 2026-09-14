"""Concrete BootPort — process singleton, durable ownership, authority publish, reconcile.

Assembles the boot lifecycle the ``RuntimeController`` drives (acquire_singleton -> open_store
-> set_weapon_ids -> reconcile -> publish_health). Every step is minimal REAL logic — no
stubs:

  * ``acquire_singleton``  — the hard POSIX process singleton (``ProcessLease``, one flock
    inode) plus a durable cross-process ownership fencing lease (``SqliteOwnershipStore``).
    The returned :class:`AppLease` releases both in reverse order.
  * ``open_store``         — proves the durable effect store is readable (reads the shadow
    account row) and PUBLISHES the config-derived authority versions
    (``config_bracket_version`` -> authority ``bracket_version``; a fresh-init portfolio/health
    version). This is the I-4b bracket-publish obligation: ``VenueBracket.usable`` requires
    ``bracket.version == portfolio.bracket_version``, so without this publish every entry
    reads a stale bracket and fails closed. Kill state is NOT touched here.
  * ``set_weapon_ids``     — enforces ``config.expected_strategy_ids ⊆ arsenal ids`` (a configured
    strategy absent from the discovered arsenal fails boot). This is the 00<->infra boundary
    check the composition id-set feeds (plan Task 4.6); the full infra startup step-2
    coordinator is deferred.
  * ``reconcile``          — the I5 startup reconcile. On a clean durable state (no open shadow
    positions) it clears an UNINITIALIZED kill on a *fresh* authority so a first clean boot can arm
    entries and returns ``ReconcileReport.ready()`` (byte-identical to the pre-I5 clean path). On a
    RESTART carrying open positions it delegates to the wired ``BootProtectionReconcilerPort`` (the
    manage lane) to re-derive the durable baseline — UNKNOWN-order terminalization, per-position
    protection re-arm through the manage tick's OWN re-arm path (no dualization), and shadow-account
    snapshot coherence — then returns ready ONLY when every open position is fully protected; any
    shortfall (residual debt, an un-re-armable orphan, an unresolved UNKNOWN order) stays not-ready
    so the runtime starts DEGRADED (protective-only). A durable kill from a prior run (a real breach
    reason, not the fresh-init marker) is always preserved — the kill/recovery tick owns its release.

Safety: this module never places an order, never signs, and only ever TRIPS/CLEARS the kill
authority through its own atomic store operations (never bypassing it). The protection re-arm the
reconcile delegates is a risk-REDUCING protective placement (a close_position STOP), never an entry.

I5 root cause this fixes: the prior deferral returned not-ready for ANY open position, pinning
``RuntimeTicks._boot_ready`` False forever, so ``health.ready`` (which needs ``reconcile_complete``)
could never become True and a ``recovery:`` kill tripped in the initial protection-debt window
could never clear (protective-only stall). The reconcile now PROVES the baseline instead of
asserting it, so a genuinely-protected restart reaches RUNNING; a store fault raises and boot fails
CLOSED (FAILED) upstream rather than asserting a baseline it never re-derived.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from auto_trade.app.ports import BootProtectionReconcilerPort, ReconcileReport
from auto_trade.app.types import RuntimePhase
from auto_trade.app.venue_bracket import config_bracket_version
from auto_trade.storage.config import RuntimeConfig
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.kill import AuthorityStoreUnavailable
from auto_trade.storage.ownership import OwnerLease, SqliteOwnershipStore
from auto_trade.storage.process_lock import ProcessLease

logger = logging.getLogger(__name__)

# Durable ownership aggregate the runtime owner fences (distinct from the entry lane's
# per-tick effect-outbox lease). Held for the process lifetime; renewal/heartbeat is a
# follow-up (the POSIX flock is the definitive within-host singleton).
_RUNTIME_OWNER_AGGREGATE = "v3-runtime-owner"
# A generous ownership-lease TTL: the process holds it for its lifetime and the hard
# singleton is the flock, so the durable lease is a cross-process ownership marker rather
# than a tight fence. External-watchdog-driven renewal is a follow-up.
_RUNTIME_OWNER_LEASE_TTL = timedelta(hours=12)
# First-boot authority versions (integers/strings the reducer re-reads and the entry claim
# re-checks; both sides source them from the authority, so they only need to be a stable,
# config-deterministic pair). ``bracket_version`` is the load-bearing one (published from
# ``config_bracket_version``); portfolio/health are the fresh-init baseline.
_INITIAL_PORTFOLIO_VERSION = 0


def _boot_health_version(config: RuntimeConfig) -> str:
    """Deterministic first-boot authority ``health_version`` for a config."""
    return f"boot-health:{config.digest}"


class AppLease:
    """LeasePort — releases the durable ownership lease then the process singleton."""

    def __init__(
        self,
        *,
        process_lease: ProcessLease,
        ownership_store: SqliteOwnershipStore,
        owner_lease: OwnerLease,
    ) -> None:
        self._process_lease = process_lease
        self._ownership_store = ownership_store
        self._owner_lease = owner_lease

    async def release(self) -> None:
        errors: list[BaseException] = []
        try:
            self._ownership_store.release(self._owner_lease)
        except BaseException as exc:  # cleanup path — collect, keep releasing the flock
            errors.append(exc)
        try:
            self._process_lease.release()
        except BaseException as exc:
            errors.append(exc)
        if errors:
            raise errors[0]


class AppBoot:
    """Concrete ``BootPort`` for the paper-shadow runtime."""

    def __init__(
        self,
        *,
        config: RuntimeConfig,
        effect_store: SqliteEffectStore,
        ownership_store: SqliteOwnershipStore,
        process_lock_path: str,
        owner_id: str,
        protection_reconciler: Optional[BootProtectionReconcilerPort] = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        if not owner_id.strip():
            raise ValueError("owner_id must be non-empty")
        self._config = config
        self._effect_store = effect_store
        self._authority = effect_store.authority_store()
        self._ownership_store = ownership_store
        self._process_lock_path = process_lock_path
        self._owner_id = owner_id.strip()
        # I5 protection re-derivation (bootstrap wires the manage lane; None in a unit AppBoot).
        # Absent -> a restart with open positions fails closed to protective-only exactly as the
        # pre-I5 deferred path did (never asserting an un-re-derived baseline).
        self._protection_reconciler = protection_reconciler
        self._clock = clock
        self._authority_was_fresh = False

    async def acquire_singleton(self) -> AppLease:
        process_lease = ProcessLease.acquire(self._process_lock_path)
        try:
            owner_lease = self._ownership_store.acquire(
                _RUNTIME_OWNER_AGGREGATE,
                self._owner_id,
                self._clock(),
                _RUNTIME_OWNER_LEASE_TTL,
            )
        except BaseException:
            process_lease.release()
            raise
        return AppLease(
            process_lease=process_lease,
            ownership_store=self._ownership_store,
            owner_lease=owner_lease,
        )

    async def open_store(self) -> None:
        # Prove the durable store is usable (raises -> boot fails, reverse cleanup runs).
        self._effect_store.read_shadow_account()
        # Fresh vs restart: ONLY a genuinely uninitialized authority (no durable row) may
        # have its UNINITIALIZED kill cleared in reconcile. Marker identity is unsafe — the
        # fail-closed snapshot a corrupt/unreadable read() returns, AND a real kill tripped
        # before publish, both carry bracket_version == "unavailable", so a marker check would
        # misread a real durable kill as a first boot and clear it (정책3). Query row existence
        # directly; an unreadable/corrupt store is NOT fresh and stays killed (DEGRADED).
        try:
            self._authority_was_fresh = self._authority.is_uninitialized()
        except AuthorityStoreUnavailable:
            self._authority_was_fresh = False
        # I-4b obligation: publish the config bracket version so ``VenueBracket.usable`` can
        # match ``portfolio.bracket_version``. publish_versions creates the row (killed) if
        # absent and updates versions without clearing an existing kill on restart.
        self._authority.publish_versions(
            portfolio_version=_INITIAL_PORTFOLIO_VERSION,
            bracket_version=config_bracket_version(self._config),
            health_version=_boot_health_version(self._config),
        )

    async def close_store(self) -> None:
        # The store now keeps ONE pooled connection per thread (infra/sqlite_conn), so this is a
        # real close: it runs after the workers stopped (runtime._release_resources), and the
        # pool stays usable afterwards (a later read simply opens a fresh handle).
        self._effect_store.close()
        return None

    async def set_weapon_ids(self, weapon_ids: frozenset[str]) -> None:
        configured = frozenset(self._config.expected_strategy_ids)
        missing = configured.difference(weapon_ids)
        if missing:
            raise ValueError(
                "configured strategy ids are not in the discovered arsenal: "
                + ", ".join(sorted(missing))
            )

    async def reconcile(self) -> ReconcileReport:
        # Outbox hygiene, FIRST and unconditionally (before the clean-state early return below, which
        # would otherwise skip it on exactly the boots that have no open positions). Retires the
        # outbox rows of protective orders that already resolved (canceled/superseded or filled) —
        # nothing else ever moves them off READY, so they accumulated unboundedly (2026-07-21 live:
        # 314 rows against 4 genuinely-live stops). This is the same durable-truth reconcile family as
        # ``terminalize_unknown_orders`` and belongs here: STATE-ONLY on already-terminal projections
        # (no position/fill/reservation/equity write), idempotent, and scoped to PROTECT so it can
        # never strand a risk-increasing order's reservation. Fail-soft: a hygiene fault must never
        # block the boot that trades.
        try:
            swept = self._effect_store.terminalize_settled_orders()
            if swept:
                logger.info(
                    "boot reconcile: terminalized %d settled protective outbox rows", swept
                )
        except Exception:  # noqa: BLE001 — maintenance only, never a trading effect
            logger.warning("boot outbox settled-order sweep failed", exc_info=True)
        try:
            swept = self._effect_store.terminalize_orphaned_management_exits()
            if swept:
                logger.info(
                    "boot reconcile: terminalized %d position-absent REDUCE rows", swept
                )
        except Exception:  # noqa: BLE001 — state hygiene; claim/fill gates remain fail-closed
            logger.warning("boot orphan REDUCE sweep failed", exc_info=True)

        account = self._effect_store.read_shadow_account()
        # Config-shrink gate (CR-4 2차 검수 MAJOR-1): every open shadow position MUST be in
        # ``config.symbols``. A restart with a shrunken symbol set would otherwise boot "fine" and
        # then fail EVERY portfolio reduction — ``risk/portfolio_reducer._position_risks`` cannot
        # resolve the dropped symbol's correlation cluster (the cluster map is derived from
        # ``config.symbols``), so each kill tick raises until the supervisor gives that worker up,
        # a durable ``reducer:unavailable`` kill latches with no self-heal (its release needs a
        # successful reducer read), and the orphaned position sits unmanaged indefinitely (the
        # manage tick holds on its absent snapshot) while in-config lanes keep running half-alive.
        # Judged trade-off (REFUTE reviewed): refusing boot outright also stops the in-config
        # lanes until the operator fixes the config — accepted, because ``symbols`` has no runtime
        # injection path (a shrink is a deliberate source edit), the message names the exact
        # recovery, and the alternative is an indefinitely half-broken process whose latched kill
        # masks the misconfiguration (§3-O⑤ — a gap is solved loudly, not hidden).
        orphaned = sorted(
            {position.symbol.upper() for position in account.open_positions}
            - {symbol.upper() for symbol in self._config.symbols}
        )
        if orphaned:
            raise RuntimeError(
                "boot reconcile: open shadow positions reference symbols missing from "
                f"config.symbols: {', '.join(orphaned)} (configured: "
                f"{', '.join(self._config.symbols)}). A shrunken config cannot manage or even "
                "mark these positions — the portfolio reducer would fail every kill tick and "
                "leave them permanently unmanaged. Restore the missing symbols to the config "
                "(or flatten the positions under the previous config) and restart."
            )
        if not account.open_positions:
            # Clean durable state (no open positions): unchanged from the pre-I5 path (byte-identical
            # on a clean DB). On a genuine first boot clear the UNINITIALIZED kill so entries can arm
            # — a still-breaching metric condition (none on a clean seed account) would be re-tripped
            # by the very next kill tick (run_kill_producers order contract). A durable kill from a
            # prior run is NOT fresh, so it is never cleared here.
            if self._authority_was_fresh:
                self._authority.clear()
            return ReconcileReport.ready()

        # Open positions on a restart: run the full I5 reconcile (UNKNOWN-order terminalization +
        # per-position protection re-arm + snapshot coherence) so a genuinely-protected restart is no
        # longer forced to DEGRADED forever (the protective-only stall this slice fixes). The re-arm
        # reuses the manage tick's own path (no dualization); the durable kill is never touched here.
        # Scope: this is a BOOT-TIME judgment only. Runtime-during phase PROMOTION (e.g. a DEGRADED
        # runtime auto-promoting to RUNNING once its open positions all close, or protection is later
        # restored by the manage tick) is a SEPARATE concern out of this slice's scope — the phase is
        # decided once here at start (existing RuntimeController structure preserved).
        if self._protection_reconciler is None:
            # No reconciler wired (a unit AppBoot without the manage lane): fail closed to protective-
            # only, exactly as the pre-I5 deferred path did — never assert an un-re-derived baseline.
            logger.warning(
                "boot reconcile found %d open shadow positions but no protection reconciler; "
                "starting protective-only (fail-closed)",
                len(account.open_positions),
            )
            return ReconcileReport(
                unknown_order_count=0,
                protection_debt_quantity=0.0,
                baseline_ready=False,
                state_parity=False,
            )

        report = self._protection_reconciler.reconcile_boot_protection(self._clock())
        if report.ready_for_new_entries:
            if self._authority_was_fresh:
                # A fresh authority with open positions is practically unreachable (positions are
                # created only after the authority row exists), but if the reconcile proves full
                # protection the UNINITIALIZED marker is cleared exactly as on a clean first boot. A
                # non-fresh restart is NOT cleared: a prior clear authority stays clear (entries
                # resume), a real durable kill stays killed (정책3 — the kill/recovery tick owns it).
                self._authority.clear()
        else:
            logger.warning(
                "boot reconcile: %d open shadow positions not fully protected after re-arm; "
                "starting protective-only (debt=%.8f unknown=%d parity=%s)",
                len(account.open_positions),
                report.protection_debt_quantity,
                report.unknown_order_count,
                report.state_parity,
            )
        return report

    async def publish_health(self, phase: RuntimePhase) -> None:
        logger.info("runtime phase -> %s", phase.value)


__all__ = ["AppBoot", "AppLease"]
