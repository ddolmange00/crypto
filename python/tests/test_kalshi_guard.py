"""Kalshi client allowlist guard (PLAN I38-f; STRATEGY §2 "public market-data GET… allowlist"). Pure (no network):
every call this module can make is checked against :data:`ALLOWED_PATH_PREFIXES` before any socket opens."""

from __future__ import annotations

import pytest

from crypto_etl.sources import kalshi


def test_allowed_paths_are_not_refused_before_the_network_call():
    for path in ("/events", "/markets", "/historical/markets", "/series/KXCPI/markets/T/candlesticks"):
        kalshi._check_allowed(path)  # no exception


@pytest.mark.parametrize(
    "path",
    ["/portfolio/orders", "/portfolio/positions", "/exchange/status", "/login", "events", ""],
)
def test_account_order_and_relative_paths_are_refused(path):
    with pytest.raises(kalshi.KalshiError):
        kalshi._check_allowed(path)


def test_fetch_json_refuses_before_opening_a_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite a disallowed path")

    monkeypatch.setattr(kalshi.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(kalshi.KalshiError):
        kalshi.fetch_json("/portfolio/orders", {})
