"""Minimal Telegram notifications for the Flow V3 paper-shadow runtime.

The V3 tree owns no notification path of its own (the live V2 tree carries the only
one). This module is that self-contained V3 layer so the runtime keeps alerting after
the V2 tree is retired (cutover) — 대표님이 자리를 비워도 알아야 할 최소 4종만 발신한다:

    1. 진입 체결 (symbol/side/qty/price/scenario·strategy)
    2. 청산 체결 (전량/부분·situation[SL/TP/REDUCE]·net 손익/R — effect store 기록 재사용)
    3. 킬스위치 발동/해제 (사유)
    4. 런타임 워커 사망 (supervisor 가 잡는 critical worker 사망)

Design contract (every method upholds it):
  * fail-soft — a send failure (network/HTTP/malformed token) never raises into the caller;
    a notification error can never touch the trading loop or the durable stores.
  * fire-and-forget — the hot path only ENQUEUEs (O(1), non-blocking); a single daemon
    worker thread performs the blocking HTTP POST off the trading path.
  * dedup — the same logical event (fill event_id / kill transition / worker death) sends once.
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

import html
import json
import logging
import os
import queue
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from auto_trade.execute.models import OrderAction, OrderKind
from auto_trade.infra.effect_store import RecordedFill
from auto_trade.infra.kill import AuthorityVersionSnapshot
from auto_trade.strategy.models import Side

logger = logging.getLogger(__name__)

Transport = Callable[[Request, float], bytes]

_TELEGRAM_API_BASE_URL = "https://api.telegram.org"
_ENV_TOKEN = "TELEGRAM_BOT_TOKEN"
_ENV_CHAT_ID = "TELEGRAM_CHAT_ID"

# ── low-level sendMessage transport SSOT (adapted from V2 trade/infra/notify/telegram.py) ──
# The reliability guards (429 backoff · 4096 truncate · no-raise fail-soft) are preserved
# verbatim in spirit; the V2-specific Settings/TradeSignal coupling is dropped (V3 is
# self-contained). Do NOT import the V2 function — this copy keeps V3 free of the V2 tree.
_TELEGRAM_MAX_UTF16 = 4096          # Telegram message length ceiling (UTF-16 code units)
_TRUNC_SUFFIX = "…(truncated)"
_MAX_SEND_ATTEMPTS = 2              # first try + one 429 retry (never retry forever)
_MAX_RETRY_WAIT_SECONDS = 3.0       # total 429 backoff cap (never block the worker forever)
_DEFAULT_RETRY_BACKOFF = 1.0        # 429 with no Retry-After header/body -> this default wait


@dataclass(frozen=True)
class SendOutcome:
    ok: bool
    reason: Optional[str] = None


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
) -> SendOutcome:
    """Low-level sendMessage SSOT (POST + reliability guards + fail-soft no-raise).

    - 429: honours retry_after, backs off, retries ONCE (total wait capped).
    - >4096: codepoint-safe truncate.
    - Any failure returns a SendOutcome(ok=False, ...) — never raises.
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
    ) -> None:
        self._token = (token or "").strip()
        self._chat_id = (chat_id or "").strip()
        self._base_url = base_url
        self._transport = transport or self._default_transport
        self._timeout_seconds = timeout_seconds
        self._dedup = _Dedup()
        # Kill-transition observation state (mutated only from the single kill executor thread).
        self._last_kill_key: Optional[str] = None
        self._background = background and self.configured
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue(maxsize=queue_capacity)
        self._worker: Optional[threading.Thread] = None
        self._worker_lock = threading.Lock()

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
            if fill.is_close:
                self._enqueue(f"fill:{fill.event_id}", self._format_exit(fill))
            elif fill.action in (OrderAction.ENTRY, OrderAction.ADD):
                self._enqueue(f"fill:{fill.event_id}", self._format_entry(fill))
        except Exception:  # noqa: BLE001 — observation must never break the record path
            logger.debug("telegram on_fill swallowed", exc_info=True)

    def observe_kill_state(self, snapshot: AuthorityVersionSnapshot) -> None:
        """Notify on a kill-authority TRANSITION (trip/clear). Dedup via last-seen state.

        The first observation only establishes the baseline (no boot-state alert). A trip whose
        reason is ``worker_critical:`` is skipped here — it is the worker-death event (#4), which
        ``notify_worker_death`` already alerts, so this avoids a double message.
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
            if previous is None or previous == key:
                return  # baseline, or no change
            if snapshot.kill_entries and snapshot.kill_reason.startswith("worker_critical:"):
                return  # covered by notify_worker_death (#4)
            self._enqueue(f"kill:{key}", self._format_kill(snapshot))
        except Exception:  # noqa: BLE001
            logger.debug("telegram observe_kill_state swallowed", exc_info=True)

    def notify_worker_death(self, worker_name: str) -> None:
        """Notify that a critical worker exhausted its restart budget (supervisor gave up)."""
        try:
            if not self.configured:
                return
            self._enqueue(
                f"worker_death:{worker_name}", self._format_worker_death(worker_name)
            )
        except Exception:  # noqa: BLE001
            logger.debug("telegram notify_worker_death swallowed", exc_info=True)

    # -- message formatting --------------------------------------------------

    @staticmethod
    def _side_word(side: Side) -> str:
        return "LONG" if side is Side.LONG else "SHORT"

    @staticmethod
    def _price(value: float) -> str:
        if value >= 1.0:
            return f"${value:,.2f}"
        return f"${value:,.6f}"

    def _format_entry(self, fill: RecordedFill) -> str:
        emoji = "🟢" if fill.position_side is Side.LONG else "🔴"
        # Distinguish a fresh open from a scale-in ADD (불타기/2차 진입) so an operator can tell a
        # new position from an increase of an existing one.
        header = "추가 진입" if fill.action is OrderAction.ADD else "진입 체결"
        lines = [
            f"{emoji} <b>{header} — {html.escape(fill.symbol)} "
            f"{self._side_word(fill.position_side)}</b>",
            f"수량 {fill.quantity:g} @ {self._price(fill.price)}",
        ]
        context = f"시나리오 {html.escape(fill.scenario_id)}"
        if fill.strategy_id:
            context += f" · 전략 {html.escape(fill.strategy_id)}"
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
            OrderKind.STOP_MARKET: "손절(SL)",
            OrderKind.TAKE_PROFIT_MARKET: "익절(TP)",
        }.get(fill.order_kind, "축소(REDUCE)")
        lines = [
            f"{emoji} <b>청산 체결 — {html.escape(fill.symbol)} "
            f"{self._side_word(fill.position_side)} ({scope})</b>",
            f"{situation} {fill.quantity:g} @ {self._price(fill.price)}",
        ]
        pnl_bits = []
        if fill.net_r is not None:
            pnl_bits.append(f"{fill.net_r:+.2f}R")
        if fill.net_pnl is not None:
            pnl_bits.append(f"{fill.net_pnl:+,.2f} USDT")
        if pnl_bits:
            lines.append("net " + " · ".join(pnl_bits))
        return "\n".join(lines)

    def _format_kill(self, snapshot: AuthorityVersionSnapshot) -> str:
        if snapshot.kill_entries:
            # #1 axis split: the manual and metric axes are independent. A manual kill shows the
            # manual reason (both axes may be active at once — the manual reason takes the headline
            # since it is the operator's explicit full-exit signal); otherwise the metric reason.
            manual = bool(snapshot.manual_reason)
            reason = (
                snapshot.manual_reason if manual else (snapshot.kill_reason or "unknown")
            )
            head = "🛑 <b>수동 킬 발동</b>" if manual else "⛔ <b>킬스위치 발동</b>"
            return (
                f"{head}\n"
                f"사유 {html.escape(reason)} (epoch {snapshot.kill_epoch})\n"
                f"신규 진입 차단"
            )
        return (
            f"✅ <b>킬스위치 해제</b>\n"
            f"신규 진입 재개 (epoch {snapshot.kill_epoch})"
        )

    @staticmethod
    def _format_worker_death(worker_name: str) -> str:
        return (
            f"🚨 <b>워커 사망 — {html.escape(worker_name)}</b>\n"
            f"재시작 예산 소진 → 킬스위치 발동 (신규 진입 차단)"
        )

    # -- dispatch (fire-and-forget) ------------------------------------------

    def _enqueue(self, dedup_key: str, message: str) -> None:
        if not self._dedup.first_time(dedup_key):
            return
        if not self._background:
            self._send(message)
            return
        self._ensure_worker()
        try:
            self._queue.put_nowait(message)
        except queue.Full:
            # Backpressure: drop the alert rather than block the trading path (fail-soft).
            logger.debug("telegram queue full; dropped alert")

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
            message = self._queue.get()
            try:
                if message is None:  # shutdown sentinel
                    return
                self._send(message)
            finally:
                self._queue.task_done()

    def _send(self, message: str) -> None:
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
        if not outcome.ok:
            logger.debug("telegram send failed: %s", outcome.reason)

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
        with urlopen(request, timeout=timeout_seconds) as response:  # nosec B310
            return response.read()


def build_telegram_notifier_from_env(
    *,
    transport: Optional[Transport] = None,
    background: bool = True,
) -> TelegramNotifier:
    """Build the notifier from the runtime env credentials (no new feature toggle).

    Reads ONLY the existing ``TELEGRAM_BOT_TOKEN`` / ``TELEGRAM_CHAT_ID`` credentials (V3 env
    policy: tuning/credentials only). When either is unset the returned notifier is inert
    (``configured`` False -> every event is a silent no-op) — the layer disables itself.
    """
    return TelegramNotifier(
        token=os.getenv(_ENV_TOKEN),
        chat_id=os.getenv(_ENV_CHAT_ID),
        transport=transport,
        background=background,
    )


__all__ = [
    "SendOutcome",
    "TelegramNotifier",
    "Transport",
    "build_telegram_notifier_from_env",
    "send_telegram_message",
]
