"""stdlib-only public REST transport (I-1a) + pure cooldown-retry judgment part.

No network is ever touched: the concrete transport takes an injected ``opener``
(the seam that is ``urllib.request.urlopen`` in production) so recorded HTTP
fixtures and live traffic exercise the exact same parse/clock path. The transport
only executes an allowlisted :class:`PublicRestRequest` (built by the credential-
free SSOT builder), captures the wall + monotonic receive clocks, returns the HTTP
status verbatim (grading is the producer's job), and raises an explicit
:class:`TransportNetworkError` on a non-HTTP network failure instead of swallowing.
"""

from __future__ import annotations

import email.message
import io
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import pytest

from auto_trade.storage.market_data import (
    PublicMarketDataRequestBuilder,
    PublicRestRequest,
)
from auto_trade.market_data.sources.base import (
    CooldownRequired,
    CooldownRetryPlan,
    CooldownRetryPolicy,
    TransportNetworkError,
    TransportResponse,
)
from auto_trade.market_data.sources.binance_rest import (
    PREMIUM_INDEX_PATH,
    BinancePublicRestSource,
)
from auto_trade.market_data.sources.urllib_transport import (
    DEFAULT_USER_AGENT,
    UrllibPublicRestTransport,
    _NoFollowRedirectHandler,
)


BUILDER = PublicMarketDataRequestBuilder.binance_usdm()


class _FakeHTTPResponse:
    """Context-managed stand-in for http.client.HTTPResponse."""

    def __init__(self, status: int, body: bytes, headers) -> None:
        self.status = status
        self._body = body
        message = email.message.Message()
        for name, value in headers:
            message[name] = value
        self.headers = message

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *_exc) -> bool:
        return False


class RecordingOpener:
    """Injected fake url-opener: records the urllib.Request, returns/raises.

    ``result`` may be a single value/exception (repeated every call) or a list
    of per-call outcomes (consumed in order — used for network-retry tests).
    """

    def __init__(self, result) -> None:
        self._queue = list(result) if isinstance(result, list) else None
        self._result = result if self._queue is None else None
        self.calls = []

    def __call__(self, request: urllib.request.Request, timeout: float):
        self.calls.append((request, timeout))
        if self._queue is not None:
            if not self._queue:
                raise AssertionError("RecordingOpener queue exhausted")
            outcome = self._queue.pop(0)
        else:
            outcome = self._result
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _http_error(code: int, body: bytes = b"", headers=()) -> urllib.error.HTTPError:
    message = email.message.Message()
    for name, value in headers:
        message[name] = value
    return urllib.error.HTTPError(
        url="https://fapi.binance.com/fapi/v1/premiumIndex",
        code=code,
        msg="err",
        hdrs=message,
        fp=io.BytesIO(body),
    )


def _premium_request() -> PublicRestRequest:
    return BUILDER.rest(PREMIUM_INDEX_PATH, {"symbol": "BTCUSDT"})


# ---------------------------------------------------------------------------
# happy path: verbatim status, body, headers + dual receive clocks
# ---------------------------------------------------------------------------


def test_fetch_returns_transport_response_with_dual_clocks() -> None:
    opener = RecordingOpener(
        _FakeHTTPResponse(200, b'{"markPrice":"1"}', (("X-Test", "ok"),))
    )
    transport = UrllibPublicRestTransport(opener=opener)

    before = time.monotonic()
    response = transport.fetch(_premium_request())
    after = time.monotonic()

    assert isinstance(response, TransportResponse)
    assert response.status_code == 200
    assert response.body == '{"markPrice":"1"}'
    assert ("X-Test", "ok") in response.headers
    assert response.received_time.tzinfo is not None
    assert response.received_time.utcoffset() is not None
    assert before <= response.received_monotonic <= after


