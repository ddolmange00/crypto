"""engine/infra/ws/event_dispatcher.py 단위 테스트.

asyncio.Queue 백프레셔 + tier 분류 + handler 라우팅 + drop policy 검증.
pytest-asyncio 미설치 → asyncio.run() 래퍼 패턴.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.infra.ws.binance_ws_client import StreamEvent, StreamType
from engine.infra.ws.event_dispatcher import (
    DispatchedEvent,
    DropPolicy,
    EventDispatcher,
    EventTier,
    classify_tier,
)


def _ev(stream_type: StreamType, symbol: str = "BTCUSDT", payload: dict = None) -> StreamEvent:
    return StreamEvent(
        stream_type=stream_type, symbol=symbol,
        payload=payload or {}, received_ts=1.0,
        raw_stream=f"{symbol.lower()}@{stream_type.value}",
    )


# ── classify_tier ───────────────────────────────────────────────────────

def test_classify_tier_force_order_is_tier1():
    assert classify_tier(_ev(StreamType.FORCE_ORDER)) == EventTier.TIER1


def test_classify_tier_mark_price_is_tier1():
    assert classify_tier(_ev(StreamType.MARK_PRICE)) == EventTier.TIER1


def test_classify_tier_depth_is_tier1():
    assert classify_tier(_ev(StreamType.DEPTH)) == EventTier.TIER1


def test_classify_tier_kline_1m_closed_is_tier2():
    ev = _ev(StreamType.KLINE, payload={"k": {"i": "1m", "x": True}})
    assert classify_tier(ev) == EventTier.TIER2


def test_classify_tier_kline_15m_closed_is_tier3():
    ev = _ev(StreamType.KLINE, payload={"k": {"i": "15m", "x": True}})
    assert classify_tier(ev) == EventTier.TIER3


def test_classify_tier_kline_unclosed_is_tier3():
    ev = _ev(StreamType.KLINE, payload={"k": {"i": "1m", "x": False}})
    assert classify_tier(ev) == EventTier.TIER3


def test_classify_tier_kline_malformed_payload_defaults_to_tier3():
    ev = _ev(StreamType.KLINE, payload={})
    assert classify_tier(ev) == EventTier.TIER3


# ── dispatcher 기본 라우팅 ──────────────────────────────────────────────

def test_dispatcher_routes_to_correct_tier():
    async def go():
        disp = EventDispatcher(maxsize=100)
        tier1_received = []
        tier2_received = []
        disp.register_handler(EventTier.TIER1, lambda d: tier1_received.append(d))
        disp.register_handler(EventTier.TIER2, lambda d: tier2_received.append(d))

        await disp.start()
        disp.enqueue(_ev(StreamType.FORCE_ORDER))
        disp.enqueue(_ev(StreamType.KLINE, payload={"k": {"i": "1m", "x": True}}))
        await asyncio.sleep(0.1)
        await disp.stop()

        assert len(tier1_received) == 1
        assert tier1_received[0].event.stream_type == StreamType.FORCE_ORDER
        assert len(tier2_received) == 1

    asyncio.run(go())


def test_dispatcher_async_handler():
    async def go():
        disp = EventDispatcher(maxsize=10)
        seen = []

        async def async_h(d: DispatchedEvent):
            await asyncio.sleep(0)
            seen.append(d.event.symbol)

        disp.register_handler(EventTier.TIER1, async_h)
        await disp.start()
        disp.enqueue(_ev(StreamType.FORCE_ORDER, symbol="ETHUSDT"))
        await asyncio.sleep(0.1)
        await disp.stop()
        assert seen == ["ETHUSDT"]

    asyncio.run(go())


# ── 백프레셔 / drop policy ─────────────────────────────────────────────

def test_queue_full_drop_newest():
    """worker 안 띄우고 enqueue 만 호출 → maxsize 초과 시 drop_newest 로 거부."""
    async def go():
        disp = EventDispatcher(maxsize=2, drop_policy=DropPolicy.DROP_NEWEST)
        assert disp.enqueue(_ev(StreamType.FORCE_ORDER)) is True
        assert disp.enqueue(_ev(StreamType.FORCE_ORDER)) is True
        assert disp.enqueue(_ev(StreamType.FORCE_ORDER)) is False
        m = disp.metrics
        assert m["enqueued"] == 2
        assert m["dropped"] == 1
        assert m["queue_size"] == 2

    asyncio.run(go())


def test_queue_full_drop_oldest():
    async def go():
        disp = EventDispatcher(maxsize=2, drop_policy=DropPolicy.DROP_OLDEST)
        assert disp.enqueue(_ev(StreamType.FORCE_ORDER, symbol="A")) is True
        assert disp.enqueue(_ev(StreamType.FORCE_ORDER, symbol="B")) is True
        assert disp.enqueue(_ev(StreamType.FORCE_ORDER, symbol="C")) is True
        m = disp.metrics
        assert m["queue_size"] == 2
        assert m["dropped"] == 1
        # 남은 큐: B, C
        seen = []
        disp.register_handler(EventTier.TIER1, lambda d: seen.append(d.event.symbol))
        await disp.start()
        await asyncio.sleep(0.1)
        await disp.stop()
        assert seen == ["B", "C"]

    asyncio.run(go())


# ── handler 예외 격리 ───────────────────────────────────────────────────

def test_handler_exception_isolated():
    async def go():
        disp = EventDispatcher(maxsize=10)
        seen = []

        def boom(_d):
            raise RuntimeError("crash")

        def good(d):
            seen.append(d.event.symbol)

        disp.register_handler(EventTier.TIER1, boom)
        disp.register_handler(EventTier.TIER1, good)
        await disp.start()
        disp.enqueue(_ev(StreamType.FORCE_ORDER, symbol="X"))
        await asyncio.sleep(0.1)
        await disp.stop()
        assert seen == ["X"]

    asyncio.run(go())


# ── clear_handlers / metrics ────────────────────────────────────────────

def test_clear_handlers_all():
    disp = EventDispatcher(maxsize=10)
    disp.register_handler(EventTier.TIER1, lambda d: None)
    disp.register_handler(EventTier.TIER2, lambda d: None)
    disp.clear_handlers()
    assert disp._handlers[EventTier.TIER1] == []
    assert disp._handlers[EventTier.TIER2] == []


def test_clear_handlers_single_tier():
    disp = EventDispatcher(maxsize=10)
    disp.register_handler(EventTier.TIER1, lambda d: None)
    disp.register_handler(EventTier.TIER2, lambda d: None)
    disp.clear_handlers(EventTier.TIER1)
    assert disp._handlers[EventTier.TIER1] == []
    assert len(disp._handlers[EventTier.TIER2]) == 1


def test_init_rejects_zero_maxsize():
    with pytest.raises(ValueError):
        EventDispatcher(maxsize=0)


def test_metrics_processed_count():
    async def go():
        disp = EventDispatcher(maxsize=10)
        disp.register_handler(EventTier.TIER1, lambda d: None)
        await disp.start()
        for _ in range(5):
            disp.enqueue(_ev(StreamType.FORCE_ORDER))
        await asyncio.sleep(0.1)
        await disp.stop()
        m = disp.metrics
        assert m["processed"] == 5
        assert m["enqueued"] == 5
        assert m["dropped"] == 0

    asyncio.run(go())
