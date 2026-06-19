"""Phase 4 (재설계) — LSR funding_flat 포켓 추출 엔진 단위 테스트.

원본 LSR 정비OFF 시에도 유일 +EV 셀(funding_flat)을 보존하는 LongShortRatioFlatFundingEngine 검증.
funding 게이트(정본 ±0.00005)·논리명·base 위임·engine_name 치환을 고정.
"""
from types import SimpleNamespace

from engine.decide.signal.long_short_ratio_signal import LongShortRatioFlatFundingEngine
from engine.decide.signal.engine_registry import resolve_logical_name


def test_logical_name_is_distinct():
    e = LongShortRatioFlatFundingEngine()
    assert resolve_logical_name(e) == "LongShortRatioFlatFunding"  # 원본과 별도 lifecycle/attribution


def test_funding_gate_blocks_non_flat():
    e = LongShortRatioFlatFundingEngine()
    # funding pos(>0.00005) / neg(<-0.00005) / None → 포켓 아님 → 미발화(base 호출 전 차단)
    for fr in (0.001, -0.001, 0.0001, -0.0001, None):
        snap = SimpleNamespace(funding_rate=fr, long_short_ratio=3.0,
                               candles_15m=[], candles_1h=[], symbol="X")
        assert e.evaluate(snap) is None, f"funding={fr} 는 flat 아님 → 미발화"


def test_funding_flat_delegates_and_renames(monkeypatch):
    e = LongShortRatioFlatFundingEngine()
    # base evaluate 가 신호를 내면, funding_flat 일 때 그 신호를 engine_name 치환해 반환
    from engine.decide.signal.trend_pullback import TradeSignal
    stub = TradeSignal(
        symbol="ETHUSDT", side="short", entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.5, take_profit_2=97.5, reason="LSR=3.0 극단",
        engine_name="LongShortRatioExtreme", trade_style="scalp",
    )
    monkeypatch.setattr(e._base, "evaluate", lambda snap: stub)
    snap = SimpleNamespace(funding_rate=0.00002, long_short_ratio=3.0,
                           candles_15m=[], candles_1h=[], symbol="ETHUSDT")  # flat
    out = e.evaluate(snap)
    assert out is not None
    assert out.engine_name == "LongShortRatioFlatFunding"  # 논리명 치환
    assert "funding_flat pocket" in out.reason
    assert out.side == "short" and out.entry_price == 100.0  # 나머지 geometry 보존


def test_funding_flat_but_base_none(monkeypatch):
    e = LongShortRatioFlatFundingEngine()
    monkeypatch.setattr(e._base, "evaluate", lambda snap: None)  # base 미발화
    snap = SimpleNamespace(funding_rate=0.0, long_short_ratio=3.0,
                           candles_15m=[], candles_1h=[], symbol="X")  # flat
    assert e.evaluate(snap) is None  # base None → 포켓도 None
