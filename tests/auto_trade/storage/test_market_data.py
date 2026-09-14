from __future__ import annotations

import pytest

from auto_trade.storage.market_data import PublicMarketDataRequestBuilder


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


def test_server_time_path_is_an_allowlisted_parameterless_public_get() -> None:
    """``/fapi/v1/time`` (시계 오프셋 측정용)은 공개 GET allowlist 안에 있고, 서명 표면 0."""
    builder = PublicMarketDataRequestBuilder.binance_usdm()
    request = builder.rest("/fapi/v1/time", {})
    assert request.method == "GET"
    assert request.url == "https://fapi.binance.com/fapi/v1/time"
    assert request.headers == ()
    # 인증/서명 파라미터는 이 경로에서도 거부된다 (allowlist 는 경로별 예외를 두지 않는다).
    with pytest.raises(ValueError, match="credential/signing"):
        builder.rest("/fapi/v1/time", {"timestamp": "1", "signature": "x"})


def test_top_trader_account_ratio_path_is_an_allowlisted_public_get() -> None:
    """D-3 단위정합 leg(``topLongShortAccountRatio``)은 공개 무인증 GET allowlist 안 · 서명 표면 0."""
    builder = PublicMarketDataRequestBuilder.binance_usdm()
    request = builder.rest(
        "/futures/data/topLongShortAccountRatio",
        {"symbol": "BTCUSDT", "period": "5m", "limit": 288},
    )
    assert request.method == "GET"
    assert request.url == (
        "https://fapi.binance.com/futures/data/topLongShortAccountRatio"
        "?limit=288&period=5m&symbol=BTCUSDT"
    )
    assert request.headers == ()
    # 경로가 허용됐다고 해서 인증/서명 파라미터가 허용되는 것은 아니다(경로별 예외 없음).
    with pytest.raises(ValueError, match="credential/signing"):
        builder.rest(
            "/futures/data/topLongShortAccountRatio",
            {"symbol": "BTCUSDT", "signature": "x"},
        )
    # 접두가 같은 이웃 경로는 여전히 거부된다(allowlist 는 정확 일치다).
    with pytest.raises(ValueError, match="public market-data path"):
        builder.rest(
            "/futures/data/topLongShortAccountRatioHist", {"symbol": "BTCUSDT"}
        )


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
