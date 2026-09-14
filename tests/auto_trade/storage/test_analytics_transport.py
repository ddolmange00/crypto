"""Offline wire fixtures only: no sockets, environment edits, files or databases."""

from __future__ import annotations

import dataclasses
import email.message
import http.client
import io
import json
import logging
import socket
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from auto_trade.storage.analytics_transport import AnalyticsRequest, AnalyticsResponse, AnalyticsTransport
from auto_trade.storage import analytics_transport as module


CG = "/api/futures/liquidation/heatmap/model1"
GN = "/v1/metrics/transactions/transfers_volume_exchanges_net"
ENTITY = "/v1/metrics/entities/min_1k_count"
CQ = "/v1/btc/exchange-flows/netflow"
SECRET = "fixture-only-credential-789"
START = datetime(2026, 9, 11, 10, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.elapsed = 0.0
        self.sleeps = []

    def __call__(self):
        return START + timedelta(seconds=self.elapsed), self.elapsed

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.elapsed += seconds


class Response:
    def __init__(self, body=b'{ "data": [1, 2.5] }\n', status=200, headers=(), *,
                 clock=None, chunk_size=None, read_seconds=0.0, url=None):
        self.body = body
        self.status = status
        self.headers = email.message.Message()
        for name, value in headers:
            self.headers[name] = value
        self.url = url
        self.clock = clock
        self.chunk_size = chunk_size
        self.read_seconds = read_seconds
        self.reads = []
        self.timeouts = []
        self.closed = False
        self.offset = 0

    def geturl(self):
        return self.url

    def settimeout(self, seconds):
        self.timeouts.append(seconds)

    def read1(self, size):
        assert size > 0
        assert not self.closed
        self.reads.append(size)
        if self.clock:
            if self.read_seconds >= self.timeouts[-1]:
                self.clock.elapsed += self.timeouts[-1]
                raise TimeoutError(SECRET)
            self.clock.elapsed += self.read_seconds
        size = min(size, self.chunk_size or size)
        result = self.body[self.offset:self.offset + size]
        self.offset += len(result)
        return result

    def read(self, *args):
        raise AssertionError("unbounded read must never be used")

    def close(self):
        self.closed = True


class Opener:
    def __init__(self, *outcomes, clock=None):
        self.outcomes = list(outcomes)
        self.calls = []
        self.clock = clock

    def __call__(self, request, timeout):
        self.calls.append((request, timeout, self.clock.elapsed if self.clock else None))
        if not self.outcomes:
            raise AssertionError("unexpected extra network attempt")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome.url is None:
            outcome.url = request.full_url
        return outcome


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("test attempted network access")
    monkeypatch.setattr(socket, "create_connection", fail)
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    monkeypatch.setattr(socket.socket, "connect", fail)
    monkeypatch.setattr(urllib.request, "urlopen", fail)


def request(provider="coinglass", path=CG, params=None, key=SECRET):
    return AnalyticsRequest(provider, path, {} if params is None else params, key)


def run(*outcomes, req=None, clock=None, **kwargs):
    clock = clock or Clock()
    opener = Opener(*outcomes, clock=clock)
    transport = AnalyticsTransport(opener=opener, clock=clock, sleep=clock.sleep, **kwargs)
    return transport.get(req or request()), opener, clock


@pytest.mark.parametrize("provider,path,params,host,header,value", [
    ("coinglass", CG, {"exchange": "Binance", "symbol": "BTCUSDT", "range": "24h"},
     "open-api-v4.coinglass.com", "cg-api-key", SECRET),
    ("glassnode", GN, {"a": "BTC", "s": 100, "u": 200, "i": "24h", "f": "JSON",
                       "c": "native", "e": "all", "timestamp_format": "unix"},
     "api.glassnode.com", "x-api-key", SECRET),
    ("cryptoquant", CQ, {"exchange": "all_exchange", "window": "day", "from": "2020-01-01",
                         "to": "2026-09-11", "limit": 10, "format": "json"},
     "api.cryptoquant.com", "authorization", "Bearer " + SECRET),
])
def test_provider_wire_and_raw_byte_contract(provider, path, params, host, header, value):
    wire_response = Response()
    result, opener, _ = run(wire_response, req=request(provider, path, params))
    assert result == AnalyticsResponse("ok", {"data": [1, 2.5]}, START, "ok", 200, None,
                                       wire_response.body)
    sent, timeout, _ = opener.calls[0]
    parts = urlsplit(sent.full_url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", host, path)
    assert parse_qs(parts.query) == {name: [str(value)] for name, value in params.items()}
    assert parts.username is None and parts.fragment == ""
    headers = {name.lower(): value for name, value in sent.header_items()}
    assert headers == {"accept": "application/json", "accept-encoding": "identity", header: value}
    assert sent.get_method() == "GET" and sent.data is None
    assert SECRET not in sent.full_url
    assert 0 < timeout <= 10
    assert wire_response.closed
    assert result.raw_payload != json.dumps(result.payload).encode()


@pytest.mark.parametrize("path,extras", [
    ("/v1/metrics/distribution/balance_exchanges", {"c": "native", "e": "all", "network": "mainnet"}),
    ("/v1/metrics/supply/current", {"c": "native"}),
    (GN, {"c": "native", "e": "all"}),
    (ENTITY, {}),
])
@pytest.mark.parametrize("suffix", ["", "_pit"])
def test_glassnode_exact_metrics_and_pit(path, extras, suffix):
    params = {"a": "BTC", "s": 100, "u": 200, "i": "24h", "f": "JSON",
              "timestamp_format": "unix", **extras}
    result, opener, _ = run(Response(), req=request("glassnode", path + suffix, params))
    assert result.status == "ok"
    assert parse_qs(urlsplit(opener.calls[0][0].full_url).query) == {
        name: [str(value)] for name, value in params.items()
    }


@pytest.mark.parametrize("path,name", [
    (GN, "network"),
    ("/v1/metrics/supply/current", "e"),
    ("/v1/metrics/supply/current", "network"),
])
@pytest.mark.parametrize("suffix", ["", "_pit"])
def test_glassnode_metric_specific_params_rejected_before_network(path, name, suffix):
    opener = Opener()
    transport = AnalyticsTransport(opener=opener)
    with pytest.raises(ValueError, match="parameter is not allowlisted"):
        transport.get(request("glassnode", path + suffix, {"a": "BTC", name: "all"}))
    assert not opener.calls


@pytest.mark.parametrize("path", [CQ, "/v1/btc/exchange-flows/reserve",
                                  "/v1/btc/flow-indicator/exchange-whale-ratio"])
def test_cryptoquant_exact_metrics(path):
    result, _, _ = run(Response(), req=request("cryptoquant", path))
    assert result.status == "ok"


def test_cryptoquant_btc_supply_exact_route_and_params():
    path = "/v1/btc/network-data/supply"
    params = {"window": "day", "from": "2020-01-01", "to": "2026-09-11", "limit": 10,
              "format": "json"}
    body = b'{"data":[{"supply_total":21000000,"supply_new":10}]}'
    result, _, _ = run(Response(body), req=request("cryptoquant", path, params))
    assert result.status == "ok" and result.raw_payload == body
    with pytest.raises(ValueError):
        request("cryptoquant", path, {"exchange": "all"})
    with pytest.raises(ValueError):
        request("cryptoquant", "/v1/erc20/network-data/supply")


@pytest.mark.parametrize("suffix", ["", "_pit"])
def test_entity_specific_param_boundary(suffix):
    allowed = {"a": "BTC", "s": 0, "u": 1, "i": "24h", "f": "JSON", "timestamp_format": "unix"}
    result, _, _ = run(Response(), req=request("glassnode", ENTITY + suffix, allowed))
    assert result.status == "ok"
    for name in ("c", "e", "network", "exchange", "api_key"):
        with pytest.raises(ValueError, match="parameter is not allowlisted"):
            request("glassnode", ENTITY + suffix, {name: "all"})


@pytest.mark.parametrize("provider", ["binance", "CoinGlass", "coinglass ",
    "https://open-api-v4.coinglass.com", "open-api-v4.coinglass.com.evil", SECRET, None, []])
def test_provider_host_override_rejected(provider):
    with pytest.raises(ValueError) as error:
        request(provider=provider)
    assert SECRET not in str(error.value)


@pytest.mark.parametrize("path", ["/api/order", "/api/accounts", "/fapi/v1/order", "/fapi/v1/depth",
    "/api/futures/liquidation/heatmap/model2", CG + "/", CG + "?api_key=" + SECRET,
    CG + "#fragment", CG + "/../order", "/%61pi/futures/liquidation/heatmap/model1",
    "//evil.invalid" + CG, "https://user:" + SECRET + "@open-api-v4.coinglass.com" + CG,
    "https://open-api-v4.coinglass.com.evil" + CG, CG + "\r\nCookie: " + SECRET, None])
def test_arbitrary_path_url_query_and_credentials_rejected(path):
    with pytest.raises(ValueError) as error:
        request(path=path)
    assert SECRET not in str(error.value)


@pytest.mark.parametrize("provider,path", [("coinglass", CG), ("glassnode", GN), ("cryptoquant", CQ)])
@pytest.mark.parametrize("name", ["api_key", "apikey", "key", "signature", "Authorization",
                                     "Cookie", "url", "host", "path", "headers"])
def test_query_auth_and_arbitrary_fields_rejected(provider, path, name):
    with pytest.raises(ValueError) as error:
        request(provider, path, {name: SECRET})
    assert SECRET not in str(error.value)


@pytest.mark.parametrize("value", [True, 1.0, None, [], {}, "BTC&api_key=" + SECRET,
    "BTC%26signature%3Dx", "https://user:pass@host", "BTC\r\nCookie:x", "", "x" * 513, 10**21])
def test_param_type_size_and_query_injection_rejected(value):
    with pytest.raises(ValueError):
        request(params={"symbol": value})


def test_family_params_cannot_cross_provider_boundary():
    for provider, path, key in [("coinglass", CG, "a"), ("glassnode", GN, "symbol"),
                                ("cryptoquant", CQ, "range")]:
        with pytest.raises(ValueError):
            request(provider, path, {key: "BTC"})
    with pytest.raises(ValueError):
        request("cryptoquant", "/v1/btc/supply/total")


def test_request_is_copied_frozen_and_revalidated():
    params = {"symbol": "BTCUSDT"}
    req = request(params=params)
    params["api_key"] = SECRET
    assert dict(req.params) == {"symbol": "BTCUSDT"}
    with pytest.raises(TypeError):
        req.params["symbol"] = "ETHUSDT"
    with pytest.raises(dataclasses.FrozenInstanceError):
        req.path = "/order"
    opener = Opener()
    transport = AnalyticsTransport(opener=opener)
    object.__setattr__(req, "path", "/order")
    with pytest.raises(ValueError):
        transport.get(req)
    assert not opener.calls


def test_public_request_and_arbitrary_headers_not_accepted():
    from auto_trade.storage.market_data import PublicRestRequest
    opener = Opener()
    transport = AnalyticsTransport(opener=opener)
    with pytest.raises(TypeError):
        transport.get(PublicRestRequest("GET", "https://fapi.binance.com/fapi/v1/depth"))
    with pytest.raises(TypeError):
        AnalyticsRequest("coinglass", CG, {}, SECRET, headers={"Cookie": SECRET})
    with pytest.raises(TypeError):
        AnalyticsTransport(allowed_base_url="https://evil.invalid")
    assert not opener.calls


def test_actual_key_cannot_be_put_in_allowed_query_field():
    with pytest.raises(ValueError, match="credentials cannot appear"):
        request(params={"symbol": "prefix-" + SECRET})


@pytest.mark.parametrize("key", [None, ""])
def test_no_key_zero_network(key):
    result, opener, clock = run(req=request(key=key))
    assert (result.status, result.reason) == ("auth_required", "missing_api_key")
    assert result.payload is None and result.raw_payload == b""
    assert result.http_status is None and not opener.calls and not clock.sleeps


@pytest.mark.parametrize("key", [42, True, "a\r\nb", "a\nb", "a b", "é", "x" * 4097])
def test_invalid_credentials_redacted(key):
    with pytest.raises(ValueError, match="invalid analytics credential"):
        request(key=key)


@pytest.mark.parametrize("code,reason", [(401, "unauthorized"), (403, "forbidden")])
@pytest.mark.parametrize("raised", [False, True])
def test_auth_statuses_and_error_bodies_are_never_exposed(code, reason, raised):
    error_body = Response(SECRET.encode() * 200000, code)
    outcome = error_body
    if raised:
        outcome = urllib.error.HTTPError("https://open-api-v4.coinglass.com" + CG, code,
                                         SECRET, email.message.Message(), error_body)
    result, opener, clock = run(outcome)
    assert (result.status, result.reason, result.http_status) == ("auth_required", reason, code)
    assert result.payload is None and result.raw_payload == b""
    assert not error_body.reads and error_body.closed
    assert len(opener.calls) == 1 and not clock.sleeps
    assert SECRET not in repr(result)


@pytest.mark.parametrize("code", [301, 302, 303, 304, 307, 308])
def test_redirect_terminal_and_response_url_mismatch(code):
    body = Response(b"", code, (("Location", "https://user:" + SECRET + "@evil.invalid"),))
    result, opener, _ = run(body)
    assert (result.status, result.reason) == ("invalid", "redirect_blocked")
    assert len(opener.calls) == 1 and body.closed and not body.reads


@pytest.mark.parametrize("url", ["http://open-api-v4.coinglass.com" + CG,
    "https://evil.invalid" + CG, "https://open-api-v4.coinglass.com" + CG + "?api_key=" + SECRET,
    "https://user:" + SECRET + "@open-api-v4.coinglass.com" + CG,
    "https://open-api-v4.coinglass.com:443" + CG])
def test_even_injected_response_url_mismatch_is_rejected(url):
    body = Response(url=url)
    result, opener, _ = run(body)
    assert (result.status, result.reason) == ("invalid", "response_url_mismatch")
    assert result.raw_payload == b"" and not body.reads and body.closed
    assert len(opener.calls) == 1 and SECRET not in repr(result)


def test_default_opener_blocks_redirect_proxy_auth_and_cookies(monkeypatch):
    captured = []
    real_build = urllib.request.build_opener
    def build(*handlers):
        director = real_build(*handlers)
        captured.append((handlers, director))
        return director
    monkeypatch.setattr(urllib.request, "build_opener", build)
    AnalyticsTransport()
    supplied, director = captured[0]
    proxy, redirect, https = supplied
    assert isinstance(proxy, urllib.request.ProxyHandler) and proxy.proxies == {}
    assert isinstance(redirect, urllib.request.HTTPRedirectHandler)
    assert isinstance(https, urllib.request.HTTPSHandler) and https._debuglevel == 0
    assert not any(isinstance(h, (urllib.request.HTTPBasicAuthHandler,
                                  urllib.request.HTTPDigestAuthHandler,
                                  urllib.request.ProxyBasicAuthHandler,
                                  urllib.request.HTTPCookieProcessor)) for h in director.handlers)
    req = urllib.request.Request("https://open-api-v4.coinglass.com" + CG)
    assert redirect.redirect_request(req, None, 302, "", {}, "https://evil.invalid") is None
    for code in (301, 302, 303, 307, 308):
        headers = email.message.Message()
        headers["Location"] = "https://evil.invalid/" + SECRET
        body = Response(b"", code)
        with pytest.raises(urllib.error.HTTPError) as caught:
            getattr(redirect, "http_error_" + str(code))(req, body, code, SECRET, headers)
        assert str(caught.value) == f"HTTP Error {code}: redirect refused"
        caught.value.close()


def test_reprs_and_logs_hide_payload_params_credential_and_exception(caplog):
    req = request(params={"symbol": "sensitive-fixture-symbol"})
    payload = {"internal": "sensitive-fixture-payload"}
    response = AnalyticsResponse("ok", payload, START, "ok", 200, None, b"sensitive-fixture-raw")
    with caplog.at_level(logging.DEBUG):
        result, _, _ = run(RuntimeError(SECRET + " URL/body/header"), req=req, max_retries=0)
        logging.getLogger(__name__).debug("%r %r %r", req, response, result)
    visible = repr(req) + repr(response) + repr(result) + caplog.text
    for text in (SECRET, "sensitive-fixture-symbol", "sensitive-fixture-payload", "sensitive-fixture-raw",
                 "URL/body/header"):
        assert text not in visible
    assert result.status == "unavailable" and result.reason == "network_error"


@pytest.mark.parametrize("body", [
    json.dumps({"echo": SECRET}).encode(),
    ('{"echo":"' + "".join(f"\\u{ord(c):04x}" for c in SECRET) + '"}').encode(),
    ('{"' + "".join(f"\\u{ord(c):04x}" for c in SECRET) + '": 1}').encode(),
    json.dumps([{"nested": ["Bearer " + SECRET]}]).encode(),
])
def test_reflected_credential_removes_parsed_and_original_payload(body):
    result, opener, _ = run(Response(body))
    assert (result.status, result.reason) == ("invalid", "credential_reflection")
    assert result.payload is None and result.raw_payload == b"" and SECRET not in repr(result)
    assert len(opener.calls) == 1


def test_429_exhaustion_and_exact_retry_timing():
    bodies = [Response(status=429, headers=(("Retry-After", "2"),)) for _ in range(3)]
    result, opener, clock = run(*bodies)
    assert (result.status, result.reason, result.http_status) == ("rate_limited", "retry_exhausted", 429)
    assert result.retry_after_seconds == 2
    assert clock.sleeps == [2, 2]
    assert [call[2] for call in opener.calls] == [0, 2, 4]
    assert all(body.closed and not body.reads for body in bodies)


@pytest.mark.parametrize("delay", ["30", "31", "120", "9999999999999999999999999999"])
def test_429_long_wait_returns_without_early_retry(delay):
    result, opener, clock = run(Response(status=429, headers=(("Retry-After", delay),)))
    assert result.status == "rate_limited" and result.reason == "retry_after_exceeds_budget"
    assert result.retry_after_seconds == min(float(delay), 86400)
    assert len(opener.calls) == 1 and not clock.sleeps


@pytest.mark.parametrize("delay", [4, 120])
def test_429_http_date(delay):
    date = format_datetime(START + timedelta(seconds=delay), usegmt=True)
    outcomes = [Response(status=429, headers=(("Retry-After", date),))]
    if delay < 30:
        outcomes.append(Response())
    result, opener, clock = run(*outcomes)
    if delay < 30:
        assert result.status == "ok" and opener.calls[1][2] == delay
        assert result.received_at == START + timedelta(seconds=delay)
    else:
        assert result.status == "rate_limited" and len(opener.calls) == 1
        assert result.retry_after_seconds == delay and not clock.sleeps


@pytest.mark.parametrize("retry", ["-1", "NaN", "Infinity", "1e1000", "garbage", "9" * 129])
def test_429_bad_retry_after_does_not_retry(retry):
    result, opener, clock = run(Response(status=429, headers=(("Retry-After", retry),)))
    assert (result.status, result.reason) == ("rate_limited", "invalid_retry_after")
    assert len(opener.calls) == 1 and not clock.sleeps


def test_429_missing_and_zero_delay_are_bounded():
    result, opener, clock = run(Response(status=429), Response(status=429,
                                headers=(("Retry-After", "0"),)), Response())
    assert result.status == "ok" and len(opener.calls) == 3
    assert clock.sleeps == [0.25]


def test_sleep_returning_early_does_not_retry_early():
    clock = Clock()
    opener = Opener(Response(status=429, headers=(("Retry-After", "3"),)), Response(), clock=clock)
    def interrupted_sleep(seconds):
        clock.elapsed += min(seconds, 1)
    result = AnalyticsTransport(opener=opener, clock=clock, sleep=interrupted_sleep).get(request())
    assert result.status == "ok" and opener.calls[1][2] == 3


def test_sleep_without_progress_or_with_exception_does_not_retry():
    clock = Clock()
    opener = Opener(Response(status=429, headers=(("Retry-After", "3"),)), clock=clock)
    result = AnalyticsTransport(opener=opener, clock=clock, sleep=lambda _: None).get(request())
    assert result.status == "rate_limited" and result.reason == "retry_wait_interrupted"
    assert len(opener.calls) == 1


@pytest.mark.parametrize("outcome,status", [(TimeoutError(SECRET), "timeout"),
    (urllib.error.URLError(TimeoutError(SECRET)), "timeout"),
    (urllib.error.URLError(SECRET), "unavailable"), (OSError(SECRET), "unavailable")])
def test_network_errors_retry_at_most_twice_without_raw_errors(outcome, status):
    result, opener, clock = run(outcome, outcome, outcome)
    assert result.status == status and result.http_status is None
    assert len(opener.calls) == 3 and clock.sleeps == [0.25, 0.5]
    assert SECRET not in repr(result) and result.raw_payload == b""


def test_server_error_then_success_closes_before_retry():
    first = Response(status=503)
    clock = Clock()
    def sleep(seconds):
        assert first.closed
        clock.sleep(seconds)
    opener = Opener(first, Response())
    result = AnalyticsTransport(opener=opener, clock=clock, sleep=sleep).get(request())
    assert result.status == "ok" and len(opener.calls) == 2


def test_total_budget_expires_during_open_without_another_attempt():
    clock = Clock()
    body = Response()
    calls = []
    def opener(req, timeout):
        calls.append(timeout)
        clock.elapsed += timeout
        body.url = req.full_url
        return body
    result = AnalyticsTransport(opener=opener, clock=clock, sleep=clock.sleep,
                                total_deadline_seconds=2).get(request())
    assert result.status == "timeout" and calls == [2]
    assert body.closed and not body.reads and not clock.sleeps


def test_slow_trickle_body_uses_remaining_deadline_for_every_read():
    clock = Clock()
    body = Response(b'{"data":12345}', clock=clock, chunk_size=1, read_seconds=0.4)
    result, opener, _ = run(body, clock=clock, total_deadline_seconds=1.0)
    assert result.status == "timeout" and clock.elapsed == pytest.approx(1)
    assert body.timeouts == pytest.approx([1, 0.6, 0.2])
    assert len(opener.calls) == 1 and body.closed
    assert result.payload is None and result.raw_payload == b""


def test_deadline_is_checked_even_if_injected_reader_ignores_timeout():
    clock = Clock()
    body = Response()
    def read1(size):
        clock.elapsed += 31
        return b"{}"
    body.read1 = read1
    result, opener, _ = run(body, clock=clock)
    assert result.status == "timeout" and len(opener.calls) == 1
    assert result.raw_payload == b"" and body.closed


@pytest.mark.parametrize("declared", [False, True])
def test_size_cap_and_exact_limit(declared):
    body = b'{"a": 1}'
    headers = (("Content-Length", str(len(body))),) if declared else ()
    success, _, _ = run(Response(body, headers=headers), max_response_bytes=len(body))
    assert success.status == "ok" and success.raw_payload == body
    too_big = Response(body, headers=headers)
    result, _, _ = run(too_big, max_response_bytes=len(body) - 1)
    assert (result.status, result.reason) == ("invalid", "response_too_large")
    assert result.raw_payload == b"" and too_big.closed
    assert all(size <= len(body) for size in too_big.reads)
    if declared:
        assert not too_big.reads


@pytest.mark.parametrize("length,reason", [("abc", "invalid_content_length"),
    ("-1", "invalid_content_length"), ("4", "content_length_mismatch")])
def test_invalid_or_truncated_content_length(length, reason):
    result, _, _ = run(Response(b"{}", headers=(("Content-Length", length),)))
    assert result.status == "invalid" and result.reason == reason


@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "identity,gzip"])
def test_unsupported_encoding_is_rejected_without_reading(encoding):
    body = Response(b"compressed data", headers=(("Content-Encoding", encoding),))
    result, _, _ = run(body)
    assert (result.status, result.reason) == ("invalid", "unsupported_encoding")
    assert not body.reads and body.closed and result.raw_payload == b""


