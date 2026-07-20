from __future__ import annotations

import pytest

from auto_trade.infra.config import CORE_SYMBOLS, RuntimeConfig, RuntimeMode
from auto_trade.infra.endpoints import PublicMarketDataEndpoint


def test_runtime_schema_has_only_the_shadow_mode_and_exact_core_universe() -> None:
    # SHADOW is the ONLY runtime mode — the paper_replay / binance_virtual scaffold was removed
    # with the demo-fapi effect endpoint (구조확정 4). The config can no longer name a non-shadow
    # execution venue.
    assert tuple(mode.value for mode in RuntimeMode) == ("shadow",)
    assert CORE_SYMBOLS == (
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "XRPUSDT",
        "BNBUSDT",
        "DOGEUSDT",
    )


@pytest.mark.parametrize("forbidden", ["live", "real", "prod", "mainnet"])
def test_runtime_config_cannot_express_a_live_effect_mode(forbidden: str) -> None:
    with pytest.raises((TypeError, ValueError)):
        RuntimeConfig(mode=forbidden)  # type: ignore[arg-type]


def test_runtime_config_normalizes_strategy_roster_and_numeric_tuning() -> None:
    config = RuntimeConfig(
        mode=RuntimeMode.SHADOW,
        strategy_ids=(" pullback ", "breakout"),
        numeric_tuning={"entry.buffer_atr": 0.15, "risk.edge_slope": 0.01},
    )

    assert config.strategy_ids == ("pullback", "breakout")
    assert dict(config.numeric_tuning) == {
        "entry.buffer_atr": 0.15,
        "risk.edge_slope": 0.01,
    }
    with pytest.raises(TypeError):
        config.numeric_tuning["entry.buffer_atr"] = 1.0  # type: ignore[index]


@pytest.mark.parametrize(
    "key",
    [
        "pipeline.enabled",
        "risk_gate.enabled",
        "legacy_fallback",
        "manager.enabled",
        "pipeline.switch",
        "use_v2",
        "manager.disabled",
        "risk.unregistered_numeric",
    ],
)
def test_only_registered_numeric_tuning_keys_are_accepted(key: str) -> None:
    with pytest.raises(ValueError, match="registered numeric tuning"):
        RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            numeric_tuning={key: 1.0},
        )


@pytest.mark.parametrize(
    ("key", "value"),
    (
        ("entry.buffer_atr", -0.01),
        ("entry.buffer_atr", 5.01),
        ("risk.edge_slope", 0.0),
        ("risk.edge_slope", 1.01),
    ),
)
def test_numeric_tuning_values_obey_registered_bounds(key: str, value: float) -> None:
    with pytest.raises(ValueError, match="outside registered bounds"):
        RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning={key: value})


def test_public_market_data_endpoint_is_credential_free_and_read_only() -> None:
    endpoint = PublicMarketDataEndpoint.binance_usdm()

    assert endpoint.rest_base_url == "https://fapi.binance.com"
    assert endpoint.websocket_base_url == "wss://fstream.binance.com"
    assert not hasattr(endpoint, "api_key")
    assert not hasattr(endpoint, "secret")
    assert not hasattr(endpoint, "sign")
    assert not hasattr(endpoint, "submit")


def test_runtime_config_has_no_effect_endpoint_field() -> None:
    # The order-submitting effect endpoint (demo-fapi scaffold) was removed entirely: a
    # "실거래 영구 차단" system holds no dormant order path, even an inert one. The config
    # exposes no such field and rejects it as an unexpected kwarg.
    config = RuntimeConfig(mode=RuntimeMode.SHADOW)
    assert not hasattr(config, "effect_endpoint")
    with pytest.raises(TypeError):
        RuntimeConfig(mode=RuntimeMode.SHADOW, effect_endpoint=object())  # type: ignore[call-arg]
