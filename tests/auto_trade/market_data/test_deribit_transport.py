"""Deribit key-less transport: allowlist guard, credential refusal, verbatim status, no redirect."""

from __future__ import annotations

import urllib.error
import urllib.request
from datetime import datetime, timezone

import pytest

from auto_trade.market_data.sources.base import TransportNetworkError
from auto_trade.market_data.sources.deribit_transport import (
    DeribitPublicRestTransport,
    DeribitRestRequest,
)
from auto_trade.storage.deribit_endpoints import BOOK_SUMMARY_PATH, INDEX_PRICE_PATH


NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


class _Body:
    """Minimal file-like body an ``HTTPError`` can be constructed around."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        return None


class _FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body
        self.headers = {"Content-Type": "application/json"}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


def _transport(opener):
    return DeribitPublicRestTransport(opener=opener, clock=lambda: (NOW, 1.0))


def test_allowlisted_get_builds_a_pinned_https_url_with_sorted_query() -> None:
    seen = {}

    def opener(request: urllib.request.Request, timeout: float):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["headers"] = dict(request.header_items())
        return _FakeResponse(200, b'{"result":{"index_price":1.0}}')

    response = _transport(opener).fetch(
        DeribitRestRequest(INDEX_PRICE_PATH, {"index_name": "btc_usd"})
    )
    assert response.status_code == 200
    assert seen["method"] == "GET"
    assert seen["url"] == (
        "https://www.deribit.com/api/v2/public/get_index_price?index_name=btc_usd"
    )
    # No credential-bearing header is ever attached — only a neutral user agent.
    assert {name.lower() for name in seen["headers"]} == {"User-agent".lower()}


@pytest.mark.parametrize(
    "path", ["/api/v2/private/buy", "/api/v2/private/get_positions", "/fapi/v1/order", "/"]
)
def test_non_allowlisted_path_never_reaches_the_wire(path: str) -> None:
    def opener(request, timeout):  # pragma: no cover - must not be called
        raise AssertionError("guard let a non-allowlisted path through")

    with pytest.raises(ValueError, match="non-allowlisted path"):
        _transport(opener).fetch(DeribitRestRequest(path))


@pytest.mark.parametrize(
    "params",
    [
        {"api_key": "x"},
        {"apiKey": "x"},
        {"signature": "deadbeef"},
        {"X-MBX-APIKEY": "x"},
        {"authorization": "Bearer x"},
        {"currency": "BTC", "secret": "x"},
    ],
)
def test_credential_like_parameters_are_refused(params) -> None:
    def opener(request, timeout):  # pragma: no cover - must not be called
        raise AssertionError("guard let a credential parameter through")

    with pytest.raises(ValueError, match="credential/signing parameters are forbidden"):
        _transport(opener).fetch(DeribitRestRequest(BOOK_SUMMARY_PATH, params))


def test_only_a_deribit_request_type_is_executed() -> None:
    def opener(request, timeout):  # pragma: no cover - must not be called
        raise AssertionError("guard let a foreign request type through")

    with pytest.raises(TypeError):
        _transport(opener).fetch(object())  # type: ignore[arg-type]


def test_http_error_status_is_returned_verbatim_for_the_producer_to_grade() -> None:
    def opener(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 429, "Too Many Requests", {"Retry-After": "5"}, _Body(b"{}")
        )

    response = _transport(opener).fetch(DeribitRestRequest(INDEX_PRICE_PATH))
    assert response.status_code == 429


def test_a_dead_wire_raises_instead_of_masquerading_as_data() -> None:
    def opener(request, timeout):
        raise urllib.error.URLError("dns failure")

    with pytest.raises(TransportNetworkError):
        _transport(opener).fetch(DeribitRestRequest(INDEX_PRICE_PATH))


def test_a_redirect_is_returned_verbatim_and_never_followed_off_host() -> None:
    def opener(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 302, "Found", {"Location": "https://evil.example/x"}, _Body(b"")
        )

    response = _transport(opener).fetch(DeribitRestRequest(INDEX_PRICE_PATH))
    assert response.status_code == 302


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("nan")])
def test_invalid_timeout_is_refused_at_construction(timeout: float) -> None:
    with pytest.raises(ValueError):
        DeribitPublicRestTransport(timeout_seconds=timeout)


@pytest.mark.parametrize(
    "params",
    [
        {"client_id": "x"},
        {"client_secret": "x"},
        {"access_token": "x"},
        {"refresh_token": "x"},
        {"nonce": "1"},
        {"grant_type": "client_credentials"},
        {"scope": "trade:read_write"},
        {"currency": "BTC", "Client-Id": "x"},  # normalization: hyphen/case folded
    ],
)
def test_deribit_oauth_parameters_are_refused(params) -> None:
    """The imported Binance set does not name these — this venue authenticates with OAuth tokens."""

    def opener(request, timeout):  # pragma: no cover - must not be called
        raise AssertionError("guard let a Deribit credential parameter through")

    with pytest.raises(ValueError, match="credential/signing parameters are forbidden"):
        _transport(opener).fetch(DeribitRestRequest(BOOK_SUMMARY_PATH, params))


def test_the_refusal_set_is_a_strict_superset_of_the_shared_ssot() -> None:
    """Additive at the edge: the shared SSOT is imported, so a future addition there propagates."""
    from auto_trade.storage.market_data import _FORBIDDEN_PARAMETER_KEYS
    from auto_trade.market_data.sources.deribit_transport import (
        _DERIBIT_CREDENTIAL_KEYS,
        _FORBIDDEN_KEYS,
    )

    assert _FORBIDDEN_PARAMETER_KEYS <= _FORBIDDEN_KEYS
    assert _DERIBIT_CREDENTIAL_KEYS <= _FORBIDDEN_KEYS
    assert _FORBIDDEN_KEYS > frozenset(_FORBIDDEN_PARAMETER_KEYS)


def test_the_request_type_has_no_header_surface_to_smuggle_through() -> None:
    """Stronger than screening header names: a caller header is unrepresentable."""
    request = DeribitRestRequest(BOOK_SUMMARY_PATH, {"currency": "BTC"})
    assert not hasattr(request, "headers")
    assert {field for field in request.__dataclass_fields__} == {"path", "params"}


def test_a_credential_minting_path_never_reaches_the_wire() -> None:
    def opener(request, timeout):  # pragma: no cover - must not be called
        raise AssertionError("guard let public/auth through")

    for path in ("/api/v2/public/auth", "/api/v2/public/exchange_token"):
        with pytest.raises(ValueError, match="non-allowlisted path"):
            _transport(opener).fetch(DeribitRestRequest(path))


def test_transport_module_declares_no_credential_provider_or_signing_surface() -> None:
    """No key can be attached because no key-attaching machinery exists in the module."""
    from pathlib import Path

    import auto_trade.market_data.sources.deribit_transport as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    lowered = source.lower()
    for forbidden in ("hmac", "hashlib", "sign(", "signature=", "credential_provider", "os.getenv"):
        assert forbidden not in lowered, forbidden
