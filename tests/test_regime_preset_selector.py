"""IMP-021/362: RegimePresetSelector 단위 테스트.

IMP-362: regime 산출이 macro_regime_provider SSOT 로 통합되어, selector 는
그 provider 를 위임 소비한다. 따라서 mock 은 provider 가 호출하는
trade.observe.macro_bias.compute_macro_bias 를 patch 한다(selector 자체는 더 이상
compute_macro_bias 를 직접 참조하지 않음).
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from engine.decide.signal.regime_preset_selector import RegimePresetSelector, get_regime_adjusted_preset


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _make_selector() -> RegimePresetSelector:
    """캐시 초기화된 신규 selector."""
    s = RegimePresetSelector()
    s.reset_cache()
    return s


def _mock_macro(risk_regime: str):
    """compute_macro_bias 반환값 mock."""
    return {"risk_regime": risk_regime, "reasons": [f"mock:{risk_regime}"]}


# ── 비활성 ────────────────────────────────────────────────────────────────────

class TestDisabled:
    def test_disabled_returns_base_preset(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "0")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("OFF")):
            result = sel.get_preset("BTCUSDT", "TRIPLE_CROWN")
        assert result == "TRIPLE_CROWN"


# ── ON / NEUTRAL 레짐 ─────────────────────────────────────────────────────────

class TestOnNeutralRegime:

    def test_on_regime_keeps_base_preset(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("ON")):
            result = sel.get_preset("BTCUSDT", "TRIPLE_CROWN")
        assert result == "TRIPLE_CROWN"

    def test_neutral_regime_keeps_base_preset(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("NEUTRAL")):
            result = sel.get_preset("ETHUSDT", "ETH_CROWN")
        assert result == "ETH_CROWN"


# ── OFF 레짐 ──────────────────────────────────────────────────────────────────

class TestOffRegime:

    def test_off_regime_switches_to_core(self, monkeypatch):
        """risk_regime=OFF → CORE 프리셋 반환."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_REGIME_OFF_PRESET", "CORE")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("OFF")):
            result = sel.get_preset("BTCUSDT", "TRIPLE_CROWN")
        assert result == "CORE"

    def test_off_regime_custom_off_preset(self, monkeypatch):
        """CRYPTO_REGIME_OFF_PRESET=TREND_HUNTER → TREND_HUNTER 반환."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_REGIME_OFF_PRESET", "TREND_HUNTER")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("OFF")):
            result = sel.get_preset("ETHUSDT", "ETH_CROWN")
        assert result == "TREND_HUNTER"

    def test_off_same_preset_no_switch_log(self, monkeypatch):
        """OFF 프리셋이 base_preset과 같으면 전환 없이 동일 반환."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_REGIME_OFF_PRESET", "CORE")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("OFF")):
            # base_preset이 이미 CORE → 전환 동작 없음, 그대로 반환
            result = sel.get_preset("BTCUSDT", "CORE")
        assert result == "CORE"


# ── 캐시 동작 ─────────────────────────────────────────────────────────────────

class TestCache:

    def test_regime_cached_within_ttl(self, monkeypatch):
        """TTL 내에는 macro_bias 재조회 없음."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_REGIME_CACHE_TTL_SEC", "300")
        sel = _make_selector()
        call_count = {"n": 0}

        def _mock(*args, **kwargs):
            call_count["n"] += 1
            return _mock_macro("NEUTRAL")

        with patch("trade.observe.macro_bias.compute_macro_bias", side_effect=_mock):
            sel.get_preset("BTCUSDT", "TRIPLE_CROWN")
            sel.get_preset("ETHUSDT", "ETH_CROWN")
            sel.get_preset("SOLUSDT", "SOL_CROWN")

        # macro_bias는 1회만 호출 (캐시 히트)
        assert call_count["n"] == 1

    def test_reset_cache_forces_refresh(self, monkeypatch):
        """reset_cache() 후 다음 호출 시 재조회."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        sel = _make_selector()
        call_count = {"n": 0}

        def _mock(*args, **kwargs):
            call_count["n"] += 1
            return _mock_macro("ON")

        with patch("trade.observe.macro_bias.compute_macro_bias", side_effect=_mock):
            sel.get_preset("BTCUSDT", "TRIPLE_CROWN")
            sel.reset_cache()
            sel.get_preset("BTCUSDT", "TRIPLE_CROWN")

        assert call_count["n"] == 2

    def test_macro_bias_failure_graceful_fallback(self, monkeypatch):
        """compute_macro_bias 실패 → NEUTRAL fallback → base_preset 유지."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        sel = _make_selector()

        with patch("trade.observe.macro_bias.compute_macro_bias",
                   side_effect=RuntimeError("network error")):
            result = sel.get_preset("BTCUSDT", "TRIPLE_CROWN")

        # 실패해도 base_preset 반환 (NEUTRAL 처리)
        assert result == "TRIPLE_CROWN"


# ── current_regime ────────────────────────────────────────────────────────────

class TestCurrentRegime:

    def test_current_regime_initial(self):
        sel = _make_selector()
        assert sel.current_regime() == "NEUTRAL"

    def test_current_regime_after_fetch(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        sel = _make_selector()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("OFF")):
            sel.get_preset("BTCUSDT", "TRIPLE_CROWN")
        assert sel.current_regime() == "OFF"


# ── 모듈 레벨 함수 ────────────────────────────────────────────────────────────

class TestModuleLevelFunction:

    def test_get_regime_adjusted_preset_off(self, monkeypatch):
        """모듈 싱글톤 함수도 동일하게 동작."""
        monkeypatch.setenv("CRYPTO_REGIME_SWITCHING_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_REGIME_OFF_PRESET", "CORE")
        from engine.decide.signal import regime_preset_selector as rps
        rps._selector.reset_cache()
        with patch("trade.observe.macro_bias.compute_macro_bias",
                   return_value=_mock_macro("OFF")):
            result = get_regime_adjusted_preset("BTCUSDT", "TRIPLE_CROWN")
        assert result == "CORE"
