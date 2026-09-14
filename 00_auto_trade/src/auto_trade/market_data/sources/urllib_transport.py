"""stdlib-only public REST transport: execute one allowlisted GET, return raw bytes.

This is the single point of network I/O for observe sources. It is deliberately
thin: it performs *no* parsing and *no* grading (that is the producer's job — see
:class:`auto_trade.market_data.sources.binance_rest.BinancePublicRestSource`). It only

  * refuses anything that is not an allowlisted public ``GET`` (arbitrary-URL
    guard — type, method, https scheme, exact public host, allowlisted path, and
    no credential-bearing header, so a signed/order URL, a look-alike host, a
    hand-built order path, or an api-key/cookie header can never travel the wire),
  * issues the request through an injected ``opener`` (a redirect-refusing
    ``urllib`` opener in production, a fake HTTP layer under test — recorded
    fixtures and live traffic hit the exact same parse/clock path),
  * refuses to follow 3xx redirects: a redirect is returned verbatim (like
    429/418) so it can never bounce the request off the pinned public host,
  * captures the wall + monotonic receive clocks at header reception (before the
    body is drained, so a slow download cannot make the field look fresher),
  * returns the HTTP status **verbatim** — including 4xx/5xx and 429/418 — so the
    producer can grade / raise the shared cooldown (never swallowed to ``None``),
  * raises an explicit :class:`TransportNetworkError` when no HTTP status was
    obtained at all (DNS/connect/timeout), never masquerading a dead wire as data.

Third-party dependencies: none (stdlib ``urllib`` only). No credential, signing,
POST, or order surface exists here — the guard rejects any non-public-GET request.
"""

from __future__ import annotations

import logging
import math
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

from auto_trade.storage.endpoints import BINANCE_PUBLIC_USDM_REST_URL
from auto_trade.storage.market_data import (
    PublicRestRequest,
    # Allowlist SSOT (single source of truth). Imported — never redefined here — so
    # the transport's defence-in-depth re-validation can never drift from the
    # builder's own allowlist/forbidden-key contract (market_data.py).
    _FORBIDDEN_PARAMETER_KEYS as _ALLOWLIST_FORBIDDEN_KEYS,
    _PUBLIC_REST_PATHS as _ALLOWLIST_REST_PATHS,
)
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse


# Neutral identifier so the exchange sees a named, unauthenticated read client.
DEFAULT_USER_AGENT = "auto-trade-observe/1.0"
# Per-GET wall budget. Must stay below passive-tape tick timeout (15s) and well inside
# the scan tick budget. 8s fails a hung TLS handshake faster than 10s so one stall is
# less likely to exhaust the whole scan tick (scan stability 2026-08-08).
DEFAULT_TIMEOUT_SECONDS = 8.0
# Wire-only retries (DNS/connect/TLS/timeout — no HTTP status). HTTP 429/418 still
# surface verbatim for the producer's CooldownRequired path; we never retry those here.
DEFAULT_NETWORK_ATTEMPTS = 2
_NETWORK_RETRY_SLEEP_SECONDS = 0.25

# Credential-bearing request headers must never travel on the public read wire — a
# signed key, bearer token, or session cookie would silently authenticate an
# otherwise-anonymous GET. Reuses the allowlist SSOT's forbidden-parameter set (same
# normalization: lowercased, hyphens->underscores) so the header and query-parameter
# credential surfaces stay in lockstep, and adds the cookie headers that only exist
# at the header layer.
_FORBIDDEN_HEADER_NAMES = frozenset(_ALLOWLIST_FORBIDDEN_KEYS) | frozenset(
    {"cookie", "set_cookie"}
)

# The seam that is real network I/O in production and a fake HTTP layer under test.
Opener = Callable[[urllib.request.Request, float], Any]


class _NoFollowRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Neutralized redirect handler: never transparently follow a 3xx off-host.

    The stdlib default opener auto-follows redirects, which could move a request off
    the pinned public host (an off-host / SSRF-style leak). Returning ``None`` from
    ``redirect_request`` makes the 3xx terminal — urllib surfaces it as an
    ``HTTPError`` that :meth:`UrllibPublicRestTransport.fetch` returns verbatim
    (status 3xx), exactly like a 4xx/5xx, so the producer grades it UNAVAILABLE and
    the wire never leaves the allowlisted host.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _build_no_redirect_opener() -> Opener:
    """Default production opener that returns 3xx verbatim instead of following it."""
    director = urllib.request.build_opener(_NoFollowRedirectHandler)

    def _open(request: urllib.request.Request, timeout: float) -> Any:
        return director.open(request, timeout=timeout)

    return _open


def _normalize_header_name(name: str) -> str:
    """Match the allowlist SSOT's key normalization (market_data.py:79)."""
    return str(name).strip().lower().replace("-", "_")


