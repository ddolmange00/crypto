"""Binance USD-M Futures WebSocket 이벤트 드리븐 클라이언트.

설계 의도 (2026-05-23, 사용자 명시 "5분 polling 은 말이 안 됨. 1분 1초가 중요"):
- 전통적 REST polling (5분 cycle) → push 기반 즉시 반응 아키텍처 전환.
- 코인 단타 = market microstructure 의존 → forceOrder/depth/aggTrade 즉시 수신.
- NautilusTrader 패턴 참조 (보고서 §3.3): event-driven core + asyncio queue.

기존 `engine.observe.scanner.binance_ws_client.BinanceWSClient` 와의 차이:
- 본 모듈은 **asyncio-native** (별도 thread 없음, 호출자가 asyncio 컨텍스트 보유).
- combined stream 한 connection 으로 다중 stream 처리 (Binance 한도 효율).
- 이벤트 콜백 등록 패턴 (5종 stream type 별 callback).
- 캐시 보관 책임 없음 — 콜백 수신자가 직접 처리 (`event_dispatcher` 등).

Binance Futures 공식 endpoint:
- mainnet: wss://fstream.binance.com/stream?streams=<s>@<ch>/<s>@<ch>...
- testnet: wss://stream.binancefuture.com/stream?streams=...

지원 stream:
- aggTrade           : 실시간 체결 (TFI/CVD)
- depth20@100ms      : 100ms 호가창 상위 20 (OBI)
- forceOrder         : 청산 이벤트 (Tier 1 즉시)
- kline_<i>          : 1m / 3m / 5m / 15m candle (close 시그널)
- markPrice@1s       : 1초 mark price + funding rate

자동 재연결: 지수 backoff (1/2/4/8/max 30 초). 24시간 정책 따라 강제 reconnect.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable, Dict, List, Optional, Set, Union

logger = logging.getLogger(__name__)


# ── 상수 / 설정 ─────────────────────────────────────────────────────────

DEFAULT_WS_BASE_MAINNET = "wss://fstream.binance.com"
DEFAULT_WS_BASE_TESTNET = "wss://stream.binancefuture.com"

# 한국 ISP 일부에서 mainnet 차단 → CLAUDE.md §2 paper/binance_virtual 정책 따라 testnet 기본.
DEFAULT_WS_BASE = DEFAULT_WS_BASE_TESTNET

_RECONNECT_BACKOFF_SEQ = (1.0, 2.0, 4.0, 8.0, 30.0)


def _reconnect_max_sec() -> float:
    try:
        return float(os.environ.get("CRYPTO_WS_RECONNECT_MAX_SEC", "30"))
    except (TypeError, ValueError):
        return 30.0


def _heartbeat_interval_sec() -> float:
    """24h 정책 (Binance) — 약간 짧게 reconnect하여 ungraceful drop 회피."""
    try:
        hours = float(os.environ.get("CRYPTO_WS_HEARTBEAT_INTERVAL_H", "23"))
    except (TypeError, ValueError):
        hours = 23.0
    return hours * 3600.0


# ── 이벤트 타입 / dataclass ────────────────────────────────────────────

class StreamType(str, Enum):
    AGG_TRADE = "aggTrade"
    DEPTH = "depth"
    FORCE_ORDER = "forceOrder"
    KLINE = "kline"
    MARK_PRICE = "markPrice"


@dataclass
class StreamEvent:
    """단일 WS 메시지를 파싱한 결과.

    - stream_type: 5종 enum.
    - symbol     : "BTCUSDT" (대문자, 정규화).
    - payload    : Binance 가 보낸 원본 data dict (e.g. {"s":..,"p":..,"q":..}).
    - received_ts: 클라이언트 수신 시각 (epoch sec, monotonic 아님).
    - raw_stream : 원본 stream 이름 (e.g. "btcusdt@kline_1m"). interval 추출 등.
    """

    stream_type: StreamType
    symbol: str
    payload: dict
    received_ts: float
    raw_stream: str


# 콜백 타입 alias — 동기 또는 async 모두 허용.
EventCallback = Callable[[StreamEvent], Union[None, Awaitable[None]]]


# ── 유틸 ────────────────────────────────────────────────────────────────

def _parse_stream_name(stream_name: str) -> Optional[StreamEvent]:
    """combined-stream 메시지의 'stream' 필드 ("btcusdt@kline_1m" 등) → (StreamType, symbol)."""
    if "@" not in stream_name:
        return None
    sym, _, ch = stream_name.partition("@")
    symbol = sym.upper()
    if ch == "aggTrade":
        return StreamType.AGG_TRADE, symbol
    if ch.startswith("depth"):
        return StreamType.DEPTH, symbol
    if ch == "forceOrder":
        return StreamType.FORCE_ORDER, symbol
    if ch.startswith("kline"):
        return StreamType.KLINE, symbol
    if ch.startswith("markPrice"):
        return StreamType.MARK_PRICE, symbol
    return None


def _build_stream_names(symbol: str, kline_intervals: List[str]) -> List[str]:
    """심볼별 표준 stream 5종 + (있으면) kline 추가."""
    s = symbol.lower()
    streams: List[str] = [
        f"{s}@aggTrade",
        f"{s}@depth20@100ms",
        f"{s}@forceOrder",
        f"{s}@markPrice@1s",
    ]
    for itv in kline_intervals:
        streams.append(f"{s}@kline_{itv}")
    return streams


# ── 클라이언트 본체 ────────────────────────────────────────────────────

class BinanceWSClient:
    """asyncio-native combined-stream 클라이언트.

    사용 예 (event loop 내부):
        client = BinanceWSClient(symbols=["btcusdt"], kline_intervals=["1m", "15m"])
        client.on_trade(my_trade_handler)
        client.on_force_order(my_liq_handler)
        await client.start()
        ...
        await client.stop()

    Symbol add/remove 는 런타임에 가능합니다 (`add_symbol` / `remove_symbol`).
    내부에서 connection 을 재구성합니다.
    """

    def __init__(
        self,
        symbols: List[str],
        kline_intervals: Optional[List[str]] = None,
        base_url: str = DEFAULT_WS_BASE,
        websockets_module=None,  # DI for tests
    ) -> None:
        if not symbols:
            raise ValueError("symbols must be non-empty")
        self._symbols: Set[str] = {s.lower() for s in symbols}
        self._kline_intervals: List[str] = list(kline_intervals or [])
        self._base_url = base_url.rstrip("/")
        self._ws_mod = websockets_module  # 테스트에서 fake 주입

        # 콜백 레지스트리 (stream type 별 다중 핸들러)
        self._handlers: Dict[StreamType, List[EventCallback]] = {st: [] for st in StreamType}

        # 내부 상태
        self._task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._restart_event: Optional[asyncio.Event] = None
        self._running = False
        self._connected = False
        self._reconnect_attempts = 0
        self._last_connect_ts = 0.0

    # ── 콜백 등록 ─────────────────────────────────────────────────

    def on_trade(self, cb: EventCallback) -> None:
        self._handlers[StreamType.AGG_TRADE].append(cb)

    def on_depth(self, cb: EventCallback) -> None:
        self._handlers[StreamType.DEPTH].append(cb)

    def on_force_order(self, cb: EventCallback) -> None:
        self._handlers[StreamType.FORCE_ORDER].append(cb)

    def on_kline(self, cb: EventCallback) -> None:
        self._handlers[StreamType.KLINE].append(cb)

    def on_mark_price(self, cb: EventCallback) -> None:
        self._handlers[StreamType.MARK_PRICE].append(cb)

    # ── symbol 관리 ───────────────────────────────────────────────

    def add_symbol(self, symbol: str) -> None:
        sym = symbol.lower()
        if sym in self._symbols:
            return
        self._symbols.add(sym)
        self._signal_restart()

    def remove_symbol(self, symbol: str) -> None:
        sym = symbol.lower()
        if sym not in self._symbols:
            return
        self._symbols.discard(sym)
        self._signal_restart()

    @property
    def symbols(self) -> List[str]:
        return sorted(self._symbols)

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def reconnect_attempts(self) -> int:
        return self._reconnect_attempts

    # ── 라이프사이클 ──────────────────────────────────────────────

    async def start(self) -> None:
        if self._running:
            logger.warning("BinanceWSClient already running")
            return
        self._running = True
        self._stop_event = asyncio.Event()
        self._restart_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_supervisor(), name="binance-ws-supervisor")

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                self._task.cancel()
                try:
                    await self._task
                except (asyncio.CancelledError, Exception):
                    pass
        self._connected = False

    # ── 내부 ──────────────────────────────────────────────────────

    def _signal_restart(self) -> None:
        if self._restart_event is not None:
            self._restart_event.set()

    def _build_url(self) -> str:
        streams: List[str] = []
        for sym in sorted(self._symbols):
            streams.extend(_build_stream_names(sym, self._kline_intervals))
        path = "/stream?streams=" + "/".join(streams)
        return f"{self._base_url}{path}"

    async def _run_supervisor(self) -> None:
        """재연결 + heartbeat + symbol-restart 통합 supervisor."""
        backoff_max = _reconnect_max_sec()
        hb_sec = _heartbeat_interval_sec()
        while self._running:
            url = self._build_url()
            try:
                await self._run_connection(url, hb_sec)
                # 정상 종료 (stop 또는 restart 신호) — restart 시 즉시 재연결
                if not self._running:
                    break
                # restart 신호 → 즉시 새 connection
                continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connected = False
                if not self._running:
                    break
                idx = min(self._reconnect_attempts, len(_RECONNECT_BACKOFF_SEQ) - 1)
                delay = min(_RECONNECT_BACKOFF_SEQ[idx], backoff_max)
                self._reconnect_attempts += 1
                logger.warning(
                    "WS disconnected (%s), reconnect in %.1fs (attempt=%d)",
                    exc, delay, self._reconnect_attempts,
                )
                # backoff sleep — stop 또는 restart 신호 발생 시 즉시 깨어남.
                stop_wait = asyncio.create_task(self._stop_event.wait())
                restart_wait = asyncio.create_task(self._restart_event.wait())
                try:
                    done, pending = await asyncio.wait(
                        [stop_wait, restart_wait],
                        timeout=delay,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for t in (stop_wait, restart_wait):
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(stop_wait, restart_wait, return_exceptions=True)
                if self._stop_event.is_set():
                    break
                if self._restart_event.is_set():
                    # symbol 변경 즉시 반영 → 다음 loop 에서 새 url build.
                    self._restart_event.clear()
                    continue
        logger.info("BinanceWSClient supervisor exited")

    async def _run_connection(self, url: str, hb_sec: float) -> None:
        ws_mod = self._ws_mod
        if ws_mod is None:
            import websockets as ws_mod  # type: ignore
        async with ws_mod.connect(url, open_timeout=10, ping_interval=180) as ws:
            self._connected = True
            self._reconnect_attempts = 0
            self._last_connect_ts = time.time()
            logger.info("WS connected (symbols=%d, streams/symbol=%d)",
                        len(self._symbols), 4 + len(self._kline_intervals))

            # 동시에 3가지 종료 신호 대기: stop / restart / heartbeat-timeout / recv
            stop_task = asyncio.create_task(self._stop_event.wait(), name="ws-stop-wait")
            restart_task = asyncio.create_task(self._restart_event.wait(), name="ws-restart-wait")
            recv_task = asyncio.create_task(self._recv_loop(ws), name="ws-recv-loop")
            hb_task = asyncio.create_task(asyncio.sleep(hb_sec), name="ws-heartbeat")

            try:
                done, pending = await asyncio.wait(
                    [stop_task, restart_task, recv_task, hb_task],
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                for t in (stop_task, restart_task, recv_task, hb_task):
                    if not t.done():
                        t.cancel()
                # gather cancel 결과 (예외 무시)
                await asyncio.gather(
                    stop_task, restart_task, recv_task, hb_task,
                    return_exceptions=True,
                )
                self._connected = False
                if self._restart_event is not None and self._restart_event.is_set():
                    self._restart_event.clear()

            # recv_task가 예외로 종료된 경우 supervisor에서 재시도하도록 raise.
            if recv_task in done:
                exc = recv_task.exception()
                if exc is not None and not isinstance(exc, asyncio.CancelledError):
                    raise exc

    async def _recv_loop(self, ws) -> None:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except (ValueError, TypeError):
                logger.debug("WS msg decode failed")
                continue
            # combined stream: {"stream": "<name>", "data": {...}}
            stream_name = msg.get("stream")
            data = msg.get("data")
            if not stream_name or not isinstance(data, dict):
                # single stream fallback (data 자체가 payload)
                if isinstance(msg, dict) and "e" in msg:
                    data = msg
                    stream_name = self._infer_stream_from_payload(data)
                if not stream_name or data is None:
                    continue
            parsed = _parse_stream_name(stream_name)
            if parsed is None:
                continue
            stream_type, symbol = parsed
            ev = StreamEvent(
                stream_type=stream_type,
                symbol=symbol,
                payload=data,
                received_ts=time.time(),
                raw_stream=stream_name,
            )
            await self._dispatch(ev)

    @staticmethod
    def _infer_stream_from_payload(data: dict) -> Optional[str]:
        """single-stream 모드 메시지의 event-type 코드(`e`) → 임의 stream 이름 합성."""
        et = data.get("e")
        sym = (data.get("s") or "").lower()
        if not et or not sym:
            return None
        if et == "aggTrade":
            return f"{sym}@aggTrade"
        if et == "depthUpdate":
            return f"{sym}@depth"
        if et == "forceOrder":
            return f"{sym}@forceOrder"
        if et == "kline":
            return f"{sym}@kline"
        if et == "markPriceUpdate":
            return f"{sym}@markPrice"
        return None

    async def _dispatch(self, ev: StreamEvent) -> None:
        handlers = self._handlers.get(ev.stream_type, [])
        for cb in handlers:
            try:
                result = cb(ev)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                logger.warning("handler (%s) failed: %s", ev.stream_type.value, exc)
