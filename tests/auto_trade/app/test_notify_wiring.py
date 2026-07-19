"""Wiring/spy test: build_runtime attaches the notifier at the three observation seams.

Drives the REAL wired runtime (``build_runtime(..., notifier=spy)``) so a real entry fill and a
real protective-close fill flow through the effect store's post-commit seam into the notifier,
and asserts the worker-death + kill seams are wired too. Reuses the deterministic end-to-end
fixtures from ``test_shadow_e2e_smoke`` (fake public-GET transport, one firing weapon). No real
network, no live data — every fill is a public-book shadow simulation.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID, build_runtime
from auto_trade.app.entry_service import _client_order_id
from auto_trade.app.types import TickContext
from auto_trade.execute.models import OrderAction, OrderKind
from auto_trade.execute.shadow import PublicTrade, simulate_protective_triggers
from auto_trade.strategy.models import Side

from tests.auto_trade.app.test_bootstrap_runtime import FakeRuntimeTransport
from tests.auto_trade.app.test_shadow_e2e_smoke import (
    _bracket_close,
    _boot_authority,
    _config,
    _pinned_scan,
    _walk_leg_to_intent,
    firing_assembly,
)
from tests.auto_trade.scan_fixtures import BASE


class SpyNotifier:
    """Records every observation seam call (duck-types the TelegramNotifier interface)."""

    def __init__(self) -> None:
        self.fills = []
        self.kill_snapshots = []
        self.worker_deaths = []

    def on_fill(self, fill) -> None:
        self.fills.append(fill)

    def observe_kill_state(self, snapshot) -> None:
        self.kill_snapshots.append(snapshot)

    def notify_worker_death(self, worker_name) -> None:
        self.worker_deaths.append(worker_name)


def _drive_entry(tmp_path, spy):
    """Real runtime with the spy notifier; walk scan->watch->entry to open one position."""
    config = _config()
    transport = FakeRuntimeTransport()
    assembled = build_runtime(config, base_path=tmp_path, transport=transport, notifier=spy)
    weapons = firing_assembly()
    scan = _pinned_scan(assembled, weapons, config)

    async def exercise():
        await _boot_authority(assembled)
        await scan.run_scan(
            TickContext(tick_id="notify-scan", started_monotonic=1.0, deadline_monotonic=1e9)
        )

    asyncio.run(exercise())
    snapshots = assembled.snapshot_registry.latest()
    intents = _walk_leg_to_intent(assembled, weapons, snapshots)
    assert len(intents) == 1
    intent = intents[0]
    entry_report = assembled.ticks._entry_pipeline.run_once(BASE)
    assert entry_report.filled == 1
    return assembled, intent


def test_notifier_wired_into_all_three_seams(tmp_path) -> None:
    spy = SpyNotifier()
    assembled, _ = _drive_entry(tmp_path, spy)
    # Effect-store fill observer is the spy's on_fill; ticks + workers hold the same spy.
    assert assembled.effect_store._fill_observer.__self__ is spy
    assert assembled.ticks._notifier is spy
    assert assembled.workers._notifier is spy


def test_entry_fill_reaches_notifier(tmp_path) -> None:
    spy = SpyNotifier()
    _drive_entry(tmp_path, spy)
    entry_fills = [fill for fill in spy.fills if not fill.is_close]
    assert len(entry_fills) == 1
    fill = entry_fills[0]
    assert fill.symbol == "BTCUSDT"
    assert fill.position_side is Side.LONG
    assert fill.action is OrderAction.ENTRY
    assert fill.quantity > 0
    assert fill.price > 0
    assert fill.net_r is None  # an open has no realized R


def test_protective_close_fill_reaches_notifier_with_net_r(tmp_path) -> None:
    spy = SpyNotifier()
    assembled, intent = _drive_entry(tmp_path, spy)

    client_order_id = _client_order_id(intent)
    entry_projection = assembled.effect_store.read_projection(client_order_id)
    filled_qty = entry_projection.cumulative_filled_quantity
    orders, projections, position = _bracket_close(assembled, intent, entry_projection)
    close_events = simulate_protective_triggers(
        orders,
        PublicTrade(
            intent.symbol,
            "notify-stop-trade",
            intent.invalidation.boundary,
            filled_qty,
            BASE + timedelta(seconds=2),
            2,
        ),
        projections=projections,
        position=position,
    )
    lease = assembled.ownership_store.acquire(
        "effect-outbox",
        _ENTRY_LEASE_OWNER_ID,
        BASE + timedelta(seconds=2),
        timedelta(minutes=10),
    )
    assembled.effect_store.record_execution_batch(close_events, lease)

    close_fills = [fill for fill in spy.fills if fill.is_close]
    assert len(close_fills) == 1
    close = close_fills[0]
    assert close.symbol == "BTCUSDT"
    assert close.action is OrderAction.PROTECT
    assert close.order_kind is OrderKind.STOP_MARKET  # the SL leg fired
    assert close.is_full_close is True
    assert close.net_r is not None and close.net_r < 0  # a stop-out is a full-R loss


def test_kill_tick_invokes_kill_observer(tmp_path) -> None:
    spy = SpyNotifier()
    assembled, _ = _drive_entry(tmp_path, spy)
    # A real kill tick must hand its post-op authority snapshot to the notifier. Either the
    # normal path (run_kill_producers result) or the reducer-unavailable except-branch (which
    # observes the trip before re-raising) reaches _observe_kill — both prove the seam is wired.
    try:
        assembled.ticks._run_kill_sync(BASE + timedelta(seconds=5))
    except Exception:
        pass
    assert len(spy.kill_snapshots) >= 1


def test_worker_death_reaches_notifier(tmp_path) -> None:
    spy = SpyNotifier()
    config = _config()
    assembled = build_runtime(
        config, base_path=tmp_path, transport=FakeRuntimeTransport(), notifier=spy
    )
    asyncio.run(assembled.workers._on_critical_failure("manage"))
    assert spy.worker_deaths == ["manage"]
