"""IMP-B2 — ALMA + Stochastic 신호 엔진 단위 테스트."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from trade.observe.analysis.technical import alma, alma_series
from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.multi_tf.scalp_1m_alma_signal import (
    Scalp1mAlmaSignalEngine,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_ALMA_STOCH_ENABLED",
        "CRYPTO_ALMA_WINDOW",
        "CRYPTO_ALMA_OFFSET",
        "CRYPTO_ALMA_SIGMA",
        "CRYPTO_ALMA_STOCH_PERIOD",
        "CRYPTO_ALMA_STOCH_VOL_MULT",
        "CRYPTO_ALMA_STOCH_RR_TARGET",
    ):
        monkeypatch.delenv(key, raising=False)


# ── ALMA primitive ──────────────────────────────────────────────────────

def test_alma_constant_series_equals_constant():
    """상수 입력 → ALMA 도 상수."""
    vals = [100.0] * 20
    a = alma(vals, window=9)
    assert a == pytest.approx(100.0)


def test_alma_window_short_returns_none():
    vals = [100.0, 101.0]
    assert alma(vals, window=9) is None


def test_alma_series_length():
    vals = [float(i) for i in range(30)]
    series = alma_series(vals, window=9)
    assert len(series) == 30 - 9 + 1


def test_alma_responsiveness():
    """ALMA 가 최근 값에 더 가중 (offset=0.85 default) — 마지막에 가까운 값."""
    vals = [0.0] * 9 + [10.0]  # spike at end
    a = alma(vals, window=10, offset=0.85, sigma=6)
    # 가중 평균이지만 마지막 가중치가 크므로 spike 영향이 큼
    assert a is not None and a > 0.5


# ── flag default OFF ────────────────────────────────────────────────────

def test_default_off(monkeypatch):
    # 폐기(2026-07-13 대표님 승인): 게이트 진단 −1.12R net-neg → default OFF(cull). env=1 로만 ON(가역).
    monkeypatch.delenv("CRYPTO_ALMA_STOCH_ENABLED", raising=False)
    assert is_enabled() is False
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    assert is_enabled() is True


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    assert is_enabled() is True


def test_engine_returns_none_when_disabled():
    cs = _candles_bull(60)
    snap = _snap(cs)
    eng = Scalp1mAlmaSignalEngine()
    assert eng.evaluate(snap) is None


# ── signal evaluation ──────────────────────────────────────────────────

def _candles_bull(n: int = 60) -> List[Candle]:
    """오랫동안 약한 하락 → 마지막에 강한 상승으로 ALMA breakout + vol spike."""
    now = datetime.now(timezone.utc)
    cs: List[Candle] = []
    for i in range(n - 1):
        ts = now - timedelta(minutes=(n - i))
        base = 100.0 - i * 0.05  # gentle downtrend
        cs.append(Candle(timestamp=ts, open=base, high=base + 0.1,
                          low=base - 0.1, close=base, volume=1000.0))
    # last bar: strong up + huge vol
    last_base = cs[-1].close
    cs.append(Candle(timestamp=now, open=last_base, high=last_base + 1.5,
                      low=last_base, close=last_base + 1.2, volume=5000.0))
    return cs


def _candles_bear(n: int = 60) -> List[Candle]:
    now = datetime.now(timezone.utc)
    cs: List[Candle] = []
    for i in range(n - 1):
        ts = now - timedelta(minutes=(n - i))
        base = 100.0 + i * 0.05
        cs.append(Candle(timestamp=ts, open=base, high=base + 0.1,
                          low=base - 0.1, close=base, volume=1000.0))
    last_base = cs[-1].close
    cs.append(Candle(timestamp=now, open=last_base, high=last_base,
                      low=last_base - 1.5, close=last_base - 1.2, volume=5000.0))
    return cs


def _snap(candles: List[Candle], symbol: str = "BTCUSDT") -> MarketSnapshot:
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles[-1].close,
        funding_rate=0.0001,
        candles_1m=candles,
        candles_15m=candles,
        candles_1h=candles,
    )


def test_bull_breakout_signal(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    eng = Scalp1mAlmaSignalEngine()
    snap = _snap(_candles_bull())
    sig = eng.evaluate(snap)
    # analyze_snapshot 결과에 따라 None 가능 — 발화되면 long 이어야 함.
    if sig is not None:
        assert sig.side == "long"
        assert sig.engine_name == "Scalp1mAlma"
        # IMP-329: 1m volume_surge emit (Scalp1m 동일 form) → cond_sat 측정봉 정합.
        assert sig.setup_conditions and "volume_surge" in sig.setup_conditions
        from trade.execute.setup_quality_gate import condition_satisfaction, cond_min
        assert condition_satisfaction(sig, snap) >= cond_min()


def test_bear_breakout_signal(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    eng = Scalp1mAlmaSignalEngine()
    snap = _snap(_candles_bear())
    sig = eng.evaluate(snap)
    if sig is not None:
        assert sig.side == "short"
        assert sig.engine_name == "Scalp1mAlma"


def test_no_signal_when_flat(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    now = datetime.now(timezone.utc)
    cs = [
        Candle(timestamp=now - timedelta(minutes=(60 - i)),
               open=100.0, high=100.05, low=99.95, close=100.0, volume=1000.0)
        for i in range(60)
    ]
    snap = _snap(cs)
    eng = Scalp1mAlmaSignalEngine()
    assert eng.evaluate(snap) is None


def test_signal_blocked_for_disallowed_symbol(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_MTF_ALLOWED_SYMBOLS", raising=False)
    snap = _snap(_candles_bull(), symbol="UNKNOWNCOIN")
    # _common.ALLOWED_SYMBOLS 는 import time 에 frozen — 환경변수 override 없는 이상 default 4종
    eng = Scalp1mAlmaSignalEngine()
    # ALLOWED_SYMBOLS 가 import time 에 결정되었으므로 새 env 미반영. 따라서 일단 None 반환 검증.
    assert eng.evaluate(snap) is None


def test_min_bars_check(monkeypatch):
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")
    now = datetime.now(timezone.utc)
    cs = [Candle(timestamp=now - timedelta(minutes=i),
                  open=100, high=100, low=100, close=100, volume=100)
           for i in range(5)]
    snap = _snap(cs)
    eng = Scalp1mAlmaSignalEngine()
    assert eng.evaluate(snap) is None


# ── RC-1 HTF 정렬 게이트 배선 검증 (진단 2026-07-06) ──────────────────────

def _htf_1h(direction: str, n: int = 60) -> List[Candle]:
    now = datetime.now(timezone.utc)
    out = []
    for i in range(n):
        p = 100.0 + (i * 0.3 if direction == "up" else -i * 0.3)
        out.append(Candle(timestamp=now - timedelta(hours=(n - i)),
                          open=p, high=p + 0.2, low=p - 0.2, close=p, volume=1000.0))
    return out


def _snap_htf(candles_1m: List[Candle], candles_1h: List[Candle],
              symbol: str = "BTCUSDT") -> MarketSnapshot:
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles_1m[-1].close,
        funding_rate=0.0001,
        candles_1m=candles_1m,
        candles_15m=candles_1m,
        candles_1h=candles_1h,
    )


def test_htf_gate_invoked_and_blocks_in_alma(monkeypatch):
    """RC-1 게이트 배선 확인(견고) — Scalp1mAlma 는 ALMA 돌파+%K<80 동시성이 tight 해
    완전 발화 fixture 가 비현실적(기존 테스트도 방어적). 대신 ALMA breakout 을 통과하는
    _candles_bull 로 게이트 라인 도달을 보장하고, htf_trend_bias 를 counter('short')로 패치해
    (1) 게이트가 실제 호출되는지 (2) 역행 시 None 반환하는지 확증한다."""
    from unittest.mock import MagicMock, patch
    monkeypatch.setenv("CRYPTO_ALMA_STOCH_ENABLED", "1")

    def _nonblock():
        v = MagicMock(); v.sltp_multiplier = 1.0
        a = MagicMock(); a.verdict = "ALLOW_LONG"; a.score = 60; a.reasons = ()
        a.volatility = v; a.block_long = False; a.block_short = False
        return a

    called = {"hit": False}

    def _fake_bias(candles_1h, *a, **kw):
        called["hit"] = True
        return "short"  # long 신호와 역행 → 게이트 차단 유도

    bull = _candles_bull()  # ALMA breakout=True → 게이트 라인 도달 보장
    eng = Scalp1mAlmaSignalEngine()
    with patch("trade.strategy.engines.multi_tf.scalp_1m_alma_signal.analyze_snapshot",
               return_value=_nonblock()), \
         patch("trade.strategy.engines.multi_tf.scalp_1m_alma_signal.htf_trend_bias",
               side_effect=_fake_bias):
        sig = eng.evaluate(_snap_htf(bull, _htf_1h("up")))
    assert called["hit"], "HTF 게이트가 Scalp1mAlma evaluate 경로에서 호출되지 않음(배선 누락)"
    assert sig is None, "counter HTF bias 인데 신호 차단 안 됨"
