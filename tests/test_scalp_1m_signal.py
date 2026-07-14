"""Unit tests for Scalp1mSignalEngine — EMA(9/21) cross + Stoch + volume scalp."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.scalp_1m_signal import Scalp1mSignalEngine


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _enable_scalp1m(monkeypatch):
    # 엔진 폐기(default OFF, 2026-07-13 게이트 진단 −2.19R). 로직 단위테스트는 명시 enable 로 검증.
    monkeypatch.setenv("CRYPTO_SCALP_1M_ENABLED", "1")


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


def _series(count: int, base: float = 100.0, vol: float = 1000.0):
    out = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=15 * (count - i))
        out.append(_candle(ts, base, base + 0.4, base - 0.4, base, vol))
    return out


def _snapshot(candles_15m, symbol="BTCUSDT"):
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_15m[-1].close,
        funding_rate=0.0001,
        candles_15m=candles_15m,
        candles_1h=[],
    )


def _build_bull_cross_series():
    """Series engineered to fire EMA9>EMA21 cross on the LAST bar.

    Shape: 40 flat bars @ 100 → 5-bar dip to 95 → 8-bar gradual recovery
    @ +0.5/bar → final 102 push. Cross fires on the final bar; %K is
    rising and well above 20.
    """
    candles = []
    base_vol = 1000.0
    # 40 flat
    for i in range(40):
        ts = _NOW - timedelta(minutes=15 * (54 - i))
        candles.append(_candle(ts, 100.0, 100.5, 99.5, 100.0, base_vol))
    # 5-bar dip 100→95
    for k in range(5):
        p = 100.0 - (k + 1) * 1.0
        ts = _NOW - timedelta(minutes=15 * (14 - k))
        candles.append(_candle(ts, p + 0.3, p + 0.5, p - 0.3, p, base_vol))
    # 8-bar recovery from 95 @ +0.5/bar
    for k in range(8):
        p = 95.0 + (k + 1) * 0.5
        ts = _NOW - timedelta(minutes=15 * (9 - k))
        candles.append(_candle(ts, p - 0.3, p + 0.4, p - 0.4, p, base_vol))
    # Last bar = strong push to 102
    ts = _NOW
    candles.append(_candle(ts, 99.0, 102.5, 98.8, 102.0, base_vol))
    return candles


def _build_bear_cross_series():
    """Mirror: 40 flat → 5-bar rise to 105 → 8-bar gradual decline → final 98 push."""
    candles = []
    base_vol = 1000.0
    for i in range(40):
        ts = _NOW - timedelta(minutes=15 * (54 - i))
        candles.append(_candle(ts, 100.0, 100.5, 99.5, 100.0, base_vol))
    for k in range(5):
        p = 100.0 + (k + 1) * 1.0
        ts = _NOW - timedelta(minutes=15 * (14 - k))
        candles.append(_candle(ts, p - 0.3, p + 0.3, p - 0.5, p, base_vol))
    for k in range(8):
        p = 105.0 - (k + 1) * 0.5
        ts = _NOW - timedelta(minutes=15 * (9 - k))
        candles.append(_candle(ts, p + 0.3, p + 0.4, p - 0.4, p, base_vol))
    ts = _NOW
    candles.append(_candle(ts, 101.0, 101.2, 97.5, 98.0, base_vol))
    return candles


def test_bull_ema_cross_with_volume_and_stoch_long():
    candles = _build_bull_cross_series()
    # Boost last-bar volume above ×1.5 of prev-5 avg.
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)

    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "Scalp1m"
    assert sig.trade_style == "scalp"
    # IMP-329: 1m volume_surge 강도 emit → setup_quality 가 generic 15m 대신 사용 →
    # cond_sat 측정봉 정합 통과(15m 오차단 해소).
    assert sig.setup_conditions and "volume_surge" in sig.setup_conditions
    from trade.execute.setup_quality_gate import condition_satisfaction, cond_min
    assert condition_satisfaction(sig, snap) >= cond_min()
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_bear_ema_cross_with_volume_short():
    candles = _build_bear_cross_series()
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)

    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=55, verdict="ALLOW_SHORT")):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 >= sig.take_profit_2


def test_volume_below_threshold_rejected():
    candles = _build_bull_cross_series()
    # Final bar volume EQUAL to baseline → ratio = 1.0 < 1.5
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, 1000.0)

    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_no_cross_returns_none():
    candles = _series(70, base=100.0, vol=2000.0)
    # Flat series → no EMA cross.
    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_atr_sl_calculation_long():
    candles = _build_bull_cross_series()
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)

    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine(rr_target=1.5)
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    risk = sig.entry_price - sig.stop_loss
    assert risk > 0
    # TP1 ≈ entry + 1.5R, TP2 ≈ entry + 2.5R (tolerant for sltp_multiplier=1.0)
    assert sig.take_profit_1 == pytest.approx(sig.entry_price + 1.5 * risk, rel=1e-6)
    assert sig.take_profit_2 == pytest.approx(sig.entry_price + 2.5 * risk, rel=1e-6)


def test_block_long_vetos_signal():
    candles = _build_bull_cross_series()
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)

    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(block_long=True)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_unsupported_symbol_rejected():
    candles = _build_bull_cross_series()
    snap = _snapshot(candles, symbol="DOGEUSDT")
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_env_flag_disables(monkeypatch):
    candles = _build_bull_cross_series()
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)
    monkeypatch.setenv("CRYPTO_SCALP_1M_ENABLED", "0")

    snap = _snapshot(candles)
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


# ── RC-1 HTF 정렬 게이트 (진단 2026-07-06) ────────────────────────────────

def _htf_candles(direction: str, n: int = 60):
    """1h HTF 시리즈 (monotonic). direction='up'(EMA20>EMA50) | 'down'(EMA20<EMA50)."""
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


def _bull_snap_with_htf(direction: str):
    candles = _build_bull_cross_series()
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)
    return _snapshot_htf(candles, _htf_candles(direction))


def test_htf_trend_bias_helper():
    from trade.strategy.engines.multi_tf._common import htf_trend_bias
    assert htf_trend_bias(_htf_candles("up")) == "long"
    assert htf_trend_bias(_htf_candles("down")) == "short"
    assert htf_trend_bias([]) is None                    # 빈 → fail-open
    assert htf_trend_bias(_htf_candles("up", n=40)) is None  # < 50봉 불충분 → fail-open


def test_htf_aligned_1h_allows_long():
    """1h 상승추세 + 1m bull cross = 정렬 → 발화."""
    snap = _bull_snap_with_htf("up")
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"


def test_htf_counter_1h_rejects_long():
    """1h 하락추세 + 1m bull cross = 역행 chop 진입 → RC-1 차단."""
    snap = _bull_snap_with_htf("down")
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is None


def test_htf_gate_flag_off_bypasses(monkeypatch):
    """CRYPTO_LOWTF_HTF_ALIGN_ENABLED=0 → 게이트 무영향(rollback parity, 역행도 통과)."""
    monkeypatch.setenv("CRYPTO_LOWTF_HTF_ALIGN_ENABLED", "0")
    snap = _bull_snap_with_htf("down")
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
    assert sig.side == "long"


def test_htf_empty_1h_fail_open():
    """1h 미공급(빈 리스트) → fail-open(기존 backtest/static 거동보존) → 발화."""
    candles = _build_bull_cross_series()
    last = candles[-1]
    candles[-1] = _candle(last.timestamp, last.open, last.high, last.low, last.close, last.volume * 3.0)
    snap = _snapshot_htf(candles, [])
    engine = Scalp1mSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_signal.analyze_snapshot",
               return_value=_mock_analysis(score=60)):
        sig = engine.evaluate(snap)
    assert sig is not None
