"""stdlib-only read-only GET transport for the O6 macro feeds (Finnhub / FRED).

This is the macro analogue of ``urllib_transport.UrllibPublicRestTransport``, kept
DELIBERATELY SEPARATE from it because the two surfaces have opposite credential
contracts:

  * the exchange transport FORBIDS any credential parameter/header (실거래 영구 차단),
  * this transport ATTACHES a data-vendor read key as a query parameter — but only the
    single key the allowlisted host expects, injected at fetch time from an injected
    secret provider (``os.getenv`` in production), and NEVER stored on the request
    object, NEVER logged, NEVER returned in the response.

Guards (defence in depth, same spirit as the exchange transport):

  * host + path + method are re-validated against ``infra/macro_endpoints`` before the
    wire — a hand-built request pointing at an exchange host, an order path, or a
    look-alike host can never travel,
  * 3xx redirects are refused (returned verbatim) so a request can never bounce off the
    pinned vendor host,
  * the caller may not supply the credential parameter itself (no smuggling / override),
  * every log/exception string is passed through :func:`redact_url`, which masks the
    key value, so a stack trace or debug line can never leak the secret,
  * an HTTP status (incl. 4xx/5xx) is returned verbatim so the producer grades it; only a
    true no-status failure (DNS/connect/timeout) raises :class:`TransportNetworkError`,
    which the collector turns into ``MacroFreshness.DEAD`` rather than silent ``None``
    (the structural fix for the V2 FRED silent-death).

No POST, no signing, no order path exists here.
"""

from __future__ import annotations

import logging
import math
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Tuple
from urllib.parse import urlencode

from auto_trade.storage.macro_endpoints import MacroHost, credential_param_names, macro_host
from auto_trade.market_data.sources.base import TransportNetworkError, TransportResponse


logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "auto-trade-macro-observe/1.0"
DEFAULT_TIMEOUT_SECONDS = 10.0

# A credential provider maps a host key ("finnhub"/"fred") to its secret value (or None
# when the env var is unset). Injected so tests supply a fake and production supplies an
# os.getenv-backed one — the transport never reads the environment itself.
CredentialProvider = Callable[[str], Optional[str]]

Opener = Callable[[urllib.request.Request, float], Any]

# Matches ``token=...`` / ``api_key=...`` (any credential param) in a URL query so the
# value can be masked before it reaches a log line or exception message.
_CREDENTIAL_QUERY_RE = re.compile(
    r"(?i)\b(" + "|".join(re.escape(name) for name in sorted(credential_param_names())) + r")=[^&\s]*"
)


def redact_url(url: str) -> str:
    """Mask every credential query value in ``url`` (``token=abc`` -> ``token=***``)."""
    return _CREDENTIAL_QUERY_RE.sub(lambda m: f"{m.group(1)}=***", url)


@dataclass(frozen=True)
class MacroRestRequest:
    """A read-only GET against an allowlisted macro host.

    Carries only NON-secret parameters. The credential is added by the transport from the
    injected provider at fetch time, so the secret never lives on this object (and thus
    never in a journal, repr, or log).
    """

    host_key: str
    path: str
    params: Mapping[str, object] = field(default_factory=dict)


class _NoFollowRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never transparently follow a 3xx off the pinned vendor host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _build_no_redirect_opener() -> Opener:
    director = urllib.request.build_opener(_NoFollowRedirectHandler)

    def _open(request: urllib.request.Request, timeout: float) -> Any:
        return director.open(request, timeout=timeout)

    return _open


def _now() -> Tuple[datetime, float]:
    return datetime.now(timezone.utc), time.monotonic()


class MacroRestTransport:
    """Concrete read-only GET transport for the two allowlisted macro hosts."""

    def __init__(
        self,
        credential_provider: CredentialProvider,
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
        self._credential_provider = credential_provider
        self._opener: Opener = opener or _build_no_redirect_opener()
        self._clock = clock or _now
        self.timeout_seconds = float(timeout_seconds)
        self._user_agent = user_agent

    def fetch(self, request: MacroRestRequest) -> TransportResponse:
        host = self._guard(request)
        url = self._build_url(host, request)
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
            # No HTTP status at all (DNS/connect/timeout). Fail loudly with a REDACTED
            # url — never swallow to a fake empty response, and never leak the key.
            raise TransportNetworkError(redact_url(url), reason=str(exc)) from exc
        return TransportResponse(
            status_code=status,
            body=body.decode("utf-8", errors="replace"),
            headers=headers,
            received_time=received_time,
            received_monotonic=received_monotonic,
        )

    def _guard(self, request: MacroRestRequest) -> MacroHost:
        if not isinstance(request, MacroRestRequest):
            raise TypeError("macro transport only executes MacroRestRequest instances")
        host = macro_host(request.host_key)  # raises on unknown host key
        if request.path not in host.paths:
            raise ValueError(
                f"macro transport refuses non-allowlisted path for {host.key}: {request.path}"
            )
        # The caller may not supply ANY credential parameter — the transport owns the one
        # the host needs; a second/override key is a smuggling attempt.
        forbidden = credential_param_names()
        normalized = {str(key).strip().lower() for key in request.params}
        if normalized & forbidden:
            raise ValueError("caller may not supply a credential parameter")
        return host

    def _build_url(self, host: MacroHost, request: MacroRestRequest) -> str:
        query_items = [(str(k), str(v)) for k, v in request.params.items()]
        if not host.credential_param:
            # KEY-LESS host (Yahoo index levels): the allowlist declares no credential param, so
            # there is nothing to inject and nothing to redact. Everything else — https, pinned
            # netloc, allowlisted path, read-only GET — is unchanged, and the caller-supplied
            # credential guard above still ran.
            return f"{host.base_url}{request.path}?{urlencode(sorted(query_items))}"
        secret = self._credential_provider(host.key)
        if not secret:
            # No key configured for this host. Do NOT hit the wire keyless (it would 401
            # and look like a data outage); surface a clear, secret-free error so the
            # collector grades the field DEAD (feed unavailable) rather than guessing.
            raise TransportNetworkError(
                f"{host.base_url}{request.path}",
                reason=f"no credential configured for macro host {host.key!r}",
            )
        query_items.append((host.credential_param, secret))
        query = urlencode(sorted(query_items))
        # URL is composed only from the pinned ``host.base_url`` (https + allowlisted
        # netloc by construction) and an allowlisted path, so no off-host URL is reachable.
        return f"{host.base_url}{request.path}?{query}"


def _normalize_headers(headers) -> Tuple[Tuple[str, str], ...]:
    if headers is None:
        return ()
    return tuple((str(name), str(value)) for name, value in headers.items())


__all__ = [
    "CredentialProvider",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_USER_AGENT",
    "MacroRestRequest",
    "MacroRestTransport",
    "redact_url",
]
