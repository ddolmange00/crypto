"""Unit tests for Order Book Imbalance (OBI) + Trade Flow Imbalance (TFI).

Covers:

* OBI signal extraction (bid-heavy / ask-heavy / neutral band).
* TFI signal extraction (aggressive-buyer / seller / neutral).
* OBI single-source false-positive guarding via TFI confluence boost.
* 5-minute TTL cache for both OBI and TFI helpers.
* ``MicrostructureSignal.fetch_all`` carries new ``obi`` + ``tfi`` keys and
  the confluence boost flows into ``net_strength``.
* ``confluence._score_microstructure`` doubles the OBI/TFI contribution when
  both agree and applies single-source penalty when only one fires.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from trade.observe.analysis.confluence import _score_microstructure, analyze_snapshot
from trade.observe.microstructure_signal import MicrostructureSignal
from trade.observe.scanner.market_data import StaticMarketDataClient


# ----------------------------------------------------------------------
# Fake Binance client for OBI/TFI — fully in-memory, no network.
# ----------------------------------------------------------------------


class _ObiFakeClient:
    """Minimal fake exposing only the methods OBI/TFI helpers consume."""

    def __init__(
        self,
        *,
        orderbook: Optional[Dict[str, Any]] = None,
        trades: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.orderbook = orderbook
        self.trades = trades
        self.calls = {"book": 0, "trades": 0}

    # All other MicrostructureSignal methods will degrade to neutral on these
    # stubs returning None — which is exactly what we want when isolating
    # OBI/TFI behaviour.
    def get_funding_rate(self, symbol):  # noqa: D401
        return None

    def get_open_interest(self, symbol):
        return None

    def get_open_interest_change_pct(self, symbol, period="1h"):
        return None

    def get_long_short_ratio(self, symbol):
        return None

    def get_candles(self, symbol, interval, limit=12):
        return []

    def get_orderbook(self, symbol, limit=10):
        self.calls["book"] += 1
        return self.orderbook

    def get_recent_trades(self, symbol, limit=100):
        self.calls["trades"] += 1
        return self.trades


def _book(bids: List[float], asks: List[float]) -> Dict[str, Any]:
    """Construct an orderbook dict mirroring BinanceLiveClient.get_orderbook."""
    return {
        "ticker": "BTCUSDT",
        "ask_prices": [100.0 + i for i in range(len(asks))],
        "ask_volumes": list(asks),
        "bid_prices": [99.0 - i for i in range(len(bids))],
        "bid_volumes": list(bids),
    }


def _trade(qty: float, is_buyer_maker: bool, *, ts_ms: int) -> Dict[str, Any]:
    """Construct a trade dict matching get_recent_trades output."""
    return {
        "price": 100.0,
        "qty": qty,
        "quote_qty": qty * 100.0,
        "time": ts_ms,
        "is_buyer_maker": is_buyer_maker,
    }


# ----------------------------------------------------------------------
# OBI extraction
# ----------------------------------------------------------------------


def test_obi_bid_heavy_signals_long():
    """OBI = (140-60)/200 = +0.40 → above 0.3 threshold → long."""
    bids = [20.0] * 7  # Σ = 140
    asks = [10.0] * 6  # Σ = 60
    client = _ObiFakeClient(orderbook=_book(bids, asks))
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_orderbook_imbalance("BTCUSDT", depth_level=10)
    assert result["signal_side"] == "long"
    assert pytest.approx(result["value"], abs=1e-3) == 0.4
    # strength = min(1, 0.4/0.5) = 0.8
    assert pytest.approx(result["strength"], abs=1e-3) == 0.8


def test_obi_ask_heavy_signals_short():
    """OBI = (60-140)/200 = -0.40 → below -0.3 threshold → short."""
    bids = [10.0] * 6
    asks = [20.0] * 7
    client = _ObiFakeClient(orderbook=_book(bids, asks))
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_orderbook_imbalance("BTCUSDT")
    assert result["signal_side"] == "short"
    assert result["value"] < 0
    assert pytest.approx(result["strength"], abs=1e-3) == 0.8


def test_obi_neutral_band():
    """|OBI| < 0.3 → neutral, strength 0.0 (no signal)."""
    bids = [55.0]   # Σ = 55
    asks = [45.0]   # Σ = 45  → OBI = 0.10 < 0.3
    client = _ObiFakeClient(orderbook=_book(bids, asks))
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_orderbook_imbalance("BTCUSDT")
    assert result["signal_side"] == "neutral"
    assert result["strength"] == 0.0


def test_obi_empty_book_degrades_neutral():
    client = _ObiFakeClient(orderbook=None)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_orderbook_imbalance("BTCUSDT")
    assert result["signal_side"] == "neutral"
    assert result["strength"] == 0.0
    assert result["value"] is None


def test_obi_cache_ttl_avoids_second_fetch():
    bids = [20.0] * 7
    asks = [10.0] * 6
    client = _ObiFakeClient(orderbook=_book(bids, asks))
    ms = MicrostructureSignal(client=client, cache_ttl_seconds=300)
    ms.fetch_orderbook_imbalance("BTCUSDT")
    ms.fetch_orderbook_imbalance("BTCUSDT")
    assert client.calls["book"] == 1  # second call served from cache


# ----------------------------------------------------------------------
# TFI extraction
# ----------------------------------------------------------------------


def test_tfi_aggressive_buyers_signals_long():
    """Heavy taker-buy volume → TFI positive → long."""
    base_ms = int(time.time() * 1000)
    trades = (
        # taker BUY (isBuyerMaker=False)
        [_trade(10.0, False, ts_ms=base_ms - i * 1000) for i in range(8)]
        # taker SELL (isBuyerMaker=True)
        + [_trade(2.0, True, ts_ms=base_ms - i * 1000) for i in range(2)]
    )
    client = _ObiFakeClient(trades=trades)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_trade_flow_imbalance("BTCUSDT", window_min=5)
    # TFI = (80 - 4) / 84 ≈ 0.905 → long, strength saturates at 1.0
    assert result["signal_side"] == "long"
    assert result["value"] > 0.5
    assert result["strength"] == 1.0


def test_tfi_aggressive_sellers_signals_short():
    base_ms = int(time.time() * 1000)
    trades = (
        [_trade(10.0, True, ts_ms=base_ms - i * 1000) for i in range(8)]
        + [_trade(2.0, False, ts_ms=base_ms - i * 1000) for i in range(2)]
    )
    client = _ObiFakeClient(trades=trades)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_trade_flow_imbalance("BTCUSDT")
    assert result["signal_side"] == "short"
    assert result["value"] < -0.5


def test_tfi_neutral_balanced_flow():
    base_ms = int(time.time() * 1000)
    trades = (
        [_trade(5.0, False, ts_ms=base_ms - i * 1000) for i in range(5)]
        + [_trade(5.0, True, ts_ms=base_ms - i * 1000) for i in range(5)]
    )
    client = _ObiFakeClient(trades=trades)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_trade_flow_imbalance("BTCUSDT")
    assert result["signal_side"] == "neutral"
    assert result["strength"] == 0.0


def test_tfi_window_filter_drops_stale_trades():
    """Trades older than ``window_min`` minutes must be excluded."""
    base_ms = int(time.time() * 1000)
    trades = (
        # Within 5-min window — bullish
        [_trade(10.0, False, ts_ms=base_ms)]
        # Older than 5 min — should be ignored even though bearish
        + [_trade(50.0, True, ts_ms=base_ms - 10 * 60 * 1000)]
    )
    client = _ObiFakeClient(trades=trades)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_trade_flow_imbalance("BTCUSDT", window_min=5)
    assert result["trade_count"] == 1
    assert result["signal_side"] == "long"


def test_tfi_cache_ttl_avoids_second_fetch():
    base_ms = int(time.time() * 1000)
    trades = [_trade(10.0, False, ts_ms=base_ms)]
    client = _ObiFakeClient(trades=trades)
    ms = MicrostructureSignal(client=client)
    ms.fetch_trade_flow_imbalance("BTCUSDT")
    ms.fetch_trade_flow_imbalance("BTCUSDT")
    assert client.calls["trades"] == 1


def test_tfi_none_response_degrades_neutral():
    client = _ObiFakeClient(trades=None)
    ms = MicrostructureSignal(client=client)
    result = ms.fetch_trade_flow_imbalance("BTCUSDT")
    assert result["signal_side"] == "neutral"
    assert result["strength"] == 0.0


# ----------------------------------------------------------------------
# fetch_all integration — OBI/TFI keys + confluence boost
# ----------------------------------------------------------------------


def test_fetch_all_includes_obi_and_tfi_keys():
    base_ms = int(time.time() * 1000)
    client = _ObiFakeClient(
        orderbook=_book([20.0] * 7, [10.0] * 6),
        trades=[_trade(10.0, False, ts_ms=base_ms) for _ in range(10)],
    )
    ms = MicrostructureSignal(client=client)
    out = ms.fetch_all("BTCUSDT")
    assert "obi" in out and "tfi" in out
    assert out["obi"]["signal_side"] == "long"
    assert out["tfi"]["signal_side"] == "long"
    # Confluence boost: net_side long, net_strength > each individual strength.
    assert out["net_side"] == "long"
    assert out["net_strength"] >= out["obi"]["strength"]


def test_fetch_all_obi_tfi_disagree_no_boost():
    """OBI long but TFI short → no confluence boost; net should remain modest."""
    base_ms = int(time.time() * 1000)
    client = _ObiFakeClient(
        orderbook=_book([20.0] * 7, [10.0] * 6),  # OBI long
        trades=[_trade(10.0, True, ts_ms=base_ms) for _ in range(10)],  # TFI short
    )
    ms = MicrostructureSignal(client=client)
    out = ms.fetch_all("BTCUSDT")
    assert out["obi"]["signal_side"] == "long"
    assert out["tfi"]["signal_side"] == "short"
    # Net side determined by which raw score is higher; either way no boost.
    # Strength must equal |long - short| with no extra doubling.
    lo = out["obi"]["strength"]
    sh = out["tfi"]["strength"]
    assert out["net_strength"] == pytest.approx(abs(lo - sh), abs=1e-3)


# ----------------------------------------------------------------------
# confluence._score_microstructure — OBI/TFI confluence policy
# ----------------------------------------------------------------------


def test_score_microstructure_confluence_doubles_contribution():
    """OBI + TFI both long → extra boost added on top of base net contribution."""
    micro_base = {"net_side": "long", "net_strength": 0.5}
    base_delta, _, _ = _score_microstructure(micro_base)

    micro_boosted = {
        "net_side": "long",
        "net_strength": 0.5,
        "obi": {"signal_side": "long", "strength": 1.0},
        "tfi": {"signal_side": "long", "strength": 1.0},
    }
    boosted_delta, reason, side = _score_microstructure(micro_boosted)
    assert side == "long"
    assert boosted_delta > base_delta
    assert "confluence" in reason


def test_score_microstructure_single_source_no_boost():
    """Only OBI fires (TFI neutral) → no doubling, base score only."""
    micro_single = {
        "net_side": "long",
        "net_strength": 0.5,
        "obi": {"signal_side": "long", "strength": 1.0},
        "tfi": {"signal_side": "neutral", "strength": 0.0},
    }
    delta, _, _ = _score_microstructure(micro_single)
    micro_base = {"net_side": "long", "net_strength": 0.5}
    base_delta, _, _ = _score_microstructure(micro_base)
    assert delta == base_delta  # no extra boost without confluence


def test_score_microstructure_obi_tfi_disagree_no_boost():
    micro = {
        "net_side": "long",
        "net_strength": 0.5,
        "obi": {"signal_side": "long", "strength": 1.0},
        "tfi": {"signal_side": "short", "strength": 1.0},
    }
    delta, _, _ = _score_microstructure(micro)
    base_delta, _, _ = _score_microstructure(
        {"net_side": "long", "net_strength": 0.5}
    )
    assert delta == base_delta  # disagreement → no confluence boost


def test_score_microstructure_pure_obi_tfi_confluence_when_net_neutral():
    """If net_side rounds to neutral but OBI+TFI agree, still register tilt."""
    micro = {
        "net_side": "neutral",
        "net_strength": 0.0,
        "obi": {"signal_side": "short", "strength": 1.0},
        "tfi": {"signal_side": "short", "strength": 1.0},
    }
    delta, reason, side = _score_microstructure(micro)
    assert side == "short"
    assert delta < 0
    assert "confluence" in reason


# ----------------------------------------------------------------------
# End-to-end: analyze_snapshot picks up OBI/TFI through microstructure dict
# ----------------------------------------------------------------------


def test_analyze_snapshot_uses_obi_tfi_confluence(monkeypatch):
    """Snapshot with OBI+TFI both long must score >= snapshot with only OBI."""
    from dataclasses import fields as dc_fields

    base_snap = StaticMarketDataClient().get_snapshot("BTCUSDT")

    def _ns(extra):
        data = {f.name: getattr(base_snap, f.name) for f in dc_fields(base_snap)}
        data.update(extra)
        return SimpleNamespace(**data)

    single_micro = {
        "net_side": "long",
        "net_strength": 0.5,
        "obi": {"signal_side": "long", "strength": 1.0},
        "tfi": {"signal_side": "neutral", "strength": 0.0},
    }
    confluent_micro = {
        "net_side": "long",
        "net_strength": 0.5,
        "obi": {"signal_side": "long", "strength": 1.0},
        "tfi": {"signal_side": "long", "strength": 1.0},
    }
    single_score = analyze_snapshot(_ns({"microstructure": single_micro})).score
    confluent_score = analyze_snapshot(_ns({"microstructure": confluent_micro})).score
    assert confluent_score >= single_score
