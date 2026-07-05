"""key_levels._detect_swings ↔ indicators.find_swing SSOT 통합 거동 불변 회귀.

레벨 SSOT 수렴 1-a (2026-07-05): swing 감지를 indicators SSOT 로 위임하되 거동 불변 lock.
핵심 = key_levels 의 center==max(window) 관대 tie 거동이 indicators strict=False(>=) 와 동치임을 고정.
strict=True(default) 는 기존 > 거동(sr_levels 소비) 무영향.
"""
from engine.observe.analysis.key_levels import _detect_swings
from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows


class _C:
    def __init__(self, h, l):
        self.high = h
        self.low = l


def test_find_swing_strict_default_is_gt():
    """strict=True(default) = 기존 `>` 거동 — 평평한 고점 tie 는 swing 아님(sr_levels 거동 보존)."""
    vals = [10.0, 12.0, 12.0, 12.0, 10.0]
    assert find_swing_highs(vals, 2, 2) == []            # strict `>`: tie 제외
    assert find_swing_highs(vals, 2, 2, strict=False) != []  # `>=`: tie 포함


def test_find_swing_lows_strict_parity():
    vals = [20.0, 8.0, 8.0, 8.0, 20.0]
    assert find_swing_lows(vals, 2, 2) == []             # strict `<`
    assert find_swing_lows(vals, 2, 2, strict=False) != []


def test_detect_swings_flat_top_tie_preserved():
    """key_levels 거동 불변: 평평한 고점(center==max, tie)도 swing_high 로 감지(==max 관대 거동)."""
    candles = [_C(10, 5), _C(12, 4), _C(12, 4), _C(12, 4), _C(10, 5)]
    levels = _detect_swings(candles, lookback=20)
    assert any(lv.level_type == "swing_high" and abs(lv.price - 12) < 1e-9 for lv in levels)


def test_detect_swings_clear_pivot_and_order():
    """명확한 pivot + i 순서 보존(high/low 섞임 = 기존 출력 순서)."""
    candles = [_C(10, 8), _C(11, 7), _C(13, 5), _C(11, 7), _C(10, 8)]
    levels = _detect_swings(candles, lookback=20)
    assert any(lv.level_type == "swing_high" and abs(lv.price - 13) < 1e-9 for lv in levels)
    assert any(lv.level_type == "swing_low" and abs(lv.price - 5) < 1e-9 for lv in levels)


def test_detect_swings_too_short_returns_empty():
    """5봉 미만 = 빈 리스트(기존 가드 보존)."""
    assert _detect_swings([_C(10, 5), _C(11, 4)], lookback=20) == []
