"""I-5 X10 crash / fault-injection at the INTEGRATION level (07 plan §X10).

These exercise crash + restart convergence and transport faults ACROSS several components at
once, using the REAL ``build_runtime`` wiring plus a restart (a fresh runtime on the SAME
durable SQLite DB). They are deliberately distinct from the UNIT crash tests in
``tests/auto_trade/app/test_entry_execution.py`` (which drive one hand-built pipeline method on
one store instance): here every scenario spans scan/watch/entry/ledger/authority AND a real
process restart, verifying the durable seams converge after a mid-chain crash.

Scenarios (07 plan §X10):
  ① crash during/after scan          -> durable scenario survives; a restarted runtime resumes.
  ② crash right after the watch CAS   -> the leg-CAS + intent-outbox landed atomically and the
                                         restarted entry lane consumes the intent exactly once.
  ③ crash right after the entry fill  -> filled-but-unprotected survives; the restarted entry
                                         lane resumes and re-arms protection (debt -> 0).
  ④ kill-trip combinations (before / during / after the fill).
  ⑤ store-file corruption             -> boot fails CLOSED (never re-derives a clean baseline);
                                         a durable kill is preserved across a clean restart.
  ⑥ transport fault (429 chain / non-200) -> scan is resilient (no crash), the market-health
                                         signal degrades (fail-closed), and a one-shot 429 retries.

Safety: no real venue, no signing. Every wire call is an allowlisted public GET; every fill is
a public-book shadow simulation.
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.entry_service import _client_order_id
from auto_trade.entry.lifecycle import LegState
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.market_data.health import DataHealthState
from auto_trade.market_data.sources.base import CooldownRetryPolicy
from auto_trade.market_data.sources.binance_rest import PREMIUM_INDEX_PATH
from auto_trade.app.loops.scan_loop import ScanPipeline
from auto_trade.app.types import TickContext

from tests.auto_trade.app.test_bootstrap_runtime import FakeRuntimeTransport
from tests.auto_trade.app.test_shadow_e2e_smoke import (
    _boot,
    _boot_authority,
    _build,
    _config,
    _run_pinned_scan,
    _walk_leg_to_intent,
)
from tests.auto_trade.scan_fixtures import BASE, clock


# ── crash-injecting stores (integration-level; injected into the real fee co-injection) ──


class _CrashOnFirstProtection(SqliteEffectStore):
    """Commit the entry fill, then crash on the FIRST protective placement."""

    def __init__(self, path, **kwargs) -> None:
        super().__init__(path, **kwargs)
        self._protection_calls = 0

    def prepare_management(self, order):
        self._protection_calls += 1
        if self._protection_calls == 1:
            raise RuntimeError("injected crash before protection commit")
        return super().prepare_management(order)


class _KillDuringFill(SqliteEffectStore):
    """Trip the durable kill in the claim->fill window (kill TOCTOU) — the fill must fail closed."""

    def __init__(self, path, **kwargs) -> None:
        super().__init__(path, **kwargs)
        self._raced = False

    def record_execution(self, event, lease, **kwargs):
        if not self._raced and event.status in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            self._raced = True
            self.authority_store().trip("kill during claim->fill race")
        return super().record_execution(event, lease, **kwargs)


# ── helpers ──


def _republish(assembled, snapshot) -> None:
    """Re-supply the coherent mark to a restarted runtime's (in-memory) snapshot registry."""
    assembled.snapshot_registry.publish(snapshot)


def _scan_snapshot(assembled) -> object:
    return assembled.snapshot_registry.latest()["BTCUSDT"]


def _lease(assembled):
    return assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, BASE + timedelta(seconds=2), timedelta(minutes=10)
    )


# ─────────────────────────── ① scan crash -> restart ───────────────────────────


