"""Binance USD-M Futures WebSocket 클라이언트 (Step 18, Refs: #1 #6 #9).

REST 폴링 대비:
- 마크 프라이스 latency 1~5초 → 100ms
- aggTrades 실시간 수신 → 정확한 CVD/OFI 계산
- depth 실시간 → orderbook asymmetry 즉시 감지

구조:
- asyncio 기반 WS는 백그라운드 데몬 스레드에서 실행
- 메시지를 thread-safe 캐시(`_LatestCache`)에 저장
- 봇 메인(동기 코드)은 캐시 조회만 (`get_mark_price`, `get_recent_trades`)
- 봇 종료 시 `stop()` 호출 (graceful disconnect)

사용 예:
    client = BinanceWSClient(symbols=["btcusdt"])
    client.start_markprice()
    ...
    mp = client.get_mark_price("BTCUSDT")
    client.stop()

데이터 신선도:
- mark price: 1초 갱신
- aggTrades: 실시간 (체결마다)
- 캐시 last_updated 확인하여 stale 시 REST fallback (운영자 책임)

테스트 가능성: WS 연결 자체는 통합 테스트 영역. 본 모듈은 인터페이스 + 캐시 로직만 단위 테스트.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


# 두 endpoint 지원:
# - mainnet: wss://fstream.binance.com/ws (일부 한국 ISP에서 차단됨)
# - testnet: wss://stream.binancefuture.com/ws (paper/binance_virtual 모드 기본)
# CLAUDE.md §2 실거래 차단 정책에 따라 testnet 우선.
_WS_BASE_TESTNET = "wss://stream.binancefuture.com/ws"
_WS_BASE_MAINNET = "wss://fstream.binance.com/ws"
_WS_BASE_DEFAULT = _WS_BASE_TESTNET   # 기본 testnet
_PING_INTERVAL = 180   # Binance 권장 (10분 안에 pong 안 보내면 끊김)
_RECV_TIMEOUT = 30
_RECONNECT_BACKOFF = (1, 2, 5, 10, 30)


# ── Thread-safe 캐시 ────────────────────────────────────────────────────

@dataclass
class _MarkPriceCache:
    price: float = 0.0
    funding_rate: float = 0.0
    next_funding_ts: int = 0
    updated_at: float = 0.0


@dataclass
class _AggTrade:
    price: float
    qty: float
    is_buyer_maker: bool   # True면 매도 우세 (taker가 sell)
    ts_ms: int
    agg_id: int = -1       # Binance aggTradeId("a") — 심볼별 단조증가. -1=미상(dedup 불가)


class _LatestCache:
    """봇 메인 thread에서 읽고, WS thread에서 쓰는 thread-safe 캐시."""

    def __init__(self, max_trades_per_symbol: int = 500):
        self._lock = threading.Lock()
        self._mark_prices: Dict[str, _MarkPriceCache] = {}
        self._trades: Dict[str, deque] = {}
        self._max_trades = max_trades_per_symbol
        # D-4a 선결 ②(2026-06-23): 재연결/중복배달 aggTrade dedup.
        # 심볼별 마지막 수용 aggTradeId. agg_id <= last → 중복 → skip(CVD 이중집계 차단).
        self._last_agg_id: Dict[str, int] = {}

    def update_mark(self, symbol: str, price: float, funding: float, next_funding_ts: int) -> None:
        with self._lock:
            self._mark_prices[symbol.upper()] = _MarkPriceCache(
                price=price, funding_rate=funding,
                next_funding_ts=next_funding_ts, updated_at=time.time(),
            )

    def add_trade(self, symbol: str, trade: _AggTrade) -> bool:
        """aggTrade 누적. 중복(이미 본 agg_id) 이면 skip 하고 False 반환.

        Returns:
            True  = 신규 수용(append 됨) → 하류(CVD accumulator) 누적 가능.
            False = 중복/역행 agg_id → skip → 하류도 누적 금지(이중집계 차단).
        """
        with self._lock:
            sym = symbol.upper()
            # dedup: agg_id 알려졌고(>=0) 마지막 수용분 이하면 중복 → 거부.
            if trade.agg_id >= 0:
                last = self._last_agg_id.get(sym, -1)
                if trade.agg_id <= last:
                    return False
                self._last_agg_id[sym] = trade.agg_id
            if sym not in self._trades:
                self._trades[sym] = deque(maxlen=self._max_trades)
            self._trades[sym].append(trade)
            return True

    def get_mark(self, symbol: str) -> Optional[_MarkPriceCache]:
        with self._lock:
            return self._mark_prices.get(symbol.upper())

    def get_recent_trades(self, symbol: str, limit: int = 100) -> List[_AggTrade]:
        with self._lock:
            buf = self._trades.get(symbol.upper())
            if not buf:
                return []
            return list(buf)[-limit:]


# ── WS 클라이언트 ──────────────────────────────────────────────────────

class BinanceWSClient:
    """백그라운드 스레드 + asyncio 기반 WS 클라이언트.

    Limitations:
    - 한 인스턴스가 한 stream만 처리 (markprice / aggTrade 등 별도 인스턴스)
    - 자동 재연결 (exponential backoff)
    - graceful shutdown via stop()
    """

    def __init__(self, symbols: List[str], base_url: str = _WS_BASE_DEFAULT) -> None:
        self.symbols = [s.lower() for s in symbols]
        self.base_url = base_url
        self.cache = _LatestCache()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._active_tasks: list = []
        self._kline_callbacks: list = []
        self._cb_lock = threading.Lock()

    # ─ public API ─────────────────────────────────────────────

    def add_kline_callback(self, cb) -> None:
        """kline 이벤트 수신 콜백 등록. cb(payload: dict) 시그니처."""
        with self._cb_lock:
            self._kline_callbacks.append(cb)

    def start(self, stream_types: List[str] = None) -> None:
        """선택한 stream type 시작 (모두 동일 thread/loop).

        Args:
            stream_types: ["markprice", "aggtrade", "kline_1m", "kline_3m"] 중 일부.
                None이면 ["markprice", "aggtrade"].
        """
        if stream_types is None:
            stream_types = ["markprice", "aggtrade"]

        streams: list = []
        handlers: list = []
        for st in stream_types:
            if st == "markprice":
                for s in self.symbols:
                    streams.append(f"{s}@markPrice@1s")
                    handlers.append(self._handle_markprice)
            elif st == "aggtrade":
                for s in self.symbols:
                    streams.append(f"{s}@aggTrade")
                    handlers.append(self._handle_aggtrade)
            elif st.startswith("kline_"):
                interval = st[len("kline_"):]  # "1m", "3m", ...
                for s in self.symbols:
                    streams.append(f"{s}@kline_{interval}")
                    handlers.append(self._handle_kline)
            else:
                logger.warning("unknown stream type: %s", st)

        if not streams:
            return
        if self._thread is not None and self._thread.is_alive():
            logger.warning("BinanceWSClient already running")
            return

        self._start_streams(streams, handlers)

    def start_markprice(self) -> None:
        """[Deprecated] start(["markprice"]) 권장. 단일 stream 호환용."""
        self.start(["markprice"])

    def start_aggtrade(self) -> None:
        """[Deprecated] start(["aggtrade"]) 권장."""
        self.start(["aggtrade"])

    def stop(self) -> None:
        """graceful shutdown."""
        self._stop_event.set()
        # task cancel + loop close는 _run_streams 안에서 자체 처리
        if self._thread is not None:
            self._thread.join(timeout=5)
        logger.info("BinanceWSClient stopped")

    def get_mark_price(self, symbol: str) -> Optional[float]:
        m = self.cache.get_mark(symbol)
        return m.price if m else None

    def get_funding_rate(self, symbol: str) -> Optional[float]:
        m = self.cache.get_mark(symbol)
        return m.funding_rate if m else None

    def get_recent_trades(self, symbol: str, limit: int = 100) -> list:
        return self.cache.get_recent_trades(symbol, limit)

    def get_mark_price_fresh(self, symbol: str, max_age_sec: float = 5.0) -> Optional[float]:
        """S1-4 B: stale(max_age 초과) markPrice 는 None 반환 → 호출자가 REST fallback.
        markPrice@1s 라 5초 초과면 outage/지연 의심(codex: mark 는 trigger 보조)."""
        m = self.cache.get_mark(symbol)
        if m is None or m.price <= 0:
            return None
        if time.time() - m.updated_at > max_age_sec:
            return None
        return m.price

    def get_last_trade_price_fresh(self, symbol: str, max_age_sec: float = 10.0) -> Optional[float]:
        """S1-4 B: aggTrade 최신 체결가(차트 lastPrice 대용) — ts_ms stale(max_age 초과)
        시 None → REST fallback. outage 중 버퍼된 오래된 trade 거부(IMP-295 동일 기준)."""
        trades = self.cache.get_recent_trades(symbol, 1)
        if not trades:
            return None
        t = trades[-1]
        try:
            px = float(getattr(t, "price", 0.0) or 0.0)
            ts_ms = float(getattr(t, "ts_ms", 0.0) or 0.0)
        except (TypeError, ValueError):
            return None
        if px <= 0 or ts_ms <= 0:
            return None
        if time.time() - ts_ms / 1000.0 > max_age_sec:
            return None
        return px

    # ─ internal ───────────────────────────────────────────────

    def _start_streams(self, streams: List[str], handlers) -> None:
        """handlers can be a single handler or list of handlers matching streams."""
        if not isinstance(handlers, list):
            handlers = [handlers] * len(streams)
        assert len(streams) == len(handlers)

        def runner():
            try:
                self._loop = asyncio.new_event_loop()
                asyncio.set_event_loop(self._loop)
                self._loop.run_until_complete(self._run_streams(streams, handlers))
                # graceful 종료: 남은 task 취소 + close
                pending = [t for t in self._active_tasks if not t.done()]
                for t in pending:
                    t.cancel()
                try:
                    self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception:
                    pass
                self._loop.close()
            except Exception as exc:
                logger.error("WS thread crashed: %s", exc)

        self._thread = threading.Thread(target=runner, daemon=True, name="binance-ws")
        self._thread.start()

    async def _run_streams(self, streams: List[str], handlers: list) -> None:
        tasks = [
            asyncio.create_task(self._stream_loop(s, h))
            for s, h in zip(streams, handlers)
        ]
        self._active_tasks = tasks
        # _stop_event 감시용 sentinel task
        async def _watch_stop():
            while not self._stop_event.is_set():
                await asyncio.sleep(0.5)
        watch_task = asyncio.create_task(_watch_stop())
        try:
            done, _ = await asyncio.wait(
                [*tasks, watch_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
        except Exception as exc:
            logger.error("stream wait failed: %s", exc)
        finally:
            watch_task.cancel()

    async def _stream_loop(self, stream: str, handler) -> None:
        """단일 stream 연결 + 자동 재연결."""
        import websockets  # asyncio websocket
        url = f"{self.base_url}/{stream}"
        attempt = 0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    url,
                    ping_interval=_PING_INTERVAL,
                    open_timeout=10,
                ) as ws:
                    logger.info("WS connected: %s", stream)
                    attempt = 0
                    while not self._stop_event.is_set():
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=_RECV_TIMEOUT)
                            data = json.loads(msg)
                            handler(data)
                        except asyncio.TimeoutError:
                            continue  # ping/pong은 라이브러리가 자동 처리
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                delay = _RECONNECT_BACKOFF[min(attempt, len(_RECONNECT_BACKOFF) - 1)]
                logger.warning("WS %s disconnected (%s), reconnect in %ds", stream, exc, delay)
                attempt += 1
                await asyncio.sleep(delay)
        logger.info("WS %s loop exited", stream)

    def _handle_markprice(self, data: dict) -> None:
        sym = data.get("s", "")
        if not sym:
            return
        try:
            price = float(data.get("p", 0))
            funding = float(data.get("r", 0))
            next_ts = int(data.get("T", 0))
            self.cache.update_mark(sym, price, funding, next_ts)
        except (TypeError, ValueError) as exc:
            logger.debug("markprice parse failed: %s", exc)

    def _handle_kline(self, data: dict) -> None:
        with self._cb_lock:
            cbs = list(self._kline_callbacks)
        for cb in cbs:
            try:
                cb(data)
            except Exception as exc:  # noqa: BLE001
                logger.debug("kline callback error: %s", exc)

    def _handle_aggtrade(self, data: dict) -> None:
        sym = data.get("s", "")
        if not sym:
            return
        try:
            trade = _AggTrade(
                price=float(data.get("p", 0)),
                qty=float(data.get("q", 0)),
                is_buyer_maker=bool(data.get("m", False)),
                ts_ms=int(data.get("T", 0)),
                agg_id=int(data.get("a", -1)),  # D-4a ②: dedup 키
            )
            # dedup: cache 가 신규(True)일 때만 하류(CVD accumulator) 누적 — 중복 이중집계 차단.
            accepted = self.cache.add_trade(sym, trade)
            if not accepted:
                return
            # IMP-005: WebSocket CVD Accumulator 누적 (15m + 1h bucket)
            # default OFF (settings.use_websocket_cvd) — accumulator는 항상 누적해 두고,
            # 시그널 엔진에서 옵션 따라 사용 여부 결정. 누적 비용은 미미 (dict 업데이트).
            try:
                from engine.observe.scanner.cvd_accumulator import get_global_accumulator
                get_global_accumulator().add_trade(
                    symbol=sym,
                    price=trade.price,
                    qty=trade.qty,
                    is_buyer_maker=trade.is_buyer_maker,
                    ts_ms=trade.ts_ms,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("CVD accumulator update failed: %s", exc)
        except (TypeError, ValueError) as exc:
            logger.debug("aggtrade parse failed: %s", exc)


# ── Real-time CVD (캐시된 aggTrades 기반) ──────────────────────────────

def compute_realtime_cvd(trades: List, lookback_seconds: int = 60) -> float:
    """최근 N초 aggTrades에서 정확한 CVD 계산.

    is_buyer_maker=False → taker는 buyer (공격 매수, +qty)
    is_buyer_maker=True  → taker는 seller (공격 매도, -qty)
    """
    if not trades:
        return 0.0
    cutoff_ms = int(time.time() * 1000) - lookback_seconds * 1000
    delta = 0.0
    for t in trades:
        if t.ts_ms < cutoff_ms:
            continue
        if t.is_buyer_maker:
            delta -= t.qty
        else:
            delta += t.qty
    return delta
