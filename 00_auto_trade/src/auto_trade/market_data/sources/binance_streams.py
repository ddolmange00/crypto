"""Public multi-stream market collector — the credential-free observation-density plane.

Why this exists (2026-09-05 관측 밀도 감사): the runtime's whole view of the market was a
45-second REST photograph. The scan tick spends ~13 public GETs per symbol per 45s (~7% of the
IP budget), the mark an entry is judged against can be 45s old, and the order book is ONE depth
snapshot per symbol per tick — at BTC's 0.1 tick a 500-level snapshot spans ~4.5bp, so the D6
census's +-10bp band was systematically graded ``depth_band_truncated`` on exactly the symbols
with the finest price grid (``observe/orderbook_imbalance.py:17-32``).

The venue publishes all of it for free on the PUBLIC stream host: no key, no signature, no
account/order/listenKey surface (정책 §2 "공개 마켓데이터 GET/WS 허용"; the endpoint contract and
the ``_STREAM`` allowlist in ``infra/market_data.py`` already reserved these stream names). This
module opens ONE combined socket over the core symbols and folds four streams into an in-memory
cache:

* ``markPrice@1s``  — mark/index/funding every second (S-1).
* ``kline_1m``/``kline_15m`` — CONFIRMED bars only (S-2).
* ``bookTicker``    — best bid/ask on every top-of-book change (S-3).
* ``depth@100ms``   — diff frames spliced onto a REST snapshot inside the existing
  :class:`~auto_trade.market_data.orderbook.LocalOrderBook` state machine, giving a FULL local book
  instead of a truncated 500-level photograph (S-4).

Three contracts hold this to an observation plane and nothing more:

**LOOKAHEAD 0.** A kline frame is admitted ONLY when ``k.x is True`` (the venue's own "this bar
is closed" flag). A forming bar is never cached, never compared and never returned, so no path
exists by which an unclosed bar could reach a closed-bar consumer. Stage 1 goes further: the
cached bars are used ONLY to cross-check the REST series (REST always wins, a mismatch is a
WARN), so even a defective confirmation cannot change a decision.

**FAIL-SOFT.** The collector is a daemon thread that owns no decision. Every read falls back to
the REST producer it wraps, so a dead socket, an empty cache, or a gapped book degrades to
exactly the pre-existing REST behaviour — never to a silent zero (§3-O② 조용한 폴백 금지: the
fallback IS the REST value, not a fabricated one).

**LIVENESS != RECENCY.** A quiet symbol legitimately prints no ``bookTicker`` for seconds, and
that silence means "nothing changed", not "we went blind". Preference is therefore gated on a
SHORT age ceiling per stream (a push-based feed that is silent past its own cadence is the
honest signal that the subscription died) — never on treating stale as fresh.

**SUBSCRIBED != DELIVERED (2026-09-05 WS 2차, measured on this host).** The combined socket
connects and ``bookTicker`` / ``depth@100ms`` flow normally, while ``markPrice@1s`` and both
``kline_*`` names deliver ZERO frames — reproduced by single-stream probes (``@markPrice``,
``@markPrice@1s``, ``!markPrice@arr@1s``, ``@kline_1m``, ``@aggTrade``, ``@miniTicker``,
``continuousKline`` all connect and stay mute; ``fstream-mm`` answers 403) and disproved as a
parser fault by replaying canned frames offline through all three folds. So it is a
venue/region/host restriction, not a defect here — and the honest response is neither to keep
asking for a name this host will never answer nor to pretend the cache is merely quiet. Each
stream KIND is therefore judged against ITS OWN publication cadence
(:func:`silence_window_seconds`): a kind that has delivered nothing for longer than that across
ALL subscribed symbols is named
in ONE warning, dropped from the NEXT reconnect's subscription, and reported in the census as
``silent=``. The dropped lane's data keeps coming from REST, which stays its SSOT. The judgment
is per collector run, never durable — :meth:`MarketStreamCollector.start` clears it, so a restart
(or a move to a host without the restriction) re-asks for everything.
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
from typing import Callable, Deque, Dict, Mapping, Optional, Tuple

from auto_trade.storage.endpoints import (
    BINANCE_PUBLIC_USDM_WEBSOCKET_URL,
    PublicMarketDataEndpoint,
)
from auto_trade.storage.market_data import PublicMarketDataRequestBuilder
from auto_trade.market_data.models import (
    CandleBar,
    OrderBookSnapshot,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.market_data.orderbook import (
    BookSyncEvidence,
    BookSyncState,
    DepthEvent,
    DepthSnapshot,
    LocalOrderBook,
    SequenceGapError,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed, ReceptionStatus
from auto_trade.market_data.source_fields import (
    INDEX_PRICE_FIELD,
    PRODUCER_MARK_FIELD,
    QUOTE_MID_BASIS,
    SNAPSHOT_MARK_BASIS,
    STREAM_SOURCE_NAME,
    source_capability,
)
from auto_trade.market_data.sources.base import CooldownRequired, PublicRestTransport
from auto_trade.market_data.sources.binance_rest import (
    BinancePublicRestSource,
    BookTickerQuote,
)

logger = logging.getLogger(__name__)

#: Provenance stamped on every field this plane produces (``STREAM_SOURCE_NAME``, re-exported from
#: the leaf ``observe/source_fields``). Distinct from ``source_fields.SOURCE_NAME`` (the REST
#: producer) so a snapshot field's ORIGIN is readable after the fact — "which transport actually
#: carried this mark" is evidence, not a detail.

MARK_STREAM = "markPrice@1s"
BOOK_TICKER_STREAM = "bookTicker"
DEPTH_STREAM = "depth@100ms"
#: The two closed-bar streams this plane confirms. Both are already in the ``_STREAM`` allowlist.
KLINE_STREAMS: Mapping[Timeframe, str] = {
    Timeframe.M1: "kline_1m",
    Timeframe.M15: "kline_15m",
}
_KLINE_INTERVAL_TO_TIMEFRAME: Mapping[str, Timeframe] = {
    timeframe.value: timeframe for timeframe in KLINE_STREAMS
}

#: Every stream KIND this plane asks for, in URL order. ONE list so the URL builder, the delivery
#: census and the silence judgment can never disagree about what was subscribed.
SUBSCRIBED_STREAMS: Tuple[str, ...] = (
    MARK_STREAM,
    BOOK_TICKER_STREAM,
    DEPTH_STREAM,
) + tuple(KLINE_STREAMS.values())

#: The venue's own MAXIMUM publication interval per stream kind — the number that separates "quiet"
#: from "dead". It has to be per-kind: a ``kline_15m`` subscription that printed nothing for five
#: minutes is a lane whose bar simply has not closed yet, while a ``markPrice@1s`` silent for five
#: minutes is a lane that will never answer. One global window would unsubscribe the healthy 15m
#: lane on its way to catching the dead mark lane.
#: ``bookTicker`` is event-driven with no guaranteed cadence, so its entry is a conservative
#: "a core symbol's touch cannot go a full minute without moving" bound, not a venue promise.
_STREAM_MAX_PUBLICATION_INTERVAL_SECONDS: Mapping[str, float] = {
    MARK_STREAM: 1.0,
    BOOK_TICKER_STREAM: 60.0,
    DEPTH_STREAM: 1.0,
    KLINE_STREAMS[Timeframe.M1]: 60.0,
    KLINE_STREAMS[Timeframe.M15]: 900.0,
}
#: Floor on the silence window regardless of cadence. Probe evidence (2026-09-05, this host): the
#: single-stream mark/kline probes received 0 frames in 8 seconds while the quote/depth lanes flowed,
#: so 8s already separates the two populations — 300s is that with a very wide margin, chosen so a
#: transient venue hiccup or a slow start can never be mistaken for a restriction.
SILENT_STREAM_OBSERVATION_FLOOR_SECONDS = 300.0
#: How many publication intervals of silence make a kind dead. TWO, not one: a lane that missed a
#: single scheduled publication is late, and only a lane that missed the NEXT one too is mute.
_SILENT_STREAM_INTERVAL_MULTIPLE = 2.0


def silence_window_seconds(stream: str) -> float:
    """How long ``stream`` may deliver NOTHING before this host is judged not to serve it.

    An unknown name falls back to the ``bookTicker`` cadence (60s) rather than to the floor alone —
    an unrecognised kind must never be judged FASTER than a known event-driven one.
    """
    interval = _STREAM_MAX_PUBLICATION_INTERVAL_SECONDS.get(stream, 60.0)
    return max(
        SILENT_STREAM_OBSERVATION_FLOOR_SECONDS,
        _SILENT_STREAM_INTERVAL_MULTIPLE * interval,
    )


def _stream_kind(label: object) -> Optional[str]:
    """``"btcusdt@markPrice@1s"`` -> ``"markPrice@1s"``: the venue's OWN label of which subscription
    delivered this frame. Unknown/malformed labels return ``None`` and are never guessed — the
    silence judgment must be driven by what the venue said, not by our inference from the payload.
    """
    if not isinstance(label, str) or "@" not in label:
        return None
    kind = label.split("@", 1)[1]
    return kind if kind in SUBSCRIBED_STREAMS else None


_STREAM_CAPABILITY_FIELD: Mapping[str, str] = {
    MARK_STREAM: "mark_price_crosscheck",
    BOOK_TICKER_STREAM: "book_ticker",
    DEPTH_STREAM: "depth_incremental",
    KLINE_STREAMS[Timeframe.M1]: "kline_crosscheck",
    KLINE_STREAMS[Timeframe.M15]: "kline_crosscheck",
}


@dataclass(frozen=True)
class StreamCapabilityCensus:
    symbol: str
    stream: str
    field_name: str
    source: str
    market: str
    transport: str
    authority: str
    reception_semantics: str
    reception_status: ReceptionStatus
    connected_since: Optional[datetime]
    last_received_at: Optional[datetime]
    available_at: datetime
    deliveries: int
    coverage: str
    calculation_version: str
    isolated: bool


#: Preference ceiling for the streamed mark. ``markPrice@1s`` pushes once per second by
#: construction, so a read older than this is not "a quiet market" — it is a dead subscription,
#: and the REST premiumIndex GET (which the scan makes anyway in this slice) takes over.
MARK_PREFER_MAX_AGE_SECONDS = 2.0
#: Preference ceiling for the streamed top of book. Deliberately TIGHTER than the mark: a REST
#: ``bookTicker`` GET is itself a live read, so a cached quote may only pre-empt it while it is
#: at least as fresh as that round trip would be. Past this the GET is the better reading.
BOOK_TICKER_PREFER_MAX_AGE_SECONDS = 1.0
#: Definition labels for "which price did this consumer actually judge on" — ``snapshot_mark``
#: (premiumIndex MARK) vs ``quote_mid`` (top-of-book mid). Defined in the leaf
#: ``observe/source_fields`` (so the manage layer can name them without importing this
#: network-capable module) and re-exported here for the stream plane's own consumers.
#: Preference ceiling for a streamed quote serving as a live "current price" reading. Deliberately
#: the SAME number as :data:`BOOK_TICKER_PREFER_MAX_AGE_SECONDS`: the age at which a cached quote
#: stops beating a fresh GET is the same age at which it stops beating anything else. A second dial
#: would let two lanes hold different definitions of "fresh".
LIVE_MID_PREFER_MAX_AGE_SECONDS = BOOK_TICKER_PREFER_MAX_AGE_SECONDS
#: Depth resynchronization snapshot size — the venue's deepest single-request tier. The local
#: book then GROWS past it: the diff stream carries every price-level change in the whole book,
#: which is precisely why the local book covers a band a 500/1000-level photograph cannot.
DEPTH_SNAPSHOT_LIMIT = 1000
#: Minimum wall-clock spacing between snapshot attempts for one symbol (a failed splice must not
#: turn into a REST request storm against the shared IP budget).
DEPTH_RESNAPSHOT_MIN_INTERVAL_SECONDS = 5.0
#: Wait applied to EVERY symbol's resnapshot when the venue answers 429/418 without a parseable
#: ``Retry-After`` — the same cap ``observe/sources/base.CooldownRetryPolicy`` bounds its own
#: backoff with (one venue budget, one ceiling; not a new number).
DEPTH_RESNAPSHOT_COOLDOWN_FALLBACK_SECONDS = 60.0
#: A splice needs at least this many buffered diff frames, else the snapshot's ``lastUpdateId``
#: has nothing to overlap and the fetch is wasted.
_DEPTH_MIN_BUFFERED_EVENTS = 2
#: Confirmed closed bars retained per (symbol, timeframe) — the cross-check only ever reads the
#: newest few, and the REST window always covers them.
_CLOSED_BAR_HISTORY = 8
_WATCH_INTERVAL_SECONDS = 1.0
_RECONNECT_BACKOFF_START = 1.0
_RECONNECT_BACKOFF_CAP = 60.0
#: Census log cadence (seconds). Connection-state CHANGES log immediately; this is the periodic
#: evidence line (frame counts, book states, confirmation lag) that makes the plane measurable.
_CENSUS_LOG_INTERVAL_SECONDS = 60.0
#: Same tolerance as the REST producer's lookahead guard: a public exchange never sends a future
#: price, so an event_time leading our receive clock by more than this is a defect, not data.
_FUTURE_SKEW_TOLERANCE_SECONDS = 1.0


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _epoch_ms(raw: object) -> Optional[datetime]:
    """Millisecond epoch -> aware UTC datetime; anything unusable is ``None`` (never 0)."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        milliseconds = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(milliseconds) or milliseconds < 1_000_000_000_000.0:
        return None
    try:
        return datetime.fromtimestamp(milliseconds / 1000.0, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _finite(raw: object) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


@dataclass(frozen=True)
class StreamReceipt:
    """When a stream frame was stamped by the venue and when this process received it."""

    event_time: datetime
    received_time: datetime
    received_monotonic: float

    def __post_init__(self) -> None:
        _aware(self.event_time, "event_time")
        _aware(self.received_time, "received_time")
        if (
            not math.isfinite(self.received_monotonic)
            or self.received_monotonic < 0.0
        ):
            raise ValueError("received_monotonic must be finite and non-negative")
        if (
            self.event_time - self.received_time
        ).total_seconds() > _FUTURE_SKEW_TOLERANCE_SECONDS:
            raise ValueError("stream event_time leads the receive clock (lookahead)")


@dataclass(frozen=True)
class MarkStreamRead:
    """One symbol's newest ``markPriceUpdate`` (mark/index/funding on one receipt)."""

    symbol: str
    mark_price: float
    index_price: Optional[float]
    funding_rate: Optional[float]
    receipt: StreamReceipt

    def __post_init__(self) -> None:
        if not math.isfinite(self.mark_price) or self.mark_price <= 0.0:
            raise ValueError("stream mark_price must be finite and positive")
        if self.index_price is not None and (
            not math.isfinite(self.index_price) or self.index_price <= 0.0
        ):
            raise ValueError("stream index_price must be finite and positive")
        if self.funding_rate is not None and not math.isfinite(self.funding_rate):
            raise ValueError("stream funding_rate must be finite")


@dataclass(frozen=True)
class BookTickerStreamRead:
    """One symbol's newest streamed top-of-book quote plus its receipt."""

    quote: BookTickerQuote
    receipt: StreamReceipt


@dataclass(frozen=True)
class LiveQuoteMid:
    """A sub-second TRADEABLE current-price reading — explicitly NOT a mark.

    Carries its own definition label and its own age so a consumer cannot record the number without
    recording what it is. ``received_time`` is the honest availability instant of this knowledge: a
    consumer that stamps a point-in-time record with an earlier clock would be backdating it.
    """

    symbol: str
    mid: float
    basis: str
    event_time: datetime
    received_time: datetime
    age_seconds: float
    #: The receipt's coordinate on the collector's monotonic clock (the SAME ``monotonic`` the
    #: source was constructed with — the exchange-clock pair in production). Carried so a consumer
    #: that re-anchors a coherent frame on this quote (``observe/live_frame.overlay_live_quote``)
    #: can stamp the derived ``mark`` field's ``received_monotonic`` on the timeline the watch
    #: lane's cache-age re-grade reads, instead of deriving it from ``age_seconds`` against a clock
    #: of its own. ``None`` = a hand-built reading (tests / adapters) — the consumer then derives.
    received_monotonic: Optional[float] = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.mid) or self.mid <= 0.0:
            raise ValueError("live quote mid must be finite and positive")
        if self.basis != QUOTE_MID_BASIS:
            # The label is the whole point of the type; a reading that could carry any label would
            # let a consumer record "quote_mid" over a number that is not one.
            raise ValueError("live quote mid must carry the quote_mid basis label")
        _aware(self.event_time, "event_time")
        _aware(self.received_time, "received_time")
        if not math.isfinite(self.age_seconds) or self.age_seconds < 0.0:
            raise ValueError("age_seconds must be finite and non-negative")
        if self.received_time < self.event_time:
            # A receipt that precedes the venue's own stamp is a clock fault, not a reading.
            raise ValueError("live quote mid received_time cannot precede event_time")
        if self.received_monotonic is not None and (
            isinstance(self.received_monotonic, bool)
            or not math.isfinite(self.received_monotonic)
            or self.received_monotonic < 0.0
        ):
            raise ValueError("received_monotonic must be finite and non-negative when present")