def test_fetch_issues_a_get_with_user_agent_and_exact_url() -> None:
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener)
    request = _premium_request()

    transport.fetch(request)

    (sent, timeout), = opener.calls
    assert sent.get_method() == "GET"
    assert sent.full_url == request.url
    assert sent.get_header("User-agent") == DEFAULT_USER_AGENT
    assert timeout == pytest.approx(UrllibPublicRestTransport().timeout_seconds)


def test_request_headers_are_preserved_and_defaulted() -> None:
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener, user_agent="custom-agent/2.0")

    transport.fetch(_premium_request())

    (sent, _), = opener.calls
    assert sent.get_header("User-agent") == "custom-agent/2.0"


# ---------------------------------------------------------------------------
# failures: status returned verbatim (no swallow); network raises explicitly
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", (429, 418, 500, 400))
def test_http_error_status_is_returned_verbatim_not_swallowed(status) -> None:
    opener = RecordingOpener(_http_error(status, b"rate limited", (("Retry-After", "5"),)))
    transport = UrllibPublicRestTransport(opener=opener)

    response = transport.fetch(_premium_request())

    assert response.status_code == status
    assert response.body == "rate limited"
    assert ("Retry-After", "5") in response.headers
    assert response.received_time.tzinfo is not None


def test_http_error_response_drives_producer_cooldown_end_to_end() -> None:
    # The transport hands the 429 to the producer verbatim, so the shared cooldown
    # event is raised through the real transport+producer stack (no RecordingTransport).
    opener = RecordingOpener(_http_error(429, b"", (("Retry-After", "9"),)))
    transport = UrllibPublicRestTransport(opener=opener)
    source = BinancePublicRestSource(transport=transport)

    with pytest.raises(CooldownRequired) as exc_info:
        source.premium_index_fields("BTCUSDT")

    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after_seconds == 9.0


@pytest.mark.parametrize(
    "network_error",
    (
        urllib.error.URLError("connection refused"),
        TimeoutError("timed out"),
        OSError("socket down"),
    ),
)
def test_network_failure_raises_explicit_transport_error(network_error) -> None:
    # Default network_attempts=2: both tries fail → TransportNetworkError.
    opener = RecordingOpener(network_error)
    transport = UrllibPublicRestTransport(opener=opener)

    with pytest.raises(TransportNetworkError) as exc_info:
        transport.fetch(_premium_request())

    assert exc_info.value.__cause__ is network_error
    assert len(opener.calls) == 2


def test_network_blip_is_retried_once_then_succeeds() -> None:
    """A single TLS/connect stall must not force a full-symbol re-fetch."""
    opener = RecordingOpener(
        [
            urllib.error.URLError("handshake timed out"),
            _FakeHTTPResponse(200, b'{"ok":true}', ()),
        ]
    )
    transport = UrllibPublicRestTransport(opener=opener)

    response = transport.fetch(_premium_request())

    assert response.status_code == 200
    assert response.body == '{"ok":true}'
    assert len(opener.calls) == 2


def test_http_429_is_not_retried_by_transport() -> None:
    """Rate-limit backoff belongs to CooldownRequired — transport must not re-GET 429."""
    opener = RecordingOpener(_http_error(429, b"", (("Retry-After", "5"),)))
    transport = UrllibPublicRestTransport(opener=opener)

    response = transport.fetch(_premium_request())

    assert response.status_code == 429
    assert len(opener.calls) == 1


def test_network_attempts_one_disables_retry() -> None:
    opener = RecordingOpener(urllib.error.URLError("down"))
    transport = UrllibPublicRestTransport(opener=opener, network_attempts=1)

    with pytest.raises(TransportNetworkError):
        transport.fetch(_premium_request())
    assert len(opener.calls) == 1


def test_end_to_end_producer_parses_real_transport_with_injected_opener() -> None:
    body = (
        b'{"symbol":"BTCUSDT","markPrice":"63990.45292029",'
        b'"lastFundingRate":"-0.00000556","time":1784319146000}'
    )
    opener = RecordingOpener(_FakeHTTPResponse(200, body, ()))
    transport = UrllibPublicRestTransport(opener=opener)
    source = BinancePublicRestSource(transport=transport)

    fields = source.premium_index_fields("BTCUSDT")

    assert fields["mark_price"].value == pytest.approx(63990.45292029)
    assert fields["funding_rate"].value == pytest.approx(-0.00000556)


