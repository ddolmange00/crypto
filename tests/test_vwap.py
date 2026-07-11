"""vwap.py + vwap_reclaim_signal.py 단위 테스트."""

from __future__ import annotations

from dataclasses import dataclass

from engine.observe.analysis.vwap import compute_vwap
from trade.strategy.engines.vwap_reclaim_signal import VWAPReclaimSignalEngine


@dataclass
class _MockCandle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 100.0


def _candles(closes: list, vols: list = None) -> list:
    out = []
    for i, c in enumerate(closes):
        prev = closes[i - 1] if i > 0 else c
        v = vols[i] if vols else 100.0
        out.append(_MockCandle(open=prev, high=c, low=c, close=c, volume=v))
    return out


def test_vwap_constant_price():
    """평탄 가격 → VWAP == price, σ == 0."""
    vp = compute_vwap(_candles([100.0] * 20))
    assert vp is not None
    assert abs(vp.vwap - 100.0) < 1e-9
    assert vp.upper_1sigma == vp.lower_1sigma == 100.0


def test_vwap_position_above():
    """현재 가격 > VWAP → position == 'above' 계열."""
    closes = [100.0] * 19 + [105.0]
    vp = compute_vwap(_candles(closes))
    assert vp is not None
    assert vp.current_price == 105.0
    assert vp.position.startswith("above")


def test_vwap_position_below():
    closes = [100.0] * 19 + [95.0]
    vp = compute_vwap(_candles(closes))
    assert vp is not None
    assert vp.position.startswith("below")


def test_vwap_volume_weighted():
    """저가 봉 volume 1000, 고가 봉 volume 10 → VWAP은 저가에 가까움."""
    closes = [100.0] * 15 + [200.0] * 5
    vols = [1000.0] * 15 + [10.0] * 5
    vp = compute_vwap(_candles(closes, vols))
    assert vp is not None
    # 평균이 weighted = (100×15000 + 200×50) / 15050 ≈ 100.33
    assert 100 <= vp.vwap < 110


def test_vwap_insufficient_data():
    assert compute_vwap(_candles([100.0] * 5)) is None


def test_vwap_zero_volume_ignored():
    """volume 0인 봉은 무시."""
    closes = [100.0] * 20
    vols = [0.0] * 20
    vp = compute_vwap(_candles(closes, vols))
    assert vp is None  # 모두 0 → typical_prices 비어있음


# ── 시그널 엔진 smoke ────────────────────────────────────────────────────

def test_engine_unsupported_symbol_returns_none():
    e = VWAPReclaimSignalEngine()

    class S:
        symbol = "DOGEUSDT"
        candles_15m = ()
        candles_1h = ()
        candles_4h = ()
        candles_1d = ()

    assert e.evaluate(S()) is None


def test_engine_insufficient_data_returns_none():
    e = VWAPReclaimSignalEngine()

    class S:
        symbol = "BTCUSDT"
        candles_15m = ()
        candles_1h = ()
        candles_4h = ()
        candles_1d = ()

    assert e.evaluate(S()) is None
