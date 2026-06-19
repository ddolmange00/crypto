"""IMP-056/057/058 단위 테스트.

IMP-056: Alt/BTC 상대강도 (alt_relative_strength.py)
IMP-057: VWAP 위치 → confluence score 가산 (vwap.py + confluence.py)
IMP-058: Small-alt 거래량 3x 하드블록 + 숏 스퀴즈 방어 (alt_gate.py)
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from engine.decide.signal.alt_specific.alt_relative_strength import (
    AltBtcRsResult,
    compute_alt_btc_rs,
)


@pytest.fixture(autouse=True)
def _disable_phase_2d_hard_gate_for_imp058_tests(monkeypatch):
    monkeypatch.setenv("CRYPTO_PHASE_2D_SMALL_ALT_HARD_GATE_ENABLED", "0")


# ── 헬퍼 ─────────────────────────────────────────────────────────────────────

def _candle(close: float):
    c = MagicMock()
    c.close = close
    c.high = close * 1.001
    c.low = close * 0.999
    c.open = close
    c.volume = 100.0
    c.timestamp = datetime(2026, 5, 23, tzinfo=timezone.utc)
    return c


def _candles(prices: list[float]):
    return [_candle(p) for p in prices]


# ── IMP-056: Alt/BTC 상대강도 ─────────────────────────────────────────────────

class TestAltBtcRelativeStrength:

    def test_insufficient_data_returns_neutral(self):
        result = compute_alt_btc_rs(_candles([100] * 5), _candles([50000] * 5))
        assert result.insufficient_data is True
        assert result.trend == "neutral"

    def test_empty_candles_returns_neutral(self):
        result = compute_alt_btc_rs([], [])
        assert result.insufficient_data is True

    def test_rs_rising_trend(self):
        """Alt 가격 상승 + BTC 횡보 → RS 상승 → trend='up'."""
        # Alt: 100 → 110 (10% 상승)
        alt = _candles([100, 101, 103, 105, 107, 108, 109, 110, 111, 112, 113, 114, 115])
        # BTC: 50000 고정 (횡보)
        btc = _candles([50000] * 13)
        result = compute_alt_btc_rs(alt, btc)
        assert result.trend == "up"
        assert result.rs_5bar_change_pct is not None
        assert result.rs_5bar_change_pct > 0
        assert result.insufficient_data is False

    def test_rs_falling_trend(self):
        """Alt 가격 하락 + BTC 횡보 → RS 하락 → trend='down'."""
        alt = _candles([100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 90, 89, 88])
        btc = _candles([50000] * 13)
        result = compute_alt_btc_rs(alt, btc)
        assert result.trend == "down"
        assert result.rs_5bar_change_pct is not None
        assert result.rs_5bar_change_pct < 0

    def test_btc_rising_same_rate_neutral(self):
        """Alt와 BTC 같은 비율 상승 → RS 불변 → trend='neutral'."""
        # 동일 비율 상승: RS 고정
        prices = [100 * (1.001 ** i) for i in range(13)]
        alt = _candles(prices)
        btc = _candles([50000 * (1.001 ** i) for i in range(13)])
        result = compute_alt_btc_rs(alt, btc)
        # RS 거의 고정 → neutral
        assert result.trend == "neutral"

    def test_strong_flag_set_when_large_change(self):
        """RS 변화율 ≥ 0.5% → strong=True."""
        alt = _candles([100, 101, 103, 105, 108, 110, 112, 115, 118, 120, 122, 125, 128])
        btc = _candles([50000] * 13)
        result = compute_alt_btc_rs(alt, btc)
        assert result.strong is True

    def test_rs_current_populated(self):
        alt = _candles([100] * 13)
        btc = _candles([50000] * 13)
        result = compute_alt_btc_rs(alt, btc)
        if not result.insufficient_data:
            assert result.rs_current is not None
            assert abs(result.rs_current - 100 / 50000) < 1e-6


# ── IMP-058: Small-alt 거래량 3x 하드블록 ────────────────────────────────────

class TestSmallAltVolGate:

    def _make_snapshot(self, rvol: float, side: str = "long", funding: float = 0.0):
        """alt_gate 호출용 snapshot mock."""
        snap = MagicMock()
        snap.symbol = "DOGEUSDT"
        snap.funding_rate = funding
        snap.open_interest_change_pct = 0.0
        snap.long_short_ratio = 1.0

        # RVOL 계산: _compute_rvol는 마지막 봉 / 직전 N봉 평균
        # 마지막 봉 volume = rvol * mean_volume
        vols = [100.0] * 20  # 20봉 평균 = 100
        vols.append(rvol * 100.0)  # 마지막 봉
        candles = []
        for v in vols:
            c = MagicMock()
            c.volume = v
            c.close = 0.1
            c.high = 0.101
            c.low = 0.099
            c.open = 0.1
            candles.append(c)
        snap.candles_15m = candles
        snap.candles_1h = candles[:20]
        snap.candles_4h = []
        snap.candles_1d = []

        # orderbook stub
        ob = {"bid_volumes": [10.0] * 10, "ask_volumes": [10.0] * 10,
              "bids": [], "asks": []}
        snap.orderbook = ob
        return snap

    def _make_signal(self, side: str = "long", score: int = 75):
        sig = MagicMock()
        sig.symbol = "DOGEUSDT"
        sig.side = side
        sig.analysis_score = score
        return sig

    def _make_btc_snapshot(self):
        snap = MagicMock()
        snap.symbol = "BTCUSDT"
        c1 = MagicMock(); c1.close = 65000.0
        c2 = MagicMock(); c2.close = 65000.0
        snap.candles_15m = [c1, c2]
        snap.open_interest_change_pct = None
        return snap

    def test_vol_below_3x_blocks(self, monkeypatch):
        """RVOL < 3.0 → 차단."""
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "3.0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
        from engine.decide.signal.alt_gate import evaluate_alt_gate
        snap = self._make_snapshot(rvol=1.5)
        result = evaluate_alt_gate(self._make_signal(), snap, self._make_btc_snapshot())
        assert result.passed is False
        assert "vol_gate" in result.block_reason

    def test_vol_above_3x_passes_gate(self, monkeypatch):
        """RVOL ≥ 3.0 → 거래량 게이트 통과 (alt_score에 따라 결정)."""
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "3.0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
        from engine.decide.signal.alt_gate import evaluate_alt_gate
        snap = self._make_snapshot(rvol=4.0)
        result = evaluate_alt_gate(self._make_signal(score=80), snap, self._make_btc_snapshot())
        # vol_gate block_reason이 없어야 함 (통과)
        assert "vol_gate" not in result.block_reason

    def test_vol_gate_disabled(self, monkeypatch):
        """CRYPTO_SMALL_ALT_VOL_GATE_ENABLED=0 → 거래량 체크 안 함."""
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
        from engine.decide.signal.alt_gate import evaluate_alt_gate
        snap = self._make_snapshot(rvol=0.5)  # 극단 낮음이지만 게이트 비활성
        result = evaluate_alt_gate(self._make_signal(score=80), snap, self._make_btc_snapshot())
        assert "vol_gate" not in result.block_reason

    def test_short_squeeze_guard_blocks(self, monkeypatch):
        """RVOL ≥ 5 + BTC 중립 → 숏 차단 (스퀴즈 방어)."""
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "1")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "3.0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "1")
        from engine.decide.signal.alt_gate import evaluate_alt_gate
        snap = self._make_snapshot(rvol=6.0)
        btc = self._make_btc_snapshot()
        # BTC 중립 (close 같음 → neutral)
        result = evaluate_alt_gate(self._make_signal(side="short", score=80), snap, btc)
        assert result.passed is False
        assert "short_squeeze" in result.block_reason

    def test_short_squeeze_guard_disabled(self, monkeypatch):
        """CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED=0 → 숏 스퀴즈 체크 안 함."""
        monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_GATE_ENABLED", "0")
        monkeypatch.setenv("CRYPTO_SMALL_ALT_SHORT_GUARD_ENABLED", "0")
        from engine.decide.signal.alt_gate import evaluate_alt_gate
        snap = self._make_snapshot(rvol=10.0)
        result = evaluate_alt_gate(self._make_signal(side="short", score=80), snap, self._make_btc_snapshot())
        assert "short_squeeze" not in result.block_reason
