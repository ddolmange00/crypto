"""stdlib-only KEY-LESS read-only GET transport for the Deribit public options feed.

Third transport, third contract — deliberately not folded into either existing one:

  * ``urllib_transport`` re-validates against the BINANCE path allowlist,
  * ``macro_transport`` ATTACHES a data-vendor key (and its allowlist forbids exchange hosts),
  * this one can attach NOTHING. There is no credential provider, no credential parameter, no
    signing, and the guard refuses a caller-supplied credential parameter or header outright — so
    an authenticated Deribit request is not merely unused here, it is unrepresentable.

Guards (same defence-in-depth spirit as the other two):

  * only a :class:`DeribitRestRequest` for an allowlisted ``/api/v2/public/...`` path travels
    (``infra/deribit_endpoints`` is the SSOT; a hand-built private/order path — and Deribit's
    ``public/auth``-family token endpoints — are refused),
  * the URL is composed from the pinned ``https://www.deribit.com`` base — an off-host or
    look-alike host is unreachable,
  * caller-supplied credential-like parameters are refused: the exchange transport's forbidden-key
    set is IMPORTED (never copied, so the two surfaces cannot drift) and EXTENDED with the OAuth /
    token parameter names this specific venue authenticates with,
  * there is NO caller-supplied header surface at all: :class:`DeribitRestRequest` carries no
    header field, and ``fetch`` builds the only header (a fixed neutral User-Agent) itself. That is
    strictly stronger than screening header names at runtime, so no such screen exists here — an
    api-key/bearer/cookie header is unrepresentable rather than rejected,
  * 3xx redirects are never followed (returned verbatim) so a request cannot bounce off-host,
  * an HTTP status is returned verbatim (incl. 4xx/5xx) for the producer to grade; only a true
    no-status failure (DNS/connect/timeout) raises :class:`TransportNetworkError`, which the
    collector turns into a DEAD feed rather than a silent ``None``.
"""

from __future__ import annotations

import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Tuple
from urllib.parse import urlencode

from auto_trade.storage.deribit_endpoints import DERIBIT_BASE_URL, is_allowlisted_path
from auto_trade.storage.market_data import (
    # Credential-key refusal SSOT — imported, never copied, so this transport's set can never drift
    # below the exchange transport's (``urllib_transport`` imports the same symbol the same way).
    _FORBIDDEN_PARAMETER_KEYS as _EXCHANGE_FORBIDDEN_KEYS,
)
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse


# Deribit does NOT authenticate with Binance's ``api_key``/``signature`` shape — it uses OAuth2
# client credentials and bearer tokens. The imported SSOT therefore does not cover this venue's
# credential names, so they are added here as a STRICT SUPERSET (additive at the edge; the shared
# SSOT stays untouched, and a test asserts the superset relation so a future SSOT addition
# propagates automatically).
_DERIBIT_CREDENTIAL_KEYS = frozenset(
    {
        "client_id",
        "client_secret",
        "access_token",
        "refresh_token",
        "nonce",
        "grant_type",
        "scope",
    }
)
_FORBIDDEN_KEYS = frozenset(_EXCHANGE_FORBIDDEN_KEYS) | _DERIBIT_CREDENTIAL_KEYS


DEFAULT_USER_AGENT = "auto-trade-observe-options/1.0"
# MEASURED, then given tail margin (2026-07-26). 24 live samples across all three paths and both
# currencies: median < 0.6s, max 2.64s (``get_instruments``, 726 KB). BUT a separate probe run saw
# ONE ``get_book_summary_by_currency`` call blow past a 6s ceiling — the tail is far fatter than the
# median suggests (CDN miss / transient TLS stall; the same class of intermittent outage recorded on
# 2026-07-21 for fapi). 8s is ~3x the measured worst call and above that observed stall.
#
# A tail timeout is DESIGNED to be cheap rather than prevented: it raises, the collector journals a
# DEAD row and logs it, and — because a failure is NOT stamped as a refresh — the currency is retried
# on the very next macro tick (~120s) instead of sleeping out a 300s window. So the cost of being
# wrong here is gamma latency, never a permanently dead feed.
#
# Worst case is bounded, not open: 3 GETs × 8s = 24s per currency, and the collector's wall-clock
# budget (10s, checked before each currency) caps a stalled round at ~34s — well inside the macro
# worker's 90s per-tick timeout, whose firing would also cost that cycle's macro journal/publish.
DEFAULT_TIMEOUT_SECONDS = 8.0

