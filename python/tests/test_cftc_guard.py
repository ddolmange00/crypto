"""I47 B2 public-only endpoint guards; all transport responses are inline fixtures."""

from __future__ import annotations

import io
import json
import urllib.parse

import pytest

from crypto_etl.sources import cftc


def test_exact_public_path_is_allowed():
    cftc.validate_allowed_path("/resource/gpe5-46if.json")
    assert cftc.ALLOWED_PATH_PREFIXES == ("/resource/gpe5-46if.json",)


@pytest.mark.parametrize("path", [
    "", "resource/gpe5-46if.json", "/resource/gpe5-46if.json/extra",
    "/resource/gpe5-46if.json?token=invalid", "/resource/gpe5-46if.json#fragment",
    "/resource/other.json", "/resource/gpe5-46if.json/../orders", "/orders", "/accounts",
    "//other.example/resource/gpe5-46if.json", "https://other.example/resource/gpe5-46if.json",
    "/resource/%67pe5-46if.json", "/resource/gpe5-46if.json%2fextra",
])
def test_disallowed_paths_are_refused_before_transport(path, monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("transport reached with a refused path")

    monkeypatch.setattr(cftc.urllib.request, "build_opener", fail_network)
    monkeypatch.setattr(cftc.urllib.request, "urlopen", fail_network)
    with pytest.raises(cftc.CftcError, match="ALLOWED_PATH_PREFIXES"):
        cftc.fetch_json(path, {})


def test_extra_query_parameters_are_refused_before_transport(monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("transport reached with a refused parameter")

    monkeypatch.setattr(cftc.urllib.request, "build_opener", fail_network)
    with pytest.raises(cftc.CftcError, match="query parameter"):
        cftc.fetch_json(cftc.ALLOWED_PATH_PREFIXES[0], {"app_token": "invalid"})


def test_allowed_request_is_get_with_only_public_query_parameters(monkeypatch):
    captured = []

    class FixtureOpener:
        def open(self, request, timeout):
            captured.append(request)
            return io.BytesIO(b'[{"open_interest_all":"12"}]')

    def build_opener(handler):
        assert isinstance(handler, cftc._RefuseRedirects)
        return FixtureOpener()

    monkeypatch.setattr(cftc.urllib.request, "build_opener", build_opener)
    monkeypatch.setattr(cftc.time, "sleep", lambda *_: None)
    assert cftc.fetch_json(cftc.ALLOWED_PATH_PREFIXES[0], {"$limit": 1, "$offset": 0}) == [{"open_interest_all": "12"}]
    request = captured[0]
    url = urllib.parse.urlsplit(request.full_url)
    assert (request.get_method(), url.scheme, url.netloc, url.path) == (
        "GET", "https", "publicreporting.cftc.gov", "/resource/gpe5-46if.json",
    )
    assert urllib.parse.parse_qs(url.query) == {"$limit": ["1"], "$offset": ["0"]}
    assert set(name.lower() for name in request.headers) == {"user-agent"}
    assert request.data is None


@pytest.mark.parametrize("target", [
    "https://other.example/orders", "https://publicreporting.cftc.gov/accounts",
    "https://publicreporting.cftc.gov/resource/gpe5-46if.json",
])
def test_redirects_cannot_open_a_second_socket(target):
    with pytest.raises(cftc.CftcError, match="redirect"):
        cftc._RefuseRedirects().redirect_request(None, None, 302, "Found", {}, target)


def test_unusable_json_is_a_source_error(monkeypatch):
    class FixtureOpener:
        def open(self, request, timeout):
            return io.BytesIO(b"not-json")

    monkeypatch.setattr(cftc.urllib.request, "build_opener", lambda *_: FixtureOpener())
    monkeypatch.setattr(cftc.time, "sleep", lambda *_: None)
    with pytest.raises(cftc.CftcError):
        cftc.fetch_json(cftc.ALLOWED_PATH_PREFIXES[0], {})
