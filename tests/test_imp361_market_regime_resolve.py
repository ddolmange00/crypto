"""IMP-361/362: _resolve_market_regime + macro_regime_provider SSOT 체인 테스트.

IMP-361 버그: compute_macro_bias() 는 dict 인데 `getattr(bias,"risk_regime","")`
속성 접근 → 항상 "neutral". IMP-362: regime SSOT 를 macro_regime_provider 로 통합 →
`_resolve_market_regime()` 는 provider.threshold_regime 위임. 여기서는 market_data
→ provider → macro_bias 전체 체인이 risk_regime 을 올바로 소문자 매핑하는지 +
None/빈dict/예외/플래그 OFF fallback 을 검증한다.
"""

from __future__ import annotations

import pytest

import trade.observe.macro_bias as macro_bias
import trade.observe.macro_regime_provider as provider
from trade.observe.scanner.market_data import _resolve_market_regime


@pytest.fixture(autouse=True)
def _reset_provider(monkeypatch):
    """각 테스트 전 provider SSOT 캐시 비우고 플래그 기본(ON) 보장."""
    monkeypatch.delenv("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED", raising=False)
    provider.reset_cache()
    yield
    provider.reset_cache()


def _patch_bias(monkeypatch, value):
    monkeypatch.setattr(macro_bias, "compute_macro_bias", lambda *a, **k: value)


def test_regime_on_maps_lowercase(monkeypatch):
    _patch_bias(monkeypatch, {"risk_regime": "ON", "reasons": ()})
    assert _resolve_market_regime() == "on"


def test_regime_off_maps_lowercase(monkeypatch):
    _patch_bias(monkeypatch, {"risk_regime": "OFF", "reasons": ()})
    assert _resolve_market_regime() == "off"


def test_regime_neutral_maps_lowercase(monkeypatch):
    _patch_bias(monkeypatch, {"risk_regime": "NEUTRAL", "reasons": ()})
    assert _resolve_market_regime() == "neutral"


def test_unknown_regime_falls_back_neutral(monkeypatch):
    _patch_bias(monkeypatch, {"risk_regime": "WEIRD"})
    assert _resolve_market_regime() == "neutral"


def test_none_bias_falls_back_neutral(monkeypatch):
    _patch_bias(monkeypatch, None)
    assert _resolve_market_regime() == "neutral"


def test_empty_dict_falls_back_neutral(monkeypatch):
    _patch_bias(monkeypatch, {})
    assert _resolve_market_regime() == "neutral"


def test_missing_risk_regime_key_falls_back_neutral(monkeypatch):
    _patch_bias(monkeypatch, {"reasons": ("x",)})
    assert _resolve_market_regime() == "neutral"


def test_compute_raises_falls_back_neutral(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(macro_bias, "compute_macro_bias", _boom)
    assert _resolve_market_regime() == "neutral"


def test_flag_off_pins_neutral_even_for_on(monkeypatch):
    # 플래그 OFF → provider 가 compute 없이 neutral 고정 (롤백 경로).
    _patch_bias(monkeypatch, {"risk_regime": "ON"})
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED", "0")
    assert _resolve_market_regime() == "neutral"


def test_flag_on_explicit(monkeypatch):
    _patch_bias(monkeypatch, {"risk_regime": "OFF"})
    monkeypatch.setenv("CRYPTO_MACRO_REGIME_RESOLVE_ENABLED", "1")
    assert _resolve_market_regime() == "off"
