"""Binance public reference-price client allowlist guard (PLAN I38-e C90-22). Pure (no network): every
(host, path) pair this module can request is checked against :data:`ALLOWED_PATHS` before any socket opens."""

from __future__ import annotations

import pytest

from crypto_etl.sources import binance_public as bp


def test_allowed_paths_are_not_refused_before_the_network_call():
    bp._check_allowed(bp.SPOT_HOST, "/api/v3/ticker/price")
    bp._check_allowed(bp.FUTURES_HOST, "/fapi/v1/premiumIndex")
    bp._check_allowed(bp.FUTURES_HOST, "/fapi/v1/fundingRate")
    bp._check_allowed(bp.FUTURES_HOST, "/fapi/v1/fundingInfo")


@pytest.mark.parametrize(
    "host,path",
    [
        (bp.SPOT_HOST, "/api/v3/order"),
        (bp.SPOT_HOST, "/api/v3/account"),
        (bp.FUTURES_HOST, "/fapi/v1/order"),
        (bp.FUTURES_HOST, "/fapi/v2/account"),
        (bp.FUTURES_HOST, "/fapi/v1/leverage"),
        (bp.SPOT_HOST, "/fapi/v1/premiumIndex"),  # wrong host for this path
        (bp.FUTURES_HOST, "/api/v3/ticker/price"),  # wrong host for this path
    ],
)
def test_order_account_and_cross_host_paths_are_refused(host, path):
    with pytest.raises(bp.BinancePublicError):
        bp._check_allowed(host, path)


def test_fetch_json_refuses_before_opening_a_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite a disallowed path")

    monkeypatch.setattr(bp.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(bp.BinancePublicError):
        bp.fetch_json(bp.SPOT_HOST, "/api/v3/order", {})
