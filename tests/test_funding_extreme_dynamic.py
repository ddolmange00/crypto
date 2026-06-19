"""AB-0027 / IMP-377 D2 — funding_extreme 동적 임계 테스트."""
from __future__ import annotations

from engine.decide.signal.threshold_resolver import (
    resolve, funding_extreme_dynamic_enabled,
)


class TestFundingExtremeCells:
    def test_neutral_baseline(self):
        assert resolve("BTCUSDT", "scalp", "neutral")["funding_extreme"] == 0.0005

    def test_on_higher_than_off(self):
        on = resolve("BTCUSDT", "scalp", "on")["funding_extreme"]
        off = resolve("BTCUSDT", "scalp", "off")["funding_extreme"]
        assert on > off                       # 과열장 높은 바, risk-off 낮은 바

    def test_small_alt_higher_than_btc(self):
        btc = resolve("BTCUSDT", "scalp", "on")["funding_extreme"]
        alt = resolve("RANDOMUSDT", "scalp", "on")["funding_extreme"]  # small_alt tier
        assert alt > btc                      # 알트 funding swing 큼 → 높은 바


class TestFundingExtremeVolState:
    def test_panic_raises_funding_bar(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        base = resolve("BTCUSDT", "scalp", "neutral")["funding_extreme"]
        panic = resolve("BTCUSDT", "scalp", "neutral", vol_state="panic")["funding_extreme"]
        assert panic > base                   # 고변동 = 높은 funding swing → 높은 바

    def test_clamp(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
        fe = resolve("RANDOMUSDT", "scalp", "on", vol_state="panic")["funding_extreme"]
        assert 0.0001 <= fe <= 0.01


class TestFundingDynamicFlag:
    def test_flag_default_on(self, monkeypatch):
        monkeypatch.delenv("CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED", raising=False)
        assert funding_extreme_dynamic_enabled() is True

    def test_flag_on(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED", "1")
        assert funding_extreme_dynamic_enabled() is True
