"""Injectable transport port and shared cooldown contract for observe sources.

Transport implementations (Stage 3) perform the actual network I/O. Everything
in this package stays pure — adapters receive raw JSON plus both reception
clocks and only parse/grade — so recorded fixtures and live traffic exercise
the exact same code path.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional, Protocol, Tuple

from auto_trade.storage.market_data import PublicRestRequest


# Binance enforces rate limits per IP (429 = backoff, 418 = auto-ban warning),
# not per endpoint, so all sources share one cooldown domain.
COOLDOWN_STATUS_CODES = frozenset({429, 418})

_RETRY_AFTER_HEADER = "retry-after"


@dataclass(frozen=True)
class TransportResponse:
    """Raw public REST payload plus both reception clocks (wall + monotonic)."""

    status_code: int
    body: str
    headers: Tuple[Tuple[str, str], ...]
    received_time: datetime
    received_monotonic: float

    def __post_init__(self) -> None:
        if self.received_time.tzinfo is None or self.received_time.utcoffset() is None:
            raise ValueError("received_time must be timezone-aware")
        if not math.isfinite(self.received_monotonic) or self.received_monotonic < 0:
            raise ValueError("received_monotonic must be finite and non-negative")


class PublicRestTransport(Protocol):
    """Injected I/O port: execute an allowlisted public GET, return the raw response."""

    def fetch(self, request: PublicRestRequest) -> TransportResponse: ...


class TransportNetworkError(Exception):
    """Non-HTTP network failure in a public REST transport (DNS/connect/timeout).

    An HTTP response — *including* 4xx/5xx and 429/418 — is never a transport
    error: it is returned verbatim as a :class:`TransportResponse` so the producer
    owns grading. This is raised only when no HTTP status was obtained at all, so a
    caller must never confuse "server said no" with "the wire was dead".
    """

    def __init__(self, url: str, *, reason: str) -> None:
        super().__init__(f"public REST transport network failure for {url}: {reason}")
        self.url = url
        self.reason = reason


class CooldownRequired(Exception):
    """Shared cooldown event raised on HTTP 429/418 from the public REST API.

    Carries the parsed ``Retry-After`` wait (seconds, ``None`` when the header
    is absent/unparseable) so the consumer never has to re-read raw headers.
    The retry *judgment* is :class:`CooldownRetryPolicy` (pure); the polling loop
    that actually sleeps lands in the I-2 scheduler assembly.
    """

    def __init__(
        self,
        *,
        status_code: int,
        retry_after_seconds: Optional[float],
        path: str,
        received_time: datetime,
    ) -> None:
        if status_code not in COOLDOWN_STATUS_CODES:
            raise ValueError("cooldown is only defined for HTTP 429/418")
        super().__init__(
            f"binance public REST cooldown: http {status_code} on {path}"
        )
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.path = path
        self.received_time = received_time


@dataclass(frozen=True)
class CooldownRetryPlan:
    """Pure verdict for one cooldown: whether to retry and how long to wait."""

    should_retry: bool
    wait_seconds: float
    attempt: int


@dataclass(frozen=True)
class CooldownRetryPolicy:
    """Stateless retry judgment for :class:`CooldownRequired` (no sleep, no loop).

    ``plan`` honours the exchange ``Retry-After`` when present, else falls back to
    capped exponential backoff (``base_seconds * 2**(attempt-1)``, mirroring the V2
    governor's base->x2->cap escalation). It only *computes* the wait — the caller
    (I-2 scheduler) owns the actual sleeping and looping, so this stays pure and
    deterministic for identical inputs.
    """

    base_seconds: float = 2.0
    cap_seconds: float = 60.0
    max_attempts: int = 4

    def __post_init__(self) -> None:
        for name in ("base_seconds", "cap_seconds"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.cap_seconds < self.base_seconds:
            raise ValueError("cap_seconds must be >= base_seconds")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")

    def plan(self, event: CooldownRequired, *, attempt: int) -> CooldownRetryPlan:
        if attempt < 1:
            raise ValueError("attempt is 1-based and must be >= 1")
        if event.retry_after_seconds is not None:
            # Honour the server's Retry-After but cap it at cap_seconds: a broken or
            # hostile header (e.g. Retry-After: 99999) must never freeze the poller
            # for hours. Any residual server-mandated wait beyond the cap is handled
            # naturally on retry — the next attempt simply re-hits the 429 and cools
            # down again, so no legitimate backpressure is lost.
            wait = min(event.retry_after_seconds, self.cap_seconds)
        else:
            wait = min(self.cap_seconds, self.base_seconds * 2.0 ** (attempt - 1))
        return CooldownRetryPlan(
            should_retry=attempt < self.max_attempts,
            wait_seconds=wait,
            attempt=attempt,
        )


def parse_retry_after(
    headers: Tuple[Tuple[str, str], ...],
    *,
    received_time: datetime,
) -> Optional[float]:
    """Parse the ``Retry-After`` header (delta-seconds or HTTP-date) into seconds.

    Returns ``None`` when the header is absent or unparseable; an HTTP-date in
    the past clamps to ``0.0`` (retry immediately, never a negative wait).
    """
    value: Optional[str] = None
    for name, header_value in headers:
        if name.strip().lower() == _RETRY_AFTER_HEADER:
            value = header_value
            break
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - received_time).total_seconds()
    if not math.isfinite(seconds):
        return None
    return max(seconds, 0.0)


__all__ = [
    "COOLDOWN_STATUS_CODES",
    "CooldownRequired",
    "CooldownRetryPlan",
    "CooldownRetryPolicy",
    "PublicRestTransport",
    "TransportNetworkError",
    "TransportResponse",
    "parse_retry_after",
]
