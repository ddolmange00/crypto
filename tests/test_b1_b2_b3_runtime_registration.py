"""Runtime registration checks for default-OFF optional candidate signal engines."""
from __future__ import annotations

import inspect

import pytest

import bot
from engine.signal.crowded_squeeze_signal import CrowdedSqueezeSignalEngine
from engine.signal.donchian_volume_breakout_signal import DonchianVolumeBreakoutSignalEngine
from engine.signal.keltner_rsi_signal import KeltnerRSISignalEngine
from engine.signal.liquidity_gap_signal import LiquidityGapSignalEngine
from engine.signal.multi_tf.scalp_1m_alma_signal import Scalp1mAlmaSignalEngine
from engine.signal.session_range_breakout_signal import SessionRangeBreakoutSignalEngine


@pytest.fixture(autouse=True)
def _clear_imp_b_env(monkeypatch):
    for key in (
        "CRYPTO_KELTNER_RSI_ENABLED",
        "CRYPTO_ALMA_STOCH_ENABLED",
        "CRYPTO_LIQUIDITY_GAP_ENABLED",
        "CRYPTO_CROWDED_SQUEEZE_ENABLED",
        "CRYPTO_DONCHIAN_VOLUME_ENABLED",
        "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED",
        # 2026-05-30 (#16) 신규 optional 3종 — .env(load_dotenv override) 잔존 격리
        "CRYPTO_HTF_SWING_FAILURE_ENABLED",
        "CRYPTO_LONG_SHORT_RATIO_ENABLED",
        "CRYPTO_FEAR_GREED_ENABLED",
        # Phase 4 (2026-06-13) LSR funding_flat 포켓 엔진 — .env=1 잔존 격리
        "CRYPTO_LSR_FLAT_FUNDING_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


def _engine_class_names(engines):
    return [type(engine).__name__ for engine in engines]


def test_optional_signal_engines_default_off(monkeypatch):
    # 정책 2026-06-07(OFF금지): 엔진 default ON 전환. 명시 0 전부일 때만 [].
    for _f in (
        "CRYPTO_KELTNER_RSI_ENABLED", "CRYPTO_ALMA_STOCH_ENABLED", "CRYPTO_LIQUIDITY_GAP_ENABLED",
        "CRYPTO_CROWDED_SQUEEZE_ENABLED", "CRYPTO_DONCHIAN_VOLUME_ENABLED", "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED",
    ):
        monkeypatch.setenv(_f, "0")
    assert bot._build_optional_signal_engines_from_env() == []


def test_optional_signal_engines_follow_independent_env_flags(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CROWDED_SQUEEZE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DONCHIAN_VOLUME_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "1")

    engines = bot._build_optional_signal_engines_from_env()

    assert _engine_class_names(engines) == [
        "KeltnerRSISignalEngine",
        "Scalp1mAlmaSignalEngine",
        "LiquidityGapSignalEngine",
        "CrowdedSqueezeSignalEngine",
        "DonchianVolumeBreakoutSignalEngine",
        "SessionRangeBreakoutSignalEngine",
    ]


def test_optional_new_three_independent_flags(monkeypatch):
    """#16 신규 REST 3종 (HTFSwingFailure / LongShortRatio / FearGreed) 독립 플래그."""
    # 정책 2026-06-07(OFF금지): default ON 엔진들을 명시 0 으로 격리해 3종만 검증.
    for _f in (
        "CRYPTO_KELTNER_RSI_ENABLED", "CRYPTO_ALMA_STOCH_ENABLED", "CRYPTO_LIQUIDITY_GAP_ENABLED",
        "CRYPTO_CROWDED_SQUEEZE_ENABLED", "CRYPTO_DONCHIAN_VOLUME_ENABLED", "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED",
    ):
        monkeypatch.setenv(_f, "0")
    monkeypatch.setenv("CRYPTO_HTF_SWING_FAILURE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LONG_SHORT_RATIO_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEAR_GREED_ENABLED", "1")
    assert _engine_class_names(bot._build_optional_signal_engines_from_env()) == [
        "HTFSwingFailureEngine",
        "LongShortRatioExtremeEngine",
        "FearGreedExtremeEngine",
    ]


def test_append_optional_signal_engines_preserves_base_and_deduplicates():
    base = [KeltnerRSISignalEngine()]
    optional = [
        KeltnerRSISignalEngine(),
        Scalp1mAlmaSignalEngine(),
        LiquidityGapSignalEngine(),
        CrowdedSqueezeSignalEngine(),
        DonchianVolumeBreakoutSignalEngine(),
        SessionRangeBreakoutSignalEngine(),
    ]

    merged = bot._append_optional_signal_engines(base, optional)

    assert merged[0] is base[0]
    assert _engine_class_names(merged) == [
        "KeltnerRSISignalEngine",
        "Scalp1mAlmaSignalEngine",
        "LiquidityGapSignalEngine",
        "CrowdedSqueezeSignalEngine",
        "DonchianVolumeBreakoutSignalEngine",
        "SessionRangeBreakoutSignalEngine",
    ]


def test_scan_runtime_uses_optional_engines_after_preset_filtering():
    source = inspect.getsource(bot._run_scan_once_impl)

    assert "_build_optional_signal_engines_from_env()" in source
    assert "_append_optional_signal_engines(_all_engines, _optional_engines)" in source
    assert "_append_optional_signal_engines(preset_engines, _optional_engines)" in source


def test_ws_kline_consumer_registers_alma_scalp_engine():
    source = inspect.getsource(bot._ws_kline_consumer)

    assert "Scalp1mAlmaSignalEngine" in source
    assert "sig_alma = scalp_alma.evaluate(ws_snap)" in source


def test_ws_kline_consumer_uses_persona_router_before_execution():
    source = inspect.getsource(bot._ws_kline_consumer)

    router_idx = source.index("_apply_persona_router_to_signal")
    execute_idx = source.index("executor.execute_signal")
    assert router_idx < execute_idx


def test_ws_kline_consumer_uses_llm_entry_params_before_execution():
    source = inspect.getsource(bot._ws_kline_consumer)

    policy_idx = source.index("_apply_llm_entry_parameters_to_signal")
    execute_idx = source.index("executor.execute_signal")
    assert policy_idx < execute_idx


def test_ws_kline_consumer_applies_entry_floor_before_execution():
    source = inspect.getsource(bot._ws_kline_consumer)

    policy_idx = source.index("_apply_llm_entry_parameters_to_signal")
    floor_idx = source.index("_apply_entry_distance_floor_to_signal")
    execute_idx = source.index("executor.execute_signal")
    assert policy_idx < floor_idx < execute_idx


def test_scan_runtime_uses_llm_entry_params_after_persona_before_execution():
    source = inspect.getsource(bot._run_scan_once_impl)

    persona_idx = source.index("_apply_persona_router_to_signal")
    addon_idx = source.index("evaluate_addon")
    policy_idx = source.index("_apply_llm_entry_parameters_to_signal")
    floor_idx = source.index("_apply_entry_distance_floor_to_signal")
    execute_idx = source.index("executor.execute_signal")
    assert persona_idx < addon_idx < policy_idx < floor_idx < execute_idx
    assert "_entry_param_existing is None" in source
    assert "reason=existing_position" in source


def test_ws_kline_consumer_skips_llm_entry_params_for_existing_positions():
    source = inspect.getsource(bot._ws_kline_consumer)

    existing_idx = source.index("_ws_existing_for_entry_params")
    policy_idx = source.index("_apply_llm_entry_parameters_to_signal")
    execute_idx = source.index("executor.execute_signal")
    assert existing_idx < policy_idx < execute_idx
    assert "reason=existing_position" in source
