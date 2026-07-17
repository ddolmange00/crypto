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

from auto_trade.infra.market_data import PublicRestRequest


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


class CooldownRequired(Exception):
    """Shared cooldown event raised on HTTP 429/418 from the public REST API.

    Type-only in this slice — the live scheduler wiring lands in Stage 3.
    Carries the parsed ``Retry-After`` wait (seconds, ``None`` when the header
    is absent/unparseable) so the consumer never has to re-read raw headers.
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
    "PublicRestTransport",
    "TransportResponse",
    "parse_retry_after",
]
