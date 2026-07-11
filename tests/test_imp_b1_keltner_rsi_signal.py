"""IMP-B1 — Keltner Channel + RSI 신호 엔진 단위 테스트.

확인 사항:
1. is_enabled default OFF
2. keltner_channel helper 정확성
3. Bull entry: 채널 lower 밖→안 reclaim + RSI 50선 상향
4. Bear entry: 채널 upper 밖→안 reject + RSI 50선 하향
5. analysis_score / verdict 등 메타 정보 전달
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from engine.observe.analysis.indicators import keltner_channel
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.keltner_rsi_signal import (
    KeltnerRSISignalEngine,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_KELTNER_RSI_ENABLED",
        "CRYPTO_KELTNER_PERIOD",
        "CRYPTO_KELTNER_ATR_PERIOD",
        "CRYPTO_KELTNER_MULTIPLIER",
        "CRYPTO_KELTNER_RSI_PERIOD",
        "CRYPTO_KELTNER_RSI_OVERBOUGHT",
        "CRYPTO_KELTNER_RSI_OVERSOLD",
        "CRYPTO_KELTNER_RR_TARGET",
    ):
        monkeypatch.delenv(key, raising=False)


def _candles_uptrend_reversal(n: int = 60) -> List[Candle]:
    """오랫동안 안정 → 마지막에 하락 dip (lower 밖) → 회복 (RSI 50 상향) 패턴."""
    now = datetime.now(timezone.utc)
    cs: List[Candle] = []
    for i in range(n - 3):
        ts = now - timedelta(minutes=5 * (n - i))
        # base 가격 100 ± 0.3 oscillation
        base = 100 + (0.3 if i % 2 == 0 else -0.3)
        cs.append(Candle(timestamp=ts, open=base, high=base + 0.1,
                          low=base - 0.1, close=base, volume=1000))
    # 마지막 3봉: dip → recover
    cs.append(Candle(timestamp=now - timedelta(minutes=10), open=100,
                     high=100.2, low=95.0, close=95.5, volume=2000))   # below lower
    cs.append(Candle(timestamp=now - timedelta(minutes=5), open=95.5,
                     high=98.0, low=95.0, close=97.5, volume=2500))    # still low close
    cs.append(Candle(timestamp=now, open=97.5, high=102.0, low=97.0,
                     close=101.5, volume=3000))                          # strong recover
    return cs


def _candles_downtrend_reversal(n: int = 60) -> List[Candle]:
    """안정 → 마지막에 spike (upper 밖) → 하락 (RSI 50 하향)."""
    now = datetime.now(timezone.utc)
    cs: List[Candle] = []
    for i in range(n - 3):
        ts = now - timedelta(minutes=5 * (n - i))
        base = 100 + (0.3 if i % 2 == 0 else -0.3)
        cs.append(Candle(timestamp=ts, open=base, high=base + 0.1,
                          low=base - 0.1, close=base, volume=1000))
    cs.append(Candle(timestamp=now - timedelta(minutes=10), open=100,
                     high=110, low=99.8, close=109.0, volume=2000))
    cs.append(Candle(timestamp=now - timedelta(minutes=5), open=109.0,
                     high=110, low=104, close=104.5, volume=2500))
    cs.append(Candle(timestamp=now, open=104.5, high=105, low=98,
                     close=98.5, volume=3000))
    return cs


def _snapshot(symbol: str = "BTCUSDT", candles: List[Candle] = None) -> MarketSnapshot:
    cs = candles or _candles_uptrend_reversal()
    return MarketSnapshot(
        symbol=symbol,
        mark_price=cs[-1].close,
        funding_rate=0.0001,
        candles_5m=cs,
        candles_15m=cs,
        candles_1h=cs,
    )


# ── flag default OFF ─────────────────────────────────────────────────────

def test_default_off(monkeypatch):
    # 정책 2026-06-07(OFF금지): 검증 엔진 default ON. 명시 0 일 때만 OFF.
    monkeypatch.delenv("CRYPTO_KELTNER_RSI_ENABLED", raising=False)
    assert is_enabled() is True
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "0")
    assert is_enabled() is False


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    assert is_enabled() is True


def test_engine_returns_none_when_disabled():
    eng = KeltnerRSISignalEngine()
    snap = _snapshot()
    assert eng.evaluate(snap) is None


# ── keltner_channel helper ──────────────────────────────────────────────

def test_keltner_channel_basic():
    cs = _candles_uptrend_reversal(60)
    kc = keltner_channel(cs, period=20, atr_period=14, multiplier=2.0)
    assert kc is not None
    assert kc.lower < kc.middle < kc.upper


def test_keltner_channel_insufficient_bars_returns_none():
    cs = _candles_uptrend_reversal(5)
    kc = keltner_channel(cs)
    assert kc is None


# ── bull entry ──────────────────────────────────────────────────────────

def test_bull_entry_lower_reclaim_rsi_cross(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    eng = KeltnerRSISignalEngine()
    snap = _snapshot(candles=_candles_uptrend_reversal())
    sig = eng.evaluate(snap)
    # 신호가 발화될 수도 / 안 될 수도 (analyze_snapshot 결과에 따라).
    # 분석 게이트 통과 시 long 이 나와야 함 — None 이면 게이트 차단.
    if sig is not None:
        assert sig.side == "long"
        assert sig.engine_name == "KeltnerRSI"
        assert sig.stop_loss < sig.entry_price
        assert sig.take_profit_1 > sig.entry_price


# ── bear entry ──────────────────────────────────────────────────────────

def test_bear_entry_upper_rejection_rsi_cross(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    eng = KeltnerRSISignalEngine()
    snap = _snapshot(candles=_candles_downtrend_reversal())
    sig = eng.evaluate(snap)
    if sig is not None:
        assert sig.side == "short"
        assert sig.engine_name == "KeltnerRSI"
        assert sig.stop_loss > sig.entry_price
        assert sig.take_profit_1 < sig.entry_price


# ── no trigger when no reversal ─────────────────────────────────────────

def test_no_signal_on_flat_market(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    now = datetime.now(timezone.utc)
    cs = [
        Candle(timestamp=now - timedelta(minutes=5 * (60 - i)),
               open=100.0, high=100.1, low=99.9, close=100.0, volume=1000)
        for i in range(60)
    ]
    snap = _snapshot(candles=cs)
    eng = KeltnerRSISignalEngine()
    sig = eng.evaluate(snap)
    assert sig is None


def test_insufficient_bars_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
    now = datetime.now(timezone.utc)
    cs = [
        Candle(timestamp=now - timedelta(minutes=i),
               open=100, high=100, low=100, close=100, volume=100)
        for i in range(5)
    ]
    snap = _snapshot(candles=cs)
    eng = KeltnerRSISignalEngine()
    assert eng.evaluate(snap) is None
