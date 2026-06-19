"""IMP-029: VWAP incremental + fingerprint cache."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from engine.observe.analysis.vwap import (
    IncrementalVWAP,
    clear_vwap_cache,
    compute_vwap,
)
from engine.observe.scanner.market_data import Candle


_T0 = datetime(2026, 5, 23, 12, 0, 0, tzinfo=timezone.utc)


def _candle(i, close=100.0, high=None, low=None, volume=1000.0):
    high = high if high is not None else close + 1
    low = low if low is not None else close - 1
    return Candle(_T0 + timedelta(minutes=15 * i), close, high, low, close, volume)


@pytest.fixture(autouse=True)
def _clean():
    clear_vwap_cache()
    yield
    clear_vwap_cache()


# ── IncrementalVWAP correctness vs reference ─────────────────────────

def _make_candles(n):
    return [_candle(i, close=100.0 + (i % 7), volume=1000.0 + i) for i in range(n)]


def test_incremental_matches_reference_session_vwap():
    candles = _make_candles(60)
    ref = compute_vwap(candles)
    inc = IncrementalVWAP()
    for c in candles:
        inc.add(c)
    val = inc.value(current_price=ref.current_price)
    assert val is not None
    assert val.vwap == pytest.approx(ref.vwap, rel=1e-9)
    assert val.upper_1sigma == pytest.approx(ref.upper_1sigma, rel=1e-9)
    assert val.lower_2sigma == pytest.approx(ref.lower_2sigma, rel=1e-9)


def test_incremental_lookback_matches_reference():
    candles = _make_candles(100)
    ref = compute_vwap(candles, lookback=30)
    inc = IncrementalVWAP(lookback=30)
    for c in candles:
        inc.add(c)
    val = inc.value(current_price=ref.current_price)
    assert val is not None
    assert val.vwap == pytest.approx(ref.vwap, rel=1e-9)
    assert val.upper_1sigma == pytest.approx(ref.upper_1sigma, rel=1e-9)


def test_incremental_duplicate_timestamp_ignored():
    inc = IncrementalVWAP()
    c = _candle(0)
    inc.add(c)
    inc.add(c)  # same ts → ignored
    assert len(inc) == 1


def test_incremental_zero_volume_skipped():
    inc = IncrementalVWAP()
    inc.add(_candle(0, volume=0))
    assert len(inc) == 0
    assert inc.value() is None


def test_incremental_reset():
    inc = IncrementalVWAP()
    for c in _make_candles(10):
        inc.add(c)
    inc.reset()
    assert len(inc) == 0
    assert inc.value() is None


# ── fingerprint cache ────────────────────────────────────────────────

def test_cache_returns_identical_object_on_repeat():
    candles = _make_candles(60)
    first = compute_vwap(candles)
    second = compute_vwap(candles)
    assert first is second  # cache hit returns the cached instance


def test_cache_invalidates_on_new_bar():
    candles = _make_candles(60)
    first = compute_vwap(candles)
    candles_plus = candles + [_candle(60, close=110.0)]
    second = compute_vwap(candles_plus)
    # Different last_ts / len fingerprint → recomputed (likely different value).
    assert first is not second
    assert first.vwap != second.vwap


def test_cache_separates_by_lookback():
    candles = _make_candles(100)
    a = compute_vwap(candles, lookback=30)
    b = compute_vwap(candles, lookback=50)
    # Same input but different lookback → distinct cache entries.
    assert a is not b


def test_cache_performance_speedup():
    """Repeated calls on the same sequence should be markedly faster
    than fresh ones (target: at least 5x)."""
    candles = _make_candles(100)
    clear_vwap_cache()
    # Cold: first call computes + caches.
    t0 = time.monotonic()
    for _ in range(100):
        clear_vwap_cache()  # force miss every time
        compute_vwap(candles)
    cold_ms = (time.monotonic() - t0) * 1000

    # Warm: identical fingerprint → cache hit.
    compute_vwap(candles)  # populate
    t1 = time.monotonic()
    for _ in range(100):
        compute_vwap(candles)
    warm_ms = (time.monotonic() - t1) * 1000

    assert warm_ms * 5 < cold_ms, (
        f"cache speedup insufficient: cold={cold_ms:.2f}ms warm={warm_ms:.2f}ms"
    )
