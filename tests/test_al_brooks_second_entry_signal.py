"""Unit tests for AlBrooksSecondEntryEngine — meta wrapper second-entry."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
from trade.strategy.engines.trend_pullback import TradeSignal


_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _make_candles(count=30, base=100.0, minutes=15):
    candles = []
    for i in range(count):
        ts = _NOW - timedelta(minutes=minutes * (count - 1 - i))
        candles.append(Candle(ts, base, base + 1, base - 1, base, 1000.0))
    return candles


def _snapshot(symbol="BTCUSDT", candles=None):
    candles = candles or _make_candles()
    return MarketSnapshot(
        symbol=symbol,
        mark_price=candles[-1].close,
        funding_rate=0.0,
        candles_15m=candles,
        candles_1h=[],
        candles_4h=(),
        candles_1d=(),
    )


class _StubEngine:
    """Inner engine stub that returns a fixed signal (or None)."""

    def __init__(self, signal):
        self._signal = signal

    def evaluate(self, snapshot):
        return self._signal


def _long_sig(entry=100.0, sl=95.0):
    # H-03: TP1을 정확히 1.5R로 설정 — AlBrooks RR 재검증 필터 통과 보장
    risk = entry - sl
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=entry, stop_loss=sl,
        take_profit_1=entry + 1.5 * risk, take_profit_2=entry + 3.0 * risk,
        reason="stub long", analysis_score=60, analysis_verdict="ALLOW_LONG",
        analysis_reasons=(), trade_style="scalp",
    )


def _short_sig(entry=100.0, sl=105.0):
    # H-03: TP1을 정확히 1.5R로 설정 — AlBrooks RR 재검증 필터 통과 보장
    risk = sl - entry
    return TradeSignal(
        symbol="BTCUSDT", side="short", entry_price=entry, stop_loss=sl,
        take_profit_1=entry - 1.5 * risk, take_profit_2=entry - 3.0 * risk,
        reason="stub short", analysis_score=60, analysis_verdict="ALLOW_SHORT",
        analysis_reasons=(), trade_style="scalp",
    )


def test_no_signal_without_recent_stop_out():
    """1차 stop-out 기록이 없으면 None."""
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_long_sig())])
    sig = engine.evaluate(_snapshot())
    assert sig is None


def test_signal_fires_after_recent_long_stop_out():
    """최근 20봉 안 같은 방향 SL 발생 + 새 시그널 → 2차 진입."""
    candles = _make_candles()
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_long_sig())])
    # Stop-out 5봉 전
    stop_ts = candles[-1].timestamp - timedelta(minutes=15 * 5)
    engine.register_stop_out("BTCUSDT", "long", stop_ts)

    sig = engine.evaluate(_snapshot(candles=candles))
    assert sig is not None
    assert sig.side == "long"
    assert sig.trade_style == "scalp"
    # 1.5R / 3R 정규화 확인
    risk = sig.entry_price - sig.stop_loss
    assert abs(sig.take_profit_1 - (sig.entry_price + 1.5 * risk)) < 1e-6
    assert abs(sig.take_profit_2 - (sig.entry_price + 3.0 * risk)) < 1e-6
    # +1 보너스: simulator stable sort에서 inner(60)보다 AlBrooks(61)가 우선 선택되도록
    assert sig.analysis_score == 61


def test_signal_blocked_if_stop_out_too_old():
    """21봉 이상 지난 SL 기록은 무효 (window=20봉 기준)."""
    candles = _make_candles()
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_long_sig())])
    stop_ts = candles[-1].timestamp - timedelta(minutes=15 * 21)
    engine.register_stop_out("BTCUSDT", "long", stop_ts)
    sig = engine.evaluate(_snapshot(candles=candles))
    assert sig is None


def test_signal_blocked_if_stop_out_opposite_side():
    """SL은 short이었는데 새 시그널은 long → 방향 불일치, 차단."""
    candles = _make_candles()
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_long_sig())])
    stop_ts = candles[-1].timestamp - timedelta(minutes=15 * 3)
    engine.register_stop_out("BTCUSDT", "short", stop_ts)
    sig = engine.evaluate(_snapshot(candles=candles))
    assert sig is None


def test_signal_fires_for_short_side_too():
    candles = _make_candles()
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_short_sig())])
    stop_ts = candles[-1].timestamp - timedelta(minutes=15 * 2)
    engine.register_stop_out("BTCUSDT", "short", stop_ts)
    sig = engine.evaluate(_snapshot(candles=candles))
    assert sig is not None
    assert sig.side == "short"
    risk = sig.stop_loss - sig.entry_price
    assert abs(sig.take_profit_1 - (sig.entry_price - 1.5 * risk)) < 1e-6


def test_no_inner_engines_returns_none():
    engine = AlBrooksSecondEntryEngine()
    sig = engine.evaluate(_snapshot())
    assert sig is None


def test_unsupported_symbol_returns_none():
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_long_sig())])
    engine.register_stop_out("DOGEUSDT", "long", _NOW)
    snap = _snapshot(symbol="DOGEUSDT")
    sig = engine.evaluate(snap)
    assert sig is None


def test_clear_history_removes_records():
    candles = _make_candles()
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([_StubEngine(_long_sig())])
    stop_ts = candles[-1].timestamp - timedelta(minutes=15 * 2)
    engine.register_stop_out("BTCUSDT", "long", stop_ts)
    assert engine.evaluate(_snapshot(candles=candles)) is not None
    engine.clear_history()
    assert engine.evaluate(_snapshot(candles=candles)) is None


def test_no_self_loop_when_self_in_inner():
    """attach_inner_engines가 self를 제외해야 무한루프 없음."""
    engine = AlBrooksSecondEntryEngine()
    engine.attach_inner_engines([engine, _StubEngine(_long_sig())])
    # 내부 리스트에 self 없음을 간접 검증: 호출 정상
    engine.register_stop_out("BTCUSDT", "long", _NOW)
    sig = engine.evaluate(_snapshot())
    assert sig is not None
    assert sig.side == "long"