@pytest.mark.parametrize("raw", [b'{"a":NaN}', b'{"a":Infinity}', b'[-Infinity]',
    b'{"a":1e999}', b'{"a":-1e999}', b'{"a":1,"a":2}',
    b'{"b":{"x":1,"x":2}}', b'{"x":1,"\\u0078":2}', b"\xff", b"", b"{} garbage"])
def test_strict_json_rejects_nonfinite_duplicates_and_malformed(raw):
    result, opener, _ = run(Response(raw))
    assert (result.status, result.reason) == ("invalid", "invalid_json")
    assert result.raw_payload == b"" and result.payload is None and len(opener.calls) == 1


def test_decoder_resource_failure_is_sanitized(monkeypatch):
    def decoder(*args, **kwargs):
        raise RecursionError(SECRET)
    monkeypatch.setattr(module.json, "loads", decoder)
    result, _, _ = run(Response())
    assert (result.status, result.reason) == ("invalid", "invalid_json")
    assert result.payload is None and result.raw_payload == b"" and SECRET not in repr(result)


@pytest.mark.parametrize("raw,payload", [(b"null", None), (b"[]", []), (b"0", 0),
                                      (b"true", True), (b'"value"', "value")])
def test_valid_json_scalars_are_left_for_domain_parser(raw, payload):
    result, _, _ = run(Response(raw))
    assert result.status == "ok" and result.payload == payload and result.raw_payload == raw


