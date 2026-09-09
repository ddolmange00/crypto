"""Public force-order (liquidation) stream collector — credential-free WS (B1, 2026-07-27).

The ONE V3 websocket: ``!forceOrder@arr`` on the public USD-M stream host
(:data:`~auto_trade.infra.endpoints.BINANCE_PUBLIC_USDM_WEBSOCKET_URL` — the endpoint contract
already reserved it; no key, no signature, market data only, 정책 §2 "공개 마켓데이터 GET/WS 허용").
There is no REST equivalent for live liquidations, which is why LIQUIDATION_CASCADE sat as a
``no_feed`` skeleton while five fade weapons carried it as a BLOCKED overlay (aibrain sweep B1:
consumers wired, producer absent — the fades could structurally never see a cascade).

Design (fail-soft observation plane — never on the protective path):

* A daemon thread runs an asyncio loop: connect → fold events → reconnect with capped backoff.
  Nothing downstream awaits it; readers take a point-in-time :class:`ForceOrderRead` under a lock.
* Events fold into PER-SYMBOL 1-MINUTE notional buckets (aibrain orderflow spec §1.6): side
  ``SELL`` = a LONG position force-closed (long-liquidation notional), ``BUY`` = short mirror.
  Each bucket is capped at :data:`BUCKET_NOTIONAL_CAP_USDT` (spec: "비정상 폭증 가능 → 1분 윈도우
  cap 50M") so one glitch print cannot saturate the classifier.
* HONEST COVERAGE (3채널 REFUTE S1 봉합): liquidations are sparse, so data recency is NEITHER
  liveness nor coverage. Liveness = the connection is open now (the library keepalive kills a dead
  link in ~40s). Coverage = the link was up for the judged minute's WHOLE span (``covered_since``)
  or events for it were folded — an uncovered minute reads as ``closed_minute_start=None`` and the
  classifier abstains. Blind is NEVER measured-quiet (§3-O② 조용한 폴백 금지).
* The classifier (:mod:`auto_trade.observe.cascade`) is pure and reads only the LAST CLOSED minute
  — the current (open) minute is never judged, mirroring the closed-bar contract everywhere else.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Deque, Dict, Optional, Tuple

from auto_trade.infra.endpoints import (
    BINANCE_PUBLIC_USDM_WEBSOCKET_URL,
    PublicMarketDataEndpoint,
)
from auto_trade.infra.market_data import PublicMarketDataRequestBuilder
from auto_trade.observe.quality import ReceptionStatus
from auto_trade.observe.source_fields import STREAM_SOURCE_NAME

logger = logging.getLogger(__name__)

#: aibrain orderflow_microstructure.md §1.6 — cascade notional floor (BTC 기준 명세값; the spec
#: publishes ONE number, so it is applied as-is and per-symbol scaling stays census-pending —
#: inventing a scale table would be a guess, 0-A).
CASCADE_NOTIONAL_FLOOR_USDT = 5_000_000.0
#: Same spec — per-minute bucket cap ("1분 윈도우 cap 50M USDT").
BUCKET_NOTIONAL_CAP_USDT = 50_000_000.0
#: Watcher cadence: the in-loop stop watcher wakes this often (seconds).
_WATCH_INTERVAL_SECONDS = 1.0
#: Bucket history kept per symbol (minutes) — the classifier needs 1 closed minute; 30 gives the
#: cohort report a short tail without unbounded growth.
_BUCKET_HISTORY_MINUTES = 30
_RECONNECT_BACKOFF_START = 1.0
_RECONNECT_BACKOFF_CAP = 60.0



@dataclass(frozen=True)
class ForceOrderRead:
    """Point-in-time view of one symbol's liquidation flow (the classifier's only input).

    ``closed_*`` fields describe the LAST CLOSED minute strictly before ``as_of``'s minute — and
    they are populated ONLY when that minute was actually OBSERVED (3채널 REFUTE S1 봉합): observed
    = the link was up for the minute's WHOLE span (``covered_since <= minute start``) or events for
    it were actually folded. A warmup/reconnect/partial-gap minute returns
    ``closed_minute_start=None`` so the classifier abstains — blind is NEVER measured-quiet.
    ``connected`` reports the current link only if its epoch began by ``as_of``;
    past connection epochs are not reconstructed. Data recency alone cannot prove
    a quiet event-driven feed is disconnected.
    """

    symbol: str
    as_of: datetime
    connected: bool
    closed_minute_start: Optional[datetime]
    closed_long_liq_notional: float
    closed_short_liq_notional: float
    reception_status: ReceptionStatus = ReceptionStatus.MISSING
    coverage_start: Optional[datetime] = None
    coverage_end: Optional[datetime] = None
    last_received_at: Optional[datetime] = None
    calculation_version: str = "force_order_closed_minute_v3"
    source: str = STREAM_SOURCE_NAME
    available_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        for name in ("closed_long_liq_notional", "closed_short_liq_notional"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0.0
            ):
                raise ValueError(f"{name} must be finite and non-negative")
        for name in ("as_of", "coverage_start", "coverage_end", "last_received_at"):
            value = getattr(self, name)
            if value is not None and (value.tzinfo is None or value.utcoffset() is None):
                raise ValueError(f"{name} must be timezone-aware when present")
            if name != "as_of" and value is not None and value > self.as_of:
                raise ValueError(f"{name} cannot follow as_of")
        if self.available_at is None:
            object.__setattr__(self, "available_at", self.as_of)
        elif self.available_at.tzinfo is None or self.available_at.utcoffset() is None:
            raise ValueError("available_at must be timezone-aware")
        if self.available_at > self.as_of:
            raise ValueError("force-order availability cannot follow as_of")
        if (
            self.coverage_start is not None
            and self.coverage_end is not None
            and self.coverage_end < self.coverage_start
        ):
            raise ValueError("force-order coverage_end cannot precede coverage_start")
        if not isinstance(self.reception_status, ReceptionStatus):
            object.__setattr__(
                self, "reception_status", ReceptionStatus(self.reception_status)
            )
        if not self.calculation_version.strip():
            raise ValueError("calculation_version must be non-empty")
        if self.source != STREAM_SOURCE_NAME:
            raise ValueError("force-order source must retain Binance USD-M WS provenance")


def fold_force_order_event(
    buckets: Deque[Tuple[int, float, float]],
    *,
    side: str,
    notional: float,
    event_ms: int,
    cap: float = BUCKET_NOTIONAL_CAP_USDT,
    history: int = _BUCKET_HISTORY_MINUTES,
) -> None:
    """Fold ONE liquidation event into a symbol's minute-bucket deque (pure on its arguments).

    Extracted from the collector so the bucket arithmetic (minute attribution, side split, cap,
    history bound) is lockable without a websocket. ``side`` is the ORDER side of the forced
    close: ``SELL`` = long liquidation, ``BUY`` = short liquidation (Binance forceOrder payload).

    The cap bounds the MINUTE'S SUM (aibrain §5 "1분 윈도우 cap 50M" — grok REFUTE: per-side caps
    let one window carry 100M). A late event for a RETAINED past minute folds into that minute
    (quant REFUTE S3-4: no consumer reads a bucket inside its own minute, so folding is safe and
    dropping under-counted exactly the whipsaw minutes the fades most need); only minutes already
    evicted from history are immutable.
    """
    if not math.isfinite(notional) or notional <= 0.0:
        return
    if side not in ("SELL", "BUY"):
        return
    minute = int(event_ms // 60_000)
    index = None
    if not buckets or minute > buckets[-1][0]:
        buckets.append((minute, 0.0, 0.0))
        while len(buckets) > history:
            buckets.popleft()
        index = len(buckets) - 1
    else:
        for position in range(len(buckets) - 1, -1, -1):
            if buckets[position][0] == minute:
                index = position
                break
        if index is None:
            if minute < buckets[0][0]:
                return  # evicted history stays immutable
            # A retained interval may have had no earlier event. Its first late
            # print still belongs between the surrounding minute buckets.
            rows = list(buckets)
            rows.append((minute, 0.0, 0.0))
            rows.sort(key=lambda row: row[0])
            buckets.clear()
            buckets.extend(rows[-min(history, buckets.maxlen or history):])
            index = next(i for i, row in enumerate(buckets) if row[0] == minute)
    bucket_minute, long_notional, short_notional = buckets[index]
    room = max(0.0, cap - (long_notional + short_notional))
    added = min(room, notional)
    if side == "SELL":
        long_notional += added
    else:
        short_notional += added
    buckets[index] = (bucket_minute, long_notional, short_notional)


class ForceOrderCollector:
    """Daemon-thread collector for the all-market force-order stream (fail-soft observation)."""

    def __init__(
        self,
        symbols: Tuple[str, ...],
        *,
        websocket_base_url: str = BINANCE_PUBLIC_USDM_WEBSOCKET_URL,
    ) -> None:
        if websocket_base_url != BINANCE_PUBLIC_USDM_WEBSOCKET_URL:
            # 안전 렌즈 S3-12: the ONE ws host is the endpoint contract's public constant — a
            # different host (e.g. a retired testnet) must fail loudly at construction.
            raise ValueError("websocket_base_url must be the public USD-M stream host")
        self._symbols = frozenset(symbol.upper() for symbol in symbols)
        # 안전 S2-6: the URL comes from the ONE validated builder (allowlisted stream, pinned
        # public host) — never a second string-concat site.
        self._url = (
            PublicMarketDataRequestBuilder(PublicMarketDataEndpoint.binance_usdm())
            .all_market_websocket("forceOrder")
            .url
        )
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[Tuple[int, float, float]]] = {}
        #: Wall-clock second the CURRENT connection has been up since; None while down. The
        #: coverage epoch (REFUTE S1): a minute is observed iff covered_since <= its start.
        self._covered_since_wall: Optional[float] = None
        self._last_received_at: Dict[str, datetime] = {}
        self._bucket_received_at: Dict[str, Dict[int, datetime]] = {}
        self._unavailable_through_minute: Dict[str, int] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ── lifecycle ────────────────────────────────────────────────────────────────────────────
    def start(self) -> None:
        """Start (or RESTART) the collector thread — grok S2: a stopped/dead instance must be
        restartable, or a worker-group stop/start cycle leaves the cascade permanently blind."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="force-order-collector", daemon=True
        )
        self._thread.start()

    def request_stop(self) -> None:
        """Signal the collector before the caller starts its bounded join sequence."""

        self._stop.set()

    def stop(self, *, join_timeout: float = 3.0) -> None:
        """Join inside the caller-owned deadline or retain the live thread and fail loudly."""

        self.request_stop()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(join_timeout)))
        if thread is not None and thread.is_alive():
            raise TimeoutError("force-order collector did not stop before the shutdown deadline")
        self._thread = None

    def _run(self) -> None:
        try:
            asyncio.run(self._loop())
        except Exception:  # noqa: BLE001 — an observation plane never propagates
            logger.warning("force-order collector loop died", exc_info=True)
        finally:
            with self._lock:
                self._covered_since_wall = None

    async def _loop(self) -> None:
        import websockets

        backoff = _RECONNECT_BACKOFF_START
        while not self._stop.is_set():
            try:
                async with websockets.connect(
                    self._url,
                    ping_interval=20,
                    # 2026-08-02 플랩 수술: 실측 connected 52 vs disconnected 221 의 주범이
                    # keepalive ping timeout(=pong 20s 요구)이었다. 조용한 스트림 + 순간 지연에
                    # 20s 는 과민 — 죽은 링크 감지는 60s 로도 충분하고(다음 ping 주기 안),
                    # 잦은 자가 절단이 오히려 재연결 1분 blind(covered_since 에폭)를 양산해
                    # fade 6무기의 캐스케이드 방어를 상시 무효화했다.
                    ping_timeout=60,
                    close_timeout=5,
                ) as connection:
                    logger.info("force-order stream connected url=%s", self._url)
                    backoff = _RECONNECT_BACKOFF_START
                    with self._lock:
                        self._covered_since_wall = time.time()
                        self._last_received_at.clear()
                        self._bucket_received_at.clear()
                        self._unavailable_through_minute.clear()
                        self._buckets.clear()

                    async def watch_stop() -> None:
                        # grok S2/S3: ``async for`` blocks on the next data frame, so a quiet
                        # market would ignore stop() until the next liquidation — this watcher
                        # closes the socket within one interval of the stop signal.
                        while not self._stop.is_set():
                            await asyncio.sleep(_WATCH_INTERVAL_SECONDS)
                        await connection.close()

                    watcher = asyncio.ensure_future(watch_stop())
                    try:
                        async for message in connection:
                            self._ingest(message)
                            if self._stop.is_set():
                                break
                    finally:
                        watcher.cancel()
            except Exception as error:  # noqa: BLE001 — reconnect with backoff, never die
                if self._stop.is_set():
                    break
                logger.warning(
                    "force-order stream disconnected (%s) — reconnect in %.0fs",
                    error,
                    backoff,
                )
                slept = 0.0
                while slept < backoff and not self._stop.is_set():
                    await asyncio.sleep(_WATCH_INTERVAL_SECONDS)
                    slept += _WATCH_INTERVAL_SECONDS
                backoff = min(_RECONNECT_BACKOFF_CAP, backoff * 2)
            finally:
                with self._lock:
                    self._covered_since_wall = None

    # ── fold ─────────────────────────────────────────────────────────────────────────────────
    def _ingest(self, message: str) -> None:
        try:
            payload = json.loads(message)
            order = payload.get("o") or {}
            symbol = str(order.get("s", "")).upper()
            if symbol not in self._symbols:
                return
            side = str(order.get("S", ""))
            # 퀀트 S2-6: notional = FILLED quantity x its average price. ``l`` (last-filled qty)
            # is additive across a partial-fill order's events; ``q`` (ORIGINAL qty) mixes the
            # unfilled remainder into the notional and double-bases against ``ap`` (avg of the
            # FILLED part). Fallback keeps legacy payloads countable. U-1 (문서 대조 잔여): the
            # stream is snapshot-throttled server-side (aibrain §3.2 "1초 throttle"), so the
            # bucket volume is a CENSORED LOWER BOUND of true liquidation flow.
            # This does not prove the uncensored total or its dominant side.
            quantity = float(order.get("l") or order.get("q") or 0.0)
            price = float(order.get("ap") or order.get("p") or 0.0)
            event_ms = int(order.get("T") or payload.get("E") or 0)
            notional = quantity * price
            if event_ms <= 0 or side not in ("SELL", "BUY") or not math.isfinite(notional) or notional <= 0.0:
                return
            with self._lock:
                buckets = self._buckets.setdefault(
                    symbol, deque(maxlen=_BUCKET_HISTORY_MINUTES)
                )
                previous_minutes = {minute for minute, _, _ in buckets}
                fold_force_order_event(
                    buckets, side=side, notional=notional, event_ms=event_ms
                )
                received_at = datetime.now(timezone.utc)
                self._last_received_at[symbol] = received_at
                retained = {minute for minute, _, _ in buckets}
                receipts = self._bucket_received_at.setdefault(symbol, {})
                minute = event_ms // 60_000
                forgotten = previous_minutes - retained
                if minute not in retained:
                    forgotten.add(minute)
                if forgotten:
                    self._unavailable_through_minute[symbol] = max(
                        self._unavailable_through_minute.get(symbol, max(forgotten)), max(forgotten)
                    )
                if minute in retained:
                    receipts[minute] = max(receipts.get(minute, received_at), received_at)
                for expired in receipts.keys() - retained:
                    del receipts[expired]
        except Exception:  # noqa: BLE001 — one malformed frame never kills the stream
            logger.debug("force-order frame ignored (malformed)", exc_info=True)

    # ── read ─────────────────────────────────────────────────────────────────────────────────
    def read(self, symbol: str, as_of: datetime) -> ForceOrderRead:
        """The last CLOSED minute's liquidation notionals — populated only if OBSERVED (S1 봉합)."""
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        symbol = symbol.upper()
        closed_minute = int(as_of.timestamp() // 60) - 1
        minute_start_seconds = closed_minute * 60
        with self._lock:
            covered_since = self._covered_since_wall
            last_received_at = self._last_received_at.get(symbol)
            connected = covered_since is not None and covered_since <= as_of.timestamp()
            bucket_received_at = self._bucket_received_at.get(symbol, {}).get(closed_minute)
            unavailable_through = self._unavailable_through_minute.get(symbol)
            long_notional = 0.0
            short_notional = 0.0
            found = False
            for bucket_minute, bucket_long, bucket_short in self._buckets.get(
                symbol, ()
            ):
                if bucket_minute == closed_minute:
                    long_notional, short_notional, found = bucket_long, bucket_short, True
                    break
        # The scan cutoff predates some concurrent WS arrivals. A mutable minute
        # cannot be reconstructed before its latest fold; do not backdate it.
        # Track this per bucket so a newer open-minute event cannot hide an
        # unchanged, already-known closed minute.
        if (unavailable_through is not None and closed_minute <= unavailable_through) or (
            covered_since is not None and not connected
        ) or (
            found and (bucket_received_at is None or bucket_received_at > as_of)
        ):
            return ForceOrderRead(
                symbol, as_of, connected, None, 0.0, 0.0,
                reception_status=ReceptionStatus.MISSING,
            )
        if last_received_at is not None and last_received_at > as_of:
            last_received_at = bucket_received_at
        fully_observed = (
            connected and covered_since is not None and covered_since <= minute_start_seconds
        )
        observed = found or fully_observed
        if not connected:
            reception_status = ReceptionStatus.DISCONNECTED
        elif found and fully_observed:
            reception_status = ReceptionStatus.DELIVERED
        elif found:
            reception_status = ReceptionStatus.CONNECTED
        elif observed:
            reception_status = ReceptionStatus.NO_EVENT
        else:
            reception_status = ReceptionStatus.CONNECTED
        minute_start = datetime.fromtimestamp(minute_start_seconds, tz=timezone.utc)
        minute_end = minute_start + timedelta(minutes=1)
        coverage_start = (
            datetime.fromtimestamp(
                max(float(covered_since), float(minute_start_seconds)), tz=timezone.utc
            )
            if connected and covered_since is not None and covered_since < minute_end.timestamp()
            else None
        )
        return ForceOrderRead(
            symbol=symbol,
            as_of=as_of,
            connected=connected,
            closed_minute_start=(
                minute_start
                if observed
                else None
            ),
            closed_long_liq_notional=long_notional if observed else 0.0,
            closed_short_liq_notional=short_notional if observed else 0.0,
            reception_status=reception_status,
            coverage_start=coverage_start,
            coverage_end=minute_end if coverage_start is not None else None,
            last_received_at=last_received_at,
        )


__all__ = [
    "BUCKET_NOTIONAL_CAP_USDT",
    "CASCADE_NOTIONAL_FLOOR_USDT",
    "ForceOrderCollector",
    "ForceOrderRead",
    "fold_force_order_event",
]
