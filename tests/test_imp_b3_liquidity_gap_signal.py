"""IMP-B3 — Liquidity Gap 스캘핑 엔진 단위 테스트."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.observe.analysis.orderbook import detect_liquidity_gap
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.liquidity_gap_signal import (
    LiquidityGapSignalEngine,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_LIQUIDITY_GAP_ENABLED",
        "CRYPTO_LIQUIDITY_GAP_MIN_BPS",
        "CRYPTO_LIQUIDITY_GAP_MAX_SPREAD_BPS",
        "CRYPTO_LIQUIDITY_GAP_MIN_OBI",
    ):
        monkeypatch.delenv(key, raising=False)


# ── detect_liquidity_gap ────────────────────────────────────────────────

def test_detect_no_gap_tight_book():
    ob = {
        "ask_prices": [100.0, 100.01, 100.02, 100.03],
        "bid_prices": [99.99, 99.98, 99.97, 99.96],
        "ask_volumes": [10, 10, 10, 10],
        "bid_volumes": [10, 10, 10, 10],
    }
    ask_gap, bid_gap = detect_liquidity_gap(ob, min_gap_bps=5.0)
    # gap = 1bp 정도 << 5 → 둘 다 None
    assert ask_gap is None and bid_gap is None


def test_detect_ask_gap():
    ob = {
        "ask_prices": [100.0, 100.5, 100.6, 100.7],  # 50bp gap between 0/1
        "bid_prices": [99.99, 99.98],
        "ask_volumes": [10, 10, 10, 10],
        "bid_volumes": [10, 10],
    }
    ask_gap, bid_gap = detect_liquidity_gap(ob, min_gap_bps=5.0)
    assert ask_gap is not None and ask_gap > 40
    assert bid_gap is None


def test_detect_bid_gap():
    ob = {
        "ask_prices": [100.0, 100.01],
        "bid_prices": [99.99, 99.49, 99.48],  # ~50bp drop
        "ask_volumes": [10, 10],
        "bid_volumes": [10, 10, 10],
    }
    ask_gap, bid_gap = detect_liquidity_gap(ob, min_gap_bps=5.0)
    assert bid_gap is not None and bid_gap > 40
    assert ask_gap is None


def test_detect_empty_book_returns_none():
    ask, bid = detect_liquidity_gap({})
    assert ask is None and bid is None


# ── flag default OFF ────────────────────────────────────────────────────

def test_engine_default_off(monkeypatch):
    # 정책 2026-06-07(OFF금지): 검증 엔진 default ON. 명시 0 일 때만 OFF.
    monkeypatch.delenv("CRYPTO_LIQUIDITY_GAP_ENABLED", raising=False)
    assert is_enabled() is True
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "0")
    assert is_enabled() is False


def test_engine_returns_none_when_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "0")  # 정책 2026-06-07: default ON → 명시 0 으로 disabled 검증
    eng = LiquidityGapSignalEngine()
    snap = _snap_with_book({
        "ask_prices": [100.0, 100.5], "ask_volumes": [10, 10],
        "bid_prices": [99.99, 99.98], "bid_volumes": [50, 10],  # bid 우세
    })
    assert eng.evaluate(snap) is None


# ── signal evaluation ──────────────────────────────────────────────────

def _snap_with_book(ob: dict, symbol: str = "BTCUSDT") -> MarketSnapshot:
    now = datetime.now(timezone.utc)
    cs = [Candle(timestamp=now, open=100, high=100, low=100, close=100, volume=1000)]
    return MarketSnapshot(
        symbol=symbol, mark_price=100.0, funding_rate=0.0,
        candles_15m=cs, candles_1h=cs, orderbook=ob,
    )


def test_long_signal_on_ask_gap_with_bid_dominant_obi(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    ob = {
        "ask_prices": [100.0, 100.5, 100.6, 100.7, 100.8],
        "ask_volumes": [10, 5, 5, 5, 5],
        "bid_prices": [99.99, 99.98, 99.97, 99.96, 99.95],
        "bid_volumes": [100, 50, 30, 20, 10],  # bid 우세 (OBI > 0)
    }
    eng = LiquidityGapSignalEngine()
    sig = eng.evaluate(_snap_with_book(ob))
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "LiquidityGap"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 < sig.take_profit_2


def test_macro_block_long_suppresses_long(monkeypatch):
    """IMP-256: 매크로 게이트 — block_long=True 면 ask-gap 롱 신호 차단(이전엔 우회)."""
    from unittest.mock import MagicMock, patch
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    ob = {
        "ask_prices": [100.0, 100.5, 100.6, 100.7, 100.8],
        "ask_volumes": [10, 5, 5, 5, 5],
        "bid_prices": [99.99, 99.98, 99.97, 99.96, 99.95],
        "bid_volumes": [100, 50, 30, 20, 10],  # bid 우세 → 평소 long
    }
    m = MagicMock()
    m.block_long = True
    m.block_short = False
    eng = LiquidityGapSignalEngine()
    with patch("trade.strategy.engines.liquidity_gap_signal.analyze_snapshot", return_value=m):
        sig = eng.evaluate(_snap_with_book(ob))
    assert sig is None


def test_short_signal_on_bid_gap_with_ask_dominant_obi(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    ob = {
        "ask_prices": [100.01, 100.02, 100.03, 100.04, 100.05],
        "ask_volumes": [100, 50, 30, 20, 10],  # ask 우세
        "bid_prices": [100.0, 99.5, 99.4, 99.3, 99.2],
        "bid_volumes": [10, 5, 5, 5, 5],
    }
    eng = LiquidityGapSignalEngine()
    sig = eng.evaluate(_snap_with_book(ob))
    assert sig is not None
    assert sig.side == "short"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 > sig.take_profit_2


def test_no_signal_when_obi_conflicts_with_gap(monkeypatch):
    """ask 측 gap이지만 OBI는 ask 우세 → confluence 실패."""
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    ob = {
        "ask_prices": [100.0, 100.5, 100.6, 100.7, 100.8],
        "ask_volumes": [200, 100, 80, 60, 40],  # ask 매우 우세 (OBI < 0)
        "bid_prices": [99.99, 99.98, 99.97, 99.96, 99.95],
        "bid_volumes": [10, 5, 5, 5, 5],
    }
    eng = LiquidityGapSignalEngine()
    sig = eng.evaluate(_snap_with_book(ob))
    assert sig is None


def test_no_signal_when_spread_too_wide(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_MAX_SPREAD_BPS", "5")
    ob = {
        "ask_prices": [101.0, 101.5],  # 100bps spread (huge)
        "ask_volumes": [10, 5],
        "bid_prices": [99.0, 98.5],
        "bid_volumes": [50, 10],
    }
    eng = LiquidityGapSignalEngine()
    sig = eng.evaluate(_snap_with_book(ob))
    assert sig is None


def test_no_signal_when_no_orderbook(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    snap = MarketSnapshot(
        symbol="BTCUSDT", mark_price=100, funding_rate=0,
        candles_15m=[], candles_1h=[], orderbook=None,
    )
    eng = LiquidityGapSignalEngine()
    assert eng.evaluate(snap) is None
