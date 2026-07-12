"""Unit tests for trade.observe.microstructure_signal.MicrostructureSignal."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Optional

import pytest

from trade.observe.microstructure_signal import MicrostructureSignal
from trade.observe.scanner.market_data import Candle


class _FakeClient:
    """In-memory stand-in for BinanceLiveClient — no network."""

    def __init__(
        self,
        *,
        funding_rate: Optional[float] = 0.0,
        open_interest: Optional[float] = 1_000_000.0,
        oi_change_5m: Optional[float] = 0.0,
        oi_change_1h: Optional[float] = 0.0,
        long_short_ratio: Optional[float] = 1.0,
        candles: Optional[List[Candle]] = None,
    ) -> None:
        self.funding_rate = funding_rate
        self.open_interest = open_interest
        self.oi_change_5m = oi_change_5m
        self.oi_change_1h = oi_change_1h
        self.long_short_ratio = long_short_ratio
        self.candles = candles or []
        self.calls = {"funding": 0, "oi_chg": 0, "lsr": 0, "candles": 0}

    def get_funding_rate(self, symbol):
        self.calls["funding"] += 1
        return self.funding_rate

    def get_open_interest(self, symbol):
        return self.open_interest

    def get_open_interest_change_pct(self, symbol, period="1h"):
        self.calls["oi_chg"] += 1
        return self.oi_change_5m if period == "5m" else self.oi_change_1h

    def get_long_short_ratio(self, symbol):
        self.calls["lsr"] += 1
        return self.long_short_ratio

    def get_candles(self, symbol, interval, limit=12):
        self.calls["candles"] += 1
        return list(self.candles)

    # ⭐ 2026-05-23 cranky-wilbur: OBI / TFI mock 메서드 (sub-agent OBI 작업 호환).
    # 기존 test_fetch_all_aggregates_net_side 가 fetch_all() 호출 시 신규 obi/tfi
    # path 접근하므로 _FakeClient 가 두 메서드 지원해야 한다. neutral default 반환.
    def get_orderbook(self, symbol, limit=10):
        # neutral book — bid/ask 균형
        return {
            "bids": [[100.0, 1.0]] * limit,
            "asks": [[101.0, 1.0]] * limit,
        }

    def get_recent_trades(self, symbol, limit=100):
        # neutral taker flow — buy/sell 균형
        return [
            {"price": 100.0, "qty": 1.0, "isBuyerMaker": i % 2 == 0}
            for i in range(limit)
        ]


def _candle(ts: datetime, o: float, h: float, lo: float, c: float, v: float) -> Candle:
    return Candle(timestamp=ts, open=o, high=h, low=lo, close=c, volume=v)


# ----------------------------------------------------------------------
# Funding rate
# ----------------------------------------------------------------------

def test_funding_rate_extreme_positive_signals_short():
    client = _FakeClient(funding_rate=0.0005)  # 0.05% — above extreme
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_funding_rate("BTCUSDT")
    assert result["signal_side"] == "short"
    assert result["is_cliff"] is True
    assert result["is_extreme"] is True
    assert result["strength"] == 1.0


def test_funding_rate_neutral_within_band():
    client = _FakeClient(funding_rate=0.00005)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_funding_rate("BTCUSDT")
    assert result["signal_side"] == "neutral"
    assert result["is_cliff"] is False
    assert result["strength"] == 0.0


def test_funding_rate_none_returns_neutral():
    client = _FakeClient(funding_rate=None)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_funding_rate("BTCUSDT")
    assert result == {
        "signal_side": "neutral",
        "strength": 0.0,
        "rate": None,
        "is_cliff": False,
        "is_extreme": False,
    }


# ----------------------------------------------------------------------
# Open interest
# ----------------------------------------------------------------------

def test_oi_surge_marks_strong_magnitude():
    client = _FakeClient(oi_change_5m=4.5)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_open_interest("BTCUSDT", period="5m")
    assert result["primary_delta_pct"] == 4.5
    assert result["is_surge"] is True
    assert result["strength"] > 0.5
    # Magnitude only — OI surge is direction-agnostic.
    assert result["signal_side"] == "neutral"


def test_oi_change_none_returns_neutral_payload():
    client = _FakeClient(oi_change_5m=None)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_open_interest("BTCUSDT")
    assert result["signal_side"] == "neutral"
    assert result["strength"] == 0.0


# ----------------------------------------------------------------------
# Long-short ratio
# ----------------------------------------------------------------------

def test_lsr_crowded_long_signals_short():
    client = _FakeClient(long_short_ratio=1.40)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_long_short_ratio("BTCUSDT")
    assert result["signal_side"] == "short"
    assert result["strength"] > 0.5


def test_lsr_crowded_short_signals_long():
    client = _FakeClient(long_short_ratio=0.6)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_long_short_ratio("BTCUSDT")
    assert result["signal_side"] == "long"
    assert result["strength"] > 0.5


# ----------------------------------------------------------------------
# Liquidation heuristic
# ----------------------------------------------------------------------

def _build_candles_with_lower_wick():
    base = datetime(2026, 5, 23, tzinfo=timezone.utc)
    candles: List[Candle] = []
    for i in range(11):
        ts = base + timedelta(minutes=5 * i)
        candles.append(_candle(ts, 100.0, 101.0, 99.5, 100.5, 1000.0))
    # Last candle: long lower wick + huge volume
    last_ts = base + timedelta(minutes=55)
    candles.append(_candle(last_ts, 100.0, 100.2, 95.0, 99.5, 5000.0))
    return candles


def test_liquidation_long_cascade_when_all_three_triggers():
    candles = _build_candles_with_lower_wick()
    client = _FakeClient(oi_change_5m=-3.0, candles=candles)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_liquidations("BTCUSDT")
    assert result["detected"] is True
    assert result["wick_side"] == "lower"
    assert result["signal_side"] == "long"
    assert result["strength"] > 0


def test_liquidation_not_triggered_without_oi_drop():
    candles = _build_candles_with_lower_wick()
    client = _FakeClient(oi_change_5m=-0.5, candles=candles)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_liquidations("BTCUSDT")
    assert result["detected"] is False
    assert result["signal_side"] == "neutral"


def test_liquidation_insufficient_candles_returns_neutral():
    base = datetime(2026, 5, 23, tzinfo=timezone.utc)
    candles = [_candle(base, 100, 101, 99, 100, 1000.0)]
    client = _FakeClient(candles=candles)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_liquidations("BTCUSDT")
    assert result["detected"] is False
    assert result["signal_side"] == "neutral"


# ----------------------------------------------------------------------
# Cache + aggregator
# ----------------------------------------------------------------------

def test_cache_avoids_duplicate_fetches():
    client = _FakeClient(funding_rate=0.0005)
    ms = MicrostructureSignal(client=client, cache_ttl_seconds=300)
    ms.fetch_funding_rate("BTCUSDT")
    ms.fetch_funding_rate("BTCUSDT")
    ms.fetch_funding_rate("BTCUSDT")
    # Cached after first call.
    assert client.calls["funding"] == 1


def test_fetch_all_aggregates_net_side():
    candles = _build_candles_with_lower_wick()
    client = _FakeClient(
        funding_rate=-0.0005,        # → long
        oi_change_5m=-3.0,           # → neutral magnitude
        long_short_ratio=0.6,        # → long
        candles=candles,             # liquidation cascade → long
    )
    ms = MicrostructureSignal(client=client)
    bundle = ms.fetch_all("BTCUSDT")
    assert bundle["symbol"] == "BTCUSDT"
    assert bundle["net_side"] == "long"
    assert bundle["net_strength"] > 0
    assert set(bundle.keys()) >= {
        "symbol", "funding", "open_interest", "long_short_ratio",
        "liquidations", "net_side", "net_strength",
    }
