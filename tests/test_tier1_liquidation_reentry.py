"""Tier 1 Liquidation re-entry signal — unit tests."""

from __future__ import annotations

import pytest

from trade.strategy.engines.tier1_liquidation_reentry import (
    LiquidationEvent,
    Tier1LiquidationReentrySignal,
)


def _evt(side: str, price: float, qty: float, ts_ms: int = 1_000_000) -> LiquidationEvent:
    return LiquidationEvent(
        symbol="BTCUSDT", side=side, price=price, qty=qty, ts_ms=ts_ms,
    )


def test_long_cascade_queues_long_entry():
    """SELL liquidation (long position wiped) → queues a LONG re-entry."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000_000, delay_sec=60, tp_pct=0.02, sl_pct=0.01,
    )
    # $1.5M long liquidation
    queued = sig.on_event(_evt("SELL", price=50_000.0, qty=30.0, ts_ms=1_000_000))
    assert queued is True
    assert sig.pending_count("BTCUSDT") == 1

    # Before delay matures: no signal.
    assert sig.poll("BTCUSDT", now_ms=1_030_000, mark_price=49_500.0) is None
    # After delay: signal fires, side=long.
    ts = sig.poll("BTCUSDT", now_ms=1_070_000, mark_price=49_500.0)
    assert ts is not None
    assert ts.side == "long"
    assert ts.entry_price == 49_500.0
    # TP +2%, SL -1% for long
    assert ts.take_profit_1 == pytest.approx(49_500.0 * 1.02)
    assert ts.stop_loss == pytest.approx(49_500.0 * 0.99)
    assert ts.engine_name == "Tier1LiquidationReentry"
    assert sig.pending_count("BTCUSDT") == 0


def test_short_squeeze_queues_short_entry():
    """BUY liquidation (short position wiped) → queues a SHORT re-entry."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000_000, delay_sec=60, tp_pct=0.02, sl_pct=0.01,
    )
    queued = sig.on_event(_evt("BUY", price=50_000.0, qty=25.0, ts_ms=2_000_000))
    assert queued is True

    ts = sig.poll("BTCUSDT", now_ms=2_080_000, mark_price=50_500.0)
    assert ts is not None
    assert ts.side == "short"
    # TP for short = entry × (1 - tp_pct)
    assert ts.take_profit_1 == pytest.approx(50_500.0 * 0.98)
    assert ts.stop_loss == pytest.approx(50_500.0 * 1.01)


def test_below_threshold_skipped():
    """Liquidation under $1M is ignored."""
    sig = Tier1LiquidationReentrySignal(min_usd=1_000_000)
    # $500k notional
    queued = sig.on_event(_evt("SELL", price=50_000.0, qty=10.0))
    assert queued is False
    assert sig.pending_count("BTCUSDT") == 0


def test_invalid_side_ignored():
    """Side that is neither BUY nor SELL is silently dropped."""
    sig = Tier1LiquidationReentrySignal(min_usd=1_000)
    queued = sig.on_event(_evt("HOLD", price=50_000.0, qty=10.0))
    assert queued is False


def test_poll_no_pending_returns_none():
    sig = Tier1LiquidationReentrySignal(min_usd=1_000)
    assert sig.poll("BTCUSDT", now_ms=9_999_999, mark_price=50_000.0) is None


def test_invalid_mark_price_returns_none():
    """Mature pending but invalid mark_price → no signal."""
    sig = Tier1LiquidationReentrySignal(min_usd=1_000, delay_sec=1, tp_pct=0.02, sl_pct=0.01)
    sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=1_000_000))
    assert sig.poll("BTCUSDT", now_ms=1_005_000, mark_price=0.0) is None
    assert sig.poll("BTCUSDT", now_ms=1_005_000, mark_price=-1.0) is None
    # Pending still in queue (not consumed on invalid input)
    assert sig.pending_count("BTCUSDT") == 1


# ─── IMP-272: pending TTL / prune (leak + stale-fire guard) ───────────────

def test_imp272_expired_pending_pruned_not_fired():
    """A pending whose reversion window is over is pruned, never fired (stale guard)."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000, delay_sec=60, tp_pct=0.02, sl_pct=0.01,
        pending_ttl_sec=300, max_pending_per_symbol=100,
    )
    sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=1_000_000))
    assert sig.pending_count("BTCUSDT") == 1
    # ready = 1_060_000; expires at 1_060_000 + 300_000 = 1_360_000.
    # Poll well past expiry → pruned, no fire.
    ts = sig.poll("BTCUSDT", now_ms=2_000_000, mark_price=49_500.0)
    assert ts is None
    assert sig.pending_count("BTCUSDT") == 0


def test_imp272_mature_within_window_still_fires():
    """A mature pending still inside its TTL window fires normally (no false prune)."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000, delay_sec=60, tp_pct=0.02, sl_pct=0.01,
        pending_ttl_sec=300,
    )
    sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=1_000_000))
    # ready 1_060_000, window until 1_360_000 → poll at 1_100_000 fires.
    ts = sig.poll("BTCUSDT", now_ms=1_100_000, mark_price=49_500.0)
    assert ts is not None
    assert ts.side == "long"


def test_imp272_never_polled_symbol_does_not_leak():
    """A never-polled symbol has stale pendings pruned as new events arrive."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000, delay_sec=60, pending_ttl_sec=300,
        max_pending_per_symbol=100,
    )
    # Events 10 min apart → each new event prunes the previous (expired) one.
    for i in range(10):
        sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=1_000_000 + i * 600_000))
    assert sig.pending_count("BTCUSDT") == 1


def test_imp272_bucket_cap_drops_oldest():
    """Bursty same-clock liquidations cannot exceed the per-symbol cap."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000, delay_sec=60, pending_ttl_sec=300,
        max_pending_per_symbol=5,
    )
    for _ in range(20):
        sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=1_000_000))
    assert sig.pending_count("BTCUSDT") == 5


def test_imp272_ttl_disabled_is_legacy_behavior():
    """Rollback: ttl<=0 disables prune/cap → stale pending still fires, bucket unbounded."""
    sig = Tier1LiquidationReentrySignal(
        min_usd=1_000, delay_sec=60, tp_pct=0.02, sl_pct=0.01,
        pending_ttl_sec=0, max_pending_per_symbol=5,
    )
    sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=1_000_000))
    # Far past any window → legacy code still fires (no TTL gate).
    ts = sig.poll("BTCUSDT", now_ms=99_000_000, mark_price=49_500.0)
    assert ts is not None
    # Cap disabled too: 20 same-ts events all retained.
    for _ in range(20):
        sig.on_event(_evt("SELL", price=50_000.0, qty=1.0, ts_ms=2_000_000))
    assert sig.pending_count("BTCUSDT") == 20
