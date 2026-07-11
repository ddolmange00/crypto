"""momentum_burst_signal.py 단위 테스트.

복잡한 마켓 시뮬레이션 대신 핵심 분기 검증만 (전체 백테스트로 통합 검증).
"""

from __future__ import annotations

import pytest

from trade.strategy.engines.momentum_burst_signal import MomentumBurstSignalEngine


def test_engine_instantiates():
    engine = MomentumBurstSignalEngine()
    assert engine is not None


def test_engine_returns_none_for_unsupported_symbol():
    """승인된 심볼 외에는 즉시 None."""
    engine = MomentumBurstSignalEngine()

    class FakeSnap:
        symbol = "DOGEUSDT"
        candles_15m = ()
        candles_1h = ()
        candles_4h = ()
        candles_1d = ()

    assert engine.evaluate(FakeSnap()) is None


def test_engine_returns_none_for_insufficient_candles():
    engine = MomentumBurstSignalEngine()

    class FakeSnap:
        symbol = "BTCUSDT"
        candles_15m = ()
        candles_1h = ()
        candles_4h = ()
        candles_1d = ()

    assert engine.evaluate(FakeSnap()) is None


# ── L2 (진단 2026-07-06): scalp TP = resolver RR SSOT + fee floor ──────────
# MomentumBurst 는 MACD 0-cross + fresh Stoch 골든 + ADX 동시 정렬이 tight 해 봉 시리즈
# firing fixture 구성이 비현실적(기존 firing 테스트 부재 원인). gating 지표만 패치해 발화를
# 성립시키고 **TP 기하(risk×rr + fee floor) 자체는 실코드**로 실행해 config-governed RR 을 검증.

def _mom_geometry_setup(atr_range: float):
    from datetime import datetime, timezone, timedelta
    from engine.observe.scanner.market_data import Candle, MarketSnapshot
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    def C(ts, o, h, l, c, v):
        return Candle(ts, o, h, l, c, v)

    # 15m: 일정 range(→ATR) + 마지막봉 대량. 방향 지표는 patch 로 강제.
    m15 = []
    for i in range(110):
        p = 100.0
        m15.append(C(now - timedelta(minutes=15 * (110 - i)),
                     p, p + atr_range, p - atr_range, p, 1000.0))
    last = m15[-1]
    m15[-1] = C(last.timestamp, last.open, last.high, last.low, last.close, 10000.0)
    # 1h 상승(EMA20>EMA50 real)
    h1 = [C(now - timedelta(hours=65 - i), 100 + i * 0.6, 100 + i * 0.6 + 0.4,
            100 + i * 0.6 - 0.4, 100 + i * 0.6, 1000.0) for i in range(65)]
    snap = MarketSnapshot(symbol="BTCUSDT", mark_price=m15[-1].close, funding_rate=0.0001,
                          candles_15m=m15, candles_1h=h1, candles_4h=[], candles_1d=[])
    return snap


def _mom_fire(snap):
    from unittest.mock import MagicMock, patch
    def mk(**kw):
        m = MagicMock()
        for k, v in kw.items():
            setattr(m, k, v)
        return m
    nb = MagicMock()
    nb.verdict = "ALLOW_LONG"; nb.score = 50; nb.reasons = ()
    nb.volatility = MagicMock(sltp_multiplier=1.0)
    nb.block_long = False; nb.block_short = False
    mod = "trade.strategy.engines.momentum_burst_signal."
    with patch(mod + "analyze_snapshot", return_value=nb), \
         patch(mod + "macd_series", return_value=[mk(hist=-1.0), mk(hist=1.0)]), \
         patch(mod + "stochastic_series",
               return_value=[mk(k_fast=40, d_fast=45), mk(k_fast=55, d_fast=48)]), \
         patch(mod + "adx", return_value=mk(adx=30.0, plus_di=25.0, minus_di=10.0)):
        return MomentumBurstSignalEngine().evaluate(snap)


def test_momentum_scalp_tp_uses_resolver_rr():
    """발화 시 TP1/TP2 가 하드코딩 1R/2R 가 아니라 resolver tp_mult/sl_mult 비율(≥1)이어야."""
    from engine.decide.signal.threshold_resolver import resolve
    th = resolve("BTCUSDT", "scalp", "neutral")
    exp_rr1 = th["atr_tp1_mult"] / th["atr_sl_mult"]
    exp_rr2 = th["atr_tp2_mult"] / th["atr_sl_mult"]
    assert exp_rr1 >= 1.0  # 불변식: rr1<1 이면 TP<1R 회귀 (YAML 감사로 보장)

    snap = _mom_geometry_setup(atr_range=0.4)   # ATR 충분 → fee floor 미구속, RR 지배
    sig = _mom_fire(snap)
    assert sig is not None and sig.side == "long"
    risk = sig.entry_price - sig.stop_loss
    assert risk > 0
    rr1 = (sig.take_profit_1 - sig.entry_price) / risk
    rr2 = (sig.take_profit_2 - sig.entry_price) / risk
    assert rr1 == pytest.approx(exp_rr1, rel=1e-6)
    assert rr2 == pytest.approx(exp_rr2, rel=1e-6)
    assert rr1 > 1.0  # 옛 RR 1:1(breakeven 50%) 탈피 확인


def test_momentum_scalp_fee_floor_binds_on_tiny_risk():
    """risk×rr < fee floor(entry×0.3%) 인 초저변동 → TP 가 fee floor 로 clamp(음수-EV 방지)."""
    snap = _mom_geometry_setup(atr_range=0.02)   # 초저 ATR → risk×rr1 < fee floor
    sig = _mom_fire(snap)
    assert sig is not None
    entry = sig.entry_price
    floor = entry * 0.003
    # TP1 은 최소 fee floor 만큼 떨어져 있어야(risk 기반이 더 작으면 floor 지배)
    assert sig.take_profit_1 >= entry + floor - 1e-9
