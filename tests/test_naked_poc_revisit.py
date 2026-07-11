"""AB-0029 / IMP-377 E4 — NakedPOCRevisit 엔진 테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.naked_poc_revisit_signal import NakedPOCRevisitEngine, is_enabled

_N = datetime(2026, 1, 1, tzinfo=timezone.utc)
_PATCH = "trade.strategy.engines.naked_poc_revisit_signal.analyze_snapshot"


def _mock_analysis(block_long=False, block_short=False):
    a = MagicMock()
    a.verdict = "NEUTRAL"
    a.score = 50
    a.reasons = ()
    a.volatility = MagicMock(sltp_multiplier=1.0)
    a.block_long = block_long
    a.block_short = block_short
    return a


def _c1h(*, naked=True):
    # prior 36봉(POC window 고정): 105 부근 대량(POC≈105)
    prior = []
    for i in range(36):
        px = 105.0 if i % 2 == 0 else 104.5
        vol = 5000.0 if i % 2 == 0 else 1000.0
        prior.append(Candle(_N + timedelta(hours=i), px, px + 0.4, px - 0.4, px, vol))
    # recent 12봉: naked=True 면 100 부근(POC 미터치) / False 면 105 관통
    rc = 100.0 if naked else 105.0
    recent = [Candle(_N + timedelta(hours=36 + i), rc, rc + 0.4, rc - 0.4, rc, 1000.0)
              for i in range(12)]
    return prior + recent


def _c15(*, current=104.52, hammer=True):
    out = [Candle(_N + timedelta(minutes=15 * i), current, current + 0.18, current - 0.2, current, 1000.0)
           for i in range(23)]
    if hammer:
        out.append(Candle(_N + timedelta(minutes=15 * 23), current + 0.03, current + 0.08,
                          current - 0.72, current, 1500.0))   # 긴 아래꼬리 해머
    else:
        out.append(Candle(_N + timedelta(minutes=15 * 23), current, current + 0.5,
                          current - 0.5, current - 0.4, 1500.0))
    return out


def _snapshot(c1h=None, c15=None):
    c1h = c1h if c1h is not None else _c1h()
    c15 = c15 if c15 is not None else _c15()
    return MarketSnapshot(symbol="BTCUSDT", mark_price=c15[-1].close, funding_rate=0.0,
                          candles_15m=c15, candles_1h=c1h)


def _run(snap, **kw):
    with patch(_PATCH, return_value=_mock_analysis(**kw)):
        return NakedPOCRevisitEngine().evaluate(snap)


def test_disabled_by_default():
    assert is_enabled() is False


def test_fires_long_toward_naked_poc_above():
    sig = _run(_snapshot())
    assert sig is not None
    assert sig.side == "long"
    assert sig.engine_name == "NakedPOCRevisit"
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2


def test_no_fire_when_poc_touched_not_naked():
    assert _run(_snapshot(c1h=_c1h(naked=False))) is None


def test_no_fire_when_too_far():
    # 현재가 101 = POC(105)에서 멀리(>1.5ATR)
    assert _run(_snapshot(c15=_c15(current=101.0))) is None


def test_no_fire_when_already_reached():
    # 현재가 104.95 = POC(105)에 거의 도달(<0.3ATR) → 자석 소진
    assert _run(_snapshot(c15=_c15(current=104.95))) is None


def test_no_fire_without_reversal_candle():
    assert _run(_snapshot(c15=_c15(hammer=False))) is None


def test_no_fire_when_block_long():
    assert _run(_snapshot(), block_long=True) is None


def _c1h_short():
    # prior 36봉: POC≈95 (아래). recent 12봉: 96 부근(POC 95 미터치=naked)
    prior = [Candle(_N + timedelta(hours=i),
                    (95.0 if i % 2 == 0 else 95.5), (95.0 if i % 2 == 0 else 95.5) + 0.4,
                    (95.0 if i % 2 == 0 else 95.5) - 0.4, (95.0 if i % 2 == 0 else 95.5),
                    (5000.0 if i % 2 == 0 else 1000.0)) for i in range(36)]
    recent = [Candle(_N + timedelta(hours=36 + i), 96.0, 96.4, 95.7, 96.0, 1000.0) for i in range(12)]
    return prior + recent


def _c15_short(current=95.6):
    out = [Candle(_N + timedelta(minutes=15 * i), current, current + 0.2, current - 0.18, current, 1000.0)
           for i in range(23)]
    # 슈팅스타(긴 위꼬리) = bearish 반전
    out.append(Candle(_N + timedelta(minutes=15 * 23), current - 0.03, current + 0.72, current - 0.08, current, 1500.0))
    return out


def test_fires_short_toward_naked_poc_below():
    snap = MarketSnapshot(symbol="BTCUSDT", mark_price=95.6, funding_rate=0.0,
                          candles_15m=_c15_short(), candles_1h=_c1h_short())
    sig = _run(snap)
    assert sig is not None
    assert sig.side == "short"
    assert sig.take_profit_2 <= sig.take_profit_1 < sig.entry_price < sig.stop_loss
    assert abs(sig.take_profit_1 - 95.0) < 0.5    # TP1 ≈ POC(자석 타깃)