@pytest.mark.parametrize("option,value", [("timeout_seconds", 31), ("timeout_seconds", float("nan")),
    ("timeout_seconds", 0), ("timeout_seconds", True), ("timeout_seconds", "10"),
    ("total_deadline_seconds", float("inf")), ("total_deadline_seconds", 31),
    ("max_response_bytes", 2097153), ("max_response_bytes", 0), ("max_response_bytes", 1.5),
    ("max_retries", 3), ("max_retries", -1), ("max_retries", True), ("max_retries", 0.5)])
def test_caps_cannot_be_disabled_or_raised(option, value):
    with pytest.raises(ValueError):
        AnalyticsTransport(**{option: value})


def test_real_httpresponse_read1_socket_timeout_and_content_length_close():
    class FakeSocket:
        def __init__(self):
            self.timeouts = []
            self.stream = io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
        def makefile(self, mode):
            return SimpleNamespace(raw=SimpleNamespace(_sock=self),
                                   readline=self.stream.readline, read1=self.stream.read1,
                                   close=self.stream.close)
        def settimeout(self, seconds):
            assert not self.stream.closed  # read1 may close fp as soon as length reaches zero.
            self.timeouts.append(seconds)
    sock = FakeSocket()
    response = http.client.HTTPResponse(sock)
    response.begin()
    response.url = "https://open-api-v4.coinglass.com" + CG
    result, _, _ = run(response)
    assert result.status == "ok" and result.raw_payload == b"{}"
    assert sock.timeouts == [10]
    assert sock.stream.closed