@dataclass(frozen=True)
class ClosedBarRead:
    """A venue-CONFIRMED closed bar (``k.x is True``) and how late the confirmation landed.

    ``confirmation_lag_seconds`` is the measurement this slice exists to produce: how long after
    a bar's close the stream actually says it is closed. It is evidence for the next slice (can
    the REST kline GET be retired?), never an input to a judgment here.
    """

    symbol: str
    timeframe: Timeframe
    bar: CandleBar
    confirmed_at: datetime
    confirmation_lag_seconds: float


@dataclass(frozen=True)
class StreamHealth:
    """Point-in-time liveness of the plane (never data recency — see the module docstring)."""

    connected: bool
    connected_since: Optional[datetime]
    frames: int
    mark_symbols: int
    book_ticker_symbols: int
    confirmed_bars: int
    synced_books: Tuple[str, ...]
    unsynced_books: Tuple[str, ...]
    max_confirmation_lag_seconds: Optional[float]


@dataclass
class _BookState:
    book: LocalOrderBook
    last_received_at: Optional[datetime] = None
    last_snapshot_monotonic: Optional[float] = None


class MarketStreamCache:
    """Thread-safe fold target for the public stream plane (one lock, O(1) writes).

    The collector thread writes; scan/entry threads read. The only non-trivial read is
    :meth:`local_book_census`, which sorts the local book once per symbol per scan tick — the
    lock is held for that sort, which is milliseconds against a cadence of tens of seconds.
    """

    def __init__(self, *, closed_bar_history: int = _CLOSED_BAR_HISTORY) -> None:
        if closed_bar_history < 1:
            raise ValueError("closed_bar_history must be positive")
        self._history = int(closed_bar_history)
        self._lock = threading.RLock()
        self._mark: Dict[str, MarkStreamRead] = {}
        self._book_ticker: Dict[str, BookTickerStreamRead] = {}
        self._closed_bars: Dict[Tuple[str, Timeframe], Deque[ClosedBarRead]] = {}
        self._books: Dict[str, _BookState] = {}
        self._connected_since: Optional[datetime] = None
        self._frames = 0
        #: Frames delivered per stream KIND on the CURRENT connection (the silence census input).
        self._deliveries: Dict[Tuple[str, str], int] = {}
        self._last_delivery_at: Dict[Tuple[str, str], datetime] = {}
        self._last_delivery_monotonic: Dict[Tuple[str, str], float] = {}

    # ── connection state ─────────────────────────────────────────────────────────────────────
    def mark_connected(self, at: datetime) -> None:
        _aware(at, "at")
        with self._lock:
            self._connected_since = at
            # A new link is a NEW census. Carrying a dead link's counts forward would let one lucky
            # earlier connection make a permanently silent stream look alive forever.
            self._deliveries = {}
            self._last_delivery_at = {}
            self._last_delivery_monotonic = {}

    def mark_disconnected(self) -> None:
        """Drop liveness AND every book: a gap in the diff sequence invalidates the local book,
        so a reconnect must re-snapshot rather than resume onto a hole (§3-O② blind != quiet)."""
        with self._lock:
            self._connected_since = None
            self._books.clear()

    def connected(self) -> bool:
        with self._lock:
            return self._connected_since is not None

    # ── folds (collector thread) ─────────────────────────────────────────────────────────────
    def record_stream_delivery(
        self,
        stream: str,
        *,
        symbol: str,
        received_at: Optional[datetime] = None,
        received_monotonic: Optional[float] = None,
    ) -> None:
        """Count ONE frame against its stream KIND — the ONLY input to the silence judgment.

        Deliberately counted at INGEST, before any admission rule: a FORMING kline is refused by the
        closed-bar contract yet it is still proof the ``kline_1m`` subscription is alive. Counting
        only admitted frames would grade a working lane as silent whenever its content was filtered.
        """
        normalized_symbol = str(symbol).strip().upper()
        if not normalized_symbol:
            raise ValueError("symbol must be non-empty")
        key = (normalized_symbol, stream)
        with self._lock:
            self._deliveries[key] = self._deliveries.get(key, 0) + 1
            if received_at is not None:
                _aware(received_at, "received_at")
                self._last_delivery_at[key] = received_at
            if received_monotonic is not None:
                if not math.isfinite(received_monotonic) or received_monotonic < 0.0:
                    raise ValueError("received_monotonic must be finite and non-negative")
                self._last_delivery_monotonic[key] = received_monotonic

    def stream_deliveries(self) -> Dict[str, int]:
        """Frames-per-stream-kind on the current connection (a copy — callers never mutate state)."""
        with self._lock:
            totals: Dict[str, int] = {}
            for (_, stream), count in self._deliveries.items():
                totals[stream] = totals.get(stream, 0) + count
            return totals

    def stream_delivery_census(
        self,
    ) -> Tuple[
        Optional[datetime],
        Dict[Tuple[str, str], int],
        Dict[Tuple[str, str], datetime],
        Dict[Tuple[str, str], float],
    ]:
        with self._lock:
            return (
                self._connected_since,
                dict(self._deliveries),
                dict(self._last_delivery_at),
                dict(self._last_delivery_monotonic),
            )

    def record_mark(self, read: MarkStreamRead) -> None:
        with self._lock:
            self._frames += 1
            self._mark[read.symbol] = read

    def record_book_ticker(self, read: BookTickerStreamRead) -> None:
        with self._lock:
            self._frames += 1
            self._book_ticker[read.quote.symbol] = read

    def record_closed_bar(self, read: ClosedBarRead) -> None:
        """Append a CONFIRMED bar. A duplicate ``open_time`` replaces in place (the venue can
        re-send a closed bar); an out-of-order older bar is ignored rather than reordering."""
        key = (read.symbol, read.timeframe)
        with self._lock:
            self._frames += 1
            bars = self._closed_bars.setdefault(key, deque(maxlen=self._history))
            for index, existing in enumerate(bars):
                if existing.bar.open_time == read.bar.open_time:
                    bars[index] = read
                    return
            if bars and read.bar.open_time < bars[-1].bar.open_time:
                return
            bars.append(read)

    def record_depth_event(self, symbol: str, event: DepthEvent, *, received_at: datetime) -> None:
        """Buffer/apply one diff frame. A sequence gap leaves the book GAPPED for the resync
        worker to re-snapshot — never a silently patched book."""
        _aware(received_at, "received_at")
        symbol = symbol.upper()
        with self._lock:
            self._frames += 1
            state = self._books.setdefault(symbol, _BookState(book=LocalOrderBook()))
            try:
                state.book.buffer(event)
            except (SequenceGapError, ValueError, RuntimeError) as error:
                logger.warning(
                    "depth stream desynchronized symbol=%s (%s) — resnapshot pending",
                    symbol,
                    error,
                )
                return
            if state.book.state is BookSyncState.SYNCED:
                state.last_received_at = received_at

    def depth_snapshot_due(self, symbol: str, monotonic_now: float) -> bool:
        """True when this symbol's book needs a REST snapshot splice right now."""
        symbol = symbol.upper()
        with self._lock:
            state = self._books.get(symbol)
            if state is None or state.book.state is BookSyncState.SYNCED:
                return False
            if state.book.buffered_events < _DEPTH_MIN_BUFFERED_EVENTS:
                return False
            last = state.last_snapshot_monotonic
            return (
                last is None
                or monotonic_now - last >= DEPTH_RESNAPSHOT_MIN_INTERVAL_SECONDS
            )

    def note_depth_snapshot_attempt(self, symbol: str, monotonic_now: float) -> None:
        symbol = symbol.upper()
        with self._lock:
            state = self._books.get(symbol)
            if state is not None:
                state.last_snapshot_monotonic = monotonic_now

    def apply_depth_snapshot(self, symbol: str, snapshot: OrderBookSnapshot) -> bool:
        """Splice a REST depth snapshot onto the buffered diffs. False = not spliceable yet."""
        symbol = symbol.upper()
        received_at = snapshot.received_at
        if received_at is None:
            raise ValueError("depth snapshot must carry its receive time")
        typed = DepthSnapshot(
            last_update_id=snapshot.last_update_id,
            bids=tuple((level.price, level.quantity) for level in snapshot.bids),
            asks=tuple((level.price, level.quantity) for level in snapshot.asks),
            event_time=received_at,
        )
        with self._lock:
            state = self._books.get(symbol)
            if state is None:
                return False
            try:
                state.book.apply_snapshot(typed)
            except (SequenceGapError, ValueError, RuntimeError):
                # Not spliceable with what is buffered yet — the worker retries after the
                # spacing interval, by which point the buffer brackets a newer snapshot.
                return False
            state.last_received_at = received_at
            return True

    # ── reads (consumer threads) ─────────────────────────────────────────────────────────────
    def read_mark(
        self, symbol: str, *, monotonic_now: float, max_age_seconds: float
    ) -> Optional[MarkStreamRead]:
        return self._fresh(self._mark, symbol.upper(), monotonic_now, max_age_seconds)

    def read_book_ticker(
        self, symbol: str, *, monotonic_now: float, max_age_seconds: float
    ) -> Optional[BookTickerStreamRead]:
        return self._fresh(
            self._book_ticker, symbol.upper(), monotonic_now, max_age_seconds
        )

    def _fresh(
        self,
        store: Mapping[str, object],
        symbol: str,
        monotonic_now: float,
        max_age_seconds: float,
    ):
        """Newest entry for ``symbol`` iff the socket is UP and the entry is inside its ceiling.

        The liveness gate comes first on purpose: a cached value from a connection that has since
        died is not a market reading, it is a memory — serving it would be the silent fallback this
        plane exists to avoid (§3-O②).
        """
        if not math.isfinite(monotonic_now) or monotonic_now < 0.0:
            raise ValueError("monotonic_now must be finite and non-negative")
        if not math.isfinite(max_age_seconds) or max_age_seconds <= 0.0:
            raise ValueError("max_age_seconds must be finite and positive")
        with self._lock:
            if self._connected_since is None:
                return None
            read = store.get(symbol)
        if read is None:
            return None
        age = monotonic_now - read.receipt.received_monotonic
        if age < 0.0 or age > max_age_seconds:
            return None
        return read

    def closed_bars(self, symbol: str, timeframe: Timeframe) -> Tuple[ClosedBarRead, ...]:
        with self._lock:
            return tuple(self._closed_bars.get((symbol.upper(), timeframe), ()))

    def local_book_census(self, symbol: str) -> Optional[OrderBookSnapshot]:
        """The FULL synchronized local book, or ``None`` when this symbol has no usable one.

        Full — not top-N — on purpose: the D6 census grades band coverage by PRICE distance, and
        a truncated view is exactly the defect this plane removes. ``None`` means "fall back to
        the REST depth GET", which is the pre-existing behaviour byte for byte.
        """
        symbol = symbol.upper()
        with self._lock:
            state = self._books.get(symbol)
            if (
                state is None
                or state.book.state is not BookSyncState.SYNCED
                or state.last_received_at is None
            ):
                return None
            try:
                return state.book.view(received_at=state.last_received_at)
            except (RuntimeError, ValueError):
                logger.warning("local book view failed symbol=%s", symbol, exc_info=True)
                self._books.pop(symbol, None)
                return None

    def local_book_status(self, symbol: str) -> BookSyncEvidence:
        """Current local-book state even when the REST fallback has to supply the value."""

        symbol = symbol.upper()
        with self._lock:
            state = self._books.get(symbol)
            if state is None:
                return BookSyncEvidence(
                    state=BookSyncState.EMPTY,
                    last_update_id=None,
                    buffered_events=0,
                    gap_count=0,
                    resync_count=0,
                    last_gap_reason=None,
                    received_at=None,
                )
            return state.book.evidence(received_at=state.last_received_at)

    def health(self) -> StreamHealth:
        with self._lock:
            lags = [
                read.confirmation_lag_seconds
                for bars in self._closed_bars.values()
                for read in bars
            ]
            return StreamHealth(
                connected=self._connected_since is not None,
                connected_since=self._connected_since,
                frames=self._frames,
                mark_symbols=len(self._mark),
                book_ticker_symbols=len(self._book_ticker),
                confirmed_bars=len(lags),
                synced_books=tuple(
                    sorted(
                        symbol
                        for symbol, state in self._books.items()
                        if state.book.state is BookSyncState.SYNCED
                    )
                ),
                unsynced_books=tuple(
                    sorted(
                        symbol
                        for symbol, state in self._books.items()
                        if state.book.state is not BookSyncState.SYNCED
                    )
                ),
                max_confirmation_lag_seconds=max(lags) if lags else None,
            )


