"""Coinbase client allowlist guard (PLAN I38-e C90-22; STRATEGY §2 "public market-data GET… allowlist"). Pure (no
network): every path this module can request is checked against :data:`ALLOWED_PATH_PREFIXES` before any socket
opens."""

from __future__ import annotations

import pytest

from crypto_etl.sources import coinbase


def test_allowed_paths_are_not_refused_before_the_network_call():
    for path in ("/products/BTC-USD/ticker", "/products/BTC-USD/candles"):
        coinbase._check_allowed(path)  # no exception


@pytest.mark.parametrize(
    "path",
    [
        "/orders",
        "/accounts",
        "/fills",
        "/withdrawals/crypto",
        "products/BTC-USD/ticker",
        "",
    ],
)
def test_order_and_account_paths_are_refused(path):
    with pytest.raises(coinbase.CoinbaseError):
        coinbase._check_allowed(path)


def test_fetch_json_refuses_before_opening_a_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite a disallowed path")

    monkeypatch.setattr(coinbase.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(coinbase.CoinbaseError):
        coinbase.fetch_json("/orders", {})
