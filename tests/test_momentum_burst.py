"""momentum_burst_signal.py 단위 테스트.

복잡한 마켓 시뮬레이션 대신 핵심 분기 검증만 (전체 백테스트로 통합 검증).
"""

from __future__ import annotations

from engine.decide.signal.momentum_burst_signal import MomentumBurstSignalEngine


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
