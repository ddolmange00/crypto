"""IMP-275 — MTFConfluenceSwingSignal (A-1 pullback continuation) 단위 테스트."""
from __future__ import annotations

import dataclasses as dc
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from engine.observe.analysis.relative_strength import RelativeStrengthInfo, SectorStrengthInfo
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.mtf_confluence_swing import MTFConfluenceSwingSignal

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
_PATCH = "trade.strategy.engines.multi_tf.mtf_confluence_swing.analyze_snapshot"


def _candle(ts, o, h, l, c, v):
    return Candle(ts, o, h, l, c, v)


def _mock_analysis(score=60, block_long=False, block_short=False, verdict="ALLOW_LONG"):
    a = MagicMock()
    a.verdict = verdict
    a.score = score
    a.reasons = ()
    a.block_long = block_long
    a.block_short = block_short
    return a


def _ramp(count, base, step, vol=5000.0, hours=1):
    out = []
    for i in range(count):
        ts = _NOW - timedelta(hours=hours * (count - i))
        p = base + i * step
        out.append(_candle(ts, p - 0.2, p + 0.4, p - 0.3, p, vol))
    return out


def _bull_1h():
    """50 ramp bars up + pullback bar near EMA20 + breakout bar (high vol)."""
    candles = _ramp(50, 110.0, 0.14)               # 110 → ~116.86
    ts_prev = _NOW - timedelta(hours=1)
    candles.append(_candle(ts_prev, 116.5, 116.7, 114.5, 115.0, 5000.0))  # pullback
    candles.append(_candle(_NOW, 115.5, 118.5, 115.2, 118.0, 9000.0))     # breakout, vol 1.8x
    return candles


def _bear_1h():
    candles = _ramp(50, 130.0, -0.14)              # 130 → ~123.14 (downtrend)
    ts_prev = _NOW - timedelta(hours=1)
    candles.append(_candle(ts_prev, 123.5, 125.5, 123.3, 124.0, 5000.0))  # pullback up to EMA20
    candles.append(_candle(_NOW, 124.5, 124.8, 121.5, 121.0, 9000.0))     # breakdown, vol 1.8x
    return candles


def _bull_4h():
    return _ramp(55, 90.0, 0.5, hours=4)           # strong 4h uptrend


def _bear_4h():
    return _ramp(55, 150.0, -0.5, hours=4)


def _rs(outperforms=True, percentile=80.0):
    return RelativeStrengthInfo(
        symbol="BTCUSDT", return_pct=0.05, rank=1, count=10,
        percentile=percentile, vs_btc_pct=0.02, outperforms_btc=outperforms,
    )


def _sector(percentile=80.0):
    return SectorStrengthInfo(sector="layer1", mean_return_pct=0.04,
                              rank=1, count=5, percentile=percentile)


def _snap(c1h, c4h, *, symbol="BTCUSDT", rs=None, sector=None):
    return MarketSnapshot(
        symbol=symbol, mark_price=c1h[-1].close, funding_rate=0.0001,
        candles_15m=c1h, candles_1h=c1h, candles_4h=c4h,
        relative_strength=rs, sector_strength=sector,
    )


def _engine():
    return MTFConfluenceSwingSignal()


# ─── positive ────────────────────────────────────────────────────────────

def test_long_fires_with_full_confluence(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    snap = _snap(_bull_1h(), _bull_4h(), rs=_rs(True, 80.0), sector=_sector(80.0))
    with patch(_PATCH, return_value=_mock_analysis()):
        sig = _engine().evaluate(snap)
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "MTFConfluenceSwing"
    assert sig.trade_style == "swing"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2
    # TP1 = 2.5R, TP2 = 3.5R
    risk = sig.entry_price - sig.stop_loss
    assert sig.take_profit_1 == pytest.approx(sig.entry_price + 2.5 * risk, rel=1e-6)
    assert sig.take_profit_2 == pytest.approx(sig.entry_price + 3.5 * risk, rel=1e-6)


def test_short_fires_with_full_confluence(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    snap = _snap(_bear_1h(), _bear_4h(), rs=_rs(outperforms=False, percentile=20.0))
    with patch(_PATCH, return_value=_mock_analysis(verdict="ALLOW_SHORT")):
        sig = _engine().evaluate(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.trade_style == "swing"
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 >= sig.take_profit_2


# ─── gates ────────────────────────────────────────────────────────────────

def test_disabled_by_default():
    snap = _snap(_bull_1h(), _bull_4h(), rs=_rs())
    with patch(_PATCH, return_value=_mock_analysis()):
        assert _engine().evaluate(snap) is None  # flag default OFF


def test_rs_missing_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    snap = _snap(_bull_1h(), _bull_4h(), rs=None)  # RS not computed
    with patch(_PATCH, return_value=_mock_analysis()):
        assert _engine().evaluate(snap) is None


def test_rs_underperform_blocks_long(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    snap = _snap(_bull_1h(), _bull_4h(), rs=_rs(outperforms=False, percentile=30.0))
    with patch(_PATCH, return_value=_mock_analysis()):
        assert _engine().evaluate(snap) is None


def test_htf_4h_misalign_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    # 1h bull but 4h bear → no full alignment
    snap = _snap(_bull_1h(), _bear_4h(), rs=_rs())
    with patch(_PATCH, return_value=_mock_analysis()):
        assert _engine().evaluate(snap) is None


def test_low_rvol_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    c1h = _bull_1h()
    c1h[-1] = _candle(_NOW, 115.5, 118.5, 115.2, 118.0, 5000.0)  # vol == avg → rvol 1.0
    snap = _snap(c1h, _bull_4h(), rs=_rs())
    with patch(_PATCH, return_value=_mock_analysis()):
        assert _engine().evaluate(snap) is None


def test_block_long_vetos(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    snap = _snap(_bull_1h(), _bull_4h(), rs=_rs())
    with patch(_PATCH, return_value=_mock_analysis(block_long=True)):
        assert _engine().evaluate(snap) is None


def test_sector_bonus_raises_score(monkeypatch):
    monkeypatch.setenv("CRYPTO_MTF_SWING_ENABLED", "1")
    with patch(_PATCH, return_value=_mock_analysis(score=60)):
        s_no = _engine().evaluate(_snap(_bull_1h(), _bull_4h(), rs=_rs(), sector=_sector(10.0)))
        s_yes = _engine().evaluate(_snap(_bull_1h(), _bull_4h(), rs=_rs(), sector=_sector(90.0)))
    assert s_no is not None and s_yes is not None
    assert s_yes.analysis_score > s_no.analysis_score
