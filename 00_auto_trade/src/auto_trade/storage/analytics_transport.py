"""Bounded analytics GETs; independent of the credential-free market transport.

Only the reviewed metric paths below can carry vendor credentials. No environment,
proxy credentials, cookies, domain parsing, persistence or logging is used here.
Successful JSON retains the original bytes for downstream evidence hashing.
Injected openers are trusted I/O adapters: they must honor timeout, refuse redirects
and expose bounded ``read1(size)`` (and optionally ``settimeout(seconds)``).
"""

from __future__ import annotations

import http.client
import json
import math
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from types import MappingProxyType
from typing import Any
from urllib.parse import urlencode


_HOSTS = MappingProxyType({
    "coinglass": "open-api-v4.coinglass.com",
    "glassnode": "api.glassnode.com",
    "cryptoquant": "api.cryptoquant.com",
})
_CG_PARAMS = frozenset({"exchange", "symbol", "range"})
_GN_PARAMS = frozenset({"a", "s", "u", "i", "f", "timestamp_format"})
_GN_ENTITY_PARAMS = _GN_PARAMS
_CQ_PARAMS = frozenset({"exchange", "window", "from", "to", "limit", "format"})
_CQ_SUPPLY_PARAMS = frozenset({"window", "from", "to", "limit", "format"})
_GN_METRICS = MappingProxyType({
    "/v1/metrics/transactions/transfers_volume_exchanges_net": _GN_PARAMS | {"c", "e"},
    "/v1/metrics/distribution/balance_exchanges": _GN_PARAMS | {"c", "e", "network"},
    "/v1/metrics/supply/current": _GN_PARAMS | {"c"},
})
_PATHS = MappingProxyType({
    "coinglass": MappingProxyType({
        "/api/futures/liquidation/heatmap/model1": _CG_PARAMS,
    }),
    "glassnode": MappingProxyType({
        **{path + suffix: params for path, params in _GN_METRICS.items() for suffix in ("", "_pit")},
        "/v1/metrics/entities/min_1k_count": _GN_ENTITY_PARAMS,
        "/v1/metrics/entities/min_1k_count_pit": _GN_ENTITY_PARAMS,
    }),
    "cryptoquant": MappingProxyType({
        "/v1/btc/exchange-flows/netflow": _CQ_PARAMS,
        "/v1/btc/exchange-flows/reserve": _CQ_PARAMS,
        "/v1/btc/flow-indicator/exchange-whale-ratio": _CQ_PARAMS,
        "/v1/btc/network-data/supply": _CQ_SUPPLY_PARAMS,
    }),
})
_VALUE = re.compile(r"[A-Za-z0-9_.,:+ -]{1,512}\Z")
_KEY = re.compile(r"[\x21-\x7e]{1,4096}\Z")
_MAX_SECONDS = 30.0
_MAX_BYTES = 2 * 1024 * 1024
_CHUNK_BYTES = 64 * 1024
# A reporting cap, never permission to retry sooner than a vendor requested.
_MAX_RETRY_AFTER = 86400.0
Clock = Callable[[], tuple[datetime, float]]
Opener = Callable[..., Any]


