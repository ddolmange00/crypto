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
from types import SimpleNamespace

import pytest

from auto_trade.app.boot import AppBoot
from auto_trade.app.venue_bracket import config_bracket_version
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.kill import AuthorityVersionStore
from auto_trade.storage.ownership import SqliteOwnershipStore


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


def test_shrunken_symbol_config_with_open_positions_fails_boot_loudly(tmp_path) -> None:
    # ④ Config-shrink gate (CR-4 MAJOR-1): an open shadow position whose symbol was dropped from
    # ``config.symbols`` must fail the boot LOUDLY. Without the gate the boot succeeds and the
    # portfolio reducer then fails EVERY kill tick (its cluster map is derived from config.symbols)
    # — a durable kill latches while the position sits permanently unmanaged, silently.
    config = _config()  # BTCUSDT, ETHUSDT
    boot, effect_store = _boot(tmp_path, config)
    effect_store.read_shadow_account = lambda: SimpleNamespace(
        open_positions=(SimpleNamespace(symbol="SOLUSDT"),)
    )

    with pytest.raises(RuntimeError, match="SOLUSDT"):
        _open_and_reconcile(boot)


def test_open_position_within_config_symbols_passes_the_shrink_gate(tmp_path) -> None:
    # ④b The gate only fires on genuinely orphaned symbols: a position covered by config.symbols
    # falls through to the normal open-position path (no reconciler wired here -> fail-closed
    # protective-only report, exactly the pre-gate behavior).
    config = _config()
    boot, effect_store = _boot(tmp_path, config)
    effect_store.read_shadow_account = lambda: SimpleNamespace(
        open_positions=(SimpleNamespace(symbol="BTCUSDT"),)
    )

    report = _open_and_reconcile(boot)

    assert report.ready_for_new_entries is False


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
