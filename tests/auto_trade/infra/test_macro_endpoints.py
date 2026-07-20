"""Macro endpoint allowlist (O6 Stage 1) — hosts, paths, credential-param names."""

from __future__ import annotations

import pytest

from auto_trade.infra.macro_endpoints import (
    FINNHUB_HOST,
    FRED_HOST,
    credential_param_names,
    host_keys,
    macro_host,
)


def test_only_two_macro_hosts_no_exchange_host() -> None:
    assert set(host_keys()) == {"finnhub", "fred"}
    for key in host_keys():
        host = macro_host(key)
        assert "binance" not in host.netloc
        assert host.base_url.startswith("https://")


def test_finnhub_host_and_paths() -> None:
    host = macro_host("finnhub")
    assert host.netloc == FINNHUB_HOST == "finnhub.io"
    assert host.credential_param == "token"
    assert "/api/v1/quote" in host.paths
    assert "/api/v1/calendar/earnings" in host.paths
    # No order/account path exists.
    assert not any("order" in p or "account" in p for p in host.paths)


def test_fred_host_correct_not_v2_nxdomain_host() -> None:
    host = macro_host("fred")
    # V2 called api.FRED.stlouisfed.org (NXDOMAIN). The correct host has no 'fred.' prefix.
    assert host.netloc == FRED_HOST == "api.stlouisfed.org"
    assert not host.netloc.startswith("api.fred.")
    assert host.credential_param == "api_key"
    assert "/fred/series/observations" in host.paths


def test_credential_param_names() -> None:
    assert credential_param_names() == frozenset({"token", "api_key"})


def test_unknown_host_raises() -> None:
    with pytest.raises(ValueError):
        macro_host("binance")