@dataclass(frozen=True, repr=False)
class AnalyticsRequest:
    provider: str
    path: str
    params: Mapping[str, str | int]
    api_key: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if type(self.provider) is not str or self.provider not in _PATHS:
            raise ValueError("analytics provider is not allowlisted")
        if type(self.path) is not str or self.path not in _PATHS[self.provider]:
            raise ValueError("analytics path is not allowlisted")
        if self.api_key is not None and (
            type(self.api_key) is not str or (self.api_key and not _KEY.fullmatch(self.api_key))
        ):
            raise ValueError("invalid analytics credential")
        if not isinstance(self.params, Mapping):
            raise ValueError("analytics params must be a mapping")
        # Copy before validating so subsequent caller mutation cannot change the URL.
        try:
            params = dict(self.params)
        except Exception:
            raise ValueError("invalid analytics params") from None
        allowed = _PATHS[self.provider][self.path]
        if len(params) > len(allowed):
            raise ValueError("analytics parameter is not allowlisted")
        for name, value in params.items():
            if type(name) is not str or name not in allowed:
                raise ValueError("analytics parameter is not allowlisted")
            if type(value) not in (str, int):
                raise ValueError("analytics parameter must be text or integer")
            if type(value) is int and abs(value) > 10**20:
                raise ValueError("analytics parameter is too large")
            if not _VALUE.fullmatch(str(value)):
                raise ValueError("invalid analytics parameter value")
        if self.api_key and any(
            self.api_key in text
            for text in (self.provider, self.path, *params.keys(), *(str(v) for v in params.values()))
        ):
            raise ValueError("analytics credentials cannot appear in the URL")
        object.__setattr__(self, "params", MappingProxyType(params))

    def __repr__(self) -> str:
        return "AnalyticsRequest(<redacted>)"


@dataclass(frozen=True)
class AnalyticsResponse:
    status: str
    payload: object | None = field(repr=False)
    received_at: datetime
    reason: str
    http_status: int | None
    retry_after_seconds: float | None
    raw_payload: bytes = field(default=b"", repr=False)


def _now() -> tuple[datetime, float]:
    return datetime.now(timezone.utc), time.monotonic()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    def http_error_302(self, req, fp, code, msg, headers):
        # Do not even parse a Location header (which may contain credentials).
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)

    http_error_301 = http_error_302
    http_error_303 = http_error_302
    http_error_307 = http_error_302
    http_error_308 = http_error_302


def _default_opener() -> Opener:
    director = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect(), _DeadlineHTTPSHandler(debuglevel=0),
    )
    return director.open


class _InvalidResponse(Exception):
    """Internal exception containing only a fixed reason code."""


_INVALID_REASONS = frozenset({
    "unsupported_encoding", "invalid_content_length", "response_too_large",
    "unbounded_response_reader", "invalid_response_body", "content_length_mismatch",
    "invalid_response_framing", "response_framing_too_large", "ambiguous_response_headers",
    "invalid_response_headers", "unsupported_transfer_encoding",
})


class _DeadlineReader:
    """Bound HTTP headers and chunk metadata as well as payload reads.

    HTTPResponse.read1 can internally use read/readline repeatedly for chunk
    framing. Replace that buffered fp with deadline-aware operations; a slow
    chunk-size line or endless trailers must not extend the request budget.
    """

    def __init__(self, stream: Any, remaining: Callable[[], float], settimeout: Callable) -> None:
        self._stream = stream
        self._remaining = remaining
        self._settimeout = settimeout
        self._framing_bytes = 0

    def read1(self, size: int) -> bytes:
        self._settimeout(self._remaining())
        chunk = self._stream.read1(size)
        self._remaining()
        return chunk

    def _framing(self, size: int, *, line: bool) -> bytes:
        if not 0 <= size <= _CHUNK_BYTES + 1:
            raise _InvalidResponse("invalid_response_framing")
        data = bytearray()
        while len(data) < size:
            piece = self.read1(1 if line else size - len(data))
            if not piece:
                break
            self._framing_bytes += len(piece)
            if self._framing_bytes > _CHUNK_BYTES:
                raise _InvalidResponse("response_framing_too_large")
            data.extend(piece)
            if line and piece == b"\n":
                break
        return bytes(data)

    def read(self, size: int) -> bytes:
        return self._framing(size, line=False)

    def readline(self, size: int) -> bytes:
        return self._framing(size, line=True)

    def close(self) -> None:
        self._stream.close()


    def flush(self) -> None:
        # HTTPResponse.close flushes fp even on a partial header. This is a
        # read-only view with no buffered writes; preserve the original error.
        pass


