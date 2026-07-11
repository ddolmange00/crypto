"""S2-(b) 추세 초입 진입 엔진 단위테스트 (MARKET_PHASE_READING_REDESIGN §3-2).

대칭 검증: 하락초입(확정 bearish)→숏 / 상승초입(확정 bullish)→롱. 미확정/정렬어긋남/데이터부족→None.
SL/TP 부호·R-multiple·rollback. 방향=setup 생성(도리#1).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as S

import pytest

from engine.observe.scanner.market_data import Candle
from trade.strategy.engines.trend_initiation_signal import TrendInitiationSignalEngine, is_enabled

_T0 = datetime(2026, 6, 6, tzinfo=timezone.utc)


def _cdl(n: int, base: float = 100.0):
    return [
        Candle(timestamp=_T0 + timedelta(hours=i), open=base, high=base * 1.01,
               low=base * 0.99, close=base, volume=1000.0)
        for i in range(n)
    ]


def _tp(kind, direction, phase, bias, conf=0.6):
    return S(reversal_kind=kind, reversal_direction=direction, phase=phase,
             phase_bias=bias, confidence=conf, reasons=("x",))


def _snap(tps, mark=100.0, n=30):
    return S(symbol="BTCUSDT", mark_price=mark, candles_1h=_cdl(n), trend_phase=tps)


@pytest.fixture(autouse=True)
def _enable(monkeypatch):
    monkeypatch.setenv("CRYPTO_TREND_INITIATION_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_TREND_INITIATION_SL_ATR", raising=False)


def test_short_on_confirmed_bearish_markdown_early():
    sig = TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bearish_flip", "markdown_early", -0.7)))
    assert sig is not None and sig.side == "short"
    assert sig.engine_name == "TrendInitiation"
    # 숏 SL>entry>TP1>TP2
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 > sig.take_profit_2 > 0


def test_long_on_confirmed_bullish_bottoming():
    sig = TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bullish_flip", "bottoming", 0.5)))
    assert sig is not None and sig.side == "long"
    assert 0 < sig.stop_loss < sig.entry_price < sig.take_profit_1 < sig.take_profit_2


def test_long_on_confirmed_bullish_markup():
    sig = TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bullish_flip", "markup", 0.3)))
    assert sig is not None and sig.side == "long"


def test_no_fire_on_early_unconfirmed():
    """생성=공격적 → 확정(KIND_CONFIRMED) 만. early_warning→None."""
    assert TrendInitiationSignalEngine().evaluate(
        _snap(_tp("early_warning", "bearish_flip", "markdown_early", -0.7))) is None


def test_no_fire_on_misaligned_phase():
    """확정 bearish 인데 phase=markup(정렬 어긋남) → None."""
    assert TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bearish_flip", "markup", 0.3))) is None


def test_no_fire_on_bias_sign_mismatch():
    """확정 bearish + markdown_early 인데 bias>0(부호 모순) → None."""
    assert TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bearish_flip", "markdown_early", 0.1))) is None


def test_no_fire_without_trend_phase():
    assert TrendInitiationSignalEngine().evaluate(
        S(symbol="X", mark_price=100.0, candles_1h=_cdl(30), trend_phase=None)) is None


def test_no_fire_insufficient_candles():
    assert TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bullish_flip", "bottoming", 0.5), n=5)) is None


def test_disabled_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_TREND_INITIATION_ENABLED", "0")
    assert is_enabled() is False
    assert TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bearish_flip", "markdown_early", -0.7))) is None


def test_score_scales_with_confidence():
    lo = TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bullish_flip", "markup", 0.3, conf=0.4)))
    hi = TrendInitiationSignalEngine().evaluate(
        _snap(_tp("confirmed", "bullish_flip", "markup", 0.3, conf=1.0)))
    assert hi.analysis_score > lo.analysis_score


def test_registered_in_always_on_meta():
    """ALWAYS_ON_META 에 등록 → 모든 preset 상시 가동(대표님 '추세 초입 맞는 방향')."""
    from engine.infra.backtest.engine_presets import ALWAYS_ON_META
    assert "TrendInitiationSignalEngine" in ALWAYS_ON_META
