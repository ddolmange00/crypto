"""IMP-067: end-to-end pipeline check for the *connected* funding-cliff path.

Project has two funding-cliff implementations:

  A) trade.observe.microstructure_signal.fetch_funding_rate — REST-based,
     wired into LiveMarketDataClient.get_snapshot() through the
     `microstructure` field, scored by trade.observe.analysis.confluence.
     ✅ Connected.

  B) trade.strategy.engines.tier1_funding_cliff.Tier1FundingCliffSignal —
     WS-event-driven, requires asyncio EventDispatcher; NOT wired into
     bot.py / main.py. Tracked separately as IMP-070.

These tests guard path (A): that a Binance funding rate at/above the
cliff threshold actually surfaces on the snapshot.microstructure dict.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from trade.observe.scanner.market_data import Candle, LiveMarketDataClient


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _candles(n: int, close: float = 50_000.0, volume: float = 10.0):
    return [
        Candle(_NOW - timedelta(minutes=i), close, close + 1, close - 1, close, volume)
        for i in range(n, 0, -1)
    ]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LOW_TF_CANDLES_ENABLED", "0")  # avoid extra calls
    c = LiveMarketDataClient()
    c._binance = MagicMock()
    c._binance.get_candles.side_effect = lambda sym, interval, limit=100: _candles(
        max(60, limit)
    )
    c._binance.get_mark_price.return_value = 50_000.0
    c._binance.get_open_interest_change_pct.return_value = 0.5
    c._binance.get_long_short_ratio.return_value = 1.0
    c._binance.get_open_interest.return_value = 1_000_000.0
    c._binance.get_orderbook.return_value = {
        "bid_volumes": [1.0] * 10, "ask_volumes": [1.0] * 10,
        "bid_prices": [50_000.0] * 10, "ask_prices": [50_001.0] * 10,
    }
    c._binance.get_recent_trades.return_value = [
        {"price": 50_000.0, "qty": 1.0, "is_buyer_maker": False}
    ] * 100
    c._us_market = MagicMock(); c._us_market.get_live_snapshot.return_value = {}
    c._events = MagicMock(); c._events.get_macro_events.return_value = []
    c._earnings = MagicMock(); c._earnings.get_earnings_events.return_value = []
    c._social = MagicMock(); c._social.get_social_events.return_value = []
    c._fear_greed = MagicMock(); c._fear_greed.get_index.return_value = 50
    # Re-wire MicrostructureSignal to point at the mocked binance client.
    from trade.observe.microstructure_signal import MicrostructureSignal
    c._micro = MicrostructureSignal(client=c._binance, cache_ttl_seconds=0)
    return c


def test_funding_cliff_extreme_positive_surfaces_short_signal(client):
    # rate=0.0005 (well above 0.0003 extreme) → crowded longs → short bias.
    client._binance.get_funding_rate.return_value = 0.0005
    snap = client.get_snapshot("BTCUSDT")
    assert snap.microstructure is not None
    funding = snap.microstructure["funding"]
    assert funding["is_cliff"] is True
    assert funding["is_extreme"] is True
    assert funding["signal_side"] == "short"
    assert funding["strength"] == pytest.approx(1.0)


def test_funding_cliff_extreme_negative_surfaces_long_signal(client):
    client._binance.get_funding_rate.return_value = -0.0006
    snap = client.get_snapshot("BTCUSDT")
    funding = snap.microstructure["funding"]
    assert funding["is_cliff"] is True
    assert funding["signal_side"] == "long"
    assert funding["strength"] == pytest.approx(1.0)


def test_funding_below_cliff_neutral(client):
    client._binance.get_funding_rate.return_value = 0.00005  # below 0.0001
    snap = client.get_snapshot("BTCUSDT")
    funding = snap.microstructure["funding"]
    assert funding["is_cliff"] is False
    assert funding["signal_side"] == "neutral"
    assert funding["strength"] == 0.0


def test_funding_rate_unavailable_neutral(client):
    client._binance.get_funding_rate.return_value = None
    snap = client.get_snapshot("BTCUSDT")
    funding = snap.microstructure["funding"]
    assert funding["signal_side"] == "neutral"
    assert funding["rate"] is None


def test_snapshot_funding_rate_field_also_populated(client):
    # snapshot.funding_rate is a separate top-level field used by other engines.
    client._binance.get_funding_rate.return_value = 0.0004
    snap = client.get_snapshot("BTCUSDT")
    assert snap.funding_rate == pytest.approx(0.0004)
