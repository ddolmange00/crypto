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
from auto_trade.execution.models import OrderAction, OrderKind
from auto_trade.execution.shadow import PublicTrade, simulate_protective_triggers
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.strategies.models import Side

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
        self.startups = []
        self.feed_gaps = []

    def on_fill(self, fill) -> None:
        self.fills.append(fill)

    def notify_feed_gap(self, *, active, detail="") -> None:
        # Mirror the real notifier's edge-idempotence so the wiring test reads clean edges.
        if self.feed_gaps and self.feed_gaps[-1] == active:
            return
        self.feed_gaps.append(active)

    def observe_kill_state(self, snapshot) -> None:
        self.kill_snapshots.append(snapshot)

    def notify_worker_death(self, worker_name) -> None:
        self.worker_deaths.append(worker_name)

    def notify_startup(self, **kwargs) -> None:
        self.startups.append(kwargs)


def _drive_entry(tmp_path, spy):
    """Real runtime with the spy notifier; walk scan->watch->entry to open one position."""
    config = _config()
    transport = FakeRuntimeTransport()
    # Same pinned timeline the e2e fixtures use (``test_shadow_e2e_smoke._build``): the ticks
    # below are driven at the historical BASE, and the entry decision clamps its decision clock
    # up to the runtime's own clock — a wall-clock runtime would evaluate a BASE-aged intent as
    # ``intent_stale``/``portfolio_snapshot_stale`` and deny it.
    assembled = build_runtime(config, base_path=tmp_path, transport=transport, notifier=spy,
                              clock=VirtualClock(BASE))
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
    # Decision-context enrichment comes from the DURABLE order facts committed with this fill —
    # these are what let 대표님 judge the position from the phone without opening the dashboard.
    assert fill.leverage is not None and fill.leverage > 0
    assert fill.initial_risk_cash is not None and fill.initial_risk_cash > 0
    assert fill.stop_price is not None and fill.stop_price > 0
    # A LONG's stop sits BELOW its fill (a stop above would be a sign/geometry bug, not decoration).
    assert fill.stop_price < fill.price
    # An open realizes nothing, so the close-only fields stay unset (never back-filled with junk).
    assert fill.average_entry_price is None
    assert fill.opened_at is None
    assert fill.daily_realized_pnl is None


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
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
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
    # Close-side enrichment: the pre-fill average entry, the position's first-fill instant (hold
    # time), and the running KST-day realized total — all read from durable facts, none invented.
    assert close.average_entry_price is not None and close.average_entry_price > 0
    assert close.opened_at is not None
    assert close.opened_at <= close.observed_at  # a position cannot close before it opened
    assert close.daily_realized_pnl is not None


def test_startup_alert_fires_at_composition(tmp_path) -> None:
    # Lifecycle alert #5: composing the runtime announces mode/symbols/strategy count/kill state,
    # so 대표님이 폰으로 봇이 떴는지 확인할 수 있다.
    spy = SpyNotifier()
    config = _config()
    build_runtime(config, base_path=tmp_path, transport=FakeRuntimeTransport(), notifier=spy)
    assert len(spy.startups) == 1
    startup = spy.startups[0]
    assert startup["mode"] == config.mode.value
    assert tuple(startup["symbols"]) == config.symbols
    assert startup["strategy_count"] > 0
    assert startup["kill_snapshot"] is not None  # the durable authority was readable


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


class _FakeScanReport:
    """Minimal ScanReport duck for ``_observe_scan`` (feed-gap edge detection)."""

    def __init__(self, *, scanned: int, failed: int) -> None:
        self.symbols_scanned = scanned
        self.failed_symbols = failed
        self.deadline_skipped = ()
        self.outcomes = ()  # no cooldown, no per-symbol data_health needed for this path


def test_feed_gap_alert_wired_through_observe_scan_debounced(tmp_path) -> None:
    """A whole-universe scan outage sustained past the debounce fires ONE feed-down alert; a
    recovered scan fires ONE feed-back alert. A single bad tick does NOT alert (대표님 visibility
    without the per-tick spam)."""
    spy = SpyNotifier()
    config = _config()
    assembled = build_runtime(
        config, base_path=tmp_path, transport=FakeRuntimeTransport(), notifier=spy
    )
    ticks = assembled.ticks

    # One bad tick -> below the debounce -> no alert yet.
    ticks._observe_scan(_FakeScanReport(scanned=6, failed=6))
    assert spy.feed_gaps == []

    # Second consecutive fully-down tick -> the down edge fires exactly once.
    ticks._observe_scan(_FakeScanReport(scanned=6, failed=6))
    ticks._observe_scan(_FakeScanReport(scanned=6, failed=6))  # still down -> no repeat
    assert spy.feed_gaps == [True]

    # A clearly-recovered tick fires the back edge exactly once.
    ticks._observe_scan(_FakeScanReport(scanned=6, failed=0))
    ticks._observe_scan(_FakeScanReport(scanned=6, failed=0))  # still up -> no repeat
    assert spy.feed_gaps == [True, False]