class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._deadline = time.monotonic() + self.timeout

        def response_class(sock, *response_args, **response_kwargs):
            response = http.client.HTTPResponse(sock, *response_args, **response_kwargs)
            response.fp = _DeadlineReader(response.fp, self._remaining, sock.settimeout)
            response.settimeout = sock.settimeout
            return response

        self.response_class = response_class

    def _remaining(self) -> float:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("analytics connection deadline exceeded")
        return min(self.timeout, remaining)

    def connect(self) -> None:
        # Native DNS/connect/TLS calls are subject to OS timeout behavior; Python
        # cannot preempt getaddrinfo. Enforce the remaining budget immediately on
        # return, and before the request or any response bytes are exchanged.
        super().connect()
        self.sock.settimeout(self._remaining())


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_DeadlineHTTPSConnection, req, context=self._context)


def _header(headers: Any, name: str, default: str | None = None) -> str | None:
    get_all = getattr(headers, "get_all", None)
    if callable(get_all) and len(get_all(name, [])) > 1:
        raise _InvalidResponse("ambiguous_response_headers")
    value = headers.get(name, default)
    if value is not None and type(value) is not str:
        raise _InvalidResponse("invalid_response_headers")
    return value


def _json_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate JSON key")
        result[name] = value
    return result


def _json_constant(value: str) -> None:
    raise ValueError("nonfinite JSON constant")


def _json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite JSON number")
    return number


def _reflects_key(payload: object, key: str) -> bool:
    # Include object keys and escaped JSON strings, without canonical reencoding.
    pending = [payload]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and key in item:
            return True
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _seconds(value: object) -> float:
    if type(value) not in (int, float) or not 0 < value <= _MAX_SECONDS:
        raise ValueError("analytics time budget must be finite, positive and at most 30 seconds")
    return float(value)


