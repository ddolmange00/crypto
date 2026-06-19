"""engine/observe/scanner/binance_ws_client — S1-4 B: monitor trigger 가격 WS fresh 검증.

cache 를 직접 조작(WS 연결 없이)해 fresh hit / stale None / no-data None 을 검증한다.
monitor TP/SL trigger 가 stale WS 가격에 발화하지 않고 REST fallback 으로 빠지는 근거.
"""
from __future__ import annotations

import time

from engine.observe.scanner.binance_ws_client import BinanceWSClient, _AggTrade


def _client() -> BinanceWSClient:
    # start() 미호출 → WS 연결 없음, _LatestCache 만 사용
    return BinanceWSClient(symbols=["btcusdt"])


def test_mark_price_fresh_hit():
    c = _client()
    c.cache.update_mark("BTCUSDT", 65000.0, 0.0001, 0)  # updated_at = now
    assert c.get_mark_price_fresh("BTCUSDT") == 65000.0


def test_mark_price_fresh_stale_returns_none():
    c = _client()
    c.cache.update_mark("BTCUSDT", 65000.0, 0.0001, 0)
    c.cache._mark_prices["BTCUSDT"].updated_at -= 100.0  # 100초 전 → stale
    assert c.get_mark_price_fresh("BTCUSDT") is None


def test_mark_price_fresh_no_data_none():
    assert _client().get_mark_price_fresh("BTCUSDT") is None


def test_last_trade_price_fresh_hit():
    c = _client()
    now_ms = int(time.time() * 1000)
    c.cache.add_trade(
        "BTCUSDT", _AggTrade(price=65010.0, qty=1.0, is_buyer_maker=False, ts_ms=now_ms),
    )
    assert c.get_last_trade_price_fresh("BTCUSDT") == 65010.0


def test_last_trade_price_fresh_stale_returns_none():
    c = _client()
    old_ms = int((time.time() - 100.0) * 1000)  # 100초 전 체결 → stale
    c.cache.add_trade(
        "BTCUSDT", _AggTrade(price=65020.0, qty=1.0, is_buyer_maker=False, ts_ms=old_ms),
    )
    assert c.get_last_trade_price_fresh("BTCUSDT") is None


def test_last_trade_price_fresh_no_data_none():
    assert _client().get_last_trade_price_fresh("BTCUSDT") is None
