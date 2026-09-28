"""Bybit client allowlist guard (PLAN I38-e C90-22; STRATEGY §2 "public market-data GET… allowlist"). Pure (no
network): every path this module can request is checked against :data:`ALLOWED_PATH_PREFIXES` before any socket
opens."""

from __future__ import annotations

import pytest

from crypto_etl.sources import bybit


def test_allowed_paths_are_not_refused_before_the_network_call():
    for path in bybit.ALLOWED_PATH_PREFIXES:
        bybit._check_allowed(path)  # no exception


@pytest.mark.parametrize(
    "path",
    [
        "/v5/order/create",
        "/v5/order/cancel",
        "/v5/order/amend",
        "/v5/position/set-leverage",
        "/v5/account/wallet-balance",
        "/v5/asset/transfer",
        "v5/market/open-interest",
        "",
    ],
)
def test_order_position_and_account_paths_are_refused(path):
    with pytest.raises(bybit.BybitError):
        bybit._check_allowed(path)


def test_fetch_json_refuses_before_opening_a_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite a disallowed path")

    monkeypatch.setattr(bybit.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(bybit.BybitError):
        bybit.fetch_json("/v5/order/create", {})
