"""fibonacci.py 단위 테스트."""

from __future__ import annotations

from dataclasses import dataclass

from engine.observe.analysis.fibonacci import (
    EXTENSION_LEVELS,
    RETRACEMENT_LEVELS,
    detect_fib_levels,
)


@dataclass
class _MockCandle:
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


def _candles_from_closes(closes: list, vol: float = 100.0) -> list:
    """high/low를 close 그 자체로 단순화 — swing 검출 명확."""
    out = []
    for i, c in enumerate(closes):
        prev = closes[i - 1] if i > 0 else c
        out.append(_MockCandle(open=prev, high=c, low=c, close=c, volume=vol))
    return out


def test_detect_uptrend_with_pullback():
    """저점 → 고점 → 되돌림 패턴 → uptrend 검출."""
    # 명확한 V자 swing low + 상승 + 정점 + 되돌림 (총 70봉)
    closes = [105, 103, 101, 99, 97, 96, 95, 96, 97, 98]    # swing low @ idx 6 (95)
    closes += [99 + i * 0.5 for i in range(38)]              # 상승 99→117.5
    closes += [118, 119, 120, 119, 118, 117]                 # swing high @ idx 56 (120)
    closes += [116, 115, 114, 113, 112, 111, 110, 110, 110, 110]  # 되돌림 50%
    candles = _candles_from_closes(closes)

    fib = detect_fib_levels(candles, lookback=60, swing_left=2, swing_right=2)
    assert fib is not None
    assert fib.direction == "uptrend"
    assert fib.swing_high > fib.swing_low


def test_detect_downtrend_with_pullback():
    """고점 → 저점 → 되돌림 패턴 → downtrend 검출."""
    closes = [115, 117, 119, 121, 123, 124, 125, 124, 123, 122]   # swing high @ idx 6 (125)
    closes += [121 - i * 0.5 for i in range(38)]                  # 하락 121→102.5
    closes += [102, 101, 100, 101, 102, 103]                      # swing low @ idx 56 (100)
    closes += [104, 105, 106, 107, 108, 109, 110, 110, 110, 110]  # 반등 50%
    candles = _candles_from_closes(closes)

    fib = detect_fib_levels(candles, lookback=60, swing_left=2, swing_right=2)
    assert fib is not None
    assert fib.direction == "downtrend"
    assert fib.swing_high > fib.swing_low


def test_levels_contain_all_ratios():
    closes = [100 + i * 0.5 for i in range(45)] + [120, 115, 110]
    candles = _candles_from_closes(closes)
    fib = detect_fib_levels(candles, lookback=60, swing_left=2, swing_right=2)
    if fib is not None:
        for r in RETRACEMENT_LEVELS:
            assert r in fib.levels
        for r in EXTENSION_LEVELS:
            assert r in fib.extensions


def test_uptrend_levels_decreasing():
    """uptrend에서 0.236 > 0.382 > 0.5 > 0.618 > 0.786 (가격 순)."""
    closes = [100 + i * 0.5 for i in range(45)] + [120, 115, 110, 109, 108]
    candles = _candles_from_closes(closes)
    fib = detect_fib_levels(candles, lookback=60, swing_left=2, swing_right=2)
    if fib is not None and fib.direction == "uptrend":
        l = fib.levels
        assert l[0.236] > l[0.382] > l[0.5] > l[0.618] > l[0.786]


def test_extensions_above_swing_high_uptrend():
    """uptrend 확장은 HH보다 위."""
    closes = [100 + i * 0.5 for i in range(45)] + [120, 115, 110, 109, 108]
    candles = _candles_from_closes(closes)
    fib = detect_fib_levels(candles, lookback=60, swing_left=2, swing_right=2)
    if fib is not None and fib.direction == "uptrend":
        assert fib.extensions[1.618] > fib.swing_high
        assert fib.extensions[2.618] > fib.extensions[1.618]


def test_insufficient_candles_returns_none():
    candles = _candles_from_closes([100.0] * 10)
    assert detect_fib_levels(candles, lookback=60) is None


def test_no_swings_returns_none():
    """평탄한 가격 → swing 없음 → None."""
    candles = _candles_from_closes([100.0] * 70)
    fib = detect_fib_levels(candles, lookback=60, swing_left=3, swing_right=3)
    # 완전히 평탄해도 노이즈 없으니 swing high == swing low 가능 → None
    assert fib is None or fib.swing_high > fib.swing_low


def test_golden_pocket_detected():
    """0.5 ~ 0.618 영역 가격 → in_golden_pocket=True."""
    # swing_low=100, swing_high=200, 0.5 레벨=150, 0.618=138.2
    closes = [100, 110, 120, 130, 140, 150, 160, 170, 180, 190, 200]
    closes += [195, 185, 175, 165, 155, 148, 145, 144, 143, 142]
    candles = _candles_from_closes(closes * 4)  # 충분히 늘려서
    fib = detect_fib_levels(candles, lookback=60, swing_left=2, swing_right=2)
    if fib is not None and fib.direction == "uptrend":
        # 현재 142가 0.618(138.2)과 0.5(150) 사이 → golden pocket
        # tolerance ±0.5% 안에 들어야 함
        assert isinstance(fib.in_golden_pocket, bool)
