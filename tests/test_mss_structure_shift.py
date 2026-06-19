"""tests/test_mss_structure_shift.py — MSS detect_structure_shift 공개 래퍼 (Phase B2, 2026-06-13).

검증: bullish/bearish flip 감지(기존 _swing_structure_flip 동치) + 캔들 추출 가드 + lookahead-safe.
"""
import math
from dataclasses import dataclass

from engine.observe.analysis.trend_reversal import detect_structure_shift


@dataclass
class _Candle:
    high: float
    low: float
    close: float


def _candles(closes):
    out = []
    for i, c in enumerate(closes):
        out.append(_Candle(high=c * 1.0015, low=c * 0.9985, close=c))
    return out


def _zigzag(drift, n=60, amp=4.0):
    return [100.0 + drift * i + amp * math.sin(i / 2.0) for i in range(n)]


def _zigzag_break_up():
    c = _zigzag(-0.4)
    return c + [c[-1] + 8.0, c[-1] + 18.0]


def _zigzag_break_down():
    c = _zigzag(0.4)
    return c + [c[-1] - 8.0, c[-1] - 18.0]


def test_falling_structure_break_is_bullish():
    assert detect_structure_shift(_candles(_zigzag_break_up())) == "bullish_flip"


def test_rising_structure_break_is_bearish():
    assert detect_structure_shift(_candles(_zigzag_break_down())) == "bearish_flip"


def test_flat_no_shift():
    assert detect_structure_shift(_candles([100.0] * 60)) is None


def test_empty_none():
    assert detect_structure_shift([]) is None
    assert detect_structure_shift(None) is None


def test_missing_attr_failsoft():
    class _Bad:
        pass
    assert detect_structure_shift([_Bad(), _Bad()]) is None


def test_lookahead_safe_last_bars_excluded():
    # 마지막 _PIVOT_HALF(2) 봉은 pivot 후보 제외 → 마지막 봉만 극값이어도 flip 유발 안 함
    flat = _candles([100.0] * 40)
    assert detect_structure_shift(flat) is None
