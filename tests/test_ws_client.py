"""binance_ws_client.py 단위 테스트.

실제 WS 연결은 통합 테스트 영역.
본 테스트는 캐시 thread-safety + 메시지 핸들러 + CVD 계산만 검증.
"""

from __future__ import annotations

import threading
import time

from engine.observe.scanner.binance_ws_client import (
    BinanceWSClient,
    _AggTrade,
    _LatestCache,
    compute_realtime_cvd,
)


# ── _LatestCache ─────────────────────────────────────────────────────────

def test_cache_mark_price_set_get():
    cache = _LatestCache()
    cache.update_mark("BTCUSDT", 77000.0, 0.0001, 1700000000000)
    m = cache.get_mark("BTCUSDT")
    assert m is not None
    assert m.price == 77000.0
    assert m.funding_rate == 0.0001


def test_cache_mark_case_insensitive():
    cache = _LatestCache()
    cache.update_mark("btcusdt", 77000, 0.0, 0)
    assert cache.get_mark("BTCUSDT") is not None
    assert cache.get_mark("BtCuSdT") is not None


def test_cache_missing_symbol_returns_none():
    assert _LatestCache().get_mark("UNKNOWN") is None


def test_cache_trades_deque_max():
    cache = _LatestCache(max_trades_per_symbol=5)
    for i in range(10):
        cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, i))
    trades = cache.get_recent_trades("BTCUSDT", limit=100)
    assert len(trades) == 5   # max 적용
    # 최신 5개
    assert trades[-1].ts_ms == 9
    assert trades[0].ts_ms == 5


def test_cache_trades_thread_safety():
    """동시 쓰기 + 읽기 race 없이 동작."""
    cache = _LatestCache(max_trades_per_symbol=1000)

    def writer():
        for i in range(500):
            cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, i))

    def reader():
        for _ in range(500):
            cache.get_recent_trades("BTCUSDT", limit=50)

    threads = [
        threading.Thread(target=writer),
        threading.Thread(target=writer),
        threading.Thread(target=reader),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # crash 없으면 OK
    assert len(cache.get_recent_trades("BTCUSDT", limit=2000)) > 0


# ── 메시지 핸들러 ────────────────────────────────────────────────────────

def test_handle_markprice():
    client = BinanceWSClient(symbols=["btcusdt"])
    msg = {"s": "BTCUSDT", "p": "77000.5", "r": "0.00012", "T": 1700000000000}
    client._handle_markprice(msg)
    assert client.get_mark_price("BTCUSDT") == 77000.5
    assert client.get_funding_rate("BTCUSDT") == 0.00012


def test_handle_markprice_invalid_data_ignored():
    client = BinanceWSClient(symbols=["btcusdt"])
    client._handle_markprice({})        # symbol 없음 → 무시
    client._handle_markprice({"s": "BTCUSDT", "p": "invalid"})   # parse 실패 → 무시
    assert client.get_mark_price("BTCUSDT") is None


def test_handle_aggtrade_accumulates():
    client = BinanceWSClient(symbols=["btcusdt"])
    for i in range(5):
        client._handle_aggtrade({
            "s": "BTCUSDT", "p": "77000", "q": "0.5",
            "m": i % 2 == 0, "T": int(time.time() * 1000),
        })
    trades = client.get_recent_trades("BTCUSDT", limit=10)
    assert len(trades) == 5


# ── 실시간 CVD ──────────────────────────────────────────────────────────

def test_realtime_cvd_balanced():
    """매수 5건 + 매도 5건 동일 qty → CVD 0."""
    now_ms = int(time.time() * 1000)
    trades = []
    for i in range(5):
        trades.append(_AggTrade(100, 1.0, False, now_ms))  # buyer
        trades.append(_AggTrade(100, 1.0, True, now_ms))   # seller
    cvd = compute_realtime_cvd(trades, lookback_seconds=60)
    assert cvd == 0.0


def test_realtime_cvd_buy_pressure():
    now_ms = int(time.time() * 1000)
    trades = [_AggTrade(100, 1.0, False, now_ms) for _ in range(10)]   # all buyer
    cvd = compute_realtime_cvd(trades, lookback_seconds=60)
    assert cvd == 10.0


def test_realtime_cvd_sell_pressure():
    now_ms = int(time.time() * 1000)
    trades = [_AggTrade(100, 1.0, True, now_ms) for _ in range(10)]    # all seller
    cvd = compute_realtime_cvd(trades, lookback_seconds=60)
    assert cvd == -10.0


def test_realtime_cvd_old_trades_excluded():
    """lookback 윈도우 밖 trades는 무시."""
    now_ms = int(time.time() * 1000)
    old_ms = now_ms - 120_000   # 2분 전
    trades = [
        _AggTrade(100, 5.0, False, old_ms),    # 윈도우 밖 (제외)
        _AggTrade(100, 1.0, False, now_ms),    # 윈도우 안
    ]
    cvd = compute_realtime_cvd(trades, lookback_seconds=60)
    assert cvd == 1.0


def test_realtime_cvd_empty_returns_zero():
    assert compute_realtime_cvd([]) == 0.0
