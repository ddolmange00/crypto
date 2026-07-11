"""Unit tests for Day5mSignalEngine — Supertrend flip + volume burst."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.day_5m_signal import Day5mSignalEngine, _supertrend


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


def _mock_analysis(score=60, sltp_mult=1.0, block_long=False, block_short=False, verdict="ALLOW_LONG"):
    mock_vol = MagicMock()
    mock_vol.sltp_multiplier = sltp_mult
    mock_a = MagicMock()
    mock_a.verdict = verdict
    mock_a.score = score
    mock_a.reasons = ()
    mock_a.volatility = mock_vol
    mock_a.block_long = block_long
    mock_a.block_short = block_short
    return mock_a


def _snapshot(candles_15m, symbol="BTCUSDT"):
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_15m[-1].close,
        funding_rate=0.0001,
        candles_15m=candles_15m,
        candles_1h=[],
    )


def _build_st_bull_flip_series():
    """Downtrend (Supertrend "short") then sharp reversal that flips ST→long
    on the LAST bar.

    50 baseline bars trending down 100→80, then last bar shoots up to 95.
    With ST(10,3) this creates a clean bear→bull flip on bar[-1].
    """
    candles = []
    base_vol = 1000.0
    # 50 bars sliding 100 → 80
    for i in range(50):
        ts = _NOW - timedelta(minutes=15 * (51 - i))
        p = 100.0 - (i * 0.4)  # gentle decline
        candles.append(_candle(ts, p + 0.3, p + 0.5, p - 0.5, p, base_vol))
    # Last bar: huge reversal to 95
    ts = _NOW
    candles.append(_candle(ts, 80.0, 96.0, 79.5, 95.0, base_vol * 3.0))
    return candles


def _build_st_bear_flip_series():
    candles = []
    base_vol = 1000.0
    for i in range(50):
        ts = _NOW - timedelta(minutes=15 * (51 - i))
        p = 80.0 + (i * 0.4)
        candles.append(_candle(ts, p - 0.3, p + 0.5, p - 0.5, p, base_vol))
    ts = _NOW
    candles.append(_candle(ts, 100.0, 100.5, 84.0, 85.0, base_vol * 3.0))
    return candles


def test_supertrend_helper_basic():
    """Sanity: _supertrend produces aligned long/short labels."""
    candles = _build_st_bull_flip_series()
    line, trend = _supertrend(candles, 10, 3.0)
    assert len(line) == len(trend)
    assert len(trend) >= 2
    # The penultimate state should be short (downtrend), final should be long.
    assert trend[-2] == "short"
    assert trend[-1] == "long"


def test_bull_supertrend_flip_long():
    candles = _build_st_bull_flip_series()
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "Day5m"
    assert sig.trade_style == "day"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_bear_supertrend_flip_short():
    candles = _build_st_bear_flip_series()
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60, verdict="ALLOW_SHORT")):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 >= sig.take_profit_2


def test_volume_below_threshold_rejects_flip():
    """ST flip exists but volume on final bar is below threshold."""
    candles = _build_st_bull_flip_series()
    # Reset last bar volume to baseline.
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, 1000.0)
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_no_flip_returns_none():
    """Smooth trend with no flip on the last bar → no signal."""
    candles = []
    base_vol = 1000.0
    for i in range(60):
        ts = _NOW - timedelta(minutes=15 * (60 - i))
        p = 100.0 + i * 0.1
        candles.append(_candle(ts, p - 0.2, p + 0.3, p - 0.4, p, base_vol))
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_block_long_vetos_bull_flip():
    candles = _build_st_bull_flip_series()
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(block_long=True)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_env_flag_disables(monkeypatch):
    candles = _build_st_bull_flip_series()
    monkeypatch.setenv("CRYPTO_DAY_5M_ENABLED", "0")
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_imp329_emits_setup_conditions_and_passes_cond_sat():
    """IMP-329: Day5m 이 supertrend_flip(1.0) + volume_confirm 을 emit →
    setup_quality 가 generic 15m 측정봉 대신 이 값 사용 → cond_sat 통과
    (5m 신호인데 15m generic 으로 cond_sat 0.2 오차단되던 문제 해소)."""
    candles = _build_st_bull_flip_series()
    snap = _snapshot(candles)
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    sc = sig.setup_conditions
    assert sc is not None
    assert sc["supertrend_flip"] == 1.0          # 신호 발생 = flip 확정
    assert 0.0 <= sc["volume_confirm"] <= 1.0    # vol_mult 정규화 강도
    # 측정봉 정합 → cond_sat ≥ cond_min(0.5) 통과
    from engine.execute.execution.setup_quality_gate import condition_satisfaction, cond_min
    assert condition_satisfaction(sig, snap) >= cond_min()


def test_imp329_day5m_profile_uses_supertrend_flip():
    """Day5m key_conditions 가 보조조건 volume_surge 단일이 아니라 주신호
    supertrend_flip 을 반영하도록 재설계됐는지 가드."""
    from engine.decide.signal.engine_profile import get_profile
    prof = get_profile("Day5m")
    assert "supertrend_flip" in prof.key_conditions
    assert "volume_confirm" in prof.key_conditions
    assert "volume_surge" not in prof.key_conditions  # 옛 부적합 단일조건 제거


# ── RC-1 HTF 정렬 게이트 배선 검증 (진단 2026-07-06) ──────────────────────

def _htf_candles(direction: str, n: int = 60):
    out = []
    for i in range(n):
        p = 100.0 + (i * 0.3 if direction == "up" else -i * 0.3)
        ts = _NOW - timedelta(hours=(n - i))
        out.append(_candle(ts, p, p + 0.2, p - 0.2, p, 1000.0))
    return out


def _snapshot_htf(candles_15m, candles_1h, symbol="BTCUSDT"):
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_15m[-1].close,
        funding_rate=0.0001,
        candles_15m=candles_15m,
        candles_1h=candles_1h,
    )


def test_htf_counter_1h_rejects_bull_flip():
    """5m bull flip 이 1h 하락추세 역행 → RC-1 게이트 차단(배선 확인)."""
    candles = _build_st_bull_flip_series()
    snap = _snapshot_htf(candles, _htf_candles("down"))
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_htf_aligned_1h_allows_bull_flip():
    """5m bull flip + 1h 상승추세 정렬 → 발화."""
    candles = _build_st_bull_flip_series()
    snap = _snapshot_htf(candles, _htf_candles("up"))
    engine = Day5mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.day_5m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
