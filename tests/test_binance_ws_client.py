"""engine/infra/ws/binance_ws_client.py 단위 테스트.

실제 Binance WS 서버에는 접속하지 않습니다. 가짜 websockets 모듈을 DI로 주입하여
재연결 backoff / symbol add-remove / 이벤트 dispatch / heartbeat-timeout 등을 검증.

pytest-asyncio 미설치 환경 → asyncio.run() 래퍼 패턴 사용.
"""

from __future__ import annotations

import asyncio
import json
from typing import List

import pytest

from engine.infra.ws.binance_ws_client import (
    BinanceWSClient,
    StreamEvent,
    StreamType,
    _build_stream_names,
    _parse_stream_name,
)


# ── 헬퍼: fake websockets module ────────────────────────────────────────

class _FakeWebSocket:
    """async iterator + async context manager fake."""

    def __init__(self, messages: List[str], raise_after: int = -1):
        self._messages = list(messages)
        self._raise_after = raise_after
        self._sent = 0
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._raise_after >= 0 and self._sent >= self._raise_after:
            raise ConnectionError("simulated disconnect")
        if not self._messages:
            # idle (실 connection 처럼 영구 대기) — sleep 으로 양보
            await asyncio.sleep(3600)
            raise StopAsyncIteration
        msg = self._messages.pop(0)
        self._sent += 1
        await asyncio.sleep(0)
        return msg


class _FakeWebsocketsModule:
    """`websockets.connect(url, ...) -> async context yielding _FakeWebSocket`."""

    def __init__(self, sockets_factory):
        self._factory = sockets_factory
        self.urls: List[str] = []
        self.connect_calls = 0

    def connect(self, url, **_kwargs):
        self.urls.append(url)
        self.connect_calls += 1
        return self._factory()


# ── _parse_stream_name / _build_stream_names ────────────────────────────

def test_parse_stream_name_recognizes_all_types():
    assert _parse_stream_name("btcusdt@aggTrade") == (StreamType.AGG_TRADE, "BTCUSDT")
    assert _parse_stream_name("btcusdt@depth20@100ms") == (StreamType.DEPTH, "BTCUSDT")
    assert _parse_stream_name("btcusdt@forceOrder") == (StreamType.FORCE_ORDER, "BTCUSDT")
    assert _parse_stream_name("btcusdt@kline_1m") == (StreamType.KLINE, "BTCUSDT")
    assert _parse_stream_name("btcusdt@markPrice@1s") == (StreamType.MARK_PRICE, "BTCUSDT")
    assert _parse_stream_name("bogus") is None
    assert _parse_stream_name("btcusdt@unknownChannel") is None


def test_build_stream_names_kline_intervals():
    streams = _build_stream_names("BTCUSDT", ["1m", "15m"])
    assert "btcusdt@aggTrade" in streams
    assert "btcusdt@depth20@100ms" in streams
    assert "btcusdt@forceOrder" in streams
    assert "btcusdt@markPrice@1s" in streams
    assert "btcusdt@kline_1m" in streams
    assert "btcusdt@kline_15m" in streams


# ── 초기화 / symbol 관리 ─────────────────────────────────────────────────

def test_init_rejects_empty_symbols():
    with pytest.raises(ValueError):
        BinanceWSClient(symbols=[])


def test_symbols_property_returns_sorted_lowercase_canonical():
    client = BinanceWSClient(symbols=["BTCUSDT", "ethusdt"])
    assert client.symbols == ["btcusdt", "ethusdt"]


def test_add_remove_symbol_changes_url():
    client = BinanceWSClient(symbols=["btcusdt"])
    url1 = client._build_url()
    client.add_symbol("ethusdt")
    url2 = client._build_url()
    assert "ethusdt@aggTrade" in url2 and "ethusdt@aggTrade" not in url1
    client.remove_symbol("btcusdt")
    url3 = client._build_url()
    assert "btcusdt@aggTrade" not in url3


# ── dispatch (콜백 호출) ────────────────────────────────────────────────

def test_dispatch_calls_sync_and_async_handlers():
    async def go():
        client = BinanceWSClient(symbols=["btcusdt"])
        sync_calls = []
        async_calls = []

        def sync_cb(ev: StreamEvent):
            sync_calls.append(ev)

        async def async_cb(ev: StreamEvent):
            async_calls.append(ev)

        client.on_trade(sync_cb)
        client.on_trade(async_cb)

        ev = StreamEvent(
            stream_type=StreamType.AGG_TRADE, symbol="BTCUSDT",
            payload={"p": "100", "q": "1"}, received_ts=1.0,
            raw_stream="btcusdt@aggTrade",
        )
        await client._dispatch(ev)
        assert len(sync_calls) == 1 and len(async_calls) == 1

    asyncio.run(go())


