"""codex S2(2026-06-04): get_last_price V1→V2 ticker 마이그레이션 + 롤백 플래그 검증.

실측(2026-06-04): /fapi/v2/ticker/price 응답 schema 는 V1 과 동일({symbol,price,time}),
testnet/mainnet 둘 다 HTTP 200. premiumIndex 는 V2 미존재(404) → V1 유지.
"""
from __future__ import annotations

from typing import List, Optional

from engine.observe.scanner.binance_live_client import BinanceLiveClient


def _client_capturing(path_box: List[str], ret) -> BinanceLiveClient:
    c = BinanceLiveClient(cache_ttl_seconds=0)  # 캐시 비활성 — 매 호출 _get 경유

    def fake_get(path: str):
        path_box.append(path)
        return ret

    c._get = fake_get  # type: ignore[assignment]
    return c


def test_get_last_price_uses_v2_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    paths: List[str] = []
    c = _client_capturing(paths, {"symbol": "BTCUSDT", "price": "64971.40", "time": 1})
    px = c.get_last_price("BTCUSDT")
    assert px == 64971.40
    assert paths == ["/fapi/v2/ticker/price?symbol=BTCUSDT"]


def test_get_last_price_v1_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "0")
    paths: List[str] = []
    c = _client_capturing(paths, {"symbol": "BTCUSDT", "price": "100.0", "time": 1})
    px = c.get_last_price("BTCUSDT")
    assert px == 100.0
    assert paths == ["/fapi/v1/ticker/price?symbol=BTCUSDT"]


def test_get_last_price_none_on_network_fail(monkeypatch):
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    paths: List[str] = []
    c = _client_capturing(paths, None)
    assert c.get_last_price("BTCUSDT") is None


def test_get_last_price_none_on_nonpositive(monkeypatch):
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    paths: List[str] = []
    c = _client_capturing(paths, {"symbol": "BTCUSDT", "price": "0"})
    assert c.get_last_price("BTCUSDT") is None  # price<=0 → None(기존 가드 유지)


def test_get_last_price_none_on_nan(monkeypatch):
    """codex S1(방어): API 가 'NaN'/'Infinity' 문자열 반환 시 float() 통과하나 finite 가드로 None."""
    monkeypatch.delenv("CRYPTO_TICKER_PRICE_V2", raising=False)
    paths: List[str] = []
    c = _client_capturing(paths, {"symbol": "BTCUSDT", "price": "NaN"})
    assert c.get_last_price("BTCUSDT") is None
    c2 = _client_capturing([], {"symbol": "BTCUSDT", "price": "Infinity"})
    assert c2.get_last_price("BTCUSDT") is None


def test_cache_key_includes_version(monkeypatch):
    """codex S3: 캐시 키에 ver 포함 → v2 캐시가 v1 롤백 경로로 새지 않음.

    TTL 을 살려야(60s) 키 미포함 시 2번째 호출이 캐시 HIT(=path 1개)로 위양성 안 남.
    키에 ver 포함 → v1 은 캐시 미스 → v1 endpoint 재호출(=path 2개)."""
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "1")
    paths: List[str] = []
    c = BinanceLiveClient(cache_ttl_seconds=60)

    def fake_get(path: str):
        paths.append(path)
        return {"symbol": "BTCUSDT", "price": "100.0", "time": 1}

    c._get = fake_get  # type: ignore[assignment]
    c.get_last_price("BTCUSDT")                 # v2 캐시 적재(lastprice:v2:BTCUSDT)
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "0")  # 런타임 롤백
    c.get_last_price("BTCUSDT")                 # v1 → 캐시 미스(lastprice:v1:BTCUSDT) → 재호출
    assert paths == [
        "/fapi/v2/ticker/price?symbol=BTCUSDT",
        "/fapi/v1/ticker/price?symbol=BTCUSDT",
    ]


def test_mark_price_still_uses_v1_premium_index(monkeypatch):
    """premiumIndex V2 미존재(404 실측) → V1 유지. ticker 플래그가 mark 경로 오염 안 함."""
    monkeypatch.setenv("CRYPTO_TICKER_PRICE_V2", "1")
    paths: List[str] = []
    c = _client_capturing(paths, {"markPrice": "64971.30", "time": 1})
    mp = c.get_mark_price("BTCUSDT")
    assert mp == 64971.30
    assert paths == ["/fapi/v1/premiumIndex?symbol=BTCUSDT"]
