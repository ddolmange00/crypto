"""IMP-062: liquidation_usdt estimate from microstructure heuristic.

Verifies that LiveMarketDataClient.get_snapshot() populates
snapshot.liquidation_usdt from MicrostructureSignal.fetch_liquidations()
heuristic output (Binance public API exposes no forceOrders).

Sign policy (alt_gate._derive_liquidation_signal):
  > 0 → long_liquidation (longs got wiped, short squeeze setup)
  < 0 → short_liquidation
  = 0 → no cascade detected / disabled
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from engine.observe.scanner.market_data import Candle, LiveMarketDataClient


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _candles(n: int, close: float = 100.0, volume: float = 1000.0):
    return [
        Candle(_NOW - timedelta(minutes=i), close, close + 1, close - 1, close, volume)
        for i in range(n, 0, -1)
    ]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CRYPTO_LOW_TF_CANDLES_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LIQUIDATION_ESTIMATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
    c = LiveMarketDataClient()
    # Stub everything except the liquidation pathway.
    c._binance = MagicMock()
    c._binance.get_candles.side_effect = lambda sym, interval, limit=100: _candles(
        max(60, limit), close=50_000.0, volume=10.0
    )
    c._binance.get_mark_price.return_value = 50_000.0
    c._binance.get_funding_rate.return_value = 0.0001
    c._binance.get_open_interest_change_pct.return_value = -2.5
    c._binance.get_long_short_ratio.return_value = 1.2
    c._binance.get_orderbook.return_value = None
    c._us_market = MagicMock()
    c._us_market.get_live_snapshot.return_value = {}
    c._events = MagicMock()
    c._events.get_macro_events.return_value = []
    c._earnings = MagicMock()
    c._earnings.get_earnings_events.return_value = []
    c._social = MagicMock()
    c._social.get_social_events.return_value = []
    c._fear_greed = MagicMock()
    c._fear_greed.get_index.return_value = 50
    c._micro = MagicMock()
    return c


def test_liquidation_long_cascade_positive_usdt(client):
    # 5m last candle: volume=10, close=50_000 → notional=500_000.
    # strength=0.6 → estimate=300_000 (positive=long_liquidation).
    client._micro.fetch_all.return_value = {
        "liquidations": {
            "detected": True,
            "cascade_direction": "long_liquidation",
            "strength": 0.6,
            "signal_side": "long",
        },
    }
    snap = client.get_snapshot("BTCUSDT")
    assert snap.liquidation_usdt == pytest.approx(300_000.0)


def test_liquidation_short_cascade_negative_usdt(client):
    client._micro.fetch_all.return_value = {
        "liquidations": {
            "detected": True,
            "cascade_direction": "short_liquidation",
            "strength": 0.4,
            "signal_side": "short",
        },
    }
    snap = client.get_snapshot("BTCUSDT")
    assert snap.liquidation_usdt == pytest.approx(-200_000.0)


def test_liquidation_not_detected_zero(client):
    client._micro.fetch_all.return_value = {
        "liquidations": {"detected": False, "strength": 0.0, "signal_side": "neutral"},
    }
    snap = client.get_snapshot("BTCUSDT")
    assert snap.liquidation_usdt == 0.0


def test_liquidation_disabled_via_env_returns_zero(monkeypatch, client):
    monkeypatch.setenv("CRYPTO_LIQUIDATION_ESTIMATE_ENABLED", "0")
    client._micro.fetch_all.return_value = {
        "liquidations": {
            "detected": True,
            "cascade_direction": "long_liquidation",
            "strength": 0.6,
        },
    }
    snap = client.get_snapshot("BTCUSDT")
    assert snap.liquidation_usdt == 0.0


def test_liquidation_zero_when_microstructure_absent(client):
    client._micro.fetch_all.return_value = None  # graceful path
    # Force microstructure branch to None by raising.
    client._micro.fetch_all.side_effect = RuntimeError("boom")
    snap = client.get_snapshot("BTCUSDT")
    assert snap.liquidation_usdt == 0.0