def test_dispatch_swallows_handler_exception():
    async def go():
        client = BinanceWSClient(symbols=["btcusdt"])
        ok = []

        def boom(_ev):
            raise RuntimeError("handler crash")

        def good(ev):
            ok.append(ev)

        client.on_force_order(boom)
        client.on_force_order(good)
        ev = StreamEvent(
            stream_type=StreamType.FORCE_ORDER, symbol="BTCUSDT",
            payload={}, received_ts=1.0, raw_stream="btcusdt@forceOrder",
        )
        await client._dispatch(ev)
        assert len(ok) == 1

    asyncio.run(go())


# ── 통합: fake WS 로 메시지 1개 수신 + 콜백 호출 ────────────────────────

def test_full_loop_dispatches_combined_stream_message():
    async def go():
        msg = json.dumps({
            "stream": "btcusdt@aggTrade",
            "data": {"e": "aggTrade", "s": "BTCUSDT", "p": "100.5", "q": "0.5", "m": False, "T": 1000},
        })
        factory = lambda: _FakeWebSocket(messages=[msg], raise_after=1)
        fake_mod = _FakeWebsocketsModule(factory)
        client = BinanceWSClient(symbols=["btcusdt"], websockets_module=fake_mod)

        received: List[StreamEvent] = []
        client.on_trade(lambda ev: received.append(ev))

        await client.start()
        await asyncio.sleep(0.3)
        await client.stop()

        assert len(received) >= 1
        assert received[0].stream_type == StreamType.AGG_TRADE
        assert received[0].symbol == "BTCUSDT"
        assert received[0].payload["p"] == "100.5"

    asyncio.run(go())


def test_reconnect_backoff_increments_attempts():
    """첫 connection 즉시 끊기 → reconnect 시도 카운트 증가."""
    async def go():
        factory = lambda: _FakeWebSocket(messages=[], raise_after=0)
        fake_mod = _FakeWebsocketsModule(factory)
        client = BinanceWSClient(symbols=["btcusdt"], websockets_module=fake_mod)

        await client.start()
        await asyncio.sleep(1.2)
        attempts_mid = client.reconnect_attempts
        await client.stop()

        assert attempts_mid >= 1

    asyncio.run(go())


def test_symbol_add_triggers_restart():
    """add_symbol → restart_event → 새 connection URL 에 신규 심볼 포함."""
    async def go():
        msg = json.dumps({
            "stream": "btcusdt@aggTrade",
            "data": {"e": "aggTrade", "s": "BTCUSDT", "p": "1", "q": "1", "m": False, "T": 1},
        })
        factory = lambda: _FakeWebSocket(messages=[msg], raise_after=1)
        fake_mod = _FakeWebsocketsModule(factory)
        client = BinanceWSClient(symbols=["btcusdt"], websockets_module=fake_mod)
        await client.start()
        await asyncio.sleep(0.1)
        client.add_symbol("ethusdt")
        await asyncio.sleep(0.4)
        await client.stop()
        assert any("ethusdt@aggTrade" in u for u in fake_mod.urls)

    asyncio.run(go())


# ── infer_stream_from_payload (single-stream fallback) ──────────────────

def test_infer_stream_from_payload_recognizes_event_types():
    assert BinanceWSClient._infer_stream_from_payload(
        {"e": "aggTrade", "s": "BTCUSDT"}
    ) == "btcusdt@aggTrade"
    assert BinanceWSClient._infer_stream_from_payload(
        {"e": "forceOrder", "s": "ETHUSDT"}
    ) == "ethusdt@forceOrder"
    assert BinanceWSClient._infer_stream_from_payload(
        {"e": "depthUpdate", "s": "BTCUSDT"}
    ) == "btcusdt@depth"
    assert BinanceWSClient._infer_stream_from_payload(
        {"e": "markPriceUpdate", "s": "BTCUSDT"}
    ) == "btcusdt@markPrice"
    assert BinanceWSClient._infer_stream_from_payload({}) is None
    assert BinanceWSClient._infer_stream_from_payload({"e": "unknown", "s": "X"}) is None
