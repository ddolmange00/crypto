"""Phase 5 (재설계) — DoubleBottom/Top + anti-FOMO 계약 테스트.

합성 패턴으로 발화 + overshoot skip + confirm 봉 쿨다운 + 무패턴 None 검증.
"""
from types import SimpleNamespace

from trade.strategy.engines.chart_patterns.double_pattern import DoubleBottomEngine, DoubleTopEngine


def _c(close, ts, hi=None, lo=None):
    return SimpleNamespace(
        open=close, high=hi if hi is not None else close + 0.2,
        low=lo if lo is not None else close - 0.2, close=close, volume=1000.0, timestamp=ts,
    )


def _double_bottom(last_close=106.35):
    """명확한 더블바텀: 하락→low1(~100)→넥라인(high≈106.2)→low2(~100.5)→넥라인 위 돌파."""
    closes = []
    closes += [110 - i for i in range(11)]            # 0..10: 110→100 (low1 @10)
    closes += [100 + 0.6 * i for i in range(1, 10)]   # 11..19: 100.6→105.4
    closes += [106.0]                                  # 20: neckline peak(high 106.2)
    closes += [106.0 - 0.55 * i for i in range(1, 10)]  # 21..29
    closes += [100.5]                                  # 30: low2
    closes += [100.9 + 0.25 * i for i in range(1, 19)]  # 31..48: rally(넥라인 아래 유지, monotonic)
    closes += [last_close]                             # 49: breakout close(>넥라인 106.2)
    return [_c(c, ts=i) for i, c in enumerate(closes)]


def _double_top(last_close=93.65):
    """명확한 더블탑: 상승→high1(~100)→넥라인(low≈93.8)→high2(~100)→넥라인 아래 이탈."""
    closes = []
    closes += [90 + i for i in range(11)]             # 0..10: 90→100 (high1 @10)
    closes += [100 - 0.6 * i for i in range(1, 10)]   # 11..19: 99.4→94.6
    closes += [94.0]                                   # 20: neckline trough(low 93.8)
    closes += [94.0 + 0.55 * i for i in range(1, 10)]  # 21..29: 94.55→98.95
    closes += [100.0]                                  # 30: high2
    closes += [99.7 - 0.30 * i for i in range(1, 19)]  # 31..48: decline(넥라인 위 유지, monotonic)
    closes += [last_close]                             # 49: breakdown close(<넥라인 93.8)
    return [_c(c, ts=i) for i, c in enumerate(closes)]


def test_double_bottom_detects_long():
    eng = DoubleBottomEngine()
    res = eng.detect(_double_bottom(), atr=1.5)
    assert res is not None and res.side == "long"
    assert res.stop_loss < res.entry < res.take_profit_1
    assert res.neckline <= res.entry  # 넥라인 돌파


def test_double_bottom_overshoot_skipped():
    """close 가 넥라인을 0.5ATR 초과로 지나치면(추격) base.evaluate 가 skip."""
    eng = DoubleBottomEngine()
    snap = SimpleNamespace(symbol="X", candles_15m=_double_bottom(last_close=130.0))
    # confluence 등 외부 의존은 evaluate 안에서 — block 없게 패치
    import engine.observe.analysis.confluence as conf
    orig = conf.analyze_snapshot
    conf.analyze_snapshot = lambda s: SimpleNamespace(block_long=False, block_short=False, score=40, verdict="x", reasons=())
    try:
        assert eng.evaluate(snap) is None  # 130 >> neckline 106 → overshoot
    finally:
        conf.analyze_snapshot = orig


def test_double_bottom_cooldown(monkeypatch):
    eng = DoubleBottomEngine()
    snap = SimpleNamespace(symbol="X", candles_15m=_double_bottom())
    import engine.observe.analysis.confluence as conf
    monkeypatch.setattr(conf, "analyze_snapshot",
                        lambda s: SimpleNamespace(block_long=False, block_short=False, score=40, verdict="x", reasons=()))
    s1 = eng.evaluate(snap)
    s2 = eng.evaluate(snap)  # 같은 confirm 봉 → 쿨다운
    assert s1 is not None and s1.engine_name == "DoubleBottom"
    assert s2 is None


def test_double_top_detects_short():
    eng = DoubleTopEngine()
    res = eng.detect(_double_top(), atr=1.5)
    assert res is not None and res.side == "short"
    assert res.take_profit_1 < res.entry < res.stop_loss


def test_no_pattern_returns_none():
    eng = DoubleBottomEngine()
    flat = [_c(100.0, ts=i) for i in range(50)]  # 평탄 → swing 없음
    assert eng.detect(flat, atr=1.5) is None