class MarketStreamCollector:
    """Daemon-thread collector for ONE combined public stream (fail-soft observation plane).

    Structurally the sibling of :class:`~auto_trade.market_data.sources.binance_ws.ForceOrderCollector`
    — same restartable daemon thread, same capped reconnect backoff, same in-loop stop watcher
    (``async for`` blocks on the next frame, so a quiet market must not defer ``stop()``) — and
    the same lifecycle owner (``AppWorkerGroup``). It differs in three ways: the URL is the
    multiplexed ``/stream?streams=`` form, the depth lane needs a REST snapshot (fetched off the
    event loop through the injected ``depth_snapshot_fetcher``), and the subscription is resolved
    PER CONNECTION so a stream kind this host has proven mute across every subscribed symbol is
    dropped from the next reconnect
    (:meth:`evaluate_silence` — see the module docstring's SUBSCRIBED != DELIVERED note).
    """

    def __init__(
        self,
        symbols: Tuple[str, ...],
        *,
        cache: MarketStreamCache,
        clock: Callable[[], Tuple[datetime, float]],
        depth_snapshot_fetcher: Optional[Callable[[str, int], OrderBookSnapshot]] = None,
        websocket_base_url: str = BINANCE_PUBLIC_USDM_WEBSOCKET_URL,
    ) -> None:
        if websocket_base_url != BINANCE_PUBLIC_USDM_WEBSOCKET_URL:
            # Same stance as the force-order collector: the ONE public stream host is the
            # endpoint contract's constant, and a different host must fail at construction.
            raise ValueError("websocket_base_url must be the public USD-M stream host")
        self._symbols = tuple(sorted({symbol.upper() for symbol in symbols}))
        if not self._symbols:
            raise ValueError("market stream collector requires at least one symbol")
        self._cache = cache
        self._clock = clock
        self._depth_fetcher = depth_snapshot_fetcher
        self._builder = PublicMarketDataRequestBuilder(
            PublicMarketDataEndpoint.binance_usdm()
        )
        #: Stream kinds this HOST has proven it will not serve (see the module docstring). Populated
        #: by :meth:`evaluate_silence`, consumed by the NEXT reconnect's subscription, and cleared by
        #: :meth:`start` — a run-local judgment, never a durable disable.
        self._silent_streams: set[str] = set()
        #: What the CURRENT connection actually subscribed (the silence judgment's denominator).
        self._subscribed: Tuple[str, ...] = SUBSCRIBED_STREAMS
        self._connected_monotonic: Optional[float] = None
        self._url = self._build_url(SUBSCRIBED_STREAMS)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _build_url(self, streams: Tuple[str, ...]) -> str:
        """One combined-stream URL over ``streams`` for every symbol.

        안전 S2-6: ONE validated assembly site. Every name here passes the same symbol shape and
        stream allowlist the single-stream form enforces.
        """
        pairs = [(symbol, stream) for symbol in self._symbols for stream in streams]
        return self._builder.combined_websocket(pairs).url

    def _active_streams(self) -> Tuple[str, ...]:
        """The kinds the next connection subscribes = everything this host has not proven mute."""
        active = tuple(
            stream for stream in SUBSCRIBED_STREAMS if stream not in self._silent_streams
        )
        if not active:
            # Everything went silent. Dropping names cannot help a host that delivers nothing at all
            # (and an empty subscription is not even a buildable URL), so re-ask for the full set and
            # let the census keep saying so rather than fail the socket into permanent silence.
            logger.warning(
                "every public stream is silent from this host — resubscribing to the full set"
            )
            self._silent_streams.clear()
            return SUBSCRIBED_STREAMS
        return active

    def evaluate_silence(self, monotonic_now: float) -> Tuple[str, ...]:
        """Judge kinds silent only after every subscribed symbol exceeds its silence window.

        Returns only the kinds judged silent by THIS call, so the caller's warning fires exactly once
        per kind per run. One symbol's delivery keeps the kind subscribed for every symbol; lagging
        symbols remain visible as ``NO_DELIVERY`` in the capability census. A kind not subscribed
        on this connection is never judged — silence is measured against the CURRENT link only
        (:meth:`MarketStreamCache.mark_connected` resets the counts).
        """
        connected_at = self._connected_monotonic
        if connected_at is None or not math.isfinite(monotonic_now):
            return ()
        elapsed = monotonic_now - connected_at
        if elapsed < 0.0:
            return ()
        _, _, _, last_delivery_monotonic = self._cache.stream_delivery_census()
        newly = tuple(
            stream
            for stream in self._subscribed
            if stream not in self._silent_streams
            and all(
                monotonic_now
                - last_delivery_monotonic.get((symbol, stream), connected_at)
                >= silence_window_seconds(stream)
                for symbol in self._symbols
            )
        )
        self._silent_streams.update(newly)
        return newly

    def capability_census(
        self, *, available_at: datetime, monotonic_now: float
    ) -> Tuple[StreamCapabilityCensus, ...]:
        """Return one auditable row per symbol x stream kind for the current connection."""

        _aware(available_at, "available_at")
        connected_since, deliveries, last_at, last_monotonic = (
            self._cache.stream_delivery_census()
        )
        connected = connected_since is not None and self._connected_monotonic is not None
        rows = []
        for symbol in self._symbols:
            for stream in SUBSCRIBED_STREAMS:
                key = (symbol, stream)
                count = deliveries.get(key, 0)
                isolated = stream in self._silent_streams or stream not in self._subscribed
                if not connected:
                    status = ReceptionStatus.DISCONNECTED
                elif count == 0:
                    age = monotonic_now - float(self._connected_monotonic)
                    status = (
                        ReceptionStatus.NO_DELIVERY
                        if isolated or age >= silence_window_seconds(stream)
                        else ReceptionStatus.CONNECTED
                    )
                else:
                    last = last_monotonic.get(key)
                    status = (
                        ReceptionStatus.NO_DELIVERY
                        if last is not None
                        and monotonic_now - last >= silence_window_seconds(stream)
                        else ReceptionStatus.DELIVERED
                    )
                capability = source_capability(_STREAM_CAPABILITY_FIELD[stream])
                rows.append(
                    StreamCapabilityCensus(
                        symbol=symbol,
                        stream=stream,
                        field_name=capability.field_name,
                        source=capability.source,
                        market=capability.market,
                        transport=capability.transport,
                        authority=capability.authority,
                        reception_semantics=capability.reception_semantics,
                        reception_status=status,
                        connected_since=connected_since,
                        last_received_at=last_at.get(key),
                        available_at=available_at,
                        deliveries=count,
                        coverage=capability.coverage,
                        calculation_version=capability.calculation_version,
                        isolated=isolated,
                    )
                )
        return tuple(rows)

    def _log_census(self, *, available_at: datetime, monotonic_now: float) -> None:
        """Emit aggregate health plus the auditable symbol x stream delivery matrix."""

        rows = self.capability_census(
            available_at=available_at,
            monotonic_now=monotonic_now,
        )
        capabilities = ",".join(
            f"{row.symbol}:{row.stream}={row.reception_status.value}" for row in rows
        ) or "-"
        health = self._cache.health()
        logger.info(
            "market stream census frames=%d mark=%d book_ticker=%d bars=%d "
            "synced=%s unsynced=%s silent=%s max_bar_confirm_lag=%s capabilities=%s",
            health.frames,
            health.mark_symbols,
            health.book_ticker_symbols,
            health.confirmed_bars,
            ",".join(health.synced_books) or "-",
            ",".join(health.unsynced_books) or "-",
            ",".join(self.silent_streams) or "-",
            (
                "n/a"
                if health.max_confirmation_lag_seconds is None
                else f"{health.max_confirmation_lag_seconds:.2f}s"
            ),
            capabilities,
        )

    @property
    def url(self) -> str:
        return self._url

    @property
    def silent_streams(self) -> Tuple[str, ...]:
        return tuple(sorted(self._silent_streams))

    # ── lifecycle ────────────────────────────────────────────────────────────────────────────
    def start(self) -> None:
        """Start (or RESTART) the collector thread — a stop/start cycle must not leave the plane
        permanently blind (the force-order collector's grok S2 lesson, same shape)."""
        if self._thread is not None and self._thread.is_alive():
            return
        # A restart RE-ASKS for everything. The silence judgment is evidence about a host/link, not a
        # verdict about a stream name — a deploy, a network change, or simply a different venue mood
        # must get a fresh chance, so the exclusion can never outlive the run that measured it.
        self._silent_streams.clear()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="market-stream-collector", daemon=True
        )
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self, *, join_timeout: float = 3.0) -> None:
        self.request_stop()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.0, float(join_timeout)))
        if thread is not None and thread.is_alive():
            raise TimeoutError("market stream collector did not stop before the deadline")
        self._thread = None

    def _run(self) -> None:
        try:
            asyncio.run(self._loop())
        except Exception:  # noqa: BLE001 — an observation plane never propagates
            logger.warning("market stream collector loop died", exc_info=True)
        finally:
            self._cache.mark_disconnected()

    async def _loop(self) -> None:
        import websockets

        backoff = _RECONNECT_BACKOFF_START
        while not self._stop.is_set():
            try:
                # Resolve the subscription PER CONNECTION: a kind judged silent on the previous link
                # is dropped from this one (its data keeps coming from REST, which stays its SSOT).
                self._subscribed = self._active_streams()
                self._url = self._build_url(self._subscribed)
                async with websockets.connect(
                    self._url,
                    ping_interval=20,
                    # Same 60s pong tolerance as the force-order stream: 20s proved over-sensitive
                    # on this host and its self-severed links cost more coverage than they bought.
                    ping_timeout=60,
                    close_timeout=5,
                ) as connection:
                    now, connected_monotonic = self._clock()
                    self._cache.mark_connected(now)
                    self._connected_monotonic = connected_monotonic
                    logger.info(
                        "market stream connected symbols=%d streams=%d subscribed=%s",
                        len(self._symbols),
                        len(self._symbols) * len(self._subscribed),
                        ",".join(self._subscribed),
                    )
                    backoff = _RECONNECT_BACKOFF_START

                    async def watch_stop() -> None:
                        while not self._stop.is_set():
                            await asyncio.sleep(_WATCH_INTERVAL_SECONDS)
                        await connection.close()

                    watcher = asyncio.ensure_future(watch_stop())
                    resync = asyncio.ensure_future(self._resync_loop())
                    census = asyncio.ensure_future(self._census_loop())
                    try:
                        async for message in connection:
                            self._ingest(message)
                            if self._stop.is_set():
                                break
                    finally:
                        for task in (watcher, resync, census):
                            task.cancel()
            except Exception as error:  # noqa: BLE001 — reconnect with backoff, never die
                if self._stop.is_set():
                    break
                logger.warning(
                    "market stream disconnected (%s) — reconnect in %.0fs", error, backoff
                )
                slept = 0.0
                while slept < backoff and not self._stop.is_set():
                    await asyncio.sleep(_WATCH_INTERVAL_SECONDS)
                    slept += _WATCH_INTERVAL_SECONDS
                backoff = min(_RECONNECT_BACKOFF_CAP, backoff * 2)
            finally:
                self._cache.mark_disconnected()
                # The silence clock belongs to a LINK. Clearing it here means the next connection
                # starts its window from zero instead of charging a reconnect gap to a stream.
                self._connected_monotonic = None

    async def _resync_loop(self) -> None:
        """Re-snapshot every book that is not SYNCED, off the event loop.

        The REST fetch blocks, so it runs in the default executor while diff frames keep
        buffering — which is exactly the venue's documented splice procedure (buffer, snapshot,
        drop everything older, apply the overlapping event onward).
        """
        if self._depth_fetcher is None:
            return
        loop = asyncio.get_running_loop()
        # VENUE COOLDOWN IS A FIRST-CLASS SIGNAL HERE TOO (2026-09-05 safety REFUTE S2-6). A bare
        # ``except Exception`` swallowed ``CooldownRequired`` and re-fired the weight-20 snapshot
        # GET on the 5s cadence — six persistently unsynced books would grind ~1,440 weight/min
        # into a 429/418 that the SCAN lane then pays for. Every other lane honours the parsed
        # ``Retry-After`` (``observe/capture.py`` re-raises it); this loop now parks ALL snapshot
        # fetches until the venue's own wait has elapsed, falling back to the same conservative
        # wait the scan lane uses when the header is absent.
        cooldown_until: Optional[float] = None
        while not self._stop.is_set():
            await asyncio.sleep(_WATCH_INTERVAL_SECONDS)
            for symbol in self._symbols:
                if self._stop.is_set():
                    return
                monotonic_now = self._clock()[1]
                if cooldown_until is not None:
                    if monotonic_now < cooldown_until:
                        break  # one venue, one cooldown — skip every symbol this pass
                    cooldown_until = None
                if not self._cache.depth_snapshot_due(symbol, monotonic_now):
                    continue
                self._cache.note_depth_snapshot_attempt(symbol, monotonic_now)
                try:
                    snapshot = await loop.run_in_executor(
                        None, self._depth_fetcher, symbol, DEPTH_SNAPSHOT_LIMIT
                    )
                except asyncio.CancelledError:
                    raise
                except CooldownRequired as cooldown:
                    wait = cooldown.retry_after_seconds
                    if wait is None or not math.isfinite(wait) or wait <= 0:
                        wait = DEPTH_RESNAPSHOT_COOLDOWN_FALLBACK_SECONDS
                    cooldown_until = monotonic_now + float(wait)
                    logger.warning(
                        "depth snapshot fetch hit venue cooldown http=%s symbol=%s — "
                        "parking all resnapshots for %.0fs",
                        cooldown.status_code, symbol, wait,
                    )
                    break
                except Exception:  # noqa: BLE001 — a failed snapshot retries on cadence
                    logger.warning(
                        "depth snapshot fetch failed symbol=%s — book stays unsynced",
                        symbol,
                        exc_info=True,
                    )
                    continue
                try:
                    spliced = self._cache.apply_depth_snapshot(symbol, snapshot)
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "depth snapshot splice failed symbol=%s", symbol, exc_info=True
                    )
                    continue
                if spliced:
                    logger.info("local order book synchronized symbol=%s", symbol)

    async def _census_loop(self) -> None:
        """One periodic evidence line — the plane must be measurable, not merely running."""
        while not self._stop.is_set():
            await asyncio.sleep(_CENSUS_LOG_INTERVAL_SECONDS)
            available_at, monotonic_now = self._clock()
            newly_silent = self.evaluate_silence(monotonic_now)
            if newly_silent:
                # ONE warning per kind per run — the census line below carries the standing state, so
                # repeating this every minute would only bury it.
                logger.warning(
                    "venue silent from this host: %s — REST remains SSOT for these; unsubscribed "
                    "from the next reconnect (re-asked on collector restart)",
                    ",".join(newly_silent),
                )
            self._log_census(
                available_at=available_at,
                monotonic_now=monotonic_now,
            )

    # ── fold ─────────────────────────────────────────────────────────────────────────────────
    def _ingest(self, message: str) -> None:
        try:
            frame = json.loads(message)
            data = frame.get("data") if isinstance(frame, dict) else None
            if not isinstance(data, dict):
                return
            symbol = str(data.get("s", "")).upper()
            if symbol not in self._symbols:
                return
            # Delivery census BEFORE any admission rule (see record_stream_delivery): the question it
            # answers is "did this subscription answer at all", not "was the content usable".
            received_time, received_monotonic = self._clock()
            kind = _stream_kind(frame.get("stream"))
            if kind is not None:
                self._cache.record_stream_delivery(
                    kind,
                    symbol=symbol,
                    received_at=received_time,
                    received_monotonic=received_monotonic,
                )
            event_type = str(data.get("e", ""))
            if event_type == "markPriceUpdate":
                self._fold_mark(symbol, data, received_time, received_monotonic)
            elif event_type == "bookTicker":
                self._fold_book_ticker(symbol, data, received_time, received_monotonic)
            elif event_type == "kline":
                self._fold_kline(symbol, data, received_time)
            elif event_type == "depthUpdate":
                self._fold_depth(symbol, data, received_time)
        except Exception:  # noqa: BLE001 — one malformed frame never kills the stream
            logger.debug("market stream frame ignored (malformed)", exc_info=True)

    def _receipt(
        self, raw_event_ms: object, received_time: datetime, received_monotonic: float
    ) -> Optional[StreamReceipt]:
        event_time = _epoch_ms(raw_event_ms)
        if event_time is None:
            return None
        try:
            return StreamReceipt(
                event_time=event_time,
                received_time=received_time,
                received_monotonic=received_monotonic,
            )
        except ValueError:
            # A future-stamped frame is a clock defect on one side of the wire; it must never
            # become a VALID observation (the REST producer holds the identical line).
            return None

    def _fold_mark(
        self,
        symbol: str,
        data: Mapping[str, object],
        received_time: datetime,
        received_monotonic: float,
    ) -> None:
        mark = _finite(data.get("p"))
        if mark is None or mark <= 0.0:
            return
        receipt = self._receipt(data.get("E"), received_time, received_monotonic)
        if receipt is None:
            return
        index = _finite(data.get("i"))
        funding = _finite(data.get("r"))
        try:
            read = MarkStreamRead(
                symbol=symbol,
                mark_price=mark,
                index_price=index if index is not None and index > 0.0 else None,
                funding_rate=funding,
                receipt=receipt,
            )
        except ValueError:
            return
        self._cache.record_mark(read)

    def _fold_book_ticker(
        self,
        symbol: str,
        data: Mapping[str, object],
        received_time: datetime,
        received_monotonic: float,
    ) -> None:
        values = {
            "bid_price": _finite(data.get("b")),
            "bid_quantity": _finite(data.get("B")),
            "ask_price": _finite(data.get("a")),
            "ask_quantity": _finite(data.get("A")),
        }
        if any(value is None for value in values.values()):
            return
        # ``E`` is the event push time; the futures bookTicker also carries ``T`` (transaction
        # time). ``E`` is the one every other lane compares against, so it is the event clock.
        receipt = self._receipt(data.get("E"), received_time, received_monotonic)
        if receipt is None:
            return
        try:
            quote = BookTickerQuote(
                symbol=symbol, event_time=receipt.event_time, **values
            )
        except ValueError:
            # Crossed/degenerate quote — the REST converter refuses it too, so refuse it here
            # rather than let a corrupt touch reach the feasibility producer.
            return
        self._cache.record_book_ticker(
            BookTickerStreamRead(quote=quote, receipt=receipt)
        )

    def _fold_kline(
        self, symbol: str, data: Mapping[str, object], received_time: datetime
    ) -> None:
        """Fold ONE kline frame — CONFIRMED bars only (``k.x is True``).

        This is the lookahead boundary of the whole module: a forming bar returns here and is
        never stored. Only the six core OHLCV fields are kept; the per-bar order-flow aggregates
        are deliberately not carried, because stage 1 uses these bars ONLY to cross-check the
        REST series and a stricter construction has more ways to reject a sound bar.
        """
        candle = data.get("k")
        if not isinstance(candle, dict) or candle.get("x") is not True:
            return
        timeframe = _KLINE_INTERVAL_TO_TIMEFRAME.get(str(candle.get("i", "")))
        if timeframe is None:
            return
        open_time = _epoch_ms(candle.get("t"))
        if open_time is None:
            return
        prices = {
            "open": _finite(candle.get("o")),
            "high": _finite(candle.get("h")),
            "low": _finite(candle.get("l")),
            "close": _finite(candle.get("c")),
        }
        volume = _finite(candle.get("v"))
        if volume is None or any(value is None for value in prices.values()):
            return
        close_time = open_time + timedelta(seconds=timeframe_seconds(timeframe))
        if (close_time - received_time).total_seconds() > _FUTURE_SKEW_TOLERANCE_SECONDS:
            # A "closed" bar whose close is still in our future is a clock/venue defect, not a
            # closed bar — refusing it keeps the closed-bar contract free of lookahead by
            # construction as well as by the ``x`` flag.
            return
        try:
            bar = CandleBar(
                open_time=open_time,
                close_time=close_time,
                volume=volume,
                **prices,
            )
        except ValueError:
            logger.debug(
                "kline confirmation rejected symbol=%s tf=%s", symbol, timeframe.value
            )
            return
        self._cache.record_closed_bar(
            ClosedBarRead(
                symbol=symbol,
                timeframe=timeframe,
                bar=bar,
                confirmed_at=received_time,
                confirmation_lag_seconds=(received_time - close_time).total_seconds(),
            )
        )

    def _fold_depth(
        self, symbol: str, data: Mapping[str, object], received_time: datetime
    ) -> None:
        first = data.get("U")
        final = data.get("u")
        previous = data.get("pu")
        event_time = _epoch_ms(data.get("E"))
        if event_time is None or first is None or final is None or previous is None:
            return
        try:
            event = DepthEvent(
                first_update_id=int(first),
                final_update_id=int(final),
                previous_final_update_id=int(previous),
                bids=tuple(
                    (float(row[0]), float(row[1])) for row in data.get("b", ()) or ()
                ),
                asks=tuple(
                    (float(row[0]), float(row[1])) for row in data.get("a", ()) or ()
                ),
                event_time=event_time,
            )
        except (TypeError, ValueError, IndexError):
            return
        self._cache.record_depth_event(symbol, event, received_at=received_time)


