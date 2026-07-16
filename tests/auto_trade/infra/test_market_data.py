from __future__ import annotations

import pytest

from auto_trade.infra.market_data import PublicMarketDataRequestBuilder


def test_public_rest_request_is_get_only_credential_free_and_allowlisted() -> None:
    builder = PublicMarketDataRequestBuilder.binance_usdm()
    request = builder.rest(
        "/fapi/v1/depth",
        {"symbol": "BTCUSDT", "limit": 1000},
    )
    assert request.method == "GET"
    assert request.url.startswith("https://fapi.binance.com/fapi/v1/depth?")
    assert request.headers == ()
    assert not hasattr(request, "signature")
    assert not hasattr(request, "api_key")


@pytest.mark.parametrize(
    "path",
    ("/fapi/v1/order", "/fapi/v2/account", "/fapi/v1/listenKey", "/unknown"),
)
def test_non_market_or_unknown_rest_path_is_rejected(path) -> None:
    with pytest.raises(ValueError, match="public market-data path"):
        PublicMarketDataRequestBuilder.binance_usdm().rest(path, {"symbol": "BTCUSDT"})


@pytest.mark.parametrize(
    "secret_key",
    ("api_key", "signature", "secret", "timestamp", "X-MBX-APIKEY", "Authorization"),
)
def test_auth_or_signing_parameters_are_rejected(secret_key) -> None:
    with pytest.raises(ValueError, match="credential/signing"):
        PublicMarketDataRequestBuilder.binance_usdm().rest(
            "/fapi/v1/depth", {"symbol": "BTCUSDT", secret_key: "forbidden"}
        )


def test_public_websocket_stream_is_exactly_validated() -> None:
    builder = PublicMarketDataRequestBuilder.binance_usdm()
    stream = builder.websocket("BTCUSDT", "depth@100ms")
    assert stream.url == "wss://fstream.binance.com/ws/btcusdt@depth@100ms"
    with pytest.raises(ValueError, match="stream"):
        builder.websocket("BTCUSDT", "userData")
    with pytest.raises(ValueError, match="symbol"):
        builder.websocket("BTC/USDT", "aggTrade")
