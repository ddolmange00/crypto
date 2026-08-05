"""AppBoot fresh-vs-restart authority handling (grok S0 remediation).

The boot reconcile may clear the UNINITIALIZED kill ONLY on a genuine first boot (no
durable authority row). It must NEVER clear a real durable kill it merely could not read
(정책3): a corrupt/unreadable read returns the fail-closed marker whose bracket_version is
``unavailable`` — the SAME value a kill tripped before the bracket publish carries — so the
old marker-identity fresh check misread both as a first boot and cleared a real kill. The
fix queries row existence directly (``AuthorityVersionStore.is_uninitialized``).
"""

from __future__ import annotations

import asyncio

from auto_trade.app.boot import AppBoot
from auto_trade.app.venue_bracket import config_bracket_version
from auto_trade.infra.config import RuntimeConfig, RuntimeMode
from auto_trade.infra.effect_store import SqliteEffectStore
from auto_trade.infra.kill import AuthorityVersionStore
from auto_trade.infra.ownership import SqliteOwnershipStore


def _config() -> RuntimeConfig:
    return RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT", "ETHUSDT"))


def _boot(tmp_path, config: RuntimeConfig):
    db_path = tmp_path / "runtime.sqlite3"
    effect_store = SqliteEffectStore(db_path)
    ownership_store = SqliteOwnershipStore(db_path)
    boot = AppBoot(
        config=config,
        effect_store=effect_store,
        ownership_store=ownership_store,
        process_lock_path=str(tmp_path / "runtime.lock"),
        owner_id="runtime-owner",
    )
    return boot, effect_store


def _open_and_reconcile(boot):
    async def _run():
        await boot.open_store()
        return await boot.reconcile()

    return asyncio.run(_run())


def test_fresh_first_boot_clears_uninitialized_kill(tmp_path) -> None:
    # ① Genuine first boot: no durable authority row exists, so the UNINITIALIZED kill the
    # publish seeds is cleared on a clean account and entries can arm.
    config = _config()
    boot, effect_store = _boot(tmp_path, config)
    orphan_sweeps = []
    real_sweep = effect_store.terminalize_orphaned_management_exits

    def _tracked_sweep():
        orphan_sweeps.append(True)
        return real_sweep()

    effect_store.terminalize_orphaned_management_exits = _tracked_sweep

    report = _open_and_reconcile(boot)

    assert report.baseline_ready is True
    assert effect_store.authority_store().read().kill_entries is False
    assert orphan_sweeps == [True]


def test_durable_trip_survives_a_clean_restart(tmp_path) -> None:
    # ② A real durable kill from a prior run (published bracket, real reason) is preserved
    # across a clean restart — reconcile never clears it (the kill/recovery tick owns release).
    config = _config()
    boot, effect_store = _boot(tmp_path, config)
    authority = effect_store.authority_store()
    authority.publish_versions(
        portfolio_version=0,
        bracket_version=config_bracket_version(config),
        health_version="boot-health",
    )
    authority.trip("daily_loss:2026-07-18")

    _open_and_reconcile(boot)

    state = effect_store.authority_store().read()
    assert state.kill_entries is True
    assert state.kill_reason == "daily_loss:2026-07-18"


def test_kill_tripped_before_publish_is_not_mistaken_for_a_fresh_boot(tmp_path) -> None:
    # ③a The marker collision: a kill tripped before the bracket publish leaves a REAL kill
    # row whose bracket_version is still the ``unavailable`` placeholder — byte-identical to
    # the fail-closed marker's bracket_version. The old marker-identity check misread this as
    # a first boot and cleared the kill; row-existence detection preserves it.
    config = _config()
    boot, effect_store = _boot(tmp_path, config)
    authority = effect_store.authority_store()
    authority.trip("drawdown:limit")  # no publish first -> bracket_version == "unavailable"
    assert authority.read().bracket_version == "unavailable"

    _open_and_reconcile(boot)

    state = effect_store.authority_store().read()
    assert state.kill_entries is True
    assert state.kill_reason == "drawdown:limit"


def test_fail_closed_read_does_not_clear_a_real_kill(tmp_path) -> None:
    # ③b Literal grok case: a real durable kill exists, but read() returns the fail-closed
    # marker (a corrupt/unreadable read). Boot must NOT infer a fresh init from that marker
    # and clear the kill — the fresh decision is driven off direct row existence, not read().
    config = _config()
    boot, effect_store = _boot(tmp_path, config)
    authority = effect_store.authority_store()
    authority.publish_versions(
        portfolio_version=0,
        bracket_version=config_bracket_version(config),
        health_version="boot-health",
    )
    authority.trip("drawdown:limit")

    fail_closed = AuthorityVersionStore.fail_closed_snapshot()
    # The old check compared read().bracket_version to the marker -> would report fresh.
    boot._authority.read = lambda: fail_closed
    assert fail_closed.bracket_version == "unavailable"

    _open_and_reconcile(boot)

    state = effect_store.authority_store().read()
    assert state.kill_entries is True
    assert state.kill_reason == "drawdown:limit"