def _stream_observed(value: float, receipt: StreamReceipt) -> Observed[float]:
    """Wrap a streamed scalar in the SAME graded shape the REST producer emits.

    Provenance is the stream source name, so ``FieldMeta.source`` answers "which transport
    carried this" after the fact. Every value reaching here already passed the producer-side
    domain and lookahead checks at fold time, so the grade is VALID.
    """
    return Observed(
        value,
        FieldMeta(
            source=STREAM_SOURCE_NAME,
            event_time=receipt.event_time,
            received_time=receipt.received_time,
            received_monotonic=receipt.received_monotonic,
            sequence=None,
            quality=FieldQuality.VALID,
            errors=(),
        ),
    )


class StreamBackedPublicSource(BinancePublicRestSource):
    """The REST producer, preferring the public stream plane wherever it is demonstrably fresher.

    Every override is REST-first in the failure direction: an empty cache, a dead socket, or a
    stale entry falls through to ``super()`` and the runtime behaves byte-identically to the
    pre-stream build. Nothing here fabricates a value.

    Request budget, stated per override (2026-09-05 safety REFUTE S3-10 corrected the blanket
    "same REST requests" claim): ``premium_index_fields`` and ``klines_with_received_time`` still
    spend their GET every time (the streamed values pre-empt / cross-check the parsed result, so
    the kline cross-check stays honest); ``book_ticker`` SKIPS its GET when the streamed quote is
    within ``BOOK_TICKER_PREFER_MAX_AGE_SECONDS`` — a pushed top-of-book that young is at least as
    fresh as a GET's response would be, and the E-4 sizing coordinate and the passive-invalidation
    fence both read it (a ≤1s quote versus a ~100-300ms REST round trip is not a staleness
    regression, and the live mid seam below is gated on the same age).
    """

    def __init__(
        self,
        transport: PublicRestTransport,
        request_builder: Optional[PublicMarketDataRequestBuilder] = None,
        *,
        cache: MarketStreamCache,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(transport, request_builder, monotonic=monotonic)
        self._cache = cache

    # -- the collector's own REST door (never the preferring override, or the depth resync
    #    would ask the local book for the snapshot that is supposed to seed it) --------------
    def rest_depth(self, symbol: str, limit: int) -> OrderBookSnapshot:
        return BinancePublicRestSource.depth(self, symbol, limit)

    def live_quote_mid(self, symbol: str) -> Optional[LiveQuoteMid]:
        """The freshest streamed top-of-book MID, or ``None`` — deliberately WITHOUT a REST fallback.

        This is the seam a PER-TICK consumer uses to ask "where is the price right now" against a
        coherent snapshot whose mark is a scan window (~45s) old. ``None`` means exactly "the stream
        plane holds nothing fresher than what you already have", and the caller then keeps its own
        reading byte-identically — it does NOT mean "go fetch". A REST fallback here would spend one
        GET per position per manage tick against the shared IP budget to buy a number the caller can
        already read off its snapshot, so the absence of one is the design, not an omission.

        The value is a QUOTE MID, not the premiumIndex mark (:data:`QUOTE_MID_BASIS` rides with it):
        the two are different definitions, and on this host the mark stream delivers nothing at all,
        so the quote is the ONLY sub-second price this plane can honestly serve.
        """
        try:
            monotonic_now = self._monotonic()
            read = self._cache.read_book_ticker(
                symbol.upper(),
                monotonic_now=monotonic_now,
                max_age_seconds=LIVE_MID_PREFER_MAX_AGE_SECONDS,
            )
        except Exception:  # noqa: BLE001 — an observation plane never breaks a consumer
            logger.warning("live quote mid read failed symbol=%s", symbol, exc_info=True)
            return None
        if read is None:
            return None
        quote = read.quote
        # The quote already passed BookTickerQuote's domain checks (finite, positive, uncrossed) at
        # fold time, so the midpoint of a VALID touch is itself valid; the guard below only catches
        # arithmetic degeneracy, never a relaxation of that contract.
        mid = (float(quote.bid_price) + float(quote.ask_price)) / 2.0
        try:
            return LiveQuoteMid(
                symbol=quote.symbol,
                mid=mid,
                basis=QUOTE_MID_BASIS,
                event_time=read.receipt.event_time,
                received_time=read.receipt.received_time,
                # One monotonic sample for BOTH the freshness gate above and this age, so the number
                # a consumer records can never exceed the ceiling that admitted it.
                age_seconds=max(0.0, monotonic_now - read.receipt.received_monotonic),
                # The receipt's own coordinate on the collector's monotonic clock (the source's
                # injected ``monotonic``) — the live-frame overlay stamps the derived mark with it.
                received_monotonic=read.receipt.received_monotonic,
            )
        except ValueError:
            return None

    def local_book_census(self, symbol: str) -> Optional[OrderBookSnapshot]:
        """Full synchronized local book for the D6 depth census, or ``None`` to use REST."""
        try:
            return self._cache.local_book_census(symbol)
        except Exception:  # noqa: BLE001 — an observation plane never breaks a capture
            logger.warning("local book census failed symbol=%s", symbol, exc_info=True)
            return None

    def observed_depth(self, symbol: str) -> Optional[OrderBookSnapshot]:
        """Latest original receipt from synchronized depth or an already-returned REST book.

        Reads only; REST retention never seeds or upgrades the D6 local-book census.
        Equal receipts prefer the full synchronized book. Consumer cutoff and economic
        vintage checks still apply, including when either retained receipt is stale.
        """
        rest = super().observed_depth(symbol)
        local = self.local_book_census(symbol)
        if local is None or local.received_at is None:
            return rest
        if rest is None or local.received_at >= rest.received_at:
            return local
        return rest

    def local_book_status(self, symbol: str) -> BookSyncEvidence:
        try:
            return self._cache.local_book_status(symbol)
        except Exception:  # noqa: BLE001
            logger.warning("local book status failed symbol=%s", symbol, exc_info=True)
            return BookSyncEvidence(
                state=BookSyncState.EMPTY,
                last_update_id=None,
                buffered_events=0,
                gap_count=0,
                resync_count=0,
                last_gap_reason=None,
                received_at=None,
            )

    def premium_index_fields(self, symbol: str) -> Mapping[str, Observed[float]]:
        """REST-authoritative premium-index fields; WS mark/index are cross-check only.

        No WS value is overlaid. The stream's ``r`` and the REST
        ``lastFundingRate`` are the same concept but not provably the same sampling, and funding
        carries a 180s freshness policy — so the overlay would trade a semantic risk for no
        latency the consumers can use. It is cached (:class:`MarkStreamRead`) for the slice that
        proves the equivalence.
        """
        fields = dict(super().premium_index_fields(symbol))
        try:
            read = self._cache.read_mark(
                symbol.upper(),
                monotonic_now=self._monotonic(),
                max_age_seconds=MARK_PREFER_MAX_AGE_SECONDS,
            )
        except Exception:  # noqa: BLE001
            logger.warning("stream mark read failed symbol=%s", symbol, exc_info=True)
            return fields
        if read is None:
            return fields
        rest_mark = fields.get(PRODUCER_MARK_FIELD)
        rest_index = fields.get(INDEX_PRICE_FIELD)
        if rest_mark is not None and rest_mark.value != read.mark_price:
            logger.warning(
                "mark cross-check mismatch symbol=%s rest=%s ws=%s; REST kept",
                symbol,
                rest_mark.value,
                read.mark_price,
            )
        if (
            read.index_price is not None
            and rest_index is not None
            and rest_index.value != read.index_price
        ):
            logger.warning(
                "index cross-check mismatch symbol=%s rest=%s ws=%s; REST kept",
                symbol,
                rest_index.value,
                read.index_price,
            )
        return fields

    def book_ticker(self, symbol: str) -> BookTickerQuote:
        """The streamed top of book when it is at least as fresh as a GET would be, else REST."""
        try:
            read = self._cache.read_book_ticker(
                symbol.upper(),
                monotonic_now=self._monotonic(),
                max_age_seconds=BOOK_TICKER_PREFER_MAX_AGE_SECONDS,
            )
        except Exception:  # noqa: BLE001
            logger.warning("stream quote read failed symbol=%s", symbol, exc_info=True)
            read = None
        if read is not None:
            return read.quote
        return super().book_ticker(symbol)

    def klines_with_received_time(
        self, symbol: str, timeframe: Timeframe, limit: int
    ) -> Tuple[Tuple[CandleBar, ...], datetime]:
        """The REST window, unchanged — plus a cross-check against the CONFIRMED stream bars.

        Stage 1 is observation only: REST is returned verbatim whether or not the streamed bar
        agrees, and a disagreement is a WARN carrying both readings. That is the evidence the
        next slice needs before a streamed bar may ever REPLACE a fetched one.
        """
        series, received = super().klines_with_received_time(symbol, timeframe, limit)
        try:
            self._cross_check_closed_bars(symbol.upper(), timeframe, series)
        except Exception:  # noqa: BLE001 — a cross-check never fails a capture
            logger.debug("closed-bar cross-check failed", exc_info=True)
        return series, received

    def _cross_check_closed_bars(
        self, symbol: str, timeframe: Timeframe, series: Tuple[CandleBar, ...]
    ) -> None:
        confirmations = self._cache.closed_bars(symbol, timeframe)
        if not confirmations or not series:
            return
        by_open = {candle.open_time: candle for candle in series}
        for confirmation in confirmations:
            fetched = by_open.get(confirmation.bar.open_time)
            if fetched is None:
                continue
            streamed = confirmation.bar
            mismatches = tuple(
                name
                for name in ("open", "high", "low", "close", "volume")
                if getattr(fetched, name) != getattr(streamed, name)
            )
            if mismatches:
                logger.warning(
                    "closed-bar mismatch symbol=%s tf=%s open=%s fields=%s "
                    "rest=(%s,%s,%s,%s,%s) ws=(%s,%s,%s,%s,%s) — REST kept",
                    symbol,
                    timeframe.value,
                    streamed.open_time.isoformat(),
                    ",".join(mismatches),
                    fetched.open,
                    fetched.high,
                    fetched.low,
                    fetched.close,
                    fetched.volume,
                    streamed.open,
                    streamed.high,
                    streamed.low,
                    streamed.close,
                    streamed.volume,
                )
            else:
                logger.debug(
                    "closed-bar confirmed symbol=%s tf=%s open=%s lag=%.2fs",
                    symbol,
                    timeframe.value,
                    streamed.open_time.isoformat(),
                    confirmation.confirmation_lag_seconds,
                )


__all__ = [
    "BOOK_TICKER_PREFER_MAX_AGE_SECONDS",
    "BOOK_TICKER_STREAM",
    "BookTickerStreamRead",
    "ClosedBarRead",
    "DEPTH_RESNAPSHOT_MIN_INTERVAL_SECONDS",
    "DEPTH_SNAPSHOT_LIMIT",
    "DEPTH_STREAM",
    "KLINE_STREAMS",
    "LIVE_MID_PREFER_MAX_AGE_SECONDS",
    "LiveQuoteMid",
    "MARK_PREFER_MAX_AGE_SECONDS",
    "MARK_STREAM",
    "MarkStreamRead",
    "MarketStreamCache",
    "MarketStreamCollector",
    "QUOTE_MID_BASIS",
    "SILENT_STREAM_OBSERVATION_FLOOR_SECONDS",
    "SNAPSHOT_MARK_BASIS",
    "STREAM_SOURCE_NAME",
    "SUBSCRIBED_STREAMS",
    "StreamBackedPublicSource",
    "StreamCapabilityCensus",
    "StreamHealth",
    "StreamReceipt",
    "silence_window_seconds",
]
