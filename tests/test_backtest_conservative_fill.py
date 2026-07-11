"""P4 Slice-3a: 백테 fill 정직화(수익 과대평가 축소) 검증.

- (i)  진입 = 다음 봉 open(신호봉 close ≠ 진입가) + 마지막 봉 신호(다음 봉 없음)는 미진입
- (ii) TP penetration — touch(등호)만으로 미체결, delta 관통 시 체결(long/short)
- (iii) SL touch 유지(penetration 미적용 — 더 잘 발화하는 쪽이 보수)
- (v)  env=0 각각 구 거동(exact-close 진입 · touch TP)

모두 default ON(보수) 기준. env=0 rollback 은 구 낙관 거동.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from engine.infra.backtest import simulator as sim_mod
from engine.infra.backtest.simulator import (
    BacktestConfig,
    BacktestSimulator,
    _OpenPosition,
    _try_close_position,
)
from engine.observe.scanner.market_data import Candle
from trade.strategy.engines.trend_pullback import TradeSignal


_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
_NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _pin_ev_priors(monkeypatch):
    """EV 게이트 결정론화 — ambient `.env` 누출이 EV 부호 기대를 뒤집지 않도록 코드 default pin."""
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.505")
    monkeypatch.setenv("CRYPTO_EV_PRIOR_REVERT", "0.55")
    monkeypatch.delenv("CRYPTO_EV_TREND_EXTRA_ENGINES", raising=False)
    monkeypatch.delenv("CRYPTO_EV_WIN_PRIOR", raising=False)


# ── 공통: 단조 상승 캔들(진입 후 SL/TP 미발화 → end_of_data 청산) ──────────────
def _rising_candles(n: int = 130) -> List[Candle]:
    base = 100.0
    out: List[Candle] = []
    for i in range(n):
        ts = _START + timedelta(minutes=15 * i)
        close = base * (1.0 + i * 0.0002)
        out.append(Candle(
            timestamp=ts,
            open=close * 0.999,     # open ≠ close (next-open 진입가 구분용)
            high=close * 1.002,     # +0.2% → tp1(+3%) 미도달
            low=close * 0.999,      # -0.1% → sl(-2%) 미발화
            close=close,
            volume=10_000.0 + i,
        ))
    return out


class _OneShotEngine:
    """첫 evaluate 에서 1회만 +EV 시그널 발화(RR=1.5)."""

    def __init__(self) -> None:
        self._used = False

    def evaluate(self, snapshot):
        if self._used:
            return None
        self._used = True
        entry = snapshot.mark_price
        return TradeSignal(
            symbol=snapshot.symbol, side="long", entry_price=entry,
            stop_loss=entry * 0.98, take_profit_1=entry * 1.03,
            take_profit_2=entry * 1.06, reason="next-open test",
            analysis_score=95, analysis_verdict="test",
            engine_name="OneShotEngine", trade_style="scalp",
        )


class _FireAtCloseEngine:
    """지정 close(=마지막 봉)에서만 발화 — 마지막 봉 미진입 검증용."""

    def __init__(self, target_close: float) -> None:
        self._target = target_close

    def evaluate(self, snapshot):
        if abs(snapshot.mark_price - self._target) > 1e-9:
            return None
        entry = snapshot.mark_price
        return TradeSignal(
            symbol=snapshot.symbol, side="long", entry_price=entry,
            stop_loss=entry * 0.98, take_profit_1=entry * 1.03,
            take_profit_2=entry * 1.06, reason="last-bar test",
            analysis_score=95, analysis_verdict="test",
            engine_name="FireAtCloseEngine", trade_style="scalp",
        )


def _make_sim(monkeypatch, engine, candles: List[Candle]) -> BacktestSimulator:
    monkeypatch.setattr(sim_mod, "load_candles", lambda *a, **k: list(candles))
    sim = BacktestSimulator()
    sim._engines = [engine]
    return sim


# ── (i) next-open 진입 ────────────────────────────────────────────────────────
def test_next_open_entry_uses_next_bar_open(monkeypatch):
    """default ON: 진입가 = 신호 확정 봉(i=100) 다음 봉(i=101) open ≠ 신호봉 close."""
    monkeypatch.delenv("CRYPTO_BACKTEST_NEXT_OPEN_ENTRY", raising=False)
    candles = _rising_candles()
    sim = _make_sim(monkeypatch, _OneShotEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert len(trades) == 1
    assert trades[0].entry_price == pytest.approx(candles[101].open)
    assert trades[0].entry_price != pytest.approx(candles[100].close)   # 신호봉 close 아님
    assert sim.last_fill_model["entry"] == "next_open"


def test_next_open_entry_off_uses_signal_close(monkeypatch):
    """(v) env=0: 구 exact-close — 진입가 = 신호봉(i=100) close(=signal.entry_price)."""
    monkeypatch.setenv("CRYPTO_BACKTEST_NEXT_OPEN_ENTRY", "0")
    candles = _rising_candles()
    sim = _make_sim(monkeypatch, _OneShotEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert len(trades) == 1
    assert trades[0].entry_price == pytest.approx(candles[100].close)
    assert sim.last_fill_model["entry"] == "signal_close"


def test_last_bar_signal_no_entry(monkeypatch):
    """default ON: 마지막 봉에서만 발화한 신호는 다음 봉 부재 → 미진입."""
    monkeypatch.delenv("CRYPTO_BACKTEST_NEXT_OPEN_ENTRY", raising=False)
    candles = _rising_candles(120)
    engine = _FireAtCloseEngine(candles[-1].close)   # 마지막 봉에서만 발화
    sim = _make_sim(monkeypatch, engine, candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert trades == []


# ── (ii)/(iii) TP penetration · SL touch (priority 함수 단위) ─────────────────
def _long_pos() -> _OpenPosition:
    return _OpenPosition(
        side="long", entry_price=100.0, stop_loss=98.0,
        take_profit_1=102.0, take_profit_2=105.0,
        quantity=1.0, quantity_remaining=1.0, tp1_hit=False,
        entry_time=_NOW, engine_id="t", analysis_score=90,
        initial_risk_usdt=2.0,
    )


def _short_pos() -> _OpenPosition:
    return _OpenPosition(
        side="short", entry_price=100.0, stop_loss=102.0,
        take_profit_1=98.0, take_profit_2=95.0,
        quantity=1.0, quantity_remaining=1.0, tp1_hit=False,
        entry_time=_NOW, engine_id="t", analysis_score=90,
        initial_risk_usdt=2.0,
    )


_PEN = 0.0001   # 1bp


def test_long_tp_touch_no_fill_penetration_fills():
    """(ii) long: high==tp1 touch → 미체결 / tp1×(1+pen) 관통 → tp1 체결."""
    # bullish candle → TP priority. high==tp1(102) touch.
    touch = Candle(timestamp=_NOW, open=100.5, high=102.0, low=100.0, close=101.0, volume=1.0)
    assert _try_close_position(_long_pos(), touch, 0.0004, _PEN) is None
    # 관통(102×1.0001=102.0102 초과)
    pen = Candle(timestamp=_NOW, open=100.5, high=102.02, low=100.0, close=101.0, volume=1.0)
    r = _try_close_position(_long_pos(), pen, 0.0004, _PEN)
    assert r is not None and r.exit_reason == "tp1"


def test_short_tp_touch_no_fill_penetration_fills():
    """(ii) short: low==tp1 touch → 미체결 / tp1×(1−pen) 관통 → tp1 체결."""
    # bearish candle → TP priority. low==tp1(98) touch.
    touch = Candle(timestamp=_NOW, open=99.5, high=100.0, low=98.0, close=99.0, volume=1.0)
    assert _try_close_position(_short_pos(), touch, 0.0004, _PEN) is None
    # 관통(98×0.9999=97.9902 미만)
    pen = Candle(timestamp=_NOW, open=99.5, high=100.0, low=97.98, close=99.0, volume=1.0)
    r = _try_close_position(_short_pos(), pen, 0.0004, _PEN)
    assert r is not None and r.exit_reason == "tp1"


def test_sl_touch_preserved_even_with_penetration():
    """(iii) SL 은 touch 유지 — penetration>0 이어도 low==sl 관통 없이 SL 발화(보수)."""
    # long bearish candle → SL priority. low==sl(98) exact touch.
    long_c = Candle(timestamp=_NOW, open=100.5, high=101.0, low=98.0, close=100.0, volume=1.0)
    r = _try_close_position(_long_pos(), long_c, 0.0004, _PEN)
    assert r is not None and r.exit_reason == "sl"
    # short bullish candle → SL priority. high==sl(102) exact touch.
    short_c = Candle(timestamp=_NOW, open=99.5, high=102.0, low=99.0, close=100.5, volume=1.0)
    r2 = _try_close_position(_short_pos(), short_c, 0.0004, _PEN)
    assert r2 is not None and r2.exit_reason == "sl"


def test_tp_touch_fills_when_penetration_zero():
    """(v) tp_pen=0(conservative OFF 등가): 구 touch — high==tp1 에서 체결."""
    touch = Candle(timestamp=_NOW, open=100.5, high=102.0, low=100.0, close=101.0, volume=1.0)
    r = _try_close_position(_long_pos(), touch, 0.0004, 0.0)
    assert r is not None and r.exit_reason == "tp1"
