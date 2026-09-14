"""Macro transport safety contracts (O6 Stage 1) — key handling + host/path guards."""

from __future__ import annotations

import urllib.error
from datetime import datetime, timezone

import pytest

from auto_trade.market_data.sources.base import TransportNetworkError
from auto_trade.market_data.sources.macro_transport import (
    MacroRestRequest,
    MacroRestTransport,
    redact_url,
)


class _FakeResp:
    def __init__(self, status: int, body: bytes, headers=()) -> None:
        self.status = status
        self._body = body
        self.headers = dict(headers)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def _clock():
    return datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc), 100.0


def _creds(_host_key: str):
    return "SECRET123"


def _capture_opener(captured: list, *, status=200, body=b"{}"):
    def _open(request, timeout):
        captured.append(request.full_url)
        return _FakeResp(status, body)

    return _open


def test_injects_key_into_wire_url_but_redacts_in_logs() -> None:
    captured: list = []
    transport = MacroRestTransport(_creds, opener=_capture_opener(captured), clock=_clock)
    resp = transport.fetch(MacroRestRequest("finnhub", "/api/v1/quote", {"symbol": "SPY"}))
    assert resp.status_code == 200
    # The secret DOES travel on the wire (Finnhub requires it) ...
    (url,) = captured
    assert "token=SECRET123" in url
    assert "symbol=SPY" in url
    assert url.startswith("https://finnhub.io/api/v1/quote?")
    # ... but redaction masks it for any log/error string.
    assert "SECRET123" not in redact_url(url)
    assert "token=***" in redact_url(url)


def test_fred_uses_api_key_param_and_correct_host() -> None:
    captured: list = []
    transport = MacroRestTransport(_creds, opener=_capture_opener(captured), clock=_clock)
    transport.fetch(MacroRestRequest("fred", "/fred/series/observations", {"series_id": "DGS10"}))
    (url,) = captured
    assert url.startswith("https://api.stlouisfed.org/fred/series/observations?")
    assert "api_key=SECRET123" in url
    assert "SECRET123" not in redact_url(url)


def test_rejects_unknown_host_key() -> None:
    transport = MacroRestTransport(_creds, opener=_capture_opener([]), clock=_clock)
    with pytest.raises(ValueError):
        transport.fetch(MacroRestRequest("binance", "/fapi/v1/order", {}))


def test_rejects_non_allowlisted_path() -> None:
    transport = MacroRestTransport(_creds, opener=_capture_opener([]), clock=_clock)
    with pytest.raises(ValueError):
        transport.fetch(MacroRestRequest("finnhub", "/api/v1/order", {}))


def test_rejects_caller_supplied_credential_param() -> None:
    # A caller may not smuggle/override the key.
    transport = MacroRestTransport(_creds, opener=_capture_opener([]), clock=_clock)
    with pytest.raises(ValueError):
        transport.fetch(MacroRestRequest("finnhub", "/api/v1/quote", {"token": "evil"}))
    with pytest.raises(ValueError):
        transport.fetch(MacroRestRequest("fred", "/fred/series/observations", {"api_key": "evil"}))


def test_missing_key_raises_secret_free_network_error_not_keyless_wire_hit() -> None:
    captured: list = []
    transport = MacroRestTransport(lambda _h: None, opener=_capture_opener(captured), clock=_clock)
    with pytest.raises(TransportNetworkError):
        transport.fetch(MacroRestRequest("finnhub", "/api/v1/quote", {"symbol": "SPY"}))
    assert captured == []  # never hit the wire keyless


def test_network_failure_redacts_url() -> None:
    def _boom(request, timeout):
        raise urllib.error.URLError("dns fail")

    transport = MacroRestTransport(_creds, opener=_boom, clock=_clock)
    with pytest.raises(TransportNetworkError) as exc_info:
        transport.fetch(MacroRestRequest("finnhub", "/api/v1/quote", {"symbol": "SPY"}))
    assert "SECRET123" not in str(exc_info.value)
    assert "token=***" in str(exc_info.value)


def test_http_error_returned_verbatim_not_raised() -> None:
    def _http_403(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, _Body(b'{"error":"no"}'))

    transport = MacroRestTransport(_creds, opener=_http_403, clock=_clock)
    resp = transport.fetch(MacroRestRequest("finnhub", "/api/v1/quote", {"symbol": "SPY"}))
    assert resp.status_code == 403  # producer grades it, not a transport crash


class _Body:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self):
        return self._body

    def close(self):
        return None


def test_redact_url_masks_all_credential_params() -> None:
    assert redact_url("https://x/y?token=abc&symbol=SPY") == "https://x/y?token=***&symbol=SPY"
    assert redact_url("https://x/y?api_key=abc123") == "https://x/y?api_key=***"
    assert redact_url("https://x/y?symbol=SPY") == "https://x/y?symbol=SPY"


def test_rejects_non_request_type() -> None:
    transport = MacroRestTransport(_creds, opener=_capture_opener([]), clock=_clock)
    with pytest.raises(TypeError):
        transport.fetch("not a request")  # type: ignore[arg-type]
