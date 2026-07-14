"""S7 (trade-rebuild Wave 1) — TrendlineBounceSignalEngine 발화/가드 + 등재 계약.

빗각(trade.levels.sources.trendline.detect_trendlines) 터치 반등 전략 엔진. 합성 캔들로 산출기까지
관통하는 통합 검증(핵심 케이스는 mock 없이 실제 detect_trendlines 경로) + 등재 3지점(roster/thesis/
sl_basis) 계약. reclaim 분기 1건만 산출기 특성상(선 ≤ 모든 low = reclaim 자명) 실제 Trendline 주입.

⚠️ 산출기 특성: support 빗각은 *모든* low 아래로 fit(비관통) → last.low ≥ current_value 항상 →
`close > current_value`(reclaim) 는 양봉이면 거의 자동 충족. 실 production 의 반등 게이트는 사실상
양봉(`close > open`) 확인이다. 따라서 "터치했으나 반등 실패" 의 realizable 경로 = 음봉(아래 test).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from trade.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines import trendline_bounce_signal as tbs
from trade.strategy.engines.trendline_bounce_signal import TrendlineBounceSignalEngine
from trade.levels.sources.trendline import Trendline

_T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _mk(i: int, o: float, h: float, l: float, c: float, v: float) -> Candle:
    return Candle(timestamp=_T0 + timedelta(minutes=15 * i), open=o, high=h, low=l, close=c, volume=v)


def _snap(candles, symbol: str = "BTCUSDT") -> MarketSnapshot:
    return MarketSnapshot(
        symbol=symbol, mark_price=candles[-1].close, funding_rate=0.0,
        candles_15m=candles, candles_1h=[],
    )


def _ascending_support(n: int = 42, base: float = 100.0, slope: float = 0.15,
                       last_vol: float = 300.0, last_bullish: bool = True):
    """상승 support 빗각: 주기적으로 선까지 dip. 마지막 봉 = 선 터치 + (양/음)봉 + 고거래량."""
    dip_bars = (4, 10, 16, 22, 28, 34)
    out = []
    for i in range(n):
        lv = base + slope * i
        if i in dip_bars:
            low, openp, close = lv + 0.02, lv + 0.5, lv + 0.9
            high = close + 0.4
        else:
            low, openp, close = lv + 1.6, lv + 2.0, lv + 2.3
            high = close + 0.5
        vol = 100.0
        if i == n - 1:
            vol, low = last_vol, lv + 0.02
            if last_bullish:
                openp, close, high = lv + 0.3, lv + 0.9, lv + 1.2
            else:  # 음봉 — 반등(양봉) 실패
                openp, close, high = lv + 0.9, lv + 0.3, lv + 1.2
        out.append(_mk(i, openp, high, low, close, vol))
    return out


def _descending_resistance(n: int = 42, base: float = 120.0, slope: float = -0.15,
                           last_vol: float = 300.0):
    """하락 resistance 빗각: 주기적으로 선까지 bump-up. 마지막 봉 = 선 터치 + 음봉 거부(short 미러)."""
    bump_bars = (4, 10, 16, 22, 28, 34)
    out = []
    for i in range(n):
        lv = base + slope * i
        if i in bump_bars:
            high, openp, close = lv - 0.02, lv - 0.5, lv - 0.9
            low = close - 0.4
        else:
            high, openp, close = lv - 1.6, lv - 2.0, lv - 2.3
            low = close - 0.5
        vol = 100.0
        if i == n - 1:
            vol, high = last_vol, lv - 0.02
            openp, close, low = lv - 0.3, lv - 0.9, lv - 1.2  # 음봉 거부
        out.append(_mk(i, openp, high, low, close, vol))
    return out


def _descending_support(n: int = 42, base: float = 120.0, slope: float = -0.15):
    """하락 support 빗각(slope<0). 마지막 봉 양봉 터치지만 slope 게이트가 롱 차단."""
    dip_bars = (4, 10, 16, 22, 28, 34)
    out = []
    for i in range(n):
        lv = base + slope * i
        if i in dip_bars:
            low, openp, close = lv + 0.02, lv + 0.5, lv + 0.9
            high = close + 0.4
        else:
            low, openp, close = lv + 1.6, lv + 2.0, lv + 2.3
            high = close + 0.5
        vol = 100.0
        if i == n - 1:
            vol, low = 300.0, lv + 0.02
            openp, close, high = lv + 0.3, lv + 0.9, lv + 1.2
        out.append(_mk(i, openp, high, low, close, vol))
    return out


# ── ① 상승 support 터치 + 양봉 reclaim → long 발화 ──
def test_ascending_support_bounce_fires_long():
    sig = TrendlineBounceSignalEngine().evaluate(_snap(_ascending_support()))
    assert sig is not None
    assert sig.side == "long"
    assert sig.trade_style == "day"
    assert sig.engine_name == "TrendlineBounce"
    # 좌표 부호: SL < entry < TP1 < TP2
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 < sig.take_profit_2
    risk = sig.entry_price - sig.stop_loss
    assert risk > 0
    assert abs((sig.take_profit_1 - sig.entry_price) / risk - 1.5) < 1e-6  # TP1 = 1.5R
    assert abs((sig.take_profit_2 - sig.entry_price) / risk - 2.5) < 1e-6  # TP2 = 2.5R
    assert 55 <= sig.analysis_score <= 65  # base 55 + 2×touch, cap 65


# ② 터치했으나 마지막 봉 음봉(반등 실패) → None (realizable reclaim-fail 경로) ──
def test_touch_without_bullish_reclaim_returns_none():
    assert TrendlineBounceSignalEngine().evaluate(
        _snap(_ascending_support(last_bullish=False))) is None


# ②' 종가가 빗각 아래(reclaim 자체 실패) → None — 산출기 특성상 실 Trendline 주입으로 분기 검증 ──
def test_close_below_line_returns_none(monkeypatch):
    candles = _ascending_support()  # atr>0 + 거래량 통과 보장
    last_close = candles[-1].close
    injected = Trendline(
        kind="support", slope=0.0, intercept=math.log(last_close + 10.0), touches=5, tf="15m",
        anchor_bar_ts=candles[0].timestamp,
        current_value=last_close + 10.0,  # 선이 종가보다 위 → reclaim(close>line) 실패
        # slope=0 → 엔진이 읽는 value_at(n_bars) == current_value (자기참조 제거 후 계약)
        n_bars=len(candles),
    )
    monkeypatch.setattr(tbs, "detect_trendlines", lambda *a, **k: [injected])
    assert TrendlineBounceSignalEngine().evaluate(_snap(candles)) is None


# ②'' 종가가 빗각 위지만 반등 마진(0.25×ATR) 미달 → None — reclaim 자명성 보강 게이트 검증 ──
def test_close_above_line_within_margin_returns_none(monkeypatch):
    candles = _ascending_support()
    last_close = candles[-1].close
    injected = Trendline(
        kind="support", slope=0.0, intercept=math.log(last_close - 1e-9), touches=5, tf="15m",
        anchor_bar_ts=candles[0].timestamp,
        current_value=last_close - 1e-9,  # close>line 이나 마진(0.25×ATR)에 크게 미달
        n_bars=len(candles),
    )
    monkeypatch.setattr(tbs, "detect_trendlines", lambda *a, **k: [injected])
    assert TrendlineBounceSignalEngine().evaluate(_snap(candles)) is None


# ②''' 선을 전혀 안 건드린 봉(무터치)인데 양봉+마진 reclaim → None (deep-review tlb-no-touch-fire 역용) ──
def test_no_touch_bullish_reclaim_returns_none(monkeypatch):
    """A-1 repro 역용: 트리거 봉 low·close 가 선에서 0.4~0.45×ATR 떠 있어(선 미접촉) 반등 마진은 넘지만
    터치가 없다 → tol 0.1×ATR(<margin 0.25×ATR)이 발화 차단. 구 tol 0.5×ATR 이면 오발화하던 경로.
    유효 support 주입 + 트리거 봉 low=line+0.4×ATR(미터치)·close=line+0.45×ATR·양봉·고거래량 → evaluate()=None."""
    from trade.observe.analysis.technical import wilder_atr
    base = _ascending_support()
    atr = wilder_atr(base, tbs._ATR_PERIOD)
    assert atr is not None and atr > 0
    # 선을 트리거 low 아래 0.4×ATR 로 앵커 → low=line+0.4×ATR(>tol 0.1×ATR = 미터치),
    # close=line+0.45×ATR(>margin 0.25×ATR = reclaim 통과), 양봉(open<close). low 는 원 last 와 동일 →
    # ATR 불변(무터치가 유일 실패 게이트). high 를 low+0.1×ATR 로 타이트하게 두어 TR 팽창 방지.
    line_val = float(base[-1].low) - 0.4 * atr
    low = line_val + 0.40 * atr
    openp = line_val + 0.42 * atr
    close = line_val + 0.45 * atr
    high = line_val + 0.50 * atr
    candles = base[:-1] + [_mk(len(base) - 1, openp, high, low, close, base[-1].volume)]
    injected = Trendline(
        kind="support", slope=0.0, intercept=math.log(line_val), touches=5, tf="15m",
        anchor_bar_ts=candles[0].timestamp, current_value=line_val, n_bars=len(candles))
    monkeypatch.setattr(tbs, "detect_trendlines", lambda *a, **k: [injected])
    assert TrendlineBounceSignalEngine().evaluate(_snap(candles)) is None


# ③ 거래량 미달 → None ──
def test_low_volume_returns_none():
    assert TrendlineBounceSignalEngine().evaluate(
        _snap(_ascending_support(last_vol=110.0))) is None  # 110 < 1.2×100


# ④ slope<0 support → None (급락 채널 하단 매수 배제) ──
def test_negative_slope_support_returns_none():
    assert TrendlineBounceSignalEngine().evaluate(_snap(_descending_support())) is None


# ⑤ resistance 미러 → short 발화 ──
def test_resistance_bounce_fires_short():
    sig = TrendlineBounceSignalEngine().evaluate(_snap(_descending_resistance(), symbol="ETHUSDT"))
    assert sig is not None
    assert sig.side == "short"
    assert sig.trade_style == "day"
    # 좌표 부호 미러: SL > entry > TP1 > TP2
    assert sig.stop_loss > sig.entry_price > sig.take_profit_1 > sig.take_profit_2
    risk = sig.stop_loss - sig.entry_price
    assert risk > 0
    assert abs((sig.entry_price - sig.take_profit_1) / risk - 1.5) < 1e-6
    assert abs((sig.entry_price - sig.take_profit_2) / risk - 2.5) < 1e-6


# ⑥ 캔들 부족 / atr 0 → None (예외 없이) ──
def test_insufficient_candles_returns_none():
    few = [_mk(i, 100, 101, 99, 100, 100) for i in range(10)]
    assert TrendlineBounceSignalEngine().evaluate(_snap(few)) is None


def test_zero_atr_flat_candles_returns_none():
    flat = [_mk(i, 100, 100, 100, 100, 100) for i in range(40)]  # 무변동 → atr 0
    assert TrendlineBounceSignalEngine().evaluate(_snap(flat)) is None


# ── 등재 3지점 계약 (roster / thesis / sl_basis) + 무소속 catchall 흡수 ──
def test_engine_registered_across_roster_thesis_sl_basis():
    from trade.strategy.registry import live_engine_logical_names
    from trade.entry.thesis_type import resolve_thesis_type, ThesisType
    from trade.levels.basis import resolve_sl_basis
    from trade.strategy.strategies import resolve_signal_owner

    assert "TrendlineBounce" in live_engine_logical_names()
    assert resolve_thesis_type("TrendlineBounce") != ThesisType.UNKNOWN
    assert resolve_sl_basis("TrendlineBounce") == "combined:trendline+atr"
    # 전략 팩토리 Batch 1(2026-07-13): 전략 L3 가 TrendlineBounce 를 소유(day reclaim,
    # regime alignment). regime_ctx 없는 판정은 소속만 확인 → E-fire.
    assert resolve_signal_owner("TrendlineBounce") == ("L3_trendline_bounce_day", "E")
