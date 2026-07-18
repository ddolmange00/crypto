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
  * ``set_weapon_ids``     — enforces ``config.strategy_ids ⊆ arsenal ids`` (a configured
    strategy absent from the discovered arsenal fails boot). This is the 00<->infra boundary
    check the composition id-set feeds (plan Task 4.6); the full infra startup step-2
    coordinator is deferred.
  * ``reconcile``          — a minimal clean-DB verification (the full I5 10-step order/position
    reconcile is deferred, see below). On a clean durable state (no open shadow positions) it
    clears an UNINITIALIZED kill on a *fresh* authority so a first clean boot can arm entries,
    and returns ``ReconcileReport.ready()``. Any open position leaves the kill untouched and
    returns a not-ready report so the runtime starts DEGRADED (protective-only) until the real
    reconcile slice lands. A durable kill from a prior run (a real breach reason, not the
    fresh-init marker) is always preserved — the kill/recovery tick owns its release.

Safety: this module never places an order, never signs, and only ever TRIPS/CLEARS the kill
authority through its own atomic store operations (never bypassing it).

I5 deferral: the full boot reconcile (UNKNOWN-order terminalization, broker-snapshot
freshness/sequence checks, per-position protection re-arm before allowing new risk) is the
10-infra I5 slice. This concrete verifies only that the durable store opens clean; it fails
CLOSED (DEGRADED) on any non-clean durable state rather than asserting a baseline it has not
actually re-derived.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

from auto_trade.app.ports import ReconcileReport
from auto_trade.app.types import RuntimePhase
from auto_trade.app.venue_bracket import config_bracket_version
from auto_trade.infra.config import RuntimeConfig
from auto_trade.infra.effect_store import SqliteEffectStore
from auto_trade.infra.kill import AuthorityStoreUnavailable
from auto_trade.infra.ownership import OwnerLease, SqliteOwnershipStore
from auto_trade.infra.process_lock import ProcessLease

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
        # SqliteEffectStore opens a fresh connection per call (no long-lived handle to close);
        # closing is a no-op marker the controller sequences into cleanup.
        return None

    async def set_weapon_ids(self, weapon_ids: frozenset[str]) -> None:
        configured = frozenset(self._config.strategy_ids)
        missing = configured.difference(weapon_ids)
        if missing:
            raise ValueError(
                "configured strategy ids are not in the discovered arsenal: "
                + ", ".join(sorted(missing))
            )

    async def reconcile(self) -> ReconcileReport:
        account = self._effect_store.read_shadow_account()
        if account.open_positions:
            # Non-clean durable state: the full I5 reconcile is deferred, so fail closed to
            # a not-ready report (runtime -> DEGRADED, protective-only) rather than assert a
            # baseline this minimal check never re-derived. The durable kill is left as-is.
            logger.warning(
                "boot reconcile found %d open shadow positions; starting protective-only "
                "(full reconcile is the deferred I5 slice)",
                len(account.open_positions),
            )
            return ReconcileReport(
                unknown_order_count=0,
                protection_debt_quantity=0.0,
                baseline_ready=False,
                state_parity=False,
            )
        if self._authority_was_fresh:
            # First clean boot: clear the UNINITIALIZED kill so entries can arm. A still-
            # breaching metric condition (there is none on a clean seed account) would be
            # re-tripped by the very next kill tick (run_kill_producers order contract). A
            # durable kill from a prior run is NOT fresh, so it is never cleared here.
            self._authority.clear()
        return ReconcileReport.ready()

    async def publish_health(self, phase: RuntimePhase) -> None:
        logger.info("runtime phase -> %s", phase.value)


__all__ = ["AppBoot", "AppLease"]
