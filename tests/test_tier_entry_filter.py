"""IMP-059: tier_entry_filter 단위 테스트 — RSI 범위 + ADX 강도 필터."""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.decide.signal.tier_entry_filter import score_rsi_tier, check_adx_tier
from engine.decide.signal.tier_classifier import TIER_BTC, TIER_MAJOR_ALT, TIER_SMALL_ALT


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _candle(close: float, high: float = None, low: float = None):
    c = MagicMock()
    c.close = close
    c.high = high or close * 1.005
    c.low = low or close * 0.995
    c.open = close
    c.volume = 1000.0
    c.timestamp = datetime(2026, 5, 23, tzinfo=timezone.utc)
    return c


def _snapshot_with_rsi(rsi_value: float, n_candles: int = 30) -> object:
    """RSI를 특정 값으로 patch할 수 있는 snapshot mock."""
    snap = MagicMock()
    snap.candles_15m = [_candle(100.0)] * n_candles
    return snap


def _snapshot_with_adx(adx_value: float, n_candles: int = 40) -> object:
    snap = MagicMock()
    snap.candles_15m = [_candle(100.0)] * n_candles
    return snap


# ── RSI 범위 스코어링 ──────────────────────────────────────────────────────────

class TestScoreRsiTier:

    def test_disabled_returns_zero(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "0")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=80.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(80), TIER_BTC, "long")
        assert delta == 0

    def test_btc_long_optimal_zone_no_penalty(self, monkeypatch):
        """BTC 롱, RSI=55 (45~68 구간) → 패널티 없음."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=55.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(55), TIER_BTC, "long")
        assert delta == 0
        assert reason == ""

    def test_btc_long_overbought_penalty(self, monkeypatch):
        """BTC 롱, RSI=80 (>68) → 패널티 발생."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=80.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(80), TIER_BTC, "long")
        assert delta < 0
        assert "overbought" in reason
        assert "btc" in reason

    def test_btc_long_oversold_penalty(self, monkeypatch):
        """BTC 롱, RSI=30 (<45) → 패널티 발생."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=30.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(30), TIER_BTC, "long")
        assert delta < 0
        assert "oversold" in reason

    def test_btc_short_optimal_zone_no_penalty(self, monkeypatch):
        """BTC 숏, RSI=44 (32~55) → 패널티 없음."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=44.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(44), TIER_BTC, "short")
        assert delta == 0

    def test_btc_short_rsi_too_high_penalty(self, monkeypatch):
        """BTC 숏, RSI=70 (>55) → 패널티."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=70.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(70), TIER_BTC, "short")
        assert delta < 0

    def test_major_alt_long_optimal_no_penalty(self, monkeypatch):
        """Major alt 롱, RSI=60 (48~72) → 패널티 없음."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=60.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(60), TIER_MAJOR_ALT, "long")
        assert delta == 0

    def test_major_penalty_lower_than_btc(self, monkeypatch):
        """RSI 동일 이탈 시 Major 패널티 < BTC 패널티 (BTC가 더 엄격)."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        rsi = 80.0
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=rsi):
            delta_btc, _ = score_rsi_tier(_snapshot_with_rsi(rsi), TIER_BTC, "long")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=rsi):
            delta_major, _ = score_rsi_tier(_snapshot_with_rsi(rsi), TIER_MAJOR_ALT, "long")
        assert abs(delta_btc) >= abs(delta_major)

    def test_small_alt_long_wide_range(self, monkeypatch):
        """Small alt 롱, RSI=75 (50~80 허용) → 패널티 없음."""
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_rsi", return_value=75.0):
            delta, reason = score_rsi_tier(_snapshot_with_rsi(75), TIER_SMALL_ALT, "long")
        assert delta == 0

    def test_insufficient_candles_returns_zero(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_RSI_TIER_FILTER_ENABLED", "1")
        snap = MagicMock()
        snap.candles_15m = [_candle(100.0)] * 5  # 부족
        delta, reason = score_rsi_tier(snap, TIER_BTC, "long")
        assert delta == 0


# ── ADX 추세 강도 필터 ──────────────────────────────────────────────────────────

class TestCheckAdxTier:

    def test_disabled_no_block(self, monkeypatch):
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "0")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=5.0):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(5), TIER_BTC)
        assert hard_block is False
        assert delta == 0

    def test_btc_adx_below_threshold_hard_block(self, monkeypatch):
        """BTC ADX=12 < 18 → 하드블록."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=12.0):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(12), TIER_BTC)
        assert hard_block is True
        assert "btc" in reason
        assert delta == 0

    def test_btc_adx_above_threshold_pass(self, monkeypatch):
        """BTC ADX=25 ≥ 18 → 통과."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=25.0):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(25), TIER_BTC)
        assert hard_block is False
        assert delta == 0

    def test_major_adx_below_threshold_soft_penalty(self, monkeypatch):
        """Major alt ADX=14 < 20 → 하드블록 없음, -5pt 패널티."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=14.0):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(14), TIER_MAJOR_ALT)
        assert hard_block is False
        assert delta == -5
        assert "major" in reason

    def test_major_adx_above_threshold_no_penalty(self, monkeypatch):
        """Major alt ADX=22 ≥ 20 → 패널티 없음."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=22.0):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(22), TIER_MAJOR_ALT)
        assert hard_block is False
        assert delta == 0

    def test_small_alt_no_filter(self, monkeypatch):
        """Small alt → ADX 필터 없음 (폭발형은 ADX 무시)."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=5.0):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(5), TIER_SMALL_ALT)
        assert hard_block is False
        assert delta == 0

    def test_insufficient_candles_graceful(self, monkeypatch):
        """봉 부족 → 그레이스풀 디그레이데이션."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        snap = MagicMock()
        snap.candles_15m = [_candle(100.0)] * 10  # 부족
        hard_block, delta, reason = check_adx_tier(snap, TIER_BTC)
        assert hard_block is False  # 데이터 없으면 차단 안 함

    def test_adx_none_graceful(self, monkeypatch):
        """ADX 계산 실패 → 차단 안 함."""
        monkeypatch.setenv("CRYPTO_ADX_TIER_FILTER_ENABLED", "1")
        with patch("engine.decide.signal.tier_entry_filter._compute_adx", return_value=None):
            hard_block, delta, reason = check_adx_tier(_snapshot_with_adx(0), TIER_BTC)
        assert hard_block is False