@pytest.mark.parametrize("slow", [False, True])
def test_real_chunked_body_including_chunk_framing_obeys_deadline(slow):
    clock = Clock()
    class FakeSocket:
        def __init__(self):
            self.timeouts = []
            self.body_started = False
            self.stream = io.BytesIO(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                                    b"1\r\n{\r\n1\r\n}\r\n0\r\nTrailer: value\r\n\r\n")
        def makefile(self, mode):
            return SimpleNamespace(raw=SimpleNamespace(_sock=self),
                                   readline=self.readline, read1=self.read1,
                                   close=self.stream.close)
        def readline(self, size):
            assert not self.body_started, "chunk framing must not call unbounded readline"
            return self.stream.readline(size)
        def read1(self, size):
            if slow:
                advance = min(0.2, self.timeouts[-1])
                clock.elapsed += advance
            return self.stream.read(min(size, 1))
        def settimeout(self, seconds):
            assert not self.stream.closed
            self.timeouts.append(seconds)
    sock = FakeSocket()
    response = http.client.HTTPResponse(sock)
    response.begin()
    sock.body_started = True
    response.url = "https://open-api-v4.coinglass.com" + CG
    result, opener, _ = run(response, clock=clock, total_deadline_seconds=1)
    if slow:
        assert result.status == "timeout" and clock.elapsed == pytest.approx(1)
        assert result.raw_payload == b"" and len(opener.calls) == 1
    else:
        assert result.status == "ok" and result.raw_payload == b"{}"
    assert sock.stream.closed


