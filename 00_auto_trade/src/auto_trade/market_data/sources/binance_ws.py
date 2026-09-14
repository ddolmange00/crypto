"""Public force-order (liquidation) stream collector — credential-free WS (B1, 2026-07-27).

The ONE V3 websocket: ``!forceOrder@arr`` on the public USD-M stream host
(:data:`~auto_trade.storage.endpoints.BINANCE_PUBLIC_USDM_WEBSOCKET_URL` — the endpoint contract
already reserved it; no key, no signature, market data only, 정책 §2 "공개 마켓데이터 GET/WS 허용").
There is no REST equivalent for live liquidations, which is why LIQUIDATION_CASCADE sat as a
``no_feed`` skeleton while five fade weapons carried it as a BLOCKED overlay (aibrain sweep B1:
consumers wired, producer absent — the fades could structurally never see a cascade).

Design (fail-soft observation plane — never on the protective path):

* A daemon thread runs an asyncio loop: connect → fold events → reconnect with capped backoff.
  Nothing downstream awaits it; readers take a point-in-time :class:`ForceOrderRead` under a lock.
* Events fold into PER-SYMBOL 1-MINUTE notional buckets (aibrain orderflow spec §1.6): side
  ``SELL`` = a LONG position force-closed (long-liquidation notional), ``BUY`` = short mirror.
  Exact uncapped proxy sums are retained; a single proportional projection bounds their sum at
  :data:`BUCKET_NOTIONAL_CAP_USDT` (50M), preserving both-side proportions independent of arrival order.
* HONEST COVERAGE (3채널 REFUTE S1 봉합): liquidations are sparse, so data recency is NEITHER
  liveness nor coverage. Liveness = the connection is open now (the library keepalive kills a dead
  link in ~40s). Coverage = the link was up for the judged minute's WHOLE span (``covered_since``)
  or events for it were folded — an uncovered minute reads as ``closed_minute_start=None`` and the
  classifier abstains. Blind is NEVER measured-quiet (§3-O② 조용한 폴백 금지).
* The classifier (:mod:`auto_trade.market_data.cascade`) is pure and reads only the LAST CLOSED minute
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
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Deque, Dict, Mapping, Optional, Tuple

from auto_trade.storage.endpoints import (
    BINANCE_PUBLIC_USDM_WEBSOCKET_URL,
    PublicMarketDataEndpoint,
)
from auto_trade.storage.market_data import PublicMarketDataRequestBuilder
from auto_trade.market_data.quality import ReceptionStatus
from auto_trade.market_data.models import (
    FORCE_ORDER_PROXY_CAP_USDT, FORCE_ORDER_RAW_LIMIT, FORCE_ORDER_SNAPSHOT_LIMIT,
    ForceOrderRead, ForceOrderSnapshot, LiquidationPrint, _exact_proxy_add,
    _project_force_order_proxy,
)

logger = logging.getLogger(__name__)

#: aibrain orderflow_microstructure.md §1.6 — cascade notional floor (BTC 기준 명세값; the spec
#: publishes ONE number, so it is applied as-is and per-symbol scaling stays census-pending —
#: inventing a scale table would be a guess, 0-A).
CASCADE_NOTIONAL_FLOOR_USDT = 5_000_000.0
#: Same spec — per-minute bucket cap ("1분 윈도우 cap 50M USDT").
BUCKET_NOTIONAL_CAP_USDT = FORCE_ORDER_PROXY_CAP_USDT
#: Watcher cadence: the in-loop stop watcher wakes this often (seconds).
_WATCH_INTERVAL_SECONDS = 1.0
#: Bucket history kept per symbol (minutes) — the classifier needs 1 closed minute; 30 gives the
#: cohort report a short tail without unbounded growth.
_BUCKET_HISTORY_MINUTES = 30
_RECONNECT_BACKOFF_START = 1.0
_RECONNECT_BACKOFF_CAP = 60.0
#: Undrained prints held for the durable plane. The scan lane drains once per symbol per tick
#: (~30-45s), so this only has to absorb one cadence of a cascade; the bound exists so a stopped
#: or unwired drainer cannot grow the collector without limit. Overflow drops the OLDEST prints
#: and is counted, never silent — a dropped print is missing evidence, not an absent liquidation.
_PENDING_PRINT_LIMIT = 4096




@dataclass(frozen=True)
class _ForceOrderBucket:
    """Uncapped state; the legacy three-value view is a projection, never accumulation input."""

    minute: int
    long_proxy: Decimal = Decimal(0)
    short_proxy: Decimal = Decimal(0)
    cap: float = BUCKET_NOTIONAL_CAP_USDT
    snapshots: Tuple[ForceOrderSnapshot, ...] = ()
    diagnostic: Optional[str] = None
    dropped_snapshot_count: int = 0
    latest_source_ms: int = 0

    def __iter__(self):
        yield self.minute
        yield from _project_force_order_proxy(self.long_proxy, self.short_proxy, self.cap)

    def __getitem__(self, index):
        return self.minute if index == 0 else tuple(self)[index]


def fold_force_order_event(
    buckets: Deque[_ForceOrderBucket],
    *,
    side: str,
    notional: float | Decimal,
    event_ms: int,
    cap: float = BUCKET_NOTIONAL_CAP_USDT,
    history: int = _BUCKET_HISTORY_MINUTES,
    snapshot: Optional[ForceOrderSnapshot] = None,
    rejected_reason: Optional[str] = None,
    latest_source_ms: int = 0,
) -> None:
    """Retain unique representative snapshots, then project their exact uncapped sums.

    The optional raw evidence shares the same 30-bucket eviction/connection epoch as
    arithmetic. A malformed or retention-limited bucket is unavailable, never quiet.
    The no-snapshot form remains a pure arithmetic helper for explicit contributions.
    """
    if snapshot is None and rejected_reason is None:
        if isinstance(notional, bool) or not math.isfinite(notional) or notional <= 0 or side not in ("SELL", "BUY"):
            return
    if not math.isfinite(cap) or cap <= 0 or history <= 0:
        raise ValueError("force-order cap and history must be positive")
    minute = int(event_ms // 60_000)
    index = None
    if not buckets or minute > buckets[-1][0]:
        buckets.append(_ForceOrderBucket(minute, cap=cap))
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
            rows.append(_ForceOrderBucket(minute, cap=cap))
            rows.sort(key=lambda row: row[0])
            buckets.clear()
            buckets.extend(rows[-min(history, buckets.maxlen or history):])
            index = next(i for i, row in enumerate(buckets) if row[0] == minute)
    bucket = buckets[index]
    raw = list(bucket.snapshots)
    diagnostic = bucket.diagnostic
    dropped = bucket.dropped_snapshot_count
    if snapshot is not None:
        identity = snapshot.payload_digest
        for i, previous in enumerate(raw):
            if previous.payload_digest == identity:
                # Preserve the first body/receipt even when the duplicate uses other whitespace.
                raw[i] = replace(previous, duplicate_count=previous.duplicate_count + 1,
                                 last_received_at=max(previous.last_received_at, snapshot.last_received_at))
                buckets[index] = replace(bucket, snapshots=tuple(raw),
                                         diagnostic=bucket.diagnostic or snapshot.diagnostic)
                return
        if len(raw) >= FORCE_ORDER_SNAPSHOT_LIMIT:
            rejected_reason = "snapshot_retention_limit"
        else:
            raw.append(snapshot)
            diagnostic = diagnostic or snapshot.diagnostic
    if rejected_reason is not None:
        diagnostic = diagnostic or rejected_reason
        dropped += 1
    long_notional, short_notional = bucket.long_proxy, bucket.short_proxy
    # Rejected operands cannot be laundered by q/p fallback or a positive product.
    added = Decimal(0) if rejected_reason or (snapshot is not None and snapshot.diagnostic) else Decimal(str(notional))
    if side == "SELL":
        long_notional = _exact_proxy_add(long_notional, added)
    elif side == "BUY":
        short_notional = _exact_proxy_add(short_notional, added)
    buckets[index] = _ForceOrderBucket(
        minute, long_notional, short_notional, cap, tuple(raw), diagnostic, dropped,
        max(bucket.latest_source_ms, latest_source_ms),
    )


class ForceOrderCollector:
    """Daemon-thread collector for the all-market force-order stream (fail-soft observation)."""

    def __init__(
        self,
        symbols: Tuple[str, ...],
        *,
        websocket_base_url: str = BINANCE_PUBLIC_USDM_WEBSOCKET_URL,
        prior_observations: Optional[Mapping[str, ForceOrderRead]] = None,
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
        self._buckets: Dict[str, Deque[_ForceOrderBucket]] = {}
        #: Wall-clock second the CURRENT connection has been up since; None while down. The
        #: coverage epoch (REFUTE S1): a minute is observed iff covered_since <= its start.
        self._covered_since_wall: Optional[float] = None
        self._last_received_at: Dict[str, datetime] = {}
        self._bucket_received_at: Dict[str, Dict[int, datetime]] = {}
        self._unavailable_through_minute: Dict[str, int] = {}
        # Restore only evidence/cutoffs. No prior bucket or connection becomes live.
        self._recovered: Dict[str, Tuple[datetime, str]] = {}
        for symbol, prior in (prior_observations or {}).items():
            if symbol not in self._symbols or not isinstance(prior, ForceOrderRead) or prior.symbol != symbol:
                raise ValueError("force-order recovery must match configured symbol")
            self._recovered[symbol] = (prior.as_of, prior.evidence_id)
            self._unavailable_through_minute[symbol] = max(
                int(prior.as_of.timestamp() // 60) - 1,
                prior.discarded_through_minute or 0,
            )
        # U4 durable print plane: every validated print waits here until the scan lane drains it.
        # The in-memory buckets stay exactly as they were — the classifier's input is untouched.
        self._pending_prints: Dict[str, Deque[LiquidationPrint]] = {}
        self._dropped_prints: Dict[str, int] = {}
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
                        # Reconnect discards the previous in-memory buckets. Keep that
                        # boundary for audit and historical reads instead of erasing it.
                        for symbol in self._symbols:
                            self._unavailable_through_minute[symbol] = max(
                                self._unavailable_through_minute.get(symbol, 0),
                                int(self._covered_since_wall // 60) - 1,
                            )
                        self._last_received_at.clear()
                        self._bucket_received_at.clear()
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
                        # Stream end is known before async context cleanup or retry
                        # can suspend. Neither may extend this connection's coverage.
                        with self._lock:
                            self._covered_since_wall = None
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
            # Permissive parse ONLY routes recognized invalid bodies to diagnostics.
            # ForceOrderSnapshot validates strict full JSON before any measured arithmetic.
            payload = json.loads(message)
            if not isinstance(payload, dict) or not isinstance(payload.get("o"), dict):
                return
            order = payload["o"]
            symbol = str(order.get("s", "")).strip().upper()
            if symbol not in self._symbols:
                return
            side = str(order.get("S", ""))
            received_at = datetime.now(timezone.utc)
            # l * ORDER-average ap is ONLY a representative snapshot proxy, neither
            # per-fill notional nor a lower bound or whole-market side measurement.
            clocks = [value for value in (order.get("T"), payload.get("E"))
                      if type(value) is int and value > 0]
            # No usable T: route a diagnostic by E, or the receipt's closed minute.
            # This route never becomes a measured trade-time fallback.
            routable_clocks = [value for value in clocks if value < 253402300800000]
            event_ms = routable_clocks[0] if routable_clocks else (int(received_at.timestamp() // 60) - 1) * 60000
            snapshot = None
            rejected_reason = None
            notional = Decimal(0)
            if len(message) > FORCE_ORDER_RAW_LIMIT:
                rejected_reason = "snapshot_raw_retention_limit"
            else:
                snapshot = ForceOrderSnapshot(message, received_at, received_at)
                try:
                    _, side, event_ms, notional = snapshot.proxy_fields()
                except ValueError:
                    pass  # The typed raw diagnostic taints its bucket below.
            with self._lock:
                buckets = self._buckets.setdefault(
                    symbol, deque(maxlen=_BUCKET_HISTORY_MINUTES)
                )
                previous_minutes = {minute for minute, _, _ in buckets}
                fold_force_order_event(
                    buckets, side=side, notional=notional, event_ms=event_ms,
                    snapshot=snapshot, rejected_reason=rejected_reason,
                    latest_source_ms=max(clocks, default=0),
                )
                if snapshot is not None and rejected_reason is None:
                    self._queue_print(symbol, snapshot, received_at, buckets)
                self._last_received_at[symbol] = max(self._last_received_at.get(symbol, received_at), received_at)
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

    def _queue_print(
        self,
        symbol: str,
        snapshot: ForceOrderSnapshot,
        received_at: datetime,
        buckets: Deque[_ForceOrderBucket],
    ) -> None:
        """Stage ONE validated print for the durable plane (caller holds the lock, post-fold).

        Two gates, both borrowed rather than invented:

        * a body whose STRICT parse fails is not queued — the same validator that refuses to let it
          contribute measured notional refuses to let it become a durable print, so the two planes
          can never disagree about what was measurable (its diagnostic still taints the in-memory
          bucket exactly as before: this path adds evidence, it never removes any);
        * a REDELIVERY is not queued — the fold has already collapsed it onto the retained snapshot
          (``duplicate_count`` incremented), so that decision is read back here instead of being
          re-derived. A snapshot the fold dropped (retention limit) is likewise not staged: the
          durable plane must not claim evidence the in-memory plane refused to keep.
        """
        retained = None
        for bucket in buckets:
            retained = next(
                (item for item in bucket.snapshots
                 if item.payload_digest == snapshot.payload_digest),
                None,
            )
            if retained is not None:
                break
        if retained is None or retained.duplicate_count > 0:
            return
        try:
            printed_symbol, side, event_ms, price, quantity, status = snapshot.print_fields()
        except ValueError:
            return
        if printed_symbol != symbol:
            return
        try:
            record = LiquidationPrint(
                symbol=symbol,
                event_time_ms=event_ms,
                received_at=received_at,
                side=side,
                price=price,
                quantity=quantity,
                payload_digest=snapshot.payload_digest,
                order_status=status,
            )
        except ValueError:
            return
        pending = self._pending_prints.setdefault(symbol, deque(maxlen=_PENDING_PRINT_LIMIT))
        if len(pending) == _PENDING_PRINT_LIMIT:
            self._dropped_prints[symbol] = self._dropped_prints.get(symbol, 0) + 1
        pending.append(record)

    def pending_prints(self, symbol: str) -> Tuple[LiquidationPrint, ...]:
        """Every staged print for ``symbol``, WITHOUT removing it (peek half of the handoff).

        The handoff is deliberately two-step (A3 #5). Taking the batch out before the store
        confirmed it meant a single ``OperationalError`` destroyed that evidence for good: the
        collector's fold had already collapsed the body, so the venue's own redelivery was then
        rejected as a duplicate and the prints came back neither in the queue nor in the store
        (measured: pending=0, dropped=0). The writer now calls :meth:`release_prints` only after
        the rows are durable, so a failed write simply retries on the next tick.

        The store write still happens on the SCAN thread, never here: a stalled WS ingest would cost
        the cascade classifier its live input, which IS on a protective path.
        """
        with self._lock:
            return tuple(self._pending_prints.get(symbol.upper(), ()))

    def release_prints(self, symbol: str, count: int) -> int:
        """Drop the ``count`` OLDEST staged prints; return how many were actually released.

        Called only after the durable write confirms. Releasing from the front (rather than
        clearing) is what makes a print that arrived DURING the write survive its confirmation —
        the queue is append-right, so the confirmed batch is exactly the left ``count``.
        """
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("released print count must be a non-negative integer")
        released = 0
        with self._lock:
            pending = self._pending_prints.get(symbol.upper())
            while pending and released < count:
                pending.popleft()
                released += 1
        return released

    def dropped_print_count(self, symbol: str) -> int:
        """Prints evicted because the queue filled before the drainer ran (monotonic).

        Consumed operationally by the scan lane, which logs every increase — an evidence loss that
        only a test ever looked at is a silent one (A3 #5b).
        """
        with self._lock:
            return self._dropped_prints.get(symbol.upper(), 0)

    # ── read ─────────────────────────────────────────────────────────────────────────────────
    def read(self, symbol: str, as_of: datetime) -> ForceOrderRead:
        """The last CLOSED minute's liquidation notionals — populated only if OBSERVED (S1 봉합)."""
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        symbol = symbol.upper()
        if symbol not in self._symbols:
            raise ValueError("symbol is not configured for this force-order collector")
        closed_minute = int(as_of.timestamp() // 60) - 1
        minute_start_seconds = closed_minute * 60
        with self._lock:
            covered_since = self._covered_since_wall
            last_received_at = self._last_received_at.get(symbol)
            connected = covered_since is not None and covered_since <= as_of.timestamp()
            bucket_received_at = self._bucket_received_at.get(symbol, {}).get(closed_minute)
            unavailable_through = self._unavailable_through_minute.get(symbol)
            recovery = self._recovered.get(symbol)
            long_notional = 0.0
            short_notional = 0.0
            found = False
            retained_bucket = None
            for bucket in self._buckets.get(symbol, ()):
                bucket_minute, bucket_long, bucket_short = bucket
                if bucket_minute == closed_minute:
                    retained_bucket = bucket
                    long_notional, short_notional, found = bucket_long, bucket_short, True
                    break
        metadata = {
            "calculation_version": "force_order_closed_minute_v4",
            "notional_semantics": "proportional_capped_l_times_ap_proxy",
            "deduplication_semantics": "canonical_full_payload_once_per_epoch",
            "cap_semantics": "single_proportional_50000000_usdt",
            "connection_started_at": (
                datetime.fromtimestamp(covered_since, tz=timezone.utc) if connected else None
            ),
            "bucket_received_at": (
                bucket_received_at if bucket_received_at is not None and bucket_received_at <= as_of else None
            ),
            "discarded_through_minute": (
                unavailable_through if unavailable_through is not None
                and unavailable_through < int(as_of.timestamp() // 60) else None
            ),
            "recovered_as_of": recovery[0] if recovery is not None and recovery[0] <= as_of else None,
            "recovered_evidence_id": recovery[1] if recovery is not None and recovery[0] <= as_of else None,
        }
        # The scan cutoff predates some concurrent WS arrivals. A mutable minute
        # cannot be reconstructed before its latest fold; do not backdate it.
        # Track this per bucket so a newer open-minute event cannot hide an
        # unchanged, already-known closed minute.
        if (unavailable_through is not None and closed_minute <= unavailable_through) or (
            covered_since is not None and not connected
        ) or (
            found and (bucket_received_at is None or bucket_received_at > as_of
                       or retained_bucket.latest_source_ms > as_of.timestamp() * 1000)
        ):
            return ForceOrderRead(
                symbol, as_of, connected, None, 0.0, 0.0,
                reception_status=ReceptionStatus.MISSING,
                **metadata,
            )
        if last_received_at is not None and last_received_at > as_of:
            last_received_at = bucket_received_at
        fully_observed = (
            connected and covered_since is not None and covered_since <= minute_start_seconds
        )
        observed = found or fully_observed
        diagnostic = retained_bucket.diagnostic if retained_bucket is not None else None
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
        if diagnostic is not None:
            reception_status = ReceptionStatus.MISSING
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
                if observed and diagnostic is None
                else None
            ),
            closed_long_liq_notional=long_notional if observed and diagnostic is None else 0.0,
            closed_short_liq_notional=short_notional if observed and diagnostic is None else 0.0,
            snapshots=retained_bucket.snapshots if retained_bucket is not None else (),
            uncapped_long_proxy_usdt=(str(retained_bucket.long_proxy) if found else "0")
                if observed and diagnostic is None else None,
            uncapped_short_proxy_usdt=(str(retained_bucket.short_proxy) if found else "0")
                if observed and diagnostic is None else None,
            snapshot_diagnostic=diagnostic,
            dropped_snapshot_count=retained_bucket.dropped_snapshot_count if found else 0,
            reception_status=reception_status,
            coverage_start=coverage_start,
            coverage_end=minute_end if coverage_start is not None else None,
            last_received_at=last_received_at,
            **metadata,
        )


__all__ = [
    "BUCKET_NOTIONAL_CAP_USDT",
    "CASCADE_NOTIONAL_FLOOR_USDT",
    "ForceOrderCollector",
    "ForceOrderRead",
    "fold_force_order_event",
]
