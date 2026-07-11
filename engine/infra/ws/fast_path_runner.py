"""IMP-A1 (2026-05-25) — WS event-driven Fast Path Runner.

IMP-246 (2026-06-05): Tier1FundingCliff(markPrice) + Tier1LiquidationReentry(forceOrder) 배선.

5분 polling 메인 루프와 격리된 *push 기반* 신호 경로. ``CRYPTO_WS_FAST_PATH_ENABLED``
환경변수로만 활성 (default OFF, 격리 원칙).

구조:
    BinanceWSClient(depth20@100ms + aggTrade + markPrice@1s + forceOrder)
        ↓
    EventDispatcher(Tier1 우선 큐 + 백프레셔)
        ↓
    Tier1OBIExtremeSignal   (depth + TFI confluence)
    Tier1FundingCliffSignal (markPrice@1s → funding cliff contrarian)
    Tier1LiquidationReentrySignal (forceOrder → pending queue → poll loop)
        ↓
    user-provided signal_callback(TradeSignal)

bot.py 측은 ON 시 별도 daemon thread (asyncio loop) 으로 ``start_fast_path`` 호출.
종료는 ``runner.shutdown()``. 신호 콜백은 기존 폴링 경로와 동일 함수를 가리키도록
설계하여 executor/리스크 게이트 재사용.

본 모듈은 *입력 검증/콜백 dispatch* 만 책임지며 주문 실행은 콜백 측 책임.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from engine.observe.analysis.orderbook import compute_imbalance, compute_weighted_imbalance
from trade.strategy.engines.tier1_funding_cliff import (
    MarkPriceEvent,
    Tier1FundingCliffSignal,
)
from trade.strategy.engines.tier1_liquidation_reentry import (
    LiquidationEvent,
    Tier1LiquidationReentrySignal,
)
from trade.strategy.engines.tier1_obi_extreme import (
    DepthEvent,
    TradeFlowSample,
    Tier1OBIExtremeSignal,
)
from trade.strategy.engines.trend_pullback import TradeSignal
from engine.infra.ws.binance_ws_client import (
    BinanceWSClient,
    DEFAULT_WS_BASE,
    StreamEvent,
    StreamType,
)
from engine.infra.ws.event_dispatcher import DispatchedEvent, EventDispatcher, EventTier

logger = logging.getLogger(__name__)


def is_fast_path_enabled() -> bool:
    """WS fast path 활성 여부.

    D-4b(2026-06-23): default OFF→ON 으로 녹임. 텔레그램-only dormant → 단일 주문경로 합류
    (route_fast_path_signal_to_scenario) 완료 후 봇의 라이브 무기로 편입(단일 섀도우 시스템).
    paper 모드 skip·봇OFF 미기동·전 안전게이트(kill/grade/orphan)·virtual broker = 안전.
    운영 비활성 escape hatch = CRYPTO_WS_FAST_PATH_ENABLED=0.
    """
    raw = os.getenv("CRYPTO_WS_FAST_PATH_ENABLED", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _tfi_window_size() -> int:
    raw = os.getenv("CRYPTO_FAST_PATH_TFI_WINDOW", "100")
    try:
        v = int(raw)
        return v if v > 0 else 100
    except (TypeError, ValueError):
        return 100


def _liq_poll_interval_sec() -> float:
    try:
        return float(os.getenv("CRYPTO_LIQ_POLL_INTERVAL_SEC", "5"))
    except (TypeError, ValueError):
        return 5.0


def _funding_cooldown_sec() -> float:
    """FundingCliff 신호 per-symbol 쿨다운. markPrice@1s 무제한 발화 방지.
    Tier1Dispatcher 쿨다운과 동일 env 재사용. default 300s (5분)."""
    try:
        return float(os.getenv("CRYPTO_TIER1_COOLDOWN_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0


def _mark_price_max_age_sec() -> float:
    """mark_price 캐시 최대 유효시간. 초과 시 stale 로 간주해 liq poll skip. default 60s."""
    try:
        return float(os.getenv("CRYPTO_MARK_PRICE_MAX_AGE_SEC", "60"))
    except (TypeError, ValueError):
        return 60.0


@dataclass
class _SymbolTfiState:
    """심볼별 rolling TFI 윈도우 — taker buy/sell volume 누적."""
    buy_vol: float = 0.0
    sell_vol: float = 0.0
    samples: int = 0
    window: int = 100

    def add(self, qty: float, is_buyer_maker: bool) -> None:
        """aggTrade 1건 누적. is_buyer_maker=True → taker SELL, False → taker BUY."""
        if is_buyer_maker:
            self.sell_vol += qty
        else:
            self.buy_vol += qty
        self.samples += 1
        # rolling window: 윈도우 초과 시 비례 축소 (간단 ema-like 감쇠)
        if self.samples > self.window:
            decay = self.window / self.samples
            self.buy_vol *= decay
            self.sell_vol *= decay
            self.samples = self.window

    def tfi(self) -> float:
        total = self.buy_vol + self.sell_vol
        if total <= 0:
            return 0.0
        return (self.buy_vol - self.sell_vol) / total


SignalCallback = Callable[[TradeSignal], None]


class FastPathRunner:
    """asyncio-native WS fast-path orchestrator. 외부 thread에서 실행.

    핵심 책임:
    1. depth 이벤트 → bids/asks 파싱 → compute_imbalance → DepthEvent → OBI evaluator
    2. aggTrade 이벤트 → TFI 누적 → OBI evaluator.on_trade_flow
    3. markPrice@1s → MarkPriceEvent → FundingCliff evaluator (IMP-246)
    4. forceOrder → LiquidationEvent → LiquidationReentry queue (IMP-246)
    5. 주기 poll loop → 성숙한 LiquidationReentry pending 발화 (IMP-246)
    6. 발화 시 signal_callback 동기 호출 (콜백 측이 executor/risk gate 책임)
    """

    def __init__(
        self,
        symbols: List[str],
        signal_callback: SignalCallback,
        *,
        base_url: str = DEFAULT_WS_BASE,
        websockets_module=None,
        obi_levels: int = 10,
        evaluator: Optional[Tier1OBIExtremeSignal] = None,
        fund_signal: Optional[Tier1FundingCliffSignal] = None,
        liq_signal: Optional[Tier1LiquidationReentrySignal] = None,
    ) -> None:
        if not symbols:
            raise ValueError("symbols must be non-empty")
        if signal_callback is None:
            raise ValueError("signal_callback required")
        self._symbols = [s.upper() for s in symbols]
        self._signal_callback = signal_callback
        self._obi_levels = max(1, int(obi_levels))
        self._evaluator = evaluator or Tier1OBIExtremeSignal()
        self._fund_signal = fund_signal or Tier1FundingCliffSignal()
        self._liq_signal = liq_signal or Tier1LiquidationReentrySignal()
        self._tfi_window = _tfi_window_size()
        self._tfi_state: Dict[str, _SymbolTfiState] = {
            s: _SymbolTfiState(window=self._tfi_window) for s in self._symbols
        }
        # markPrice 캐시 — (price, received_ts_ms) 튜플.
        # liquidation poll loop 에서 최신 가격 제공 + stale 체크에 사용.
        self._last_mark_price: Dict[str, tuple] = {}  # symbol → (price, ts_ms)
        # FundingCliff per-symbol 쿨다운 — markPrice@1s 무제한 발화 방지 (S2 fix).
        self._fund_last_fire_ms: Dict[str, int] = {}
        self._fund_cooldown_ms = int(_funding_cooldown_sec() * 1000)
        self._mark_price_max_age_ms = int(_mark_price_max_age_sec() * 1000)
        self._client = BinanceWSClient(
            symbols=self._symbols,
            kline_intervals=[],  # fast path은 depth+aggTrade+markPrice+forceOrder 만
            base_url=base_url,
            websockets_module=websockets_module,
        )
        self._dispatcher = EventDispatcher()
        self._client.on_depth(self._dispatcher.enqueue)
        self._client.on_trade(self._dispatcher.enqueue)
        self._client.on_mark_price(self._dispatcher.enqueue)
        self._client.on_force_order(self._dispatcher.enqueue)  # IMP-246
        self._dispatcher.register_handler(EventTier.TIER1, self._handle_tier1)
        # metrics
        self._depth_count = 0
        self._trade_count = 0
        self._funding_count = 0
        self._liq_event_count = 0
        self._signal_count = 0
        # IMP-246: liquidation reentry poll task (created in start())
        self._liq_poll_task: Optional[asyncio.Task] = None

    # ── public lifecycle ──────────────────────────────────────────

    async def start(self) -> None:
        await self._dispatcher.start()
        await self._client.start()
        self._liq_poll_task = asyncio.create_task(
            self._poll_liq_loop(), name="liq-reentry-poll"
        )
        logger.info(
            "[fast_path] started — symbols=%s tfi_window=%d obi_levels=%d",
            self._symbols, self._tfi_window, self._obi_levels,
        )

    async def stop(self) -> None:
        if self._liq_poll_task is not None and not self._liq_poll_task.done():
            self._liq_poll_task.cancel()
            try:
                await self._liq_poll_task
            except asyncio.CancelledError:
                pass
        try:
            await self._client.stop()
        finally:
            await self._dispatcher.stop()
        logger.info(
            "[fast_path] stopped — depth=%d trade=%d funding=%d liq_events=%d signals=%d",
            self._depth_count, self._trade_count,
            self._funding_count, self._liq_event_count, self._signal_count,
        )

    @property
    def metrics(self) -> Dict[str, int]:
        return {
            "depth_events": self._depth_count,
            "trade_events": self._trade_count,
            "funding_events": self._funding_count,
            "liq_events": self._liq_event_count,
            "signals_emitted": self._signal_count,
            **self._dispatcher.metrics,
        }

    # ── tier1 router ──────────────────────────────────────────────

    async def _handle_tier1(self, d_ev: DispatchedEvent) -> None:
        ev = d_ev.event
        st = ev.stream_type
        if st == StreamType.AGG_TRADE:
            self._on_agg_trade(ev)
        elif st == StreamType.DEPTH:
            self._on_depth(ev)
        elif st == StreamType.MARK_PRICE:
            self._on_mark_price(ev)
        elif st == StreamType.FORCE_ORDER:
            self._on_force_order(ev)

    def _on_agg_trade(self, ev: StreamEvent) -> None:
        """Binance aggTrade payload: {"s":..,"p":..,"q":..,"m":bool,"T":ms}."""
        payload = ev.payload
        try:
            qty = float(payload.get("q", 0.0) or 0.0)
            is_maker = bool(payload.get("m", False))
            ts_ms = int(payload.get("T", int(time.time() * 1000)))
        except (TypeError, ValueError):
            return
        if qty <= 0:
            return
        state = self._tfi_state.get(ev.symbol)
        if state is None:
            return
        state.add(qty, is_maker)
        self._trade_count += 1
        # 새 TFI 샘플을 evaluator 에 push.
        try:
            self._evaluator.on_trade_flow(TradeFlowSample(
                symbol=ev.symbol,
                tfi=state.tfi(),
                ts_ms=ts_ms,
            ))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[fast_path] on_trade_flow failed %s: %s", ev.symbol, exc)

    def _on_depth(self, ev: StreamEvent) -> None:
        """Binance depth20 payload: {"bids":[["price","qty"]...], "asks":[...]}.

        partial book stream: ``bids``/``asks`` 가 절대값. depthUpdate 가 아님.
        """
        payload = ev.payload
        bids = payload.get("bids") or payload.get("b") or []
        asks = payload.get("asks") or payload.get("a") or []
        if not bids or not asks:
            return
        try:
            best_bid = float(bids[0][0])
            best_ask = float(asks[0][0])
        except (TypeError, ValueError, IndexError):
            return
        if best_bid <= 0 or best_ask <= 0 or best_ask < best_bid:
            return
        mid_price = (best_bid + best_ask) / 2.0
        bid_volumes = [self._safe_qty(b) for b in bids[: self._obi_levels]]
        ask_volumes = [self._safe_qty(a) for a in asks[: self._obi_levels]]
        obi = compute_imbalance(bid_volumes, ask_volumes, levels=self._obi_levels)
        ts_ms = int(payload.get("E", payload.get("T", int(time.time() * 1000))))
        depth_ev = DepthEvent(
            symbol=ev.symbol,
            obi=obi,
            mid_price=mid_price,
            ts_ms=ts_ms,
        )
        self._depth_count += 1
        try:
            signal = self._evaluator.evaluate(depth_ev)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[fast_path] evaluator failed %s: %s", ev.symbol, exc)
            return
        if signal is None:
            return
        self._signal_count += 1
        try:
            self._signal_callback(signal)
        except Exception as exc:  # noqa: BLE001
            logger.error("[fast_path] signal_callback failed %s: %s", ev.symbol, exc)

    def _on_mark_price(self, ev: StreamEvent) -> None:
        """markPrice@1s → MarkPriceEvent → Tier1FundingCliffSignal (IMP-246).

        Binance markPrice payload: {"E": epoch_ms, "s": symbol, "p": mark_price,
        "r": funding_rate, "T": next_funding_ts_ms}.

        Per-symbol cooldown (``CRYPTO_TIER1_COOLDOWN_SEC``, default 300s) prevents
        repeated signals when the funding cliff condition persists across many ticks.
        """
        payload = ev.payload
        try:
            mark_price = float(payload.get("p") or 0.0)
            funding_rate = float(payload.get("r") or 0.0)
            next_funding_ts_ms = int(payload.get("T") or 0)
            ts_ms = int(payload.get("E") or int(time.time() * 1000))
        except (TypeError, ValueError):
            return
        if mark_price <= 0:
            return
        # Update (price, ts_ms) cache for liq poll stale check.
        self._last_mark_price[ev.symbol] = (mark_price, ts_ms)
        self._funding_count += 1
        mark_ev = MarkPriceEvent(
            symbol=ev.symbol,
            mark_price=mark_price,
            funding_rate=funding_rate,
            next_funding_ts_ms=next_funding_ts_ms,
            ts_ms=ts_ms,
        )
        try:
            signal = self._fund_signal.evaluate(mark_ev)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[fast_path] fund_signal.evaluate failed %s: %s", ev.symbol, exc)
            return
        if signal is None:
            return
        # Per-symbol cooldown — Tier1FundingCliffSignal is stateless, so without
        # a cooldown every markPrice@1s tick during a cliff window fires a signal.
        last_fire = self._fund_last_fire_ms.get(ev.symbol)
        if last_fire is not None and (ts_ms - last_fire) < self._fund_cooldown_ms:
            logger.debug(
                "[fast_path] funding_cliff cooldown: %s remaining=%.1fs",
                ev.symbol, (self._fund_cooldown_ms - (ts_ms - last_fire)) / 1000.0,
            )
            return
        self._fund_last_fire_ms[ev.symbol] = ts_ms
        self._signal_count += 1
        try:
            self._signal_callback(signal)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "[fast_path] signal_callback (funding_cliff) failed %s: %s", ev.symbol, exc
            )

    def _on_force_order(self, ev: StreamEvent) -> None:
        """forceOrder → LiquidationEvent → Tier1LiquidationReentrySignal queue (IMP-246).

        Binance forceOrder payload: {"o": {"S": "BUY"|"SELL", "ap": avg_price,
        "z": filled_qty, "T": trade_ts_ms}}.
        """
        payload = ev.payload
        order = payload.get("o") if isinstance(payload, dict) else None
        if not isinstance(order, dict):
            return
        try:
            side = str(order.get("S") or "")
            # ap (average price) preferred; fallback to p (order price).
            price = float(order.get("ap") or order.get("p") or 0.0)
            # z (filled qty) preferred; fallback to l (last filled qty).
            qty = float(order.get("z") or order.get("l") or 0.0)
            ts_ms = int(order.get("T") or int(time.time() * 1000))
        except (TypeError, ValueError):
            return
        if price <= 0 or qty <= 0 or side not in ("BUY", "SELL"):
            return
        liq_ev = LiquidationEvent(
            symbol=ev.symbol,
            side=side,
            price=price,
            qty=qty,
            ts_ms=ts_ms,
        )
        try:
            queued = self._liq_signal.on_event(liq_ev)
            if queued:
                self._liq_event_count += 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("[fast_path] liq_signal.on_event failed %s: %s", ev.symbol, exc)

    async def _poll_liq_loop(self) -> None:
        """Periodically fire matured Tier1LiquidationReentry pendings (IMP-246).

        Interval: ``CRYPTO_LIQ_POLL_INTERVAL_SEC`` (default 5s).
        Uses cached markPrice from the most recent markPrice@1s event per symbol.
        Skips poll if the cached price is older than ``CRYPTO_MARK_PRICE_MAX_AGE_SEC``
        (default 60s) — stale price guard (S2 fix).
        """
        interval = _liq_poll_interval_sec()
        while True:
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            now_ms = int(time.time() * 1000)
            for symbol in self._symbols:
                cached = self._last_mark_price.get(symbol)
                if not cached:
                    continue
                mark_price, price_ts_ms = cached
                if not mark_price:
                    continue
                # Stale price guard: skip if cached price is too old.
                if (now_ms - price_ts_ms) > self._mark_price_max_age_ms:
                    logger.debug(
                        "[fast_path] liq poll skipped: stale mark_price %s age=%.1fs",
                        symbol, (now_ms - price_ts_ms) / 1000.0,
                    )
                    continue
                try:
                    signal = self._liq_signal.poll(
                        symbol, now_ms=now_ms, mark_price=mark_price
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "[fast_path] liq_signal.poll failed %s: %s", symbol, exc
                    )
                    continue
                if signal is None:
                    continue
                self._signal_count += 1
                try:
                    self._signal_callback(signal)
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "[fast_path] signal_callback (liq_reentry) failed %s: %s",
                        symbol, exc,
                    )

    @staticmethod
    def _safe_qty(level) -> float:
        try:
            return float(level[1])
        except (TypeError, ValueError, IndexError):
            return 0.0


def start_fast_path_thread(
    symbols: List[str],
    signal_callback: SignalCallback,
    *,
    base_url: str = DEFAULT_WS_BASE,
    obi_levels: int = 10,
) -> "FastPathThreadHandle":
    """daemon thread 안에서 asyncio loop 을 띄워 FastPathRunner 실행.

    bot.py 측이 호출 — return된 handle 로 stop() 호출하여 graceful shutdown.
    """
    handle = FastPathThreadHandle(
        symbols=symbols,
        signal_callback=signal_callback,
        base_url=base_url,
        obi_levels=obi_levels,
    )
    handle.start()
    return handle


@dataclass
class FastPathThreadHandle:
    symbols: List[str]
    signal_callback: SignalCallback
    base_url: str = DEFAULT_WS_BASE
    obi_levels: int = 10
    _thread: Optional[threading.Thread] = field(default=None, init=False)
    _runner: Optional[FastPathRunner] = field(default=None, init=False)
    _loop: Optional[asyncio.AbstractEventLoop] = field(default=None, init=False)
    _ready: threading.Event = field(default_factory=threading.Event, init=False)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run_loop,
            name="ws-fast-path",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            self._runner = FastPathRunner(
                symbols=self.symbols,
                signal_callback=self.signal_callback,
                base_url=self.base_url,
                obi_levels=self.obi_levels,
            )
            loop.run_until_complete(self._runner.start())
            self._ready.set()
            loop.run_forever()
        except Exception as exc:  # noqa: BLE001
            logger.error("[fast_path] thread crashed: %s", exc)
            self._ready.set()
        finally:
            try:
                if self._runner is not None:
                    loop.run_until_complete(self._runner.stop())
            except Exception:  # noqa: BLE001
                pass
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass

    def stop(self, timeout: float = 5.0) -> None:
        loop = self._loop
        runner = self._runner
        if loop is None or runner is None:
            return
        future = asyncio.run_coroutine_threadsafe(runner.stop(), loop)
        try:
            future.result(timeout=timeout)
        except Exception:  # noqa: BLE001
            pass
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    @property
    def metrics(self) -> Optional[Dict[str, int]]:
        if self._runner is None:
            return None
        return self._runner.metrics


__all__ = (
    "FastPathRunner",
    "FastPathThreadHandle",
    "SignalCallback",
    "is_fast_path_enabled",
    "start_fast_path_thread",
)