def test_x10_scan_crash_then_restart_resumes_the_chain(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    config = _config()

    # Runtime A: boot + scan store the scenario durably, then "crash" (discard A).
    a, weapons_a, _ = _build(tmp_path, transport=transport)
    _boot(a)
    scan_report = _run_pinned_scan(a, weapons_a, config, tick_id="x10-scan-A")
    assert scan_report.total_stored == 1
    stored_a = a.scenario_store.active_scenarios(BASE)
    assert len(stored_a) == 1
    surviving_id = stored_a[0].candidate.scenario_id
    snapshot = _scan_snapshot(a)

    # Runtime B on the SAME durable DB: the scenario survived the crash intact.
    b, weapons_b, _ = _build(tmp_path, transport=transport)
    stored_b = b.scenario_store.active_scenarios(BASE)
    assert [item.candidate.scenario_id for item in stored_b] == [surviving_id]
    # The durable effect store still opens clean (no half-written corruption from A).
    assert b.effect_store.read_shadow_account().open_positions == ()

    # B boots and drives the REST of the chain (watch -> entry) to a real position.
    _boot(b)
    _republish(b, snapshot)
    intents = _walk_leg_to_intent(b, weapons_b, {"BTCUSDT": snapshot})
    assert len(intents) == 1
    report = b.ticks._entry_pipeline.run_once(BASE)
    assert report.filled == 1
    assert len(b.effect_store.read_shadow_account().open_positions) == 1


# ─────────────────────── ② watch-CAS crash -> intent outbox atomic ───────────────────────


def test_x10_watch_crash_intent_outbox_is_atomic_and_consumed_once(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    config = _config()

    # Runtime A: scan + walk the leg to INTENT_EMITTED (CAS + outbox write in one txn), crash.
    a, weapons_a, _ = _build(tmp_path, transport=transport)
    _boot(a)
    _run_pinned_scan(a, weapons_a, config, tick_id="x10-scan-A")
    snapshot = _scan_snapshot(a)
    intents = _walk_leg_to_intent(a, weapons_a, {"BTCUSDT": snapshot})
    assert len(intents) == 1
    intent = intents[0]
    assert a.scenario_store.read_ready_intents()  # durable outbox has it

    # Runtime B on the SAME DB: the leg CAS AND the intent outbox landed atomically (both
    # present) and survived the crash.
    b, weapons_b, _ = _build(tmp_path, transport=transport)
    ready = b.scenario_store.read_ready_intents()
    assert [item.intent_id for item in ready] == [intent.intent_id]
    leg = b.scenario_store.read_leg(intent.scenario_id, intent.leg_id)
    assert leg.runtime.state is LegState.INTENT_EMITTED

    # B's entry lane consumes the durable intent EXACTLY ONCE.
    _boot(b)
    _republish(b, snapshot)
    first = b.ticks._entry_pipeline.run_once(BASE)
    assert first.filled == 1 and first.consumed == 1
    second = b.ticks._entry_pipeline.run_once(BASE)
    assert second.ready == 0 and second.filled == 0
    assert len(b.effect_store.read_shadow_account().open_positions) == 1


# ─────────────────────── ③ fill crash -> protection resume ───────────────────────


def test_x10_fill_crash_then_restart_resumes_protection(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    config = _config()

    # Runtime A with a store that crashes on the FIRST protective placement: the entry fills
    # durably but protection crashes, leaving a filled-but-UNPROTECTED position.
    a, weapons_a, _ = _build(
        tmp_path, transport=transport, effect_store_cls=_CrashOnFirstProtection
    )
    _boot(a)
    _run_pinned_scan(a, weapons_a, config, tick_id="x10-scan-A")
    snapshot = _scan_snapshot(a)
    intents = _walk_leg_to_intent(a, weapons_a, {"BTCUSDT": snapshot})
    intent = intents[0]
    report = a.ticks._entry_pipeline.run_once(BASE)
    # The fill committed but protection crashed: the intent is NOT consumed (retried).
    assert report.filled == 0
    assert len(report.intent_errors) == 1
    client_order_id = _client_order_id(intent)
    crashed = a.effect_store.read_projection(client_order_id)
    assert crashed.status is ExecutionStatus.FILLED
    assert crashed.protection_debt_quantity > 0  # unprotected

    # Runtime B with a NORMAL store on the same DB: the filled-but-unprotected state survived.
    b, weapons_b, _ = _build(tmp_path, transport=transport)
    resumed_before = b.effect_store.read_projection(client_order_id)
    assert resumed_before.protection_debt_quantity > 0
    assert b.scenario_store.read_ready_intents()  # intent still awaiting the order lane

    # B's next entry tick RESUMES: it re-arms protection (idempotent digest-keyed resume).
    _boot(b)
    _republish(b, snapshot)
    resume = b.ticks._entry_pipeline.run_once(BASE)
    assert resume.filled == 1
    resumed = b.effect_store.read_projection(client_order_id)
    assert resumed.protection_debt_quantity == 0
    assert resumed.protected_quantity == pytest.approx(resumed.cumulative_filled_quantity)


# ─────────────────────── ④ kill-trip combinations (before / during / after) ───────────────────────


def test_x10_kill_before_fill_denies_entry_no_position(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    config = _config()
    a, weapons, _ = _build(tmp_path, transport=transport)
    _boot(a)
    _run_pinned_scan(a, weapons, config, tick_id="x10-kill-before")
    snapshot = _scan_snapshot(a)
    intents = _walk_leg_to_intent(a, weapons, {"BTCUSDT": snapshot})
    assert len(intents) == 1

    # Trip the durable kill BEFORE the entry tick — the entry lane's durable authority re-read
    # (risk gate + claim) must deny it; no shadow position is opened.
    a.authority_store.trip("daily_loss breach before entry")
    report = a.ticks._entry_pipeline.run_once(BASE)
    assert report.filled == 0
    assert report.risk_denied + report.claim_denied == 1
    assert a.effect_store.read_shadow_account().open_positions == ()
    assert a.scenario_store.read_ready_intents() == ()  # consumed (deny is terminal)


def test_x10_kill_during_fill_fails_closed_no_position(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    config = _config()
    # Integration TOCTOU: the kill trips in the claim->fill window (real runtime wiring). The
    # record_execution epoch guard must roll the fill back — no position, reservation released,
    # intent consumed as a claim-deny.
    a, weapons, _ = _build(
        tmp_path, transport=transport, effect_store_cls=_KillDuringFill
    )
    _boot(a)
    _run_pinned_scan(a, weapons, config, tick_id="x10-kill-during")
    snapshot = _scan_snapshot(a)
    intents = _walk_leg_to_intent(a, weapons, {"BTCUSDT": snapshot})
    assert len(intents) == 1

    report = a.ticks._entry_pipeline.run_once(BASE)
    assert report.filled == 0
    assert report.claim_denied == 1
    account = a.effect_store.read_shadow_account()
    assert account.open_positions == ()
    assert a.authority_store.read().kill_entries is True
    assert a.scenario_store.read_ready_intents() == ()


def test_x10_kill_after_fill_leaves_position_and_protection_intact(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    config = _config()
    a, weapons, _ = _build(tmp_path, transport=transport)
    _boot(a)
    _run_pinned_scan(a, weapons, config, tick_id="x10-kill-after")
    snapshot = _scan_snapshot(a)
    intents = _walk_leg_to_intent(a, weapons, {"BTCUSDT": snapshot})
    intent = intents[0]
    assert a.ticks._entry_pipeline.run_once(BASE).filled == 1
    client_order_id = _client_order_id(intent)
    before = a.effect_store.read_projection(client_order_id)
    assert before.protection_debt_quantity == 0  # protected

    # Trip the kill AFTER the position is open+protected: a forward-only entry gate must NOT
    # retroactively disturb the open position or drop its protective stop.
    a.authority_store.trip("daily_loss breach after entry")
    account = a.effect_store.read_shadow_account()
    assert len(account.open_positions) == 1
    after = a.effect_store.read_projection(client_order_id)
    assert after.protection_debt_quantity == 0
    assert after.protected_quantity == before.protected_quantity
    # The reducer surfaces BOTH the tripped kill and the still-open protected position.
    reduction = a.portfolio_store.current_reduction(BASE)
    assert reduction.snapshot.kill_entries is True
    assert reduction.snapshot.positions


# ─────────────────────── ⑤ store corruption -> boot fail-closed / durable kill preserved ───────────────────────


def test_x10_durable_kill_is_preserved_across_a_clean_restart(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    a, _, _ = _build(tmp_path, transport=transport)
    _boot(a)  # fresh boot clears the UNINITIALIZED kill
    assert a.authority_store.read().kill_entries is False
    a.authority_store.trip("real durable breach")

    # Restart on the same DB: a durable kill from a prior run is NOT a fresh boot, so reconcile
    # must PRESERVE it (never re-derive a clean baseline and clear a real breach).
    b, _, _ = _build(tmp_path, transport=transport)
    asyncio.run(_boot_authority(b))
    assert b.authority_store.read().kill_entries is True


def test_x10_corrupt_store_boot_fails_closed(tmp_path) -> None:
    transport = FakeRuntimeTransport()
    a, _, _ = _build(tmp_path, transport=transport)
    _boot(a)
    a.authority_store.trip("real durable breach before corruption")

    # Corrupt the durable DB file: an unreadable store must NOT be treated as a fresh boot
    # (which would clear the kill and arm entries). The runtime fails CLOSED — it cannot even
    # open the durable store (raises), so it never reaches a state where it could arm entries.
    main_db = tmp_path / "runtime.sqlite3"
    # Simulate corruption AFTER the old process has exited.  Overwriting Runtime A's live path
    # is not that scenario: on Windows a still-open WAL handle may checkpoint after the write
    # and legitimately restore the main DB, making this test depend on GC timing.  Checkpoint
    # the durable truth, copy it to a handle-isolated restart path, then corrupt that copy.
    connection = sqlite3.connect(main_db)
    try:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        connection.close()
    restart_dir = tmp_path / "corrupt-restart"
    restart_dir.mkdir()
    restart_db = restart_dir / "runtime.sqlite3"
    restart_db.write_bytes(main_db.read_bytes())
    restart_db.write_bytes(b"not a sqlite database at all -- corrupt bytes" * 64)

    with pytest.raises(sqlite3.DatabaseError):
        b, _, _ = _build(restart_dir, transport=transport)
        asyncio.run(_boot_authority(b))


# ─────────────────────── ⑥ transport fault -> fail-closed + retry ───────────────────────


def _fault_scan(assembled, weapons, config, *, retry_attempts):
    sleeps: list[float] = []

    async def _record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    scan = ScanPipeline(
        source=assembled.source,
        assembly=weapons,
        config=config,
        clock=clock,
        monotonic=lambda: 0.0,
        retry_policy=CooldownRetryPolicy(
            base_seconds=0.001, cap_seconds=0.001, max_attempts=retry_attempts
        ),
        sleep=_record_sleep,
        scenario_store=assembled.scenario_store,
        snapshot_registry=assembled.snapshot_registry,
    )
    report = asyncio.run(
        scan.run_scan(
            TickContext(tick_id="x10-fault", started_monotonic=1.0, deadline_monotonic=1e9)
        )
    )
    return report, sleeps


def test_x10_transport_cooldown_chain_degrades_health_and_keeps_kill_closed(tmp_path) -> None:
    transport = FakeRuntimeTransport(cooldown_paths=frozenset({PREMIUM_INDEX_PATH}))
    config = _config()
    a, weapons, _ = _build(tmp_path, transport=transport)
    _boot(a)
    a.authority_store.trip("prior breach")  # kill already tripped

    # A persistent 429 chain: the scan tick does NOT raise (per-symbol isolation) and records a
    # cooldown-exhausted outcome after consuming its bounded retries.
    report, sleeps = _fault_scan(a, weapons, config, retry_attempts=2)
    outcome = report.outcomes[0]
    assert outcome.error is not None and outcome.error.startswith("cooldown_exhausted:http_429")
    assert len(sleeps) == 1  # one retry consumed before exhaustion

    # The runtime folds that fault into a degraded market-data signal (fail-closed).
    a.ticks._observe_scan(report)
    assert a.ticks._market_health is not DataHealthState.HEALTHY

    # With degraded health the kill tick cannot RECOVER a tripped kill (no clean re-arm).
    a.ticks._run_kill_sync(datetime.now(timezone.utc))
    assert a.authority_store.read().kill_entries is True


def test_x10_transport_cooldown_recovers_on_retry(tmp_path) -> None:
    config = _config()

    class _CooldownOnce(FakeRuntimeTransport):
        """429 the premium path on the FIRST hit, then serve it normally (200)."""

        def __init__(self, **kwargs) -> None:
            super().__init__(**kwargs)
            self._fired = False

        def fetch(self, request):
            from urllib.parse import urlsplit

            if urlsplit(request.url).path == PREMIUM_INDEX_PATH and not self._fired:
                self._fired = True
                self.requests.append(request)
                from auto_trade.market_data.sources.base import TransportResponse
                from tests.auto_trade.scan_fixtures import RECEIVED_MONOTONIC

                return TransportResponse(429, "", (), BASE, RECEIVED_MONOTONIC)
            return super().fetch(request)

    transport = _CooldownOnce()
    a, weapons, _ = _build(tmp_path, transport=transport)
    _boot(a)

    report, sleeps = _fault_scan(a, weapons, config, retry_attempts=3)
    outcome = report.outcomes[0]
    # The one-shot 429 is retried and the symbol then scans cleanly (no residual error).
    assert outcome.error is None
    assert len(sleeps) == 1
    assert outcome.materialized == 1
    assert all(request.method == "GET" for request in transport.requests)