class UrllibPublicRestTransport:
    """Concrete :class:`PublicRestTransport` over stdlib ``urllib`` (public GET only)."""

    def __init__(
        self,
        *,
        opener: Optional[Opener] = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        user_agent: str = DEFAULT_USER_AGENT,
        allowed_base_url: str = BINANCE_PUBLIC_USDM_REST_URL,
        clock: Optional[Callable[[], tuple[datetime, float]]] = None,
        network_attempts: int = DEFAULT_NETWORK_ATTEMPTS,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if not user_agent.strip():
            raise ValueError("user_agent must be non-empty")
        if int(network_attempts) < 1:
            raise ValueError("network_attempts must be >= 1")
        base = urlsplit(allowed_base_url)
        if base.scheme != "https" or not base.netloc:
            raise ValueError("allowed_base_url must be an https URL with a host")
        self._opener: Opener = opener or _build_no_redirect_opener()
        # ``received_time`` must be stamped on the SAME timeline as the exchange-sourced
        # ``event_time`` it is later compared against (strategy/requirements.py receive-age,
        # binance_rest.py's divergence future-guard). Production injects the offset-corrected
        # ExchangeClock; the default is the raw local clock, so an un-injected transport
        # behaves exactly as before. The monotonic half stays local either way — it measures
        # durations, not instants (exchange_clock.py::now_with_monotonic).
        self._clock: Callable[[], tuple[datetime, float]] = clock or _now
        self.timeout_seconds = timeout_seconds
        self._network_attempts = int(network_attempts)
        self._user_agent = user_agent
        self._allowed_scheme = base.scheme
        self._allowed_netloc = base.netloc

    def fetch(self, request: PublicRestRequest) -> TransportResponse:
        self._guard(request)
        urllib_request = urllib.request.Request(
            request.url, headers=self._headers(request), method="GET"
        )
        last_network_exc: Optional[BaseException] = None
        for attempt in range(1, self._network_attempts + 1):
            try:
                with self._opener(urllib_request, self.timeout_seconds) as response:
                    # Stamp the receive clocks at header reception (urlopen return),
                    # *before* draining the body: a slow/large download must not shrink
                    # the field's apparent receive-age (make it look fresher than it is).
                    received_time, received_monotonic = self._clock()
                    status = int(response.status)
                    headers = _normalize_headers(response.headers)
                    body = response.read()
                return TransportResponse(
                    status_code=status,
                    # Binance serves UTF-8 JSON; malformed bytes decode to replacement chars
                    # and surface downstream as INVALID JSON (fail-closed at the producer).
                    body=body.decode("utf-8", errors="replace"),
                    headers=headers,
                    received_time=received_time,
                    received_monotonic=received_monotonic,
                )
            except urllib.error.HTTPError as exc:
                # An HTTP status *was* obtained: return it verbatim (429/418/4xx/5xx, and
                # a 3xx the no-redirect opener refused to follow) so the producer grades /
                # raises the cooldown. Never retried here — rate-limit backoff is the
                # producer's CooldownRequired path, not a silent re-GET.
                received_time, received_monotonic = self._clock()
                status = int(exc.code)
                headers = _normalize_headers(exc.headers)
                body = exc.read()
                return TransportResponse(
                    status_code=status,
                    body=body.decode("utf-8", errors="replace"),
                    headers=headers,
                    received_time=received_time,
                    received_monotonic=received_monotonic,
                )
            except (urllib.error.URLError, OSError) as exc:
                # No HTTP status at all (DNS/connect/timeout/reset). Retry a short blip
                # once so a single TLS handshake stall does not force a full-symbol
                # re-fetch of ~12 GETs at the scan layer.
                last_network_exc = exc
                if attempt < self._network_attempts:
                    logger.debug(
                        "public REST network blip attempt %d/%d url=%s reason=%s",
                        attempt,
                        self._network_attempts,
                        request.url,
                        exc,
                    )
                    time.sleep(_NETWORK_RETRY_SLEEP_SECONDS)
                    continue
                raise TransportNetworkError(request.url, reason=str(exc)) from exc
        # Unreachable — loop always returns or raises — keeps type checkers happy.
        raise TransportNetworkError(
            request.url,
            reason=str(last_network_exc) if last_network_exc is not None else "network exhausted",
        )

    def _guard(self, request: PublicRestRequest) -> None:
        if not isinstance(request, PublicRestRequest):
            raise TypeError("transport only executes PublicRestRequest instances")
        if request.method != "GET":
            raise ValueError("public REST transport executes GET only")
        parts = urlsplit(request.url)
        if parts.scheme != self._allowed_scheme or parts.netloc != self._allowed_netloc:
            raise ValueError(
                "transport refuses non-allowlisted URL: "
                f"expected {self._allowed_scheme}://{self._allowed_netloc}"
            )
        # Defence-in-depth: re-validate the path against the allowlist SSOT even
        # though the builder already did. A hand-built PublicRestRequest (bypassing
        # the builder) that points at /fapi/v1/order or /account on the *same* host
        # must never reach the wire.
        if parts.path not in _ALLOWLIST_REST_PATHS:
            raise ValueError(f"transport refuses non-allowlisted path: {parts.path}")
        # No credential-bearing header may travel with a public read — an api-key,
        # bearer token, or cookie would silently authenticate the request.
        for name, _value in request.headers:
            if _normalize_header_name(name) in _FORBIDDEN_HEADER_NAMES:
                raise ValueError(f"transport refuses credential-like header: {name}")

    def _headers(self, request: PublicRestRequest) -> dict:
        headers = {"User-Agent": self._user_agent}
        for name, value in request.headers:
            headers[name] = value
        return headers


def _now() -> tuple[datetime, float]:
    """Wall (aware UTC) + monotonic receive clocks, captured together."""
    return datetime.now(timezone.utc), time.monotonic()


def _normalize_headers(headers) -> tuple:
    if headers is None:
        return ()
    return tuple((str(name), str(value)) for name, value in headers.items())


__all__ = [
    "DEFAULT_NETWORK_ATTEMPTS",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_USER_AGENT",
    "UrllibPublicRestTransport",
]