# ---------------------------------------------------------------------------
# arbitrary-URL rejection guard (only allowlisted public GET requests)
# ---------------------------------------------------------------------------


def test_non_public_rest_request_is_rejected_before_any_io() -> None:
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener)

    with pytest.raises(TypeError):
        transport.fetch("https://fapi.binance.com/fapi/v1/premiumIndex")  # type: ignore[arg-type]
    assert opener.calls == []


def test_non_get_method_is_rejected() -> None:
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener)
    posted = PublicRestRequest(method="POST", url=_premium_request().url)

    with pytest.raises(ValueError):
        transport.fetch(posted)
    assert opener.calls == []


@pytest.mark.parametrize(
    "bad_url",
    (
        "http://fapi.binance.com/fapi/v1/premiumIndex",  # not https
        "https://fapi.binance.com.evil.com/fapi/v1/premiumIndex",  # suffix attack
        "https://demo-fapi.binance.com/fapi/v1/order",  # effect/order host
        "https://example.com/anything",
    ),
)
def test_off_host_or_non_https_url_is_rejected(bad_url) -> None:
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener)
    request = PublicRestRequest(method="GET", url=bad_url)

    with pytest.raises(ValueError):
        transport.fetch(request)
    assert opener.calls == []


# ---------------------------------------------------------------------------
# redirect refusal: a 3xx is returned verbatim, never followed off-host
# ---------------------------------------------------------------------------


def test_redirect_status_is_returned_verbatim_not_followed() -> None:
    # A 3xx must never be transparently followed off the pinned host. The no-redirect
    # opener surfaces it as an HTTPError; the transport returns the 3xx verbatim
    # (status + body + headers) exactly like a 4xx/5xx, and the opener is hit once.
    opener = RecordingOpener(
        _http_error(302, b"moved", (("Location", "https://evil.example.com/steal"),))
    )
    transport = UrllibPublicRestTransport(opener=opener)

    response = transport.fetch(_premium_request())

    assert response.status_code == 302
    assert response.body == "moved"
    assert ("Location", "https://evil.example.com/steal") in response.headers
    assert len(opener.calls) == 1  # not re-issued against the Location target


def test_default_opener_neutralizes_redirect_following() -> None:
    # redirect_request returning None makes urllib surface the 3xx as a terminal
    # HTTPError instead of transparently following it off the allowlisted host.
    handler = _NoFollowRedirectHandler()
    message = email.message.Message()
    message["Location"] = "https://evil.example.com/x"

    assert (
        handler.redirect_request(
            None, None, 302, "Found", message, "https://evil.example.com/x"
        )
        is None
    )


# ---------------------------------------------------------------------------
# defence-in-depth guard: path allowlist + credential-header refusal
# ---------------------------------------------------------------------------


def test_hand_built_order_path_on_same_host_is_rejected() -> None:
    # A PublicRestRequest built by hand (bypassing the allowlist builder) that points
    # at an order path on the *same* public host must still be refused before any I/O.
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener)
    order = PublicRestRequest(
        method="GET", url="https://fapi.binance.com/fapi/v1/order?symbol=BTCUSDT"
    )

    with pytest.raises(ValueError):
        transport.fetch(order)
    assert opener.calls == []


@pytest.mark.parametrize(
    "credential_header",
    (
        ("X-MBX-APIKEY", "leaked-key"),
        ("Authorization", "Bearer secret"),
        ("Cookie", "session=abc"),
    ),
)
def test_credential_like_header_is_rejected_before_any_io(credential_header) -> None:
    opener = RecordingOpener(_FakeHTTPResponse(200, b"{}", ()))
    transport = UrllibPublicRestTransport(opener=opener)
    request = PublicRestRequest(
        method="GET", url=_premium_request().url, headers=(credential_header,)
    )

    with pytest.raises(ValueError):
        transport.fetch(request)
    assert opener.calls == []


