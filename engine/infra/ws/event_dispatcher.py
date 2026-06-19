"""WS 이벤트 dispatcher — Tier 분류 + 핸들러 라우팅 + 백프레셔.

설계 (2026-05-23):
- BinanceWSClient → on_*() 콜백 → dispatcher.enqueue(event)
- dispatcher 백그라운드 worker(asyncio.Task) → tier 분류 → 등록된 핸들러 호출.
- asyncio.Queue(maxsize=N) 백프레셔: queue full 시 drop policy (oldest / newest).

Tier 분류 (이벤트 의미론 기반):
- Tier 1 (즉시):    forceOrder / depth (extreme OBI) / markPrice (펀딩 spike)
- Tier 2 (1m):      kline_1m close 이벤트
- Tier 3 (slow):    kline_5m / kline_15m / kline_3m close

Depth/markPrice 는 default Tier 1 — 단, dispatcher 호출자가 별도 사전 필터링 후
넘기는 패턴 권장 (depth raw 100ms × N symbols 부하 문제). 본 dispatcher 는
경량 라우터 역할만 수행하고 시그널 계산은 핸들러에 위임합니다.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable, Dict, List, Optional, Union

from engine.infra.ws.binance_ws_client import StreamEvent, StreamType

logger = logging.getLogger(__name__)


# ── tier / drop policy enums ───────────────────────────────────────────

class EventTier(str, Enum):
    TIER1 = "tier1"   # 즉시 (강제청산, depth, mark)
    TIER2 = "tier2"   # 1m candle close
    TIER3 = "tier3"   # 5m+ candle close


class DropPolicy(str, Enum):
    DROP_NEWEST = "drop_newest"   # 새 이벤트 거부 (queue full)
    DROP_OLDEST = "drop_oldest"   # 가장 오래된 이벤트 폐기 후 push


# ── dispatched event wrapper ────────────────────────────────────────────

@dataclass
class DispatchedEvent:
    """tier 분류 + 메타 정보 포함."""
    tier: EventTier
    event: StreamEvent


# 핸들러 타입
TierHandler = Callable[[DispatchedEvent], Union[None, Awaitable[None]]]


# ── 환경변수 ────────────────────────────────────────────────────────────

def _queue_maxsize() -> int:
    try:
        return int(os.environ.get("CRYPTO_WS_QUEUE_MAXSIZE", "10000"))
    except (TypeError, ValueError):
        return 10000


# kline interval → tier 매핑
_KLINE_TIER: Dict[str, EventTier] = {
    "1m": EventTier.TIER2,
    "3m": EventTier.TIER3,
    "5m": EventTier.TIER3,
    "15m": EventTier.TIER3,
    "30m": EventTier.TIER3,
    "1h": EventTier.TIER3,
}


def classify_tier(ev: StreamEvent) -> EventTier:
    """이벤트 → tier 분류 (의미론).

    - forceOrder / markPrice : Tier 1 (즉시)
    - depth                  : Tier 1 (raw 100ms — 호출자가 사전 필터 권장)
    - aggTrade               : Tier 1 (체결 즉시)
    - kline closed?
        - kline_1m close = Tier 2
        - kline_5m+ close = Tier 3
        - kline open (not closed) = Tier 3 (관망)
    """
    st = ev.stream_type
    if st in (StreamType.FORCE_ORDER, StreamType.MARK_PRICE, StreamType.DEPTH, StreamType.AGG_TRADE):
        return EventTier.TIER1
    if st == StreamType.KLINE:
        # Binance kline payload: {"k": {"i": "<interval>", "x": <is_closed bool>}}
        kdata = ev.payload.get("k") if isinstance(ev.payload, dict) else None
        if not isinstance(kdata, dict):
            return EventTier.TIER3
        is_closed = bool(kdata.get("x", False))
        interval = str(kdata.get("i", "")).lower()
        tier = _KLINE_TIER.get(interval, EventTier.TIER3)
        if not is_closed:
            # 미마감 candle 은 슬로우 tier 로 (대량 noise 방지)
            return EventTier.TIER3
        return tier
    return EventTier.TIER3


# ── Dispatcher 본체 ─────────────────────────────────────────────────────

class EventDispatcher:
    """asyncio.Queue 기반 백프레셔 dispatcher.

    사용 예:
        disp = EventDispatcher()
        disp.register_handler(EventTier.TIER1, my_urgent_handler)
        await disp.start()
        ws.on_force_order(disp.enqueue)
        ...
        await disp.stop()
    """

    def __init__(
        self,
        maxsize: Optional[int] = None,
        drop_policy: DropPolicy = DropPolicy.DROP_OLDEST,
    ) -> None:
        self._maxsize = maxsize if maxsize is not None else _queue_maxsize()
        if self._maxsize <= 0:
            raise ValueError("maxsize must be > 0")
        self._drop_policy = drop_policy
        # Python 3.9 호환: asyncio.Queue 는 event loop 컨텍스트가 있을 때만 안전하게 생성됨.
        # 첫 사용 시점에 지연 초기화 (enqueue 또는 start 호출 시).
        self._queue: Optional[asyncio.Queue] = None
        self._handlers: Dict[EventTier, List[TierHandler]] = {t: [] for t in EventTier}
        self._worker_task: Optional[asyncio.Task] = None
        self._running = False
        # metrics
        self._dropped = 0
        self._enqueued = 0
        self._processed = 0

    # ── handler registry ────────────────────────────────────────

    def register_handler(self, tier: EventTier, handler: TierHandler) -> None:
        self._handlers[tier].append(handler)

    def clear_handlers(self, tier: Optional[EventTier] = None) -> None:
        if tier is None:
            for t in EventTier:
                self._handlers[t].clear()
        else:
            self._handlers[tier].clear()

    # ── enqueue (sync or async) ─────────────────────────────────

    def _ensure_queue(self) -> asyncio.Queue:
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self._maxsize)
        return self._queue

    def enqueue(self, ev: StreamEvent) -> bool:
        """동기 enqueue (WS 핸들러에서 직접 호출 가능).

        Returns True if enqueued, False if dropped (queue full + drop_newest).
        Raises 없음 (백프레셔는 dispatcher 내부에서 silent drop).
        """
        q = self._ensure_queue()
        tier = classify_tier(ev)
        d_ev = DispatchedEvent(tier=tier, event=ev)
        try:
            q.put_nowait(d_ev)
            self._enqueued += 1
            return True
        except asyncio.QueueFull:
            if self._drop_policy == DropPolicy.DROP_NEWEST:
                self._dropped += 1
                logger.debug("queue full, drop newest (tier=%s symbol=%s)",
                             tier.value, ev.symbol)
                return False
            # DROP_OLDEST: 가장 오래된 item 제거 후 put
            try:
                _ = q.get_nowait()
                q.task_done()
                self._dropped += 1
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(d_ev)
                self._enqueued += 1
                return True
            except asyncio.QueueFull:
                self._dropped += 1
                return False

    # ── lifecycle ───────────────────────────────────────────────

    async def start(self) -> None:
        if self._running:
            return
        self._ensure_queue()
        self._running = True
        self._worker_task = asyncio.create_task(self._worker_loop(), name="dispatcher-worker")

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        # sentinel 으로 worker 깨우기
        if self._queue is not None:
            try:
                self._queue.put_nowait(None)  # type: ignore[arg-type]
            except asyncio.QueueFull:
                pass
        if self._worker_task is not None:
            try:
                await asyncio.wait_for(self._worker_task, timeout=3.0)
            except asyncio.TimeoutError:
                self._worker_task.cancel()
                try:
                    await self._worker_task
                except (asyncio.CancelledError, Exception):
                    pass

    async def _worker_loop(self) -> None:
        while self._running or not self._queue.empty():
            try:
                item = await self._queue.get()
            except asyncio.CancelledError:
                break
            if item is None:
                # sentinel
                try:
                    self._queue.task_done()
                except ValueError:
                    pass
                if not self._running:
                    break
                continue
            try:
                await self._dispatch_one(item)
            except Exception as exc:
                logger.warning("dispatch_one failed (tier=%s): %s",
                               item.tier.value, exc)
            finally:
                try:
                    self._queue.task_done()
                except ValueError:
                    pass
                self._processed += 1

    async def _dispatch_one(self, d_ev: DispatchedEvent) -> None:
        for handler in self._handlers.get(d_ev.tier, []):
            try:
                result = handler(d_ev)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                logger.warning("handler failed (tier=%s symbol=%s): %s",
                               d_ev.tier.value, d_ev.event.symbol, exc)

    # ── metrics ─────────────────────────────────────────────────

    @property
    def metrics(self) -> Dict[str, int]:
        return {
            "enqueued": self._enqueued,
            "processed": self._processed,
            "dropped": self._dropped,
            "queue_size": self._queue.qsize() if self._queue is not None else 0,
            "queue_maxsize": self._maxsize,
        }

    @property
    def queue_size(self) -> int:
        return self._queue.qsize() if self._queue is not None else 0
