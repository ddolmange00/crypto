"""Minimal Telegram notifications for the Flow V3 paper-shadow runtime.

The V3 tree owns no notification path of its own (the live V2 tree carries the only
one). This module is that self-contained V3 layer so the runtime keeps alerting after
the V2 tree is retired (cutover) — 대표님이 자리를 비워도 폰만 보고 판단할 수 있어야 할 6종:

    1. 진입 체결 (symbol/side/qty/price + SL·TP·RR·1R USDT·레버리지·명목·scenario/strategy)
    2. 청산 체결 (전량/부분·situation[SL/TP/REDUCE]·진입가→청산가·보유시간·net 손익/R·당일 누적)
    3. 킬스위치 발동/해제 (사유 — 기동 시점 이미 잠긴 상태 포함)
    4. 런타임 워커 사망 (supervisor 가 잡는 critical worker 사망)
    5. 런타임 기동 (모드·심볼·전략 수·킬스위치 초기 상태)
    6. 런타임 종료 (정상/비정상)

Every message stamps the event's own instant in KST: a queued or retried alert must never be
read as "방금 일어난 일". Enrichment fields are all OPTIONAL — when a durable fact is missing the
LINE IS OMITTED; no value in any message is inferred, defaulted, or fabricated.

An alert that silently fails to arrive is indistinguishable from an event that never happened —
the 2026-07-20 outage (a first-tick ``reducer_unavailable`` kill absorbed as the observation
baseline, so the bot sat entry-blocked all day unannounced). Two guards follow from it: the kill
observer alerts on a boot-time ACTIVE kill rather than absorbing it, and every delivery failure
or queue drop is logged at WARNING/ERROR and counted into ``status()``.

Design contract (every method upholds it):
  * fail-soft — a send failure (network/HTTP/malformed token) never raises into the caller;
    a notification error can never touch the trading loop or the durable stores.
  * fire-and-forget — the hot path only ENQUEUEs (O(1), non-blocking); a single daemon
    worker thread performs the blocking HTTP POST off the trading path.
  * sent-once, DURABLE — the same logical alert (a fill event_id, a kill epoch/state) sends
    exactly once for the LIFE OF THE FACT, not the life of the process. A restart is a fresh
    process with an empty in-memory dedup, so absent a durable record every still-active kill is
    re-observed and re-announced on each boot — that is exactly the 2026-07-20 alert flood (5
    overnight restarts × a locked kill). A small ``sent_once`` sqlite ledger records each alert's key
    AFTER a successful send, so a re-observation across any restart is suppressed. The claim is
    written post-send, never before: an alert that was never actually delivered is NOT recorded, so a
    kill that is re-observed every boot still fires on the next boot until it is delivered — the
    outage guard (dup is safer than a silent loss). (A fill is emitted to the observer exactly once by
    the effect store — a replayed event_id is never re-emitted — so the durable fill key is defence in
    depth against a re-emit, not a re-fire mechanism; a fill whose send fails is surfaced through the
    delivery-failure counters, not retried.) Per-process events (worker death, startup, shutdown) are
    not fact-durable — they are keyed per process (startup is rate-limited across rapid restarts;
    shutdown always fires for crash visibility).
  * silent no-op when credentials are absent (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID unset) —
    the whole layer disables itself with zero effect on the runtime.

Safety: this module only READS already-committed paper-shadow facts and POSTs text to the
Telegram Bot API. It never places, signs, or influences an order; it is observation-only.

Low-level transport SSOT (``send_telegram_message``) is ADAPTED (copied, not imported) from the
V2 module ``trade/infra/notify/telegram.py`` — its 429-backoff / 4096-truncate / no-raise
reliability guards were re-validated in V2 today (slice S4). It is re-homed here so the V3
runtime is self-contained and survives the V2 tree's deletion at cutover (no V2 import).
"""

from __future__ import annotations

import atexit
import html
import json
import logging
import math
import os
import queue
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from auto_trade.execution.models import OrderAction, OrderKind
from auto_trade.storage.effect_store import RecordedFill
from auto_trade.storage.kill import AuthorityVersionSnapshot, snapshot_demands_flatten
from auto_trade.storage.telegram_ssl import telegram_urlopen
from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)

Transport = Callable[[Request, float], bytes]

_TELEGRAM_API_BASE_URL = "https://api.telegram.org"
_ENV_TOKEN = "TELEGRAM_BOT_TOKEN"
_ENV_CHAT_ID = "TELEGRAM_CHAT_ID"

# 대표님이 폰에서 읽는 시각대. Every message stamps the EVENT's own instant in KST so a queued or
# retried alert is never mistaken for something that just happened (a delayed send is still legible).
_KST = timezone(timedelta(hours=9))


def _kst_stamp(moment: Optional[datetime]) -> Optional[str]:
    """Render an event instant as ``MM-DD HH:MM:SS KST`` (None when unavailable/unparseable).

    A naive datetime is read as UTC (the runtime stamps tz-aware instants; this is the defensive
    branch only). Never raises — a clock-formatting fault must not cost the whole alert.
    """
    if moment is None:
        return None
    try:
        stamped = moment
        if stamped.tzinfo is None or stamped.utcoffset() is None:
            stamped = stamped.replace(tzinfo=timezone.utc)
        return stamped.astimezone(_KST).strftime("%m-%d %H:%M:%S KST")
    except (ValueError, OverflowError, OSError):
        return None