def test_constructor_rejects_non_positive_timeout() -> None:
    with pytest.raises(ValueError):
        UrllibPublicRestTransport(timeout_seconds=0)
    with pytest.raises(ValueError):
        UrllibPublicRestTransport(timeout_seconds=float("inf"))


def test_transport_has_no_signing_or_order_surface() -> None:
    transport = UrllibPublicRestTransport()
    for forbidden in ("sign", "signature", "api_key", "order", "account", "post"):
        assert not hasattr(transport, forbidden)


# ---------------------------------------------------------------------------
# pure cooldown-retry judgment part (no sleep, no loop — I-2 owns the loop)
# ---------------------------------------------------------------------------


def _cooldown(retry_after) -> CooldownRequired:
    return CooldownRequired(
        status_code=429,
        retry_after_seconds=retry_after,
        path=PREMIUM_INDEX_PATH,
        received_time=datetime(2026, 7, 18, tzinfo=timezone.utc),
    )


def test_retry_after_is_honoured_when_present() -> None:
    policy = CooldownRetryPolicy(base_seconds=2.0, cap_seconds=60.0, max_attempts=4)

    plan = policy.plan(_cooldown(7.0), attempt=1)

    assert isinstance(plan, CooldownRetryPlan)
    assert plan.wait_seconds == 7.0
    assert plan.should_retry is True
    assert plan.attempt == 1


def test_retry_after_is_capped_against_a_hostile_header() -> None:
    # A broken/malicious Retry-After (99999s) must be clamped to cap_seconds so the
    # poller cannot be frozen for hours; residual server wait is re-cooled on retry.
    policy = CooldownRetryPolicy(base_seconds=2.0, cap_seconds=60.0, max_attempts=4)

    plan = policy.plan(_cooldown(99999.0), attempt=1)

    assert plan.wait_seconds == 60.0
    assert plan.should_retry is True


def test_exponential_backoff_when_no_retry_after_header() -> None:
    policy = CooldownRetryPolicy(base_seconds=2.0, cap_seconds=60.0, max_attempts=6)

    waits = [policy.plan(_cooldown(None), attempt=n).wait_seconds for n in (1, 2, 3, 4)]

    assert waits == [2.0, 4.0, 8.0, 16.0]


def test_backoff_is_capped() -> None:
    policy = CooldownRetryPolicy(base_seconds=2.0, cap_seconds=10.0, max_attempts=99)

    assert policy.plan(_cooldown(None), attempt=8).wait_seconds == 10.0


def test_should_retry_stops_at_max_attempts() -> None:
    policy = CooldownRetryPolicy(base_seconds=2.0, cap_seconds=60.0, max_attempts=3)

    assert policy.plan(_cooldown(1.0), attempt=2).should_retry is True
    assert policy.plan(_cooldown(1.0), attempt=3).should_retry is False


def test_plan_rejects_non_positive_attempt() -> None:
    policy = CooldownRetryPolicy()
    with pytest.raises(ValueError):
        policy.plan(_cooldown(1.0), attempt=0)


@pytest.mark.parametrize(
    "kwargs",
    (
        {"base_seconds": 0.0},
        {"base_seconds": float("nan")},
        {"cap_seconds": 1.0, "base_seconds": 2.0},  # cap < base
        {"max_attempts": 0},
    ),
)
def test_policy_rejects_invalid_configuration(kwargs) -> None:
    with pytest.raises(ValueError):
        CooldownRetryPolicy(**kwargs)


def test_plan_is_pure_no_wall_clock_dependency() -> None:
    # Same inputs -> identical plan (no hidden time.monotonic/sleep inside).
    policy = CooldownRetryPolicy()
    first = policy.plan(_cooldown(None), attempt=2)
    second = policy.plan(_cooldown(None), attempt=2)
    assert first == second
