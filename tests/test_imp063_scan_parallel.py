"""IMP-063: parallelised scan() — order preservation + concurrency."""
from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import LiveMarketDataClient, MarketSnapshot


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CRYPTO_SCAN_PARALLEL_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SCAN_PARALLEL_WORKERS", "4")
    c = LiveMarketDataClient()
    # Stub get_snapshot to return a marker snapshot quickly.
    def _fake(sym):
        time.sleep(0.05)  # simulate I/O
        return MarketSnapshot(
            symbol=sym, mark_price=1.0, funding_rate=0.0,
            candles_15m=[], candles_1h=[],
        )
    monkeypatch.setattr(c, "get_snapshot", _fake)
    return c


def test_scan_preserves_order(client):
    result = client.scan(["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"])
    assert [s.symbol for s in result] == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]


def test_scan_parallel_faster_than_sequential(client):
    # 4 symbols × 0.05s sleep each.
    # Sequential ≈ 0.20s, parallel(4 workers) ≈ 0.05s + overhead.
    start = time.monotonic()
    client.scan(["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"])
    elapsed = time.monotonic() - start
    # Generous bound — allow up to 0.15s to absorb GIL / scheduler jitter.
    assert elapsed < 0.15, f"parallel scan too slow: {elapsed:.3f}s"


def test_scan_falls_back_to_serial_when_disabled(monkeypatch, client):
    monkeypatch.setenv("CRYPTO_SCAN_PARALLEL_ENABLED", "0")
    start = time.monotonic()
    client.scan(["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"])
    elapsed = time.monotonic() - start
    # 4 × 0.05s = 0.20s minimum when sequential.
    assert elapsed >= 0.18, f"expected sequential ≥0.18s, got {elapsed:.3f}s"


def test_scan_single_symbol_short_circuits(client):
    # len(symbols) == 1 → serial path (no ThreadPool overhead).
    result = client.scan(["BTCUSDT"])
    assert len(result) == 1
    assert result[0].symbol == "BTCUSDT"


def test_scan_empty_symbols(client):
    assert client.scan([]) == []


def test_workers_clamped_to_symbol_count(monkeypatch, client):
    # workers=4 but only 2 symbols → max 2 workers (no error).
    monkeypatch.setenv("CRYPTO_SCAN_PARALLEL_WORKERS", "10")
    result = client.scan(["BTCUSDT", "ETHUSDT"])
    assert [s.symbol for s in result] == ["BTCUSDT", "ETHUSDT"]


def test_invalid_workers_env_falls_back(monkeypatch, client):
    monkeypatch.setenv("CRYPTO_SCAN_PARALLEL_WORKERS", "bogus")
    result = client.scan(["BTCUSDT", "ETHUSDT"])
    assert len(result) == 2