def _finite(value: Optional[float]) -> Optional[float]:
    """Pass through a FINITE number, else None — NaN/inf never reach a message."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _kill_effect_line(snapshot: AuthorityVersionSnapshot) -> str:
    """What this ACTIVE kill actually does to the book — asked of the policy, never hardcoded.

    Until 2026-07-27 every kill alert ended with the single sentence "신규 진입 차단 (청산·손절 보호는
    계속 동작)". That was true when ``manual:`` was the only flattening reason and false the moment a
    financial axis was promoted: 대표님 would read "진입만 막힘" on the phone while the manage tick was
    liquidating every position. The disposition is now READ from the kill policy SSOT
    (:func:`~auto_trade.storage.kill.snapshot_demands_flatten`), so an allowlist change moves this
    sentence with it — a message can never describe a disposition the exit lane does not apply.
    """
    if snapshot_demands_flatten(snapshot):
        return "신규 진입 차단 + 다음 manage tick 에 전 포지션 청산"
    return "신규 진입 차단 · 청산·손절 보호는 계속 동작"


def _hold_duration(opened_at: Optional[datetime], closed_at: Optional[datetime]) -> Optional[str]:
    """Human hold time (``3h 12m`` / ``47m`` / ``38s``) — None when either end is unknown."""
    if opened_at is None or closed_at is None:
        return None
    try:
        start, end = opened_at, closed_at
        if start.tzinfo is None or start.utcoffset() is None:
            start = start.replace(tzinfo=timezone.utc)
        if end.tzinfo is None or end.utcoffset() is None:
            end = end.replace(tzinfo=timezone.utc)
        seconds = (end - start).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None  # a backdated close (clock skew) is reported as "unknown", not as a lie
    total = int(seconds)
    if total < 60:
        return f"{total}s"
    hours, minutes = divmod(total // 60, 60)
    if hours == 0:
        return f"{minutes}m"
    return f"{hours}h {minutes}m"

# ── low-level sendMessage transport SSOT (adapted from V2 trade/infra/notify/telegram.py) ──
# The reliability guards (429 backoff · 4096 truncate · no-raise fail-soft) are preserved
# verbatim in spirit; the V2-specific Settings/TradeSignal coupling is dropped (V3 is
# self-contained). Do NOT import the V2 function — this copy keeps V3 free of the V2 tree.
_TELEGRAM_MAX_UTF16 = 4096          # Telegram message length ceiling (UTF-16 code units)
_TRUNC_SUFFIX = "…(truncated)"
_MAX_SEND_ATTEMPTS = 2              # first try + one 429 retry (never retry forever)
_MAX_RETRY_WAIT_SECONDS = 3.0       # total 429 backoff cap (never block the worker forever)
_DEFAULT_RETRY_BACKOFF = 1.0        # 429 with no Retry-After header/body -> this default wait


_DELIVERY_ALARM_THRESHOLD = 3  # consecutive failures before the log escalates to ERROR


@dataclass(frozen=True)
class SendOutcome:
    ok: bool
    reason: Optional[str] = None


@dataclass(frozen=True)
class NotifierStatus:
    """Delivery health of the alert layer — makes SILENT alert loss observable.

    ``configured`` False means the layer is intentionally inert (credentials unset). Non-zero
    ``dropped`` (queue saturation) or ``consecutive_failures`` means events happened that the
    operator was never told about — the exact failure mode this layer must not have.
    Carries counters only; no credential ever appears here.
    """

    configured: bool
    sent_ok: int
    send_failures: int
    consecutive_failures: int
    dropped: int
    queued: int
    suppressed: int = 0
    last_failure_reason: Optional[str] = None


def _utf16_units(text: str) -> int:
    """Telegram's length unit = UTF-16 code units (a surrogate pair counts as 2)."""
    return len(text.encode("utf-16-le")) // 2


