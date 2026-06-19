"""Runtime registration checks for default-system entry signal plugins."""
from __future__ import annotations

import inspect
import importlib

import pytest

import bot
import engine.infra.ops.crypto_engine_taxonomy as engine_taxonomy
from engine.infra.ops.crypto_engine_taxonomy import _CRYPTO_ENTRY_PLUGIN_FLAGS
from engine.execute.entry.plugins import EntrySignalPlugin
from engine.decide.signal.crowded_squeeze_signal import CrowdedSqueezeSignalEngine
from engine.decide.signal.donchian_volume_breakout_signal import DonchianVolumeBreakoutSignalEngine
from engine.decide.signal.keltner_rsi_signal import KeltnerRSISignalEngine
from engine.decide.signal.liquidity_gap_signal import LiquidityGapSignalEngine
from engine.decide.signal.multi_tf.scalp_1m_alma_signal import Scalp1mAlmaSignalEngine
from engine.decide.signal.session_range_breakout_signal import SessionRangeBreakoutSignalEngine


@pytest.fixture(autouse=True)
def _clear_imp_b_env(monkeypatch):
    for key in (
        "CRYPTO_KELTNER_RSI_ENABLED",
        "CRYPTO_ALMA_STOCH_ENABLED",
        "CRYPTO_LIQUIDITY_GAP_ENABLED",
        "CRYPTO_CROWDED_SQUEEZE_ENABLED",
        "CRYPTO_DONCHIAN_VOLUME_ENABLED",
        "CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED",
        # 2026-05-30 (#16) 신규 plugin 3종 — .env(load_dotenv override) 잔존 격리
        "CRYPTO_HTF_SWING_FAILURE_ENABLED",
        "CRYPTO_LONG_SHORT_RATIO_ENABLED",
        "CRYPTO_FEAR_GREED_ENABLED",
        # Phase 4 (2026-06-13) LSR funding_flat 포켓 엔진 — .env=1 잔존 격리
        "CRYPTO_LSR_FLAT_FUNDING_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


def _engine_class_names(engines):
    return [
        getattr(engine, "engine_class_name", type(engine).__name__)
        for engine in engines
    ]


def test_entry_plugin_taxonomy_covers_runtime_plugin_flags():
    flags = {flag for flag, _class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS}

    assert {
        "CRYPTO_HTF_SWING_FAILURE_ENABLED",
        "CRYPTO_LONG_SHORT_RATIO_ENABLED",
        "CRYPTO_LSR_FLAT_FUNDING_ENABLED",
        "CRYPTO_FEAR_GREED_ENABLED",
        "CRYPTO_SUPPORT_DIP_LONG_ENABLED",
        "CRYPTO_VWAP_BAND_REVERSION_ENABLED",
        "CRYPTO_NAKED_POC_ENABLED",
        "CRYPTO_BASIS_EXTREME_FADE_ENABLED",
        "CRYPTO_CROWD_FADE_ENABLED",
        "CRYPTO_MAX_PAIN_PIN_ENABLED",
        "CRYPTO_SPOT_PERP_CVD_ENABLED",
        "CRYPTO_MTF_SWING_ENABLED",
        "CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED",
        "CRYPTO_CHART_CUP_HANDLE_ENABLED",
    }.issubset(flags)


def test_entry_plugin_builder_uses_taxonomy_registry_specs():
    plugin_builder = importlib.import_module("engine.infra.ops.crypto_entry_plugins")
    assert hasattr(engine_taxonomy, "_CRYPTO_ENTRY_PLUGIN_SPECS")
    specs = engine_taxonomy._CRYPTO_ENTRY_PLUGIN_SPECS
    assert [(spec.flag, spec.class_name) for spec in specs] == list(_CRYPTO_ENTRY_PLUGIN_FLAGS)

    source = inspect.getsource(plugin_builder.build_entry_signal_plugins_from_registry)
    assert "_CRYPTO_ENTRY_PLUGIN_SPECS" in source
    assert "KeltnerRSISignalEngine()" not in source
    assert "CRYPTO_CHART_DOUBLE_BOTTOM_ENABLED" not in source


def test_bot_entry_plugin_helpers_delegate_to_ops_module():
    build_source = inspect.getsource(bot._build_entry_signal_plugins_from_registry)
    append_source = inspect.getsource(bot._append_entry_signal_plugins)

    assert "build_entry_signal_plugins_from_registry()" in build_source
    assert "append_entry_signal_plugins(engines, plugins)" in append_source
    assert "importlib.import_module" not in build_source


def test_entry_plugin_builder_preserves_legacy_order(monkeypatch):
    for flag, _class_name in list(_CRYPTO_ENTRY_PLUGIN_FLAGS)[:10]:
        monkeypatch.setenv(flag, "1")
    for flag, _class_name in list(_CRYPTO_ENTRY_PLUGIN_FLAGS)[10:]:
        monkeypatch.setenv(flag, "0")

    plugins = bot._build_entry_signal_plugins_from_registry()

    assert all(isinstance(plugin, EntrySignalPlugin) for plugin in plugins)
    assert _engine_class_names(plugins) == [
        "KeltnerRSISignalEngine",
        "Scalp1mAlmaSignalEngine",
        "LiquidityGapSignalEngine",
        "CrowdedSqueezeSignalEngine",
        "DonchianVolumeBreakoutSignalEngine",
        "SessionRangeBreakoutSignalEngine",
        "HTFSwingFailureEngine",
        "LongShortRatioExtremeEngine",
        "LongShortRatioFlatFundingEngine",
        "FearGreedExtremeEngine",
    ]
    assert plugins[0].stage == "signal_functions"
    assert plugins[0].plugin_id == "KeltnerRSISignalEngine"
    assert type(plugins[0].engine).__name__ == "KeltnerRSISignalEngine"


def test_entry_signal_plugins_explicit_off(monkeypatch):
    for _f, _class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS:
        monkeypatch.setenv(_f, "0")
    assert bot._build_entry_signal_plugins_from_registry() == []


def test_entry_signal_plugins_follow_independent_env_flags(monkeypatch):
    for flag, _class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS:
        monkeypatch.setenv(flag, "0")
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LIQUIDITY_GAP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CROWDED_SQUEEZE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_DONCHIAN_VOLUME_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED", "1")

    engines = bot._build_entry_signal_plugins_from_registry()

    assert _engine_class_names(engines) == [
        "KeltnerRSISignalEngine",
        "Scalp1mAlmaSignalEngine",
        "LiquidityGapSignalEngine",
        "CrowdedSqueezeSignalEngine",
        "DonchianVolumeBreakoutSignalEngine",
        "SessionRangeBreakoutSignalEngine",
    ]


def test_entry_plugin_new_three_independent_flags(monkeypatch):
    """#16 신규 REST 3종 (HTFSwingFailure / LongShortRatio / FearGreed) 독립 플래그."""
    for _f, _class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS:
        monkeypatch.setenv(_f, "0")
    monkeypatch.setenv("CRYPTO_HTF_SWING_FAILURE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_LONG_SHORT_RATIO_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_FEAR_GREED_ENABLED", "1")
    assert _engine_class_names(bot._build_entry_signal_plugins_from_registry()) == [
        "HTFSwingFailureEngine",
        "LongShortRatioExtremeEngine",
        "FearGreedExtremeEngine",
    ]


def test_append_entry_signal_plugins_preserves_base_and_deduplicates():
    base = [KeltnerRSISignalEngine()]
    plugins = [
        KeltnerRSISignalEngine(),
        Scalp1mAlmaSignalEngine(),
        LiquidityGapSignalEngine(),
        CrowdedSqueezeSignalEngine(),
        DonchianVolumeBreakoutSignalEngine(),
        SessionRangeBreakoutSignalEngine(),
    ]

    merged = bot._append_entry_signal_plugins(base, plugins)

    assert merged[0] is base[0]
    assert _engine_class_names(merged) == [
        "KeltnerRSISignalEngine",
        "Scalp1mAlmaSignalEngine",
        "LiquidityGapSignalEngine",
        "CrowdedSqueezeSignalEngine",
        "DonchianVolumeBreakoutSignalEngine",
        "SessionRangeBreakoutSignalEngine",
    ]


def test_entry_signal_plugin_delegates_evaluate():
    class _Engine:
        def evaluate(self, snapshot):
            return ("signal", snapshot)

    plugin = EntrySignalPlugin(
        plugin_id="StubPlugin",
        env_key="CRYPTO_STUB_ENABLED",
        engine=_Engine(),
    )

    assert plugin.evaluate("snapshot") == ("signal", "snapshot")


def test_scan_runtime_uses_entry_plugins_after_preset_filtering():
    source = inspect.getsource(bot._run_scan_once_impl)

    assert "_build_entry_signal_plugins_from_registry()" in source
    assert "_append_entry_signal_plugins(_all_engines, _entry_plugin_engines)" in source
    assert "_append_entry_signal_plugins(preset_engines, _entry_plugin_engines)" in source


def test_ws_kline_consumer_registers_alma_scalp_engine():
    source = inspect.getsource(bot._ws_kline_consumer)

    assert "Scalp1mAlmaSignalEngine" in source
    assert "sig_alma = scalp_alma.evaluate(ws_snap)" in source


# [B5 제거] persona/llm/floor "before execution" 순서 테스트 5종 삭제 — 즉시진입(execute_signal)
# 경로가 zone-entry 단일화로 폐기됨(legacy). persona/llm/floor 변환은 zone-style 에선 dead-output
# (선재) — zone 경로 배선/제거는 별도 followup. 엔진 등록 테스트(위)는 유지.