class AnalyticsTransport:
    """GET JSON with one total monotonic budget, including retries and body reads.

    ``clock`` returns (aware wall datetime, monotonic seconds). ``received_at`` is
    completion time, when the entire JSON is available, not the metric event time.
    Errors have no body/payload; even HTTP error bodies are discarded without reads.
    Statuses: ok, auth_required, rate_limited, timeout, unavailable, invalid.
    No status asserts subscription access or valid domain data beyond this response.
    """

    def __init__(
        self,
        *,
        opener: Opener | None = None,
        clock: Clock | None = None,
        sleep: Callable[[float], None] = time.sleep,
        timeout_seconds: float = 10.0,
        total_deadline_seconds: float = 30.0,
        max_response_bytes: int = _MAX_BYTES,
        max_retries: int = 2,
    ) -> None:
        self._timeout = _seconds(timeout_seconds)
        self._total = _seconds(total_deadline_seconds)
        if type(max_response_bytes) is not int or not 1 <= max_response_bytes <= _MAX_BYTES:
            raise ValueError("analytics byte cap must be between 1 and 2097152")
        if type(max_retries) is not int or not 0 <= max_retries <= 2:
            raise ValueError("analytics retries must be between 0 and 2")
        if not callable(sleep) or (opener is not None and not callable(opener)) or (
            clock is not None and not callable(clock)
        ):
            raise ValueError("analytics I/O dependencies must be callable")
        self._opener = opener if opener is not None else _default_opener()
        self._clock = clock if clock is not None else _now
        self._sleep = sleep
        self._max_bytes = max_response_bytes
        self._retries = max_retries

    def _time(self) -> tuple[datetime, float]:
        try:
            wall, mono = self._clock()
        except Exception:
            raise ValueError("analytics clock failed") from None
        if not isinstance(wall, datetime) or wall.tzinfo is None or wall.utcoffset() is None:
            raise ValueError("analytics clock must return an aware datetime")
        if type(mono) not in (int, float) or not math.isfinite(mono):
            raise ValueError("analytics clock must return finite monotonic seconds")
        return wall.astimezone(timezone.utc), float(mono)

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - self._time()[1]
        if remaining <= 0:
            raise TimeoutError("analytics deadline exceeded")
        return min(self._timeout, remaining)

    def _result(self, status: str, reason: str, http_status: int | None = None,
                retry_after: float | None = None, payload: object = None,
                raw: bytes = b"") -> AnalyticsResponse:
        return AnalyticsResponse(status, payload, self._time()[0], reason, http_status,
                                 retry_after, raw)

    def _read(self, response: Any, deadline: float) -> bytes:
        encoding = _header(response.headers, "Content-Encoding", "identity").strip().lower()
        if encoding != "identity":
            raise _InvalidResponse("unsupported_encoding")
        length = _header(response.headers, "Content-Length")
        transfer = _header(response.headers, "Transfer-Encoding", "").strip().lower()
        if transfer and (transfer != "chunked" or length is not None):
            raise _InvalidResponse("unsupported_transfer_encoding")
        if length is not None:
            if not re.fullmatch(r"[0-9]{1,20}", length.strip()):
                raise _InvalidResponse("invalid_content_length")
            length = int(length)
            if length > self._max_bytes:
                raise _InvalidResponse("response_too_large")
        read1 = getattr(response, "read1", None)
        if not callable(read1):
            raise _InvalidResponse("unbounded_response_reader")
        # Reduce the socket timeout before each raw read, including EOF. Chunk
        # metadata needs its own bounded reader because read1 alone is insufficient.
        sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
        settimeout = getattr(sock, "settimeout", None) or getattr(response, "settimeout", None)
        if isinstance(response, http.client.HTTPResponse) and response.chunked and not isinstance(
            response.fp, _DeadlineReader
        ):
            if not callable(settimeout):
                raise _InvalidResponse("unbounded_response_reader")
            response.fp = _DeadlineReader(response.fp, lambda: self._remaining(deadline), settimeout)
        body = bytearray()
        while True:
            if length is not None and len(body) == length:
                break
            remaining = self._remaining(deadline)
            if settimeout is not None:
                settimeout(remaining)
            amount = min(_CHUNK_BYTES, self._max_bytes + 1 - len(body))
            chunk = read1(amount)
            self._remaining(deadline)
            if type(chunk) is not bytes:
                raise _InvalidResponse("invalid_response_body")
            if len(chunk) > amount or len(body) + len(chunk) > self._max_bytes:
                raise _InvalidResponse("response_too_large")
            if not chunk:
                break
            body.extend(chunk)
        if length is not None and len(body) != length:
            raise _InvalidResponse("content_length_mismatch")
        return bytes(body)

    def _retry_after(self, response: Any) -> float | None:
        value = _header(response.headers, "Retry-After")
        if value is None:
            return None
        if type(value) is not str or len(value) > 128:
            raise _InvalidResponse("invalid_retry_after")
        value = value.strip()
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
            return min(float(value), _MAX_RETRY_AFTER)
        try:
            timestamp = parsedate_to_datetime(value)
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError("naive retry date")
            return min(max(0.0, (timestamp - self._time()[0]).total_seconds()), _MAX_RETRY_AFTER)
        except (ValueError, TypeError, OverflowError):
            raise _InvalidResponse("invalid_retry_after") from None

    def get(self, request: AnalyticsRequest) -> AnalyticsResponse:
        if type(request) is not AnalyticsRequest:
            raise TypeError("transport requires an AnalyticsRequest")
        # Revalidate the wire boundary even if a frozen object was forcibly changed.
        request = AnalyticsRequest(request.provider, request.path, request.params, request.api_key)
        if not request.api_key:
            return self._result("auth_required", "missing_api_key")
        url = "https://" + _HOSTS[request.provider] + request.path
        query = urlencode(sorted(request.params.items()))
        if query:
            url += "?" + query
        deadline = self._time()[1] + self._total
        for attempt in range(self._retries + 1):
            response = None
            http_status = None
            retry_after = None
            try:
                wire = urllib.request.Request(url, method="GET", headers={
                    "Accept": "application/json", "Accept-Encoding": "identity",
                })
                header = {"coinglass": "CG-API-KEY", "glassnode": "X-Api-Key",
                          "cryptoquant": "Authorization"}[request.provider]
                credential = ("Bearer " if request.provider == "cryptoquant" else "") + request.api_key
                wire.add_unredirected_header(header, credential)
                try:
                    response = self._opener(wire, timeout=self._remaining(deadline))
                except urllib.error.HTTPError as error:
                    response = error
                self._remaining(deadline)
                if response.geturl() != url:
                    return self._result("invalid", "response_url_mismatch")
                http_status = response.status
                if type(http_status) is not int or not 100 <= http_status <= 599:
                    return self._result("invalid", "invalid_http_status")
                if 300 <= http_status < 400:
                    return self._result("invalid", "redirect_blocked", http_status)
                if http_status in (401, 403):
                    reason = "unauthorized" if http_status == 401 else "forbidden"
                    return self._result("auth_required", reason, http_status)
                if http_status == 429:
                    try:
                        retry_after = self._retry_after(response)
                    except _InvalidResponse:
                        return self._result("rate_limited", "invalid_retry_after", 429)
                    status, reason = "rate_limited", "retry_exhausted"
                elif 500 <= http_status <= 599:
                    status, reason = "unavailable", "server_error"
                elif not 200 <= http_status < 300:
                    return self._result("unavailable", "http_error", http_status)
                else:
                    raw = self._read(response, deadline)
                    if request.api_key.encode("ascii") in raw:
                        return self._result("invalid", "credential_reflection", http_status)
                    try:
                        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object,
                                             parse_constant=_json_constant, parse_float=_json_float)
                    except (ValueError, UnicodeError, RecursionError):
                        return self._result("invalid", "invalid_json", http_status)
                    if _reflects_key(payload, request.api_key):
                        return self._result("invalid", "credential_reflection", http_status)
                    self._remaining(deadline)
                    return self._result("ok", "ok", http_status, payload=payload, raw=raw)
            except _InvalidResponse as error:
                reason = str(error)
                return self._result("invalid", reason if reason in _INVALID_REASONS
                                    else "invalid_response", http_status)
            except TimeoutError:
                status, reason = "timeout", "deadline_or_socket_timeout"
            except urllib.error.URLError as error:
                status, reason = (("timeout", "deadline_or_socket_timeout")
                                  if isinstance(error.reason, TimeoutError)
                                  else ("unavailable", "network_error"))
            except Exception:
                # Raw exceptions can embed headers, URLs and reflected vendor bodies.
                status, reason = "unavailable", "network_error"
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass  # No connection is reused; never expose close exceptions.
            if attempt == self._retries:
                return self._result(status, reason, http_status, retry_after)
            delay = retry_after if retry_after is not None else 0.25 * (2**attempt)
            remaining = deadline - self._time()[1]
            if delay >= remaining:
                if status == "rate_limited":
                    return self._result(status, "retry_after_exceeds_budget", http_status, retry_after)
                return self._result("timeout", "deadline_exceeded", http_status)
            # Wait against a monotonic target as injected/interruptible sleep may
            # return early. Never send the next request before the vendor's delay.
            wake = self._time()[1] + delay
            try:
                while (left := wake - self._time()[1]) > 0:
                    before = self._time()[1]
                    self._sleep(left)
                    if self._time()[1] <= before:
                        return self._result(status, "retry_wait_interrupted", http_status, retry_after)
                self._remaining(deadline)
            except Exception:
                return self._result(status, "retry_wait_interrupted", http_status, retry_after)
        raise AssertionError("unreachable analytics retry loop")


__all__ = ["AnalyticsRequest", "AnalyticsResponse", "AnalyticsTransport"]