def _truncate_for_telegram(text: str) -> str:
    """Codepoint-safe truncate to the 4096 UTF-16 ceiling + a marker (HTML-safe tail)."""
    if _utf16_units(text) <= _TELEGRAM_MAX_UTF16:
        return text
    budget = _TELEGRAM_MAX_UTF16 - _utf16_units(_TRUNC_SUFFIX)
    if budget <= 0:  # unreachable (suffix < 4096) — defensive.
        return _TRUNC_SUFFIX
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _utf16_units(text[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    head = text[:lo]
    # A truncated HTML fragment must not end mid-tag (``<b …``) or Telegram returns 400.
    if head.rfind("<") > head.rfind(">"):
        head = head[: head.rfind("<")]
    return head + _TRUNC_SUFFIX


def _retry_after_seconds(exc: HTTPError) -> Optional[float]:
    """Extract 429 retry_after (seconds) — header first, then JSON body ``parameters``."""
    try:
        headers = getattr(exc, "headers", None)
        raw = headers.get("Retry-After") if headers is not None else None
        if raw is not None:
            return float(raw)
    except (TypeError, ValueError, AttributeError):
        pass
    try:
        body = exc.read()
        if body:
            parsed = json.loads(body.decode("utf-8"))
            retry_after = (parsed.get("parameters") or {}).get("retry_after")
            if retry_after is not None:
                return float(retry_after)
    except Exception:  # noqa: BLE001 — retry_after extraction failure -> use default backoff
        pass
    return None


def send_telegram_message(
    *,
    base_url: str,
    token: str,
    chat_id: str,
    text: str,
    transport: Transport,
    timeout_seconds: float,
    redact: Optional[Callable[[object], str]] = None,
    reply_markup: Optional[Mapping[str, object]] = None,
) -> SendOutcome:
    """Low-level sendMessage SSOT (POST + reliability guards + fail-soft no-raise).

    - 429: honours retry_after, backs off, retries ONCE (total wait capped).
    - >4096: codepoint-safe truncate.
    - Any failure returns a SendOutcome(ok=False, ...) — never raises.
    - ``reply_markup`` (optional) — ReplyKeyboard / InlineKeyboard JSON object; serialized
      as Telegram expects. Callers that omit it keep the historical bare-text send.
    """
    _redact = redact or (lambda v: str(v))
    text = _truncate_for_telegram(text)
    url = f"{base_url.rstrip('/')}/bot{token}/sendMessage"
    fields = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    if reply_markup is not None:
        fields["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False, separators=(",", ":"))
    payload = urlencode(fields).encode("utf-8")

    for attempt in range(1, _MAX_SEND_ATTEMPTS + 1):
        try:
            # Request construction is inside try: a malformed token -> InvalidURL raised here
            # would break the no-raise contract + leak the token-bearing URL; catch it below.
            request = Request(url, data=payload, method="POST")
            raw = transport(request, timeout_seconds)
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except HTTPError as exc:
            if exc.code == 429 and attempt < _MAX_SEND_ATTEMPTS:
                wait = _retry_after_seconds(exc)
                wait = _DEFAULT_RETRY_BACKOFF if wait is None else wait
                time.sleep(max(0.0, min(wait, _MAX_RETRY_WAIT_SECONDS)))
                continue
            return SendOutcome(ok=False, reason=f"Telegram HTTP {exc.code}")
        except (URLError, TimeoutError, OSError) as exc:
            return SendOutcome(ok=False, reason=f"Telegram network error: {_redact(exc)}")
        except json.JSONDecodeError:
            return SendOutcome(ok=False, reason="Telegram returned non-JSON response")
        except Exception as exc:  # noqa: BLE001 — Request ValueError/InvalidURL: keep no-raise + mask token
            return SendOutcome(ok=False, reason=f"Telegram send error: {_redact(exc)}")

        if data.get("ok") is True:
            return SendOutcome(ok=True)
        description = data.get("description") or "Telegram sendMessage failed"
        return SendOutcome(ok=False, reason=str(description))

    return SendOutcome(ok=False, reason="Telegram HTTP 429")


class _Dedup:
    """Bounded insertion-ordered set of seen event keys (FIFO eviction)."""

    def __init__(self, capacity: int = 512) -> None:
        self._capacity = max(1, capacity)
        self._seen: "OrderedDict[str, None]" = OrderedDict()
        self._lock = threading.Lock()

    def first_time(self, key: str) -> bool:
        """True if ``key`` is new (and record it); False if already seen."""
        with self._lock:
            if key in self._seen:
                return False
            self._seen[key] = None
            while len(self._seen) > self._capacity:
                self._seen.popitem(last=False)
            return True


# ── durable sent-once ledger (cross-restart alert de-duplication) ──
# 30-day retention: far longer than any realistic restart/replay horizon, so no key that could still
# recur is ever pruned. A kill epoch and a fill event_id are both monotonic/unique — an old, pruned
# key can never be re-observed — so age-pruning can never make an already-sent alert re-send. Pruning
# runs once at construction (each process start bounds an idle ledger) plus a rate-limited pass on
# writes (bounds a long-running process). No credential is ever stored — only alert keys + a claim
# timestamp — so the file is safe to keep alongside the other runtime stores.
_LEDGER_RETAIN_DAYS = 30.0
_LEDGER_PRUNE_INTERVAL_SECONDS = 3600.0
_LEDGER_CONNECT_TIMEOUT_SECONDS = 1.0
# Rapid-restart startup rate-limit: repeated boots inside this window collapse to one startup alert
# (the 2026-07-20 night saw 5 restarts). Time-bucketing the startup key reuses the SAME sent-once
# primitive — no separate rate-limit machinery.
_STARTUP_RATE_LIMIT_WINDOW_SECONDS = 600.0


class _SentOnceLedger:
    """Durable, cross-restart record of which alert keys were already DELIVERED.

    ``already_claimed`` (read) gates a send; ``mark_claimed`` (write) records it only AFTER the send
    succeeds. That ordering is the whole point: a locked kill that a prior process never actually
    delivered is not in the ledger, so it fires on the next boot (outage guard), while a kill that
    WAS delivered is suppressed on every subsequent restart (flood guard). Same subordinate-plane
    discipline as the other V3 sinks (WAL, short connect timeout, fresh connection per op): a
    notification bookkeeping write never stalls or contends with the trading path.

    fail-soft everywhere — any sqlite fault degrades to "send" (a read fault returns not-claimed; a
    write fault is logged and dropped). A duplicate alert is a strictly smaller harm than a silently
    lost one, so the ledger never converts a database problem into a missed notification.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        retain_days: float = _LEDGER_RETAIN_DAYS,
        connect_timeout: float = _LEDGER_CONNECT_TIMEOUT_SECONDS,
        prune_interval_seconds: float = _LEDGER_PRUNE_INTERVAL_SECONDS,
    ) -> None:
        self._path = str(path)
        self._retain_seconds = max(1.0, float(retain_days) * 86400.0)
        self._connect_timeout = float(connect_timeout)
        self._prune_interval_seconds = float(prune_interval_seconds)
        self._prune_lock = threading.Lock()
        self._last_prune_monotonic: Optional[float] = None
        self._initialize()
        self._prune_expired()  # bound an idle ledger at each process start

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self._path, timeout=self._connect_timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            connection.execute(
                "CREATE TABLE IF NOT EXISTS sent_once ("
                " key TEXT PRIMARY KEY,"
                " claimed_at REAL NOT NULL"
                ")"
            )
        finally:
            connection.close()

    def already_claimed(self, key: str) -> bool:
        """True if this key was already delivered by some process (read-only, fail-soft = False)."""
        try:
            connection = self._connect()
            try:
                row = connection.execute(
                    "SELECT 1 FROM sent_once WHERE key = ? LIMIT 1", (key,)
                ).fetchone()
                return row is not None
            finally:
                connection.close()
        except sqlite3.Error:
            logger.warning(
                "telegram sent-once ledger read failed; sending anyway (dup safer than loss)",
                exc_info=True,
            )
            return False

    def mark_claimed(self, key: str) -> None:
        """Record a key as delivered (idempotent INSERT OR IGNORE). Called AFTER a successful send."""
        self._maybe_prune()
        try:
            connection = self._connect()
            try:
                connection.execute(
                    "INSERT OR IGNORE INTO sent_once (key, claimed_at) VALUES (?, ?)",
                    (key, time.time()),
                )
            finally:
                connection.close()
        except sqlite3.Error:
            logger.warning(
                "telegram sent-once ledger write failed; a restart may re-send this alert",
                exc_info=True,
            )

    def _prune_expired(self) -> None:
        cutoff = time.time() - self._retain_seconds
        try:
            connection = self._connect()
            try:
                connection.execute(
                    "DELETE FROM sent_once WHERE claimed_at < ?", (cutoff,)
                )
            finally:
                connection.close()
        except sqlite3.Error:
            logger.debug("telegram sent-once ledger prune failed", exc_info=True)

    def _maybe_prune(self) -> None:
        now = time.monotonic()
        with self._prune_lock:
            last = self._last_prune_monotonic
            if last is not None and (now - last) < self._prune_interval_seconds:
                return
            self._last_prune_monotonic = now
        self._prune_expired()


#: The durable sent-once contract, exported for OUT-OF-PROCESS senders that write to the SAME
#: ledger file (``scripts/ops/daily_retro_notify.py`` — the 00:05 KST self-review report). It is
#: exported rather than re-implemented so there is ONE marker table and ONE claim ordering
#: (claim written only AFTER a confirmed send); a second private copy is how a restart ends up
#: re-sending an alert one writer already delivered. Same class, no behaviour change.
SentOnceLedger = _SentOnceLedger


class TelegramNotifier:
    """The V3 runtime's minimal alerting layer (see module docstring for the contract).

    Constructed inert when credentials are absent (``configured`` False -> every method is a
    silent no-op). All public methods are guaranteed no-raise so a notification fault can never
    reach a caller on the trading path.
    """

    def __init__(
        self,
        *,
        token: Optional[str],
        chat_id: Optional[str],
        base_url: str = _TELEGRAM_API_BASE_URL,
        transport: Optional[Transport] = None,
        timeout_seconds: float = 8.0,
        background: bool = True,
        queue_capacity: int = 256,
        ledger_path: Optional[str | Path] = None,
    ) -> None:
        self._token = (token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._base_url = base_url
        self._transport = transport or self._default_transport
        self._timeout_seconds = timeout_seconds
        self._dedup = _Dedup()
        # Durable cross-restart sent-once ledger (None = in-process dedup only, the pre-existing
        # behaviour a unit test keeps). Built only for a configured, path-supplied notifier; any
        # construction fault degrades to None (fail-soft — durability is best-effort, never a
        # precondition for sending).
        self._ledger: Optional[_SentOnceLedger] = None
        if ledger_path and self.configured:
            try:
                self._ledger = _SentOnceLedger(ledger_path)
            except Exception:  # noqa: BLE001 — durable layer is best-effort
                logger.warning(
                    "telegram sent-once ledger unavailable; in-process dedup only",
                    exc_info=True,
                )
                self._ledger = None
        # Kill-transition observation state (mutated only from the single kill executor thread).
        self._last_kill_key: Optional[str] = None
        self._background = background and self.configured
        self._queue: "queue.Queue[Optional[Tuple[str, Optional[str]]]]" = queue.Queue(
            maxsize=queue_capacity
        )
        self._queue_capacity = queue_capacity
        self._worker: Optional[threading.Thread] = None
        self._worker_lock = threading.Lock()
        # Delivery health counters. A notification layer that fails silently is worse than none —
        # 대표님이 "알림이 안 왔다"를 "사건이 없었다"로 오독하면 안 되므로 실패를 세어 노출한다.
        # Mutated from the single drain worker (and inline sends); read for ``status()``.
        self._counter_lock = threading.Lock()
        self._sent_ok = 0
        self._send_failures = 0
        self._consecutive_failures = 0
        self._dropped = 0
        # Alerts a prior process already delivered, suppressed by the durable ledger on this boot —
        # counted so a cross-restart suppression is observable (a quiet drop, not a silent one).
        self._suppressed = 0
        self._last_failure_reason: Optional[str] = None
        # Shutdown alerting: armed by ``notify_startup`` so only a real runtime registers a process
        # exit hook (a unit-test notifier never does). ``_shutdown_sent`` makes the alert once-only
        # whichever path reaches it first (explicit stop vs the atexit fallback).
        self._shutdown_hook_armed = False
        self._shutdown_sent = False
        # Feed-gap edge state (network 순단 복원력): the market-data feed being down (fapi outage) is
        # a distinct, operator-meaningful event from a kill. We alert ONCE when the whole-universe
        # observation feed goes down and ONCE when it recovers — never per-tick (that per-tick kill
        # spam was the 2026-07-21 symptom). In-process edge only (a gap in a later process is a new
        # event; a restart mid-gap re-announces once, which is correct visibility).
        self._feed_gap_active = False
        # Per-episode sequence so a LATER gap is a distinct alert key (the ``_enqueue`` in-process
        # dedup would otherwise suppress a repeated ``feed_gap`` key — the edge guard above already
        # prevents per-tick spam, so this only distinguishes separate outages).
        self._feed_gap_seq = 0

    # -- state ---------------------------------------------------------------

    @property
    def configured(self) -> bool:
        return bool(self._token and self._chat_id)

    # -- event entry points --------------------------------------------------

    def on_fill(self, fill: RecordedFill) -> None:
        """Effect-store fill observer — routes an entry/close fill to the right message.

        Called post-commit from the effect store's record path (§ single-funnel). Guaranteed
        no-raise: a bad payload or a send fault is swallowed so the durable store is never hit.
        """
        try:
            if not self.configured:
                return
            # A fill event_id is a stable, globally-unique fact: durable=True so a replayed fill on
            # restart is announced once for its lifetime (defence in depth — the effect store also
            # skips notifying a replayed event_id).
            if fill.is_close:
                self._enqueue(f"fill:{fill.event_id}", self._format_exit(fill), durable=True)
            elif fill.action in (OrderAction.ENTRY, OrderAction.ADD):
                self._enqueue(f"fill:{fill.event_id}", self._format_entry(fill), durable=True)
        except Exception:  # noqa: BLE001 — observation must never break the record path
            logger.debug("telegram on_fill swallowed", exc_info=True)

    def on_stop_moved(
        self,
        *,
        position_id: str,
        symbol: str,
        side: Side,
        entry_price: Optional[float],
        previous_stop: Optional[float],
        new_stop: float,
        situation: str,
        observed_at: Optional[datetime] = None,
    ) -> None:
        """Announce a protective stop that crossed a RISK BOUNDARY (관리 알림, 2026-07-22).

        대표님: "관리되는게 텔레그램으로 알림도 안오고." Exits already surface — a manage REDUCE
        produces a fill and ``on_fill`` announces it. What was invisible is the management that does
        NOT trade: the stop being ratcheted. This closes that gap.

        SPAM DISCIPLINE (the reason this is not "alert on every stop move"). The manage lane emits a
        decision every tick — tens of thousands of them, overwhelmingly ``hold`` — and even a real
        trail re-arms the protective order repeatedly with near-identical prices. Alerting on each
        one would bury 대표님 and train them to ignore the channel, which is worse than silence.

        So the trigger is a STATE TRANSITION across the entry price, not a magnitude:

            위험 구간 (스톱이 진입가 반대편)  →  본절 확보  →  이익 확정

        The entry price is a NATURAL boundary the position itself defines — there is no invented
        threshold here, which is deliberate: an arbitrary "alert every 0.25R" dial would be one more
        made-up number. Crossing into breakeven means the trade can no longer lose, and crossing into
        profit means gain is banked even if stopped; those are the two moments an operator actually
        wants pushed to their phone. Ordinary tightening inside the same band stays silent.

        Guaranteed no-raise: this is observation riding on the manage path, so a formatting or send
        fault must never disturb protection.
        """
        try:
            if not self.configured:
                return
            band = self._stop_band(side, entry_price, new_stop)
            if band is None:
                return
            previous_band = self._stop_band(side, entry_price, previous_stop)
            if band == previous_band:
                return  # 같은 구간 안에서의 미세 조정 — 침묵
            self._enqueue(
                f"stop:{position_id}:{band}",
                self._format_stop_move(
                    symbol=symbol,
                    side=side,
                    band=band,
                    entry_price=entry_price,
                    new_stop=new_stop,
                    situation=situation,
                    observed_at=observed_at,
                ),
                durable=True,
            )
        except Exception:  # noqa: BLE001 — 관측이 보호 경로를 방해할 수 없다
            logger.debug("telegram on_stop_moved swallowed", exc_info=True)

    @staticmethod
    def _stop_band(
        side: Side, entry_price: Optional[float], stop: Optional[float]
    ) -> Optional[str]:
        """Which risk band a stop sits in, relative to the position's own entry price.

        ``None`` when either price is unusable — an unknown band is never guessed, and an unknown
        band compares unequal to nothing, so a missing input simply produces no alert.
        """
        entry = _finite(entry_price)
        level = _finite(stop)
        if entry is None or level is None:
            return None
        if side is Side.LONG:
            if level < entry:
                return "at_risk"
            return "breakeven" if level == entry else "profit_locked"
        if level > entry:
            return "at_risk"
        return "breakeven" if level == entry else "profit_locked"

    def _format_stop_move(
        self,
        *,
        symbol: str,
        side: Side,
        band: str,
        entry_price: Optional[float],
        new_stop: float,
        situation: str,
        observed_at: Optional[datetime],
    ) -> str:
        headline = {
            "breakeven": ("🛡️", "본절 확보 — 더 이상 잃지 않음"),
            "profit_locked": ("🔒", "이익 확정 — 여기서 털려도 수익"),
            "at_risk": ("⚠️", "보호 스톱 재설정"),
        }[band]
        emoji, title = headline
        lines = [f"{emoji} <b>{title} — {html.escape(symbol)} {self._side_word(side)}</b>"]
        stamp = _kst_stamp(observed_at)
        if stamp:
            lines.append(f"🕒 {stamp}")
        entry = _finite(entry_price)
        if entry is not None:
            lines.append(f"📍 진입 {self._price(entry)} → 스톱 {self._price(new_stop)}")
            # 확보된 폭은 순수 산술 사실(진입가 대비 스톱 거리) — 재판정이 아니다.
            locked = (new_stop - entry) if side is Side.LONG else (entry - new_stop)
            lines.append(f"💰 확보 {locked / entry * 100:+.2f}%")
        else:
            lines.append(f"📍 스톱 {self._price(new_stop)}")
        lines.append(f"🧭 사유 {html.escape(situation)}")
        return "\n".join(lines)

    def observe_kill_state(self, snapshot: AuthorityVersionSnapshot) -> None:
        """Notify on a kill-authority state that BLOCKS entries, or on a transition. Dedup by state.

        The first observation is NOT unconditionally absorbed as a baseline. That absorption was a
        real outage: on 2026-07-20 the runtime tripped ``reducer_unavailable`` on its very first kill
        tick, so the trip WAS the first observation, was swallowed as the baseline, and the bot sat
        entry-blocked all day with 대표님 never alerted. The rule is now asymmetric:

          * first observation, kill CLEAR   -> silent baseline (nothing is wrong; no boot spam).
          * first observation, kill ACTIVE  -> ALERT, flagged as a boot-time state (the process came
            up already locked, or tripped on its first tick — either way 대표님 must learn of it).
          * same state repeated             -> silent (스팸 방지).
          * any state change (entries flag / epoch / reason / manual reason) -> ALERT.

        A ``worker_critical:`` trip observed as a TRANSITION is skipped — that is the worker-death
        event (#4) which ``notify_worker_death`` already sent, so this avoids a double message. Seen
        as a boot-time state it IS alerted: no worker died in THIS process, so nothing else reports it.

        The kill key (entries · epoch · reason · manual_reason) is the alert's durable identity. The
        in-process ``_last_kill_key`` still suppresses an unchanged repeat within one process; the
        durable ledger extends that ACROSS restarts (durable=True below), so a kill epoch/state that
        was already delivered is not re-announced on the next 5 boots (the 2026-07-20 flood), while a
        kill that was never delivered still fires — the ledger records only what was actually sent.
        """
        try:
            if not self.configured:
                return
            key = (
                f"{int(snapshot.kill_entries)}:{snapshot.kill_epoch}:"
                f"{snapshot.kill_reason}:{snapshot.manual_reason}"
            )
            previous = self._last_kill_key
            self._last_kill_key = key
            if previous == key:
                return  # no change
            first_observation = previous is None
            if first_observation and not snapshot.kill_entries:
                return  # boot baseline: entries are open, nothing to report
            if (
                not first_observation
                and snapshot.kill_entries
                and snapshot.kill_reason.startswith("worker_critical:")
            ):
                return  # covered by notify_worker_death (#4)
            self._enqueue(
                f"kill:{key}",
                self._format_kill(snapshot, at_boot=first_observation),
                durable=True,
            )
        except Exception:  # noqa: BLE001
            logger.debug("telegram observe_kill_state swallowed", exc_info=True)

    def notify_startup(
        self,
        *,
        mode: str,
        symbols: Sequence[str] = (),
        strategy_count: Optional[int] = None,
        kill_snapshot: Optional[AuthorityVersionSnapshot] = None,
        at: Optional[datetime] = None,
    ) -> None:
        """Alert that the runtime came up, and ARM the process-exit (shutdown) alert.

        Pairs with ``notify_shutdown`` so 대표님이 폰만 보고 봇의 on/off 를 판정할 수 있다. The exit
        hook is registered HERE (not in ``__init__``) so only a real runtime arms it. It is
        best-effort: SIGKILL / power loss can be reported by nobody, but a graceful stop, a SIGTERM
        (the controller's own handler returns normally, so interpreter exit still runs atexit), and
        an unhandled-exception exit all reach it.
        """
        try:
            if not self.configured:
                return
            self._arm_shutdown_hook()
            # Rapid-restart rate-limit: the key buckets REAL restart time (not the event ``at``), so
            # repeated boots inside one window collapse to a single startup alert via the same durable
            # sent-once primitive (durable=True). A restart in a later window announces normally.
            bucket = int(time.time() // _STARTUP_RATE_LIMIT_WINDOW_SECONDS)
            self._enqueue(
                f"startup:{bucket}",
                self._format_startup(
                    mode=mode,
                    symbols=symbols,
                    strategy_count=strategy_count,
                    kill_snapshot=kill_snapshot,
                    at=at,
                ),
                durable=True,
            )
        except Exception:  # noqa: BLE001
            logger.debug("telegram notify_startup swallowed", exc_info=True)

    def notify_shutdown(self, reason: str = "shutdown", *, graceful: bool = True) -> None:
        """Alert that the runtime is going down (once-only, whichever path arrives first).

        Sent INLINE (not through the background queue): at interpreter exit the daemon drain worker
        may never be scheduled again, so a queued shutdown alert would be lost exactly when it
        matters most. The inline send keeps the same fail-soft no-raise contract.
        """
        try:
            if not self.configured:
                return
            with self._counter_lock:
                if self._shutdown_sent:
                    return
                self._shutdown_sent = True
            self._send(self._format_shutdown(reason, graceful=graceful))
        except Exception:  # noqa: BLE001
            logger.debug("telegram notify_shutdown swallowed", exc_info=True)

    def _arm_shutdown_hook(self) -> None:
        with self._counter_lock:
            if self._shutdown_hook_armed:
                return
            self._shutdown_hook_armed = True
        atexit.register(self._on_process_exit)

    def _on_process_exit(self) -> None:
        """atexit fallback: report an exit nobody explicitly announced as ABNORMAL."""
        self.notify_shutdown("process exit", graceful=False)

    def notify_worker_death(self, worker_name: str) -> None:
        """Notify that a critical worker exhausted its restart budget (supervisor gave up).

        NOT durable: a worker death is a per-process event (a death in a later process is a new
        event, not a re-observation of the same fact), so it must ALWAYS fire — only the in-process
        dedup applies. Suppressing it across restarts is exactly the silent-failure class this layer
        exists to prevent.
        """
        try:
            if not self.configured:
                return
            self._enqueue(
                f"worker_death:{worker_name}", self._format_worker_death(worker_name)
            )
        except Exception:  # noqa: BLE001
            logger.debug("telegram notify_worker_death swallowed", exc_info=True)

    def notify_feed_gap(self, *, active: bool, detail: str = "") -> None:
        """Alert ONCE when the market-data feed goes down, and ONCE when it recovers (edge-only).

        The market feed (Binance public GETs) being unreachable — an fapi outage — is an operator
        event 대표님 must SEE, but it must not spam: the old behaviour tripped ``reducer:unavailable``
        and paged on EVERY kill tick through the gap. This fires on the transition only, so a routine
        순단 is one "feed down" + one "recovered" message, and the bot keeps retrying and auto-resumes
        in between (it never stops — entries just fail closed while the feed is down, open positions
        stay protected by their resting SL). Sustained outages still escalate to a durable kill
        separately (that alert is unchanged). NOT durable: an in-process edge, so a restart mid-gap
        re-announces once (correct — the operator should re-learn the state after a restart).
        """
        try:
            if not self.configured:
                return
            if active == self._feed_gap_active:
                return  # no edge -> no message (the anti-spam invariant)
            self._feed_gap_active = active
            if active:
                self._feed_gap_seq += 1  # a new outage episode -> a distinct alert key
            edge = "down" if active else "up"
            self._enqueue(
                f"feed_gap:{edge}:{self._feed_gap_seq}",
                self._format_feed_gap(active, detail),
            )
        except Exception:  # noqa: BLE001
            logger.debug("telegram notify_feed_gap swallowed", exc_info=True)

    # -- message formatting --------------------------------------------------

    @staticmethod
    def _format_feed_gap(active: bool, detail: str) -> str:
        if active:
            body = (
                "⚠️ <b>데이터 피드 순단 — 시장 관측 중단</b>\n"
                "Binance 공개 시세(fapi) 도달 불가. 신규 진입은 보류되고, 열린 포지션은 "
                "거래소 보호 SL로 유지됩니다. 봇은 계속 재시도하며 시세 복귀 시 자동 재개합니다."
            )
        else:
            body = (
                "✅ <b>데이터 피드 복구 — 시장 관측 재개</b>\n"
                "Binance 공개 시세가 복귀했습니다. 관측·진입 판정이 정상 재개됩니다."
            )
        note = html.escape(detail.strip())
        return f"{body}\n<code>{note}</code>" if note else body

    @staticmethod
    def _side_word(side: Side) -> str:
        return "LONG" if side is Side.LONG else "SHORT"

    @staticmethod
    def _price(value: float) -> str:
        if value >= 1.0:
            return f"${value:,.2f}"
        return f"${value:,.6f}"

    @staticmethod
    def _signed_pct(reference: Optional[float], target: Optional[float]) -> Optional[str]:
        """``target`` vs ``reference`` as a signed percent — None on a missing/zero reference.

        div0-safe by construction: a non-positive or non-finite reference yields None (the caller
        omits the parenthetical) instead of raising or printing an infinity.
        """
        base = _finite(reference)
        value = _finite(target)
        if base is None or value is None or base <= 0:
            return None
        return f"{(value / base - 1.0) * 100.0:+.2f}%"

    def _format_entry(self, fill: RecordedFill) -> str:
        emoji = "🟢" if fill.position_side is Side.LONG else "🔴"
        # Distinguish a fresh open from a scale-in ADD (불타기/2차 진입) so an operator can tell a
        # new position from an increase of an existing one.
        header = "추가 진입" if fill.action is OrderAction.ADD else "진입 체결"
        price = _finite(fill.price)
        quantity = _finite(fill.quantity)
        lines = [
            f"{emoji} <b>{header} — {html.escape(fill.symbol)} "
            f"{self._side_word(fill.position_side)}</b>",
        ]
        stamp = _kst_stamp(fill.observed_at)
        if stamp:
            lines.append(f"🕒 {stamp}")
        # Size line: notional is a derived arithmetic fact (qty × price), shown only when BOTH
        # inputs are finite — never a fabricated number.
        size = f"💵 {fill.quantity:g} @ {self._price(fill.price)}"
        if price is not None and quantity is not None:
            size += f" · 명목 {self._price(price * quantity)}"
        lines.append(size)

        # SL / TP coordinates + the reward:risk they imply. Each line appears only when its durable
        # fact was actually available on the order (a missing fact is OMITTED, never guessed).
        stop = _finite(fill.stop_price)
        target = _finite(fill.take_profit_price)
        if stop is not None:
            move = self._signed_pct(price, stop)
            lines.append(f"🛑 손절 {self._price(stop)}" + (f" ({move})" if move else ""))
        if target is not None:
            move = self._signed_pct(price, target)
            tp_line = f"🎯 익절 {self._price(target)}" + (f" ({move})" if move else "")
            # RR from the actual fill coordinates; risk distance must be strictly positive.
            if price is not None and stop is not None:
                risk = abs(price - stop)
                if risk > 0:
                    tp_line += f" · RR {abs(target - price) / risk:.2f}"
            lines.append(tp_line)

        risk_bits = []
        risk_cash = _finite(fill.initial_risk_cash)
        if risk_cash is not None and risk_cash > 0:
            risk_bits.append(f"1R = {risk_cash:,.2f} USDT")
        if fill.leverage is not None:
            risk_bits.append(f"레버리지 {fill.leverage}x")
        if risk_bits:
            lines.append("⚖️ " + " · ".join(risk_bits))

        context = f"📋 {html.escape(fill.scenario_id)}"
        if fill.strategy_id:
            context += f" · {html.escape(fill.strategy_id)}"
        lines.append(context)
        return "\n".join(lines)

    def _format_exit(self, fill: RecordedFill) -> str:
        # Win/loss emoji from the realized R sign; fall back to net P&L when R is unavailable
        # (a legacy/incomplete-risk close carries net_r=None), else neutral-green.
        outcome = fill.net_r if fill.net_r is not None else fill.net_pnl
        win = outcome is None or outcome >= 0
        emoji = "🟢" if win else "🔴"
        scope = "전량" if fill.is_full_close else "부분"
        situation = {
            OrderKind.STOP_MARKET: "🛑 손절(SL)",
            OrderKind.TAKE_PROFIT_MARKET: "🎯 익절(TP)",
        }.get(fill.order_kind, "✂️ 축소(REDUCE)")
        lines = [
            f"{emoji} <b>청산 체결 — {html.escape(fill.symbol)} "
            f"{self._side_word(fill.position_side)} ({scope})</b>",
        ]
        stamp = _kst_stamp(fill.observed_at)
        if stamp:
            lines.append(f"🕒 {stamp}")
        lines.append(f"{situation} {fill.quantity:g} @ {self._price(fill.price)}")

        # Entry -> exit travel. The percent is the RAW price move (not P&L): direction-agnostic, so
        # it is labelled as a price move and the signed R/USDT below carry the actual outcome.
        entry = _finite(fill.average_entry_price)
        if entry is not None:
            move = self._signed_pct(entry, fill.price)
            travel = f"📈 진입 {self._price(entry)} → 청산 {self._price(fill.price)}"
            if move:
                travel += f" ({move})"
            lines.append(travel)
        held = _hold_duration(fill.opened_at, fill.observed_at)
        if held:
            lines.append(f"⏱ 보유 {held}")

        pnl_bits = []
        if _finite(fill.net_r) is not None:
            pnl_bits.append(f"{fill.net_r:+.2f}R")
        if _finite(fill.net_pnl) is not None:
            pnl_bits.append(f"{fill.net_pnl:+,.2f} USDT")
        if pnl_bits:
            lines.append("💰 net " + " · ".join(pnl_bits))
        daily = _finite(fill.daily_realized_pnl)
        if daily is not None:
            lines.append(f"📊 당일 누적 {daily:+,.2f} USDT")

        context = f"📋 {html.escape(fill.scenario_id)}"
        if fill.strategy_id:
            context += f" · {html.escape(fill.strategy_id)}"
        lines.append(context)
        return "\n".join(lines)

    def _format_kill(
        self, snapshot: AuthorityVersionSnapshot, *, at_boot: bool = False
    ) -> str:
        # The authority snapshot carries no instant of its own, so the stamp is this OBSERVATION's
        # time — labelled 관측 to stay honest about what the timestamp means.
        stamp = _kst_stamp(datetime.now(timezone.utc))
        clock = f"🕒 {stamp} 관측\n" if stamp else ""
        if snapshot.kill_entries:
            # #1 axis split: the manual and metric axes are independent. A manual kill shows the
            # manual reason (both axes may be active at once — the manual reason takes the headline
            # since it is the operator's explicit full-exit signal); otherwise the metric reason.
            manual = bool(snapshot.manual_reason)
            reason = (
                snapshot.manual_reason if manual else (snapshot.kill_reason or "unknown")
            )
            head = "🛑 <b>수동 킬 발동</b>" if manual else "⛔ <b>킬스위치 발동</b>"
            if at_boot:
                # The 2026-07-20 outage shape: the process came up (or tripped on its first tick)
                # ALREADY blocked. Naming it explicitly stops it reading as a fresh trip.
                head += " — 기동 시점 잠김 상태"
            return (
                f"{head}\n"
                f"{clock}"
                f"사유 {html.escape(reason)} (epoch {snapshot.kill_epoch})\n"
                f"{_kill_effect_line(snapshot)}"
            )
        return (
            f"✅ <b>킬스위치 해제</b>\n"
            f"{clock}"
            f"신규 진입 재개 (epoch {snapshot.kill_epoch})"
        )

    def _format_startup(
        self,
        *,
        mode: str,
        symbols: Sequence[str],
        strategy_count: Optional[int],
        kill_snapshot: Optional[AuthorityVersionSnapshot],
        at: Optional[datetime],
    ) -> str:
        lines = [f"🚀 <b>봇 기동 — {html.escape(str(mode))}</b>"]
        stamp = _kst_stamp(at if at is not None else datetime.now(timezone.utc))
        if stamp:
            lines.append(f"🕒 {stamp}")
        listed = [str(symbol) for symbol in symbols if str(symbol).strip()]
        if listed:
            lines.append(
                f"🎯 심볼 {len(listed)}종 · " + html.escape(", ".join(listed))
            )
        if strategy_count is not None:
            lines.append(f"🔧 전략 {int(strategy_count)}개")
        if kill_snapshot is not None:
            if kill_snapshot.kill_entries:
                reason = (
                    kill_snapshot.manual_reason
                    or kill_snapshot.kill_reason
                    or "unknown"
                )
                lines.append(
                    f"⛔ 킬스위치 활성 — {html.escape(reason)} "
                    f"({_kill_effect_line(kill_snapshot)})"
                )
            else:
                lines.append("✅ 킬스위치 정상 — 신규 진입 허용")
        return "\n".join(lines)

    @staticmethod
    def _format_shutdown(reason: str, *, graceful: bool) -> str:
        head = "🛑 <b>봇 종료 (정상)</b>" if graceful else "⚠️ <b>봇 종료 (비정상)</b>"
        lines = [head]
        stamp = _kst_stamp(datetime.now(timezone.utc))
        if stamp:
            lines.append(f"🕒 {stamp}")
        lines.append(f"사유 {html.escape(str(reason))}")
        lines.append("신규 진입·관리 중단 — 열린 포지션은 재기동까지 무관리")
        return "\n".join(lines)

    @staticmethod
    def _format_worker_death(worker_name: str) -> str:
        lines = [f"🚨 <b>워커 사망 — {html.escape(worker_name)}</b>"]
        stamp = _kst_stamp(datetime.now(timezone.utc))
        if stamp:
            lines.append(f"🕒 {stamp}")
        lines.append("재시작 예산 소진 → 킬스위치 발동 (신규 진입 차단)")
        return "\n".join(lines)

    # -- dispatch (fire-and-forget) ------------------------------------------

    def _enqueue(self, dedup_key: str, message: str, *, durable: bool = False) -> None:
        if not self._dedup.first_time(dedup_key):
            return
        # Cross-restart suppression: only what a PRIOR process actually DELIVERED is suppressed here
        # (the claim is written after a successful send — see ``_send``), so an event that was never
        # delivered is never absorbed and still fires on the next boot. ``durable_key`` rides with the
        # message so the send path knows what to mark on success.
        durable_key: Optional[str] = None
        if durable and self._ledger is not None:
            if self._ledger.already_claimed(dedup_key):
                with self._counter_lock:
                    self._suppressed += 1
                    suppressed = self._suppressed
                logger.info(
                    "telegram alert already delivered by a prior process; suppressing re-send "
                    "(key=%s, total suppressed=%d)",
                    dedup_key,
                    suppressed,
                )
                return
            durable_key = dedup_key
        if not self._background:
            self._send(message, durable_key=durable_key)
            return
        self._ensure_worker()
        try:
            self._queue.put_nowait((message, durable_key))
        except queue.Full:
            # Backpressure: drop the alert rather than block the trading path (fail-soft). A DROP is
            # a lost event — it must be loud in the log, otherwise a saturated queue looks exactly
            # like "nothing happened" (the same silent-failure class as the swallowed kill alert).
            with self._counter_lock:
                self._dropped += 1
                dropped = self._dropped
            logger.warning(
                "telegram queue full (capacity=%d); ALERT DROPPED (total dropped=%d) — "
                "delivery is behind; this event will not reach the operator",
                self._queue_capacity,
                dropped,
            )

    def _ensure_worker(self) -> None:
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            worker = threading.Thread(
                target=self._drain, name="v3-telegram-notify", daemon=True
            )
            self._worker = worker
            worker.start()

    def _drain(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:  # shutdown sentinel
                    return
                message, durable_key = item
                self._send(message, durable_key=durable_key)
            finally:
                self._queue.task_done()

    def _send(self, message: str, *, durable_key: Optional[str] = None) -> None:
        def _redact(value: object) -> str:
            text = str(value)
            return text.replace(self._token, "***") if self._token else text

        outcome = send_telegram_message(
            base_url=self._base_url,
            token=self._token,
            chat_id=self._chat_id,
            text=message,
            transport=self._transport,
            timeout_seconds=self._timeout_seconds,
            redact=_redact,
        )
        # ``outcome.reason`` is already token-redacted by ``send_telegram_message`` (the redact
        # callable above masks the bot token); chat_id is never placed in a reason string.
        if outcome.ok:
            # Record the durable claim ONLY on a confirmed send: a failed delivery is never marked,
            # so it is retried on the next restart (the outage guard). fail-soft inside the ledger.
            if durable_key is not None and self._ledger is not None:
                self._ledger.mark_claimed(durable_key)
            with self._counter_lock:
                self._sent_ok += 1
                recovered = self._consecutive_failures
                self._consecutive_failures = 0
            if recovered:
                logger.warning(
                    "telegram delivery RECOVERED after %d consecutive failures", recovered
                )
            return
        with self._counter_lock:
            self._send_failures += 1
            self._consecutive_failures += 1
            self._last_failure_reason = outcome.reason
            consecutive = self._consecutive_failures
            total = self._send_failures
        # WARNING, not debug: a failed alert means 대표님 폰에 아무것도 안 갔다는 뜻이다. Silent
        # failure here is precisely what made the 2026-07-20 outage invisible.
        logger.warning(
            "telegram send FAILED (consecutive=%d, total=%d): %s",
            consecutive,
            total,
            outcome.reason,
        )
        if consecutive >= _DELIVERY_ALARM_THRESHOLD:
            logger.error(
                "telegram delivery is DOWN — %d consecutive failures; alerts are not reaching "
                "the operator (last reason: %s)",
                consecutive,
                outcome.reason,
            )

    def status(self) -> "NotifierStatus":
        """Delivery-health snapshot — lets a status/diagnostic surface see silent alert loss."""
        with self._counter_lock:
            return NotifierStatus(
                configured=self.configured,
                sent_ok=self._sent_ok,
                send_failures=self._send_failures,
                consecutive_failures=self._consecutive_failures,
                dropped=self._dropped,
                queued=self._queue.qsize() if self._background else 0,
                suppressed=self._suppressed,
                last_failure_reason=self._last_failure_reason,
            )

    def flush(self, timeout: float = 2.0) -> None:
        """Block until all queued alerts are sent (test helper; no-op when inline)."""
        if not self._background:
            return
        deadline = time.monotonic() + timeout
        while not self._queue.empty() and time.monotonic() < deadline:
            time.sleep(0.01)
        # Best-effort drain barrier for any in-flight send.
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks and time.monotonic() < deadline:
                self._queue.all_tasks_done.wait(timeout=max(0.0, deadline - time.monotonic()))

    def close(self) -> None:
        """Stop the worker thread (daemon; optional — process exit also reclaims it)."""
        if self._worker is None:
            return
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

    def _default_transport(self, request: Request, timeout_seconds: float) -> bytes:
        # certifi-backed context — Windows system store can fail Telegram TLS
        # (self-signed intermediate in chain) while Mozilla CA bundle succeeds.
        return telegram_urlopen(request, timeout_seconds)


def build_telegram_notifier_from_env(
    *,
    transport: Optional[Transport] = None,
    background: bool = True,
    ledger_path: Optional[str | Path] = None,
) -> TelegramNotifier:
    """Build the notifier from the runtime env credentials (no new feature toggle).

    Reads ONLY the existing ``TELEGRAM_BOT_TOKEN`` / ``TELEGRAM_CHAT_ID`` credentials (V3 env
    policy: tuning/credentials only). When either is unset the returned notifier is inert
    (``configured`` False -> every event is a silent no-op) — the layer disables itself.

    ``ledger_path`` is the durable sent-once ledger's sqlite file (the runtime passes a path under
    its data dir so alerts are once-per-fact across restarts). When None the notifier keeps only
    in-process dedup — the historical behaviour, and what an inert/unit-test notifier gets.
    """
    return TelegramNotifier(
        token=os.getenv(_ENV_TOKEN),
        chat_id=os.getenv(_ENV_CHAT_ID),
        transport=transport,
        background=background,
        ledger_path=ledger_path,
    )


__all__ = [
    "NotifierStatus",
    "SendOutcome",
    "SentOnceLedger",
    "TelegramNotifier",
    "Transport",
    "build_telegram_notifier_from_env",
    "send_telegram_message",
]
