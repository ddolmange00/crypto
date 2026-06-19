"""tests/test_binance_live_cache_lru.py — BinanceLiveClient in-memory cache LRU 캡 검증.

배경: ``get_klines_range`` 의 캐시 키(``klines_range:{symbol}:{interval}:{st}:{et}:{lim}``)
는 호출자가 넘기는 startTime/endTime 가 매번 달라진다(rvol_tod_provider D3, post-exit
가격 재구성). 이 키들은 한 번 쓰이고 다시 읽히지 않아 TTL-on-read 경로로는 절대 evict 되지
않는다 → 24/7 봇에서 무한 메모리 증가. LRU 캡으로 키 churn 과 무관하게 메모리를 bound 한다.
"""
from __future__ import annotations

from unittest.mock import patch

from engine.observe.scanner.binance_live_client import BinanceLiveClient

# _parse_kline 이 요구하는 최소 row: [openTime, open, high, low, close, volume]
_FAKE_KLINE_ROWS = [[0, "1.0", "2.0", "0.5", "1.5", "100.0"]]


def test_klines_range_distinct_keys_never_exceed_cap():
    """수백 개의 distinct startTime/endTime 창을 fetch 해도 캐시는 캡을 넘지 않는다."""
    cap = 8
    client = BinanceLiveClient(cache_ttl_seconds=60, cache_max_entries=cap)

    peak = 0
    with patch.object(client, "_get", return_value=_FAKE_KLINE_ROWS):
        for i in range(500):
            st = 1_700_000_000_000 + i * 60_000
            et = st + 60_000
            result = client.get_klines_range("BTCUSDT", "15m", st, et, limit=500)
            assert result is not None and len(result) == 1
            peak = max(peak, len(client._cache))

    # 루프 도중에도, 끝난 뒤에도 캡을 절대 넘지 않는다.
    assert peak <= cap
    assert len(client._cache) <= cap


def test_lru_protects_frequently_read_stable_key():
    """반복 read 되는 stable 키(get_candles)는 klines_range churn 에 evict 되지 않는다."""
    cap = 4
    client = BinanceLiveClient(cache_ttl_seconds=60, cache_max_entries=cap)

    with patch.object(client, "_get", return_value=_FAKE_KLINE_ROWS):
        # stable 키 1개 적재
        client.get_candles("BTCUSDT", "1h", limit=100)
        stable_key = "klines:BTCUSDT:1h:100"
        assert stable_key in client._cache

        # 매 반복마다 stable 키를 read(=LRU 갱신)한 뒤 새 klines_range 키 삽입
        for i in range(200):
            assert client.get_candles("BTCUSDT", "1h", limit=100) is not None  # hit → move_to_end
            st = 1_700_000_000_000 + i * 60_000
            client.get_klines_range("ETHUSDT", "15m", st, st + 60_000, limit=500)
            assert len(client._cache) <= cap

    # 꾸준히 읽힌 stable 키는 끝까지 살아남는다.
    assert stable_key in client._cache


def test_unread_stable_key_is_evicted_under_churn():
    """반대로 한 번 쓰고 안 읽는 키는 churn 에 밀려 evict 된다(누수 방지의 핵심)."""
    cap = 4
    client = BinanceLiveClient(cache_ttl_seconds=60, cache_max_entries=cap)

    with patch.object(client, "_get", return_value=_FAKE_KLINE_ROWS):
        client.get_candles("BTCUSDT", "1h", limit=100)  # 적재 후 다시 안 읽음
        stable_key = "klines:BTCUSDT:1h:100"

        for i in range(50):
            st = 1_700_000_000_000 + i * 60_000
            client.get_klines_range("ETHUSDT", "15m", st, st + 60_000, limit=500)
            assert len(client._cache) <= cap

    assert stable_key not in client._cache  # 안 읽혀서 evict 됨


def test_ttl_on_read_eviction_preserved():
    """기존 TTL-on-read 동작 보존: 만료된 엔트리는 read 시 evict 되고 None 반환."""
    client = BinanceLiveClient(cache_ttl_seconds=60, cache_max_entries=256)

    with patch("engine.observe.scanner.binance_live_client.time.monotonic") as mono:
        mono.return_value = 1000.0
        client._set_cache("premium:BTCUSDT", 123.4)
        assert client._get_cache("premium:BTCUSDT") == 123.4

        # TTL(60s) 초과 시점으로 진행 → read 시 만료 처리
        mono.return_value = 1000.0 + 61.0
        assert client._get_cache("premium:BTCUSDT") is None
        assert "premium:BTCUSDT" not in client._cache


def test_cap_floor_guards_nonpositive_override():
    """캡이 0/음수로 들어와도 최소 1 로 floor (캐싱 자체가 꺼지지 않게)."""
    assert BinanceLiveClient(cache_max_entries=0)._cache_max_entries == 1
    assert BinanceLiveClient(cache_max_entries=-5)._cache_max_entries == 1


def test_concurrent_access_no_keyerror_under_eviction():
    """공유 client 가 scan ThreadPool 에서 동시 접근돼도 KeyError 없이 캡 유지.

    lock 없으면 _get_cache 의 get→move_to_end 사이 / _set_cache 의 setitem→popitem
    사이에 다른 스레드가 같은 키를 evict → KeyError. 이 race 는 기본 switch interval(5ms)
    에서는 GIL 이 compound op 를 끝까지 잡고 있어 거의 안 터진다 → switch interval 을 극소로
    낮추고 작은 캡(상시 eviction)으로 강제. 검증: 같은 조건의 unlocked 변형은 KeyError 발생함.
    """
    import sys
    import threading

    cap = 4  # 상시 popitem 유발 → race window 최대화
    client = BinanceLiveClient(cache_ttl_seconds=60, cache_max_entries=cap)
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker(wid: int) -> None:
        try:
            barrier.wait()  # 동시 시작 강제
            for i in range(800):
                st = 1_700_000_000_000 + (wid * 1000 + i) * 60_000
                client.get_klines_range("BTCUSDT", "15m", st, st + 60_000, limit=500)
                client.get_candles("ETHUSDT", "1h", limit=100)  # stable hit 경합
        except BaseException as exc:  # noqa: BLE001 — race 예외 수집 목적
            errors.append(exc)

    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-7)  # 바이트코드 경계마다 스레드 전환 강제
    try:
        with patch.object(client, "_get", return_value=_FAKE_KLINE_ROWS):
            threads = [threading.Thread(target=worker, args=(w,)) for w in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
    finally:
        sys.setswitchinterval(old_interval)

    assert not errors, f"concurrent cache access raised: {errors[:3]}"
    assert len(client._cache) <= cap


def test_cap_env_override():
    """CRYPTO_LIVE_CACHE_MAX_ENTRIES 환경변수로 캡 조정."""
    with patch.dict("os.environ", {"CRYPTO_LIVE_CACHE_MAX_ENTRIES": "32"}):
        assert BinanceLiveClient()._cache_max_entries == 32
    # 미설정 시 기본 256
    with patch.dict("os.environ", {}, clear=False):
        import os

        os.environ.pop("CRYPTO_LIVE_CACHE_MAX_ENTRIES", None)
        assert BinanceLiveClient()._cache_max_entries == 256