Opener = Callable[[urllib.request.Request, float], Any]


@dataclass(frozen=True)
class DeribitRestRequest:
    """A key-less read-only GET against an allowlisted Deribit public path."""

    path: str
    params: Mapping[str, object] = field(default_factory=dict)


class _NoFollowRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never transparently follow a 3xx off the pinned host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _build_no_redirect_opener() -> Opener:
    director = urllib.request.build_opener(_NoFollowRedirectHandler)

    def _open(request: urllib.request.Request, timeout: float) -> Any:
        return director.open(request, timeout=timeout)

    return _open


def _now() -> Tuple[datetime, float]:
    return datetime.now(timezone.utc), time.monotonic()


def _normalize_key(name: object) -> str:
    """Match the allowlist SSOT's key normalization (market_data.py)."""
    return str(name).strip().lower().replace("-", "_")


class DeribitPublicRestTransport:
    """Concrete key-less GET transport for the allowlisted Deribit public paths."""

    def __init__(
        self,
        *,
        opener: Optional[Opener] = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = DEFAULT_USER_AGENT,
        clock: Optional[Callable[[], Tuple[datetime, float]]] = None,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if not user_agent.strip():
            raise ValueError("user_agent must be non-empty")
        self._opener: Opener = opener or _build_no_redirect_opener()
        self._clock = clock or _now
        self.timeout_seconds = float(timeout_seconds)
        self._user_agent = user_agent

    def fetch(self, request: DeribitRestRequest) -> TransportResponse:
        self._guard(request)
        url = self._build_url(request)
        urllib_request = urllib.request.Request(
            url, headers={"User-Agent": self._user_agent}, method="GET"
        )
        try:
            with self._opener(urllib_request, self.timeout_seconds) as response:
                received_time, received_monotonic = self._clock()
                status = int(response.status)
                headers = _normalize_headers(response.headers)
                body = response.read()
        except urllib.error.HTTPError as exc:
            received_time, received_monotonic = self._clock()
            status = int(exc.code)
            headers = _normalize_headers(exc.headers)
            body = exc.read()
        except (urllib.error.URLError, OSError) as exc:
            raise TransportNetworkError(url, reason=str(exc)) from exc
        return TransportResponse(
            status_code=status,
            body=body.decode("utf-8", errors="replace"),
            headers=headers,
            received_time=received_time,
            received_monotonic=received_monotonic,
        )

    def _guard(self, request: DeribitRestRequest) -> None:
        if not isinstance(request, DeribitRestRequest):
            raise TypeError("deribit transport only executes DeribitRestRequest instances")
        if not is_allowlisted_path(request.path):
            raise ValueError(
                f"deribit transport refuses non-allowlisted path: {request.path}"
            )
        normalized = {_normalize_key(key) for key in request.params}
        if normalized & _FORBIDDEN_KEYS:
            raise ValueError("credential/signing parameters are forbidden")

    def _build_url(self, request: DeribitRestRequest) -> str:
        query = urlencode(sorted((str(key), str(value)) for key, value in request.params.items()))
        url = f"{DERIBIT_BASE_URL}{request.path}"
        return f"{url}?{query}" if query else url


def _normalize_headers(headers) -> Tuple[Tuple[str, str], ...]:
    if headers is None:
        return ()
    return tuple((str(name), str(value)) for name, value in headers.items())


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_USER_AGENT",
    "DeribitPublicRestTransport",
    "DeribitRestRequest",
]
