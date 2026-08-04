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
        expected_strategy_ids=(" pullback ", "breakout"),
        numeric_tuning={"execution.taker_fee_rate": 0.0004, "risk.style_base_r_scalp": 0.01},
    )

    assert config.expected_strategy_ids == ("pullback", "breakout")
    assert dict(config.numeric_tuning) == {
        "execution.taker_fee_rate": 0.0004,
        "risk.style_base_r_scalp": 0.01,
    }
    with pytest.raises(TypeError):
        config.numeric_tuning["execution.taker_fee_rate"] = 1.0  # type: ignore[index]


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
        ("execution.taker_fee_rate", -0.01),
        ("execution.taker_fee_rate", 0.011),
        ("risk.style_base_r_scalp", 0.0),
        ("risk.style_base_r_scalp", 0.51),
        # S1: bounds are lower-EXCLUSIVE, so an exact 0.0 dial is rejected — locks the corrected
        # rollback contract (the earlier "set dial to 0.0" note would crash config load).
        ("manage.invalidation_decisive_atr_mult", 0.0),
        ("manage.invalidation_decisive_atr_mult", 5.01),
        ("manage.invalidation_decisive_atr_mult_chop", 0.0),
        ("manage.invalidation_decisive_atr_mult_chop", 5.01),
        # S2a 분기시 쿨오프: lower-EXCLUSIVE 라 exact 0(=게이트 무력화)은 다이얼로 표현 불가하고,
        # 60s(=1분 통째 차단) 초과는 게이트가 아니라 정책 변경이라 부팅에서 거부한다.
        ("entry.quarter_cooloff_seconds", 0.0),
        ("entry.quarter_cooloff_seconds", -1.0),
        ("entry.quarter_cooloff_seconds", 60.01),
    ),
)
def test_numeric_tuning_values_obey_registered_bounds(key: str, value: float) -> None:
    with pytest.raises(ValueError, match="outside registered bounds"):
        RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning={key: value})


def test_quarter_cooloff_dial_accepts_the_tunable_band() -> None:
    # 창을 좁히거나(3s) 넓히는(30s) 조정은 허용된다 — 상한 60s 까지가 다이얼의 표현 범위다.
    for value in (3.0, 10.0, 30.0, 60.0):
        config = RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            numeric_tuning={"entry.quarter_cooloff_seconds": value},
        )
        assert config.numeric_tuning["entry.quarter_cooloff_seconds"] == value


def test_s1_invalidation_decisive_rollback_contract() -> None:
    # S1 chop-shakeout 게이트 롤백 계약 (quant REFUTE 후 교정): exact 0.0 dial 은 bounds 가 거부하므로
    # SOFT rollback = 작은 양수(밴드≈0≈pre-S1), HARD disable = enabled=False/None 주입. 이 계약을 잠근다.
    from auto_trade.app.manage_execution import InvalidationDecisivenessConfig

    # (1) exact 0.0 은 config load 에서 거부(위 파라미터라이즈가 커버) — 여기선 작은 양수/상한 허용 확인.
    for value in (0.001, 5.0):
        config = RuntimeConfig(
            mode=RuntimeMode.SHADOW,
            numeric_tuning={"manage.invalidation_decisive_atr_mult": value},
        )
        assert config.numeric_tuning["manage.invalidation_decisive_atr_mult"] == value
    # (2) SOFT rollback: 작은 dial → 밴드가 0 으로 수렴 → 사실상 pre-S1(항상 발화)에 근접.
    soft = InvalidationDecisivenessConfig.from_tuning(
        {"manage.invalidation_decisive_atr_mult": 0.001,
         "manage.invalidation_decisive_atr_mult_chop": 0.001}
    )
    assert soft.enabled is True and soft.atr_mult == 0.001 and soft.atr_mult_chop == 0.001
    # (3) HARD disable: enabled=False 는 구성 가능 (frame builder 가 게이트를 통째로 건너뜀 → pre-S1).
    hard = InvalidationDecisivenessConfig(enabled=False)
    assert hard.enabled is False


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
