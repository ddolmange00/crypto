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


# ── D-4a ② aggTrade dedup (재연결/중복배달 → CVD 이중집계 차단) ────────────

def test_add_trade_dedup_skips_seen_agg_id():
    """agg_id <= last 면 중복 → skip + False. CVD 이중집계 차단."""
    cache = _LatestCache()
    assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, 1, agg_id=1000)) is True
    assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, 2, agg_id=1001)) is True
    # 재연결 중복 재전송 (동일 agg_id)
    assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, 2, agg_id=1001)) is False
    assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, 1, agg_id=1000)) is False  # 역행
    # 신규 진행
    assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, 3, agg_id=1002)) is True
    trades = cache.get_recent_trades("BTCUSDT", limit=10)
    assert [t.agg_id for t in trades] == [1000, 1001, 1002]   # 중복 2건 미적재


def test_add_trade_dedup_per_symbol():
    """dedup 키는 심볼별 독립."""
    cache = _LatestCache()
    assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, 1, agg_id=500)) is True
    # 다른 심볼은 같은 agg_id 라도 영향 없음
    assert cache.add_trade("ETHUSDT", _AggTrade(100, 1, False, 1, agg_id=500)) is True


def test_add_trade_no_agg_id_no_dedup():
    """agg_id=-1(미상) → dedup 비활성(backward compat) → 전부 수용."""
    cache = _LatestCache()
    for i in range(3):
        assert cache.add_trade("BTCUSDT", _AggTrade(100, 1, False, i)) is True  # agg_id 기본 -1
    assert len(cache.get_recent_trades("BTCUSDT", limit=10)) == 3


def test_handle_aggtrade_dedup_blocks_accumulator_double_count():
    """_handle_aggtrade: 중복 agg_id 면 cache 도 accumulator 도 미누적(이중집계 차단)."""
    from engine.observe.scanner.cvd_accumulator import (
        get_global_accumulator, reset_global_accumulator,
    )
    reset_global_accumulator()
    client = BinanceWSClient(symbols=["btcusdt"])
    base = (1_700_000_000_000 // 900_000) * 900_000
    msg = {"s": "BTCUSDT", "p": "77000", "q": "2.0", "m": False, "T": base, "a": 7000}
    client._handle_aggtrade(msg)
    client._handle_aggtrade(dict(msg))   # 동일 agg_id 재전송(중복)
    # cache: 1건만
    assert len(client.get_recent_trades("BTCUSDT", limit=10)) == 1
    # accumulator: +2.0 1회만 (이중집계면 +4.0)
    cum = get_global_accumulator().get_cumulative_cvd("BTCUSDT", 900_000, count=5)
    assert cum == [2.0]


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
