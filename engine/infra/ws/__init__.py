"""Tier 1 event-driven WebSocket infrastructure for Binance USD-M Futures.

신규 모듈 (2026-05-23):
- `binance_ws_client.BinanceWSClient`: asyncio-native combined-stream WS 클라이언트.
  - aggTrade / depth / forceOrder / kline / markPrice 다중 stream 동시 구독.
  - 자동 재연결 (지수 backoff 1/2/4/8/30s), 24h heartbeat reconnect, 런타임 symbol add/remove.
  - 이벤트별 콜백 (`on_trade` / `on_depth` / `on_force_order` / `on_kline` / `on_mark_price`).

- `event_dispatcher.EventDispatcher`: 들어온 WS 이벤트를 tier로 분류 + 핸들러 라우팅.
  - Tier 1 (즉시 실행): forceOrder, depth extreme OBI, markPrice spike.
  - Tier 2 (1m cycle): kline_1m close.
  - Tier 3 (slow):     kline_15m close.
  - asyncio.Queue 백프레셔 (queue full → drop policy / metrics).

기존 `engine.observe.scanner.binance_ws_client.BinanceWSClient` 는 thread+cache 기반의
저지연 mark/aggTrade 캐시용으로 유지됩니다 (백워드 호환). 본 모듈은 새 이벤트 드리븐
파이프라인을 위한 분리 인프라입니다.
"""

from engine.infra.ws.binance_ws_client import (
    BinanceWSClient,
    StreamEvent,
    StreamType,
    DEFAULT_WS_BASE_TESTNET,
    DEFAULT_WS_BASE_MAINNET,
)
from engine.infra.ws.event_dispatcher import (
    EventDispatcher,
    EventTier,
    DispatchedEvent,
    DropPolicy,
)

__all__ = [
    "BinanceWSClient",
    "StreamEvent",
    "StreamType",
    "DEFAULT_WS_BASE_TESTNET",
    "DEFAULT_WS_BASE_MAINNET",
    "EventDispatcher",
    "EventTier",
    "DispatchedEvent",
    "DropPolicy",
]
