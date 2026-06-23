"""AB-0031 / IMP-377 §3 — Regime-conditional 엔진 스위칭(ADX×vol-state) 테스트."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from engine.observe.scanner.market_data import Candle
from engine.decide.signal.regime_engine_gate import (
    _classify, evaluate_regime_fit, regime_engine_gate_enabled,
)

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _range_1h():
    return [Candle(_N + timedelta(hours=i), 100 + 1.5 * math.sin(i / 2.5),
                   100 + 1.5 * math.sin(i / 2.5) + 0.4, 100 + 1.5 * math.sin(i / 2.5) - 0.4,
                   100 + 1.5 * math.sin(i / 2.5), 1000.0) for i in range(40)]


def _trend_1h():
    return [Candle(_N + timedelta(hours=i), 100 + i * 1.5, 100 + i * 1.5 + 0.5,
                   100 + i * 1.5 - 0.5, 100 + i * 1.5, 1000.0) for i in range(40)]


def _snap(candles, vol_state="normal"):
    return SimpleNamespace(candles_1h=candles, vol_state=vol_state)


class TestClassify:
    def test_trend(self):
        assert _classify("TrendPullback") == "trend"
        assert _classify("DonchianVolumeBreakout") == "trend"

    def test_mr(self):
        assert _classify("CrowdedSqueeze") == "mr"
        assert _classify("VWAPBandReversion") == "mr"

    def test_neutral(self):
        assert _classify("FVGSignal") == "neutral"
        assert _classify("UnknownEngine") == "neutral"

    def test_low_tf_scalp_exempt(self):
        # Codex S2: 1m/3m scalp 은 1h ADX 부적합 → neutral(미억제)
        assert _classify("Scalp1m") == "neutral"
        assert _classify("Scalp1mAlma") == "neutral"
        assert _classify("Scalp3m") == "neutral"


class TestEnabled:
    def test_default_enabled(self, monkeypatch):
        monkeypatch.delenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", raising=False)
        assert regime_engine_gate_enabled() is True

    def test_off_flag(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "0")
        assert regime_engine_gate_enabled() is False


class TestEvaluate:
    def test_default_on_suppresses_and_blocks(self, monkeypatch):
        monkeypatch.delenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", raising=False)
        decision = evaluate_regime_fit(_snap(_range_1h()), "TrendPullback")
        assert decision.suppress is True
        assert decision.should_block is True   # R9: default ON = live block

    def test_off_no_suppress(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "0")
        d = evaluate_regime_fit(_snap(_range_1h()), "TrendPullback")
        assert d.suppress is False and d.should_block is False and d.reason == "off"

    def test_trend_engine_in_range_suppressed(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        d = evaluate_regime_fit(_snap(_range_1h()), "TrendPullback")
        assert d.suppress is True and d.should_block is True
        assert d.reason == "trend_in_range"

    def test_mr_engine_in_trend_suppressed(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        d = evaluate_regime_fit(_snap(_trend_1h()), "CrowdedSqueeze")
        assert d.suppress is True and d.reason == "mr_in_trend"

    def test_mr_in_choppy_expansion_suppressed(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        d = evaluate_regime_fit(_snap(_range_1h(), vol_state="panic"), "CrowdedSqueeze")
        assert d.suppress is True and d.reason == "mr_in_choppy_expansion"

    def test_trend_engine_in_trend_ok(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        d = evaluate_regime_fit(_snap(_trend_1h()), "TrendPullback")
        assert d.suppress is False and d.reason == "regime_fit_ok"

    def test_mr_engine_in_range_calm_ok(self, monkeypatch):
        # MR + range + calm = MR 의 home → 미억제
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        d = evaluate_regime_fit(_snap(_range_1h(), vol_state="normal"), "CrowdedSqueeze")
        assert d.suppress is False

    def test_neutral_engine_never_suppressed(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        assert evaluate_regime_fit(_snap(_range_1h()), "FVGSignal").suppress is False

    def test_adx_insufficient_no_suppress(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_REGIME_ENGINE_GATE_ENABLED", "1")
        d = evaluate_regime_fit(_snap(_range_1h()[:10]), "TrendPullback")
        assert d.suppress is False and d.reason == "adx_insufficient"