@pytest.mark.parametrize("headers,reason", [
    ((("Content-Length", "2"), ("Content-Length", "20")), "ambiguous_response_headers"),
    ((("Content-Encoding", "identity"), ("Content-Encoding", "gzip")), "ambiguous_response_headers"),
    ((("Content-Length", "2"), ("Transfer-Encoding", "chunked")), "unsupported_transfer_encoding"),
    ((("Transfer-Encoding", "gzip"),), "unsupported_transfer_encoding"),
])
def test_ambiguous_or_unsupported_response_headers_rejected(headers, reason):
    body = Response(b"{}", headers=headers)
    result, _, _ = run(body)
    assert (result.status, result.reason) == ("invalid", reason)
    assert not body.reads and body.closed


def test_ambiguous_retry_after_never_retries():
    result, opener, clock = run(Response(status=429, headers=(("Retry-After", "0"),
                                                             ("Retry-After", "120"))))
    assert (result.status, result.reason) == ("rate_limited", "invalid_retry_after")
    assert len(opener.calls) == 1 and not clock.sleeps


@pytest.mark.parametrize("slow,chunked", [(False, False), (False, True), (True, False)])
def test_default_opener_real_http_stack_has_bounded_header_reads(monkeypatch, slow, chunked):
    clock = Clock()
    sockets = []
    class FakeSocket:
        def __init__(self):
            self.timeout = 0
            self.sent = []
            self.closed = False
            self.stream = io.BytesIO(
                (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n"
                 if chunked else b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}"))
        def makefile(self, mode):
            return SimpleNamespace(read1=self.read1, close=self.stream.close)
        def read1(self, size):
            if slow:
                clock.elapsed += min(0.2, self.timeout)
            return self.stream.read(size)
        def sendall(self, data):
            self.sent.append(data)
        def settimeout(self, seconds):
            self.timeout = seconds
        def close(self):
            self.closed = True
    def connect(connection):
        assert connection.host == "open-api-v4.coinglass.com"
        connection.sock = FakeSocket()
        sockets.append(connection.sock)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", connect)
    monkeypatch.setattr(module.time, "monotonic", lambda: clock.elapsed)
    transport = AnalyticsTransport(clock=clock, sleep=clock.sleep, max_retries=0,
                                   timeout_seconds=1, total_deadline_seconds=1)
    failures = []
    real_open = transport._opener
    def checked_open(*args, **kwargs):
        try:
            return real_open(*args, **kwargs)
        except Exception as error:
            failures.append((type(error).__name__, str(error)))
            raise
    transport._opener = checked_open
    result = transport.get(request())
    if slow:
        assert result.status == "timeout" and clock.elapsed == pytest.approx(1), failures
        assert result.raw_payload == b""
    else:
        assert result.status == "ok" and result.raw_payload == b"{}"
    assert len(sockets) == 1 and sockets[0].closed and sockets[0].stream.closed
    sent = b"".join(sockets[0].sent)
    assert sent.startswith(b"GET " + CG.encode() + b" HTTP/1.1\r\n")
    assert b"Cg-Api-Key: " + SECRET.encode() + b"\r\n" in sent
    assert b"Cookie:" not in sent and b"Proxy-Authorization:" not in sent
