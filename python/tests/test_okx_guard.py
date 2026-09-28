"""OKX client allowlist guard (PLAN I38-e C90-22; STRATEGY §2 "public market-data GET… allowlist"). Pure (no
network): every path this module can request is checked against :data:`ALLOWED_PATH_PREFIXES` before any socket
opens."""

from __future__ import annotations

import pytest

from crypto_etl.sources import okx


def test_allowed_paths_are_not_refused_before_the_network_call():
    for path in okx.ALLOWED_PATH_PREFIXES:
        okx._check_allowed(path)  # no exception


@pytest.mark.parametrize(
    "path",
    [
        "/api/v5/trade/order",
        "/api/v5/trade/cancel-order",
        "/api/v5/trade/amend-order",
        "/api/v5/account/balance",
        "/api/v5/account/positions",
        "/api/v5/asset/withdrawal",
        "api/v5/public/open-interest",
        "",
    ],
)
def test_trade_account_and_asset_paths_are_refused(path):
    with pytest.raises(okx.OkxError):
        okx._check_allowed(path)


def test_fetch_json_refuses_before_opening_a_socket(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("network was reached despite a disallowed path")

    monkeypatch.setattr(okx.urllib.request, "urlopen", fail_if_called)
    with pytest.raises(okx.OkxError):
        okx.fetch_json("/api/v5/trade/order", {})
