"""trend_reversal._find_pivots ↔ indicators.find_swing SSOT 통합 거동 불변 회귀 (레벨 SSOT 1-b).

_find_pivots 자체 fractal(==max/min) 제거 → indicators.find_swing(strict=False) 위임.
거동 불변 두 성질 lock: ① ==max(window) 관대 tie ② 마지막 half 봉 제외(lookahead 안전).
"""
from engine.observe.analysis.trend_reversal import _find_pivots


def test_find_pivots_clear_pivot():
    """명확한 pivot high/low 감지 (half=2 = 5-bar)."""
    highs = [10.0, 11.0, 13.0, 11.0, 10.0, 9.0, 8.0]
    lows = [5.0, 4.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    ph, pl = _find_pivots(highs, lows, half=2)
    assert any(i == 2 and abs(p - 13.0) < 1e-9 for i, p in ph)
    assert any(i == 2 and abs(p - 3.0) < 1e-9 for i, p in pl)


def test_find_pivots_tie_preserved():
    """평평한 고점 tie(center==max)도 pivot — strict=False 관대 거동 보존."""
    highs = [10.0, 12.0, 12.0, 12.0, 10.0, 9.0, 8.0]
    lows = [5.0, 4.0, 4.0, 4.0, 5.0, 6.0, 7.0]
    ph, _ = _find_pivots(highs, lows, half=2)
    assert any(abs(p - 12.0) < 1e-9 for _, p in ph), "평평한 고점 tie 가 pivot 으로 감지돼야(==max 거동)"


def test_find_pivots_lookahead_guard():
    """마지막 half 봉 제외(우측 미확정) — lookahead 안전 보존."""
    highs = [10.0, 11.0, 20.0, 11.0, 10.0, 30.0]  # index5(30)=마지막, 우측 확정 불가
    lows = [5.0, 4.0, 3.0, 4.0, 5.0, 1.0]
    ph, pl = _find_pivots(highs, lows, half=2)
    assert not any(i == 5 for i, _ in ph), "마지막 half 봉은 우측 미확정 → pivot 제외"
    assert not any(i == 5 for i, _ in pl)


def test_find_pivots_returns_index_price_tuples():
    """반환 계약 유지: (index, price) 튜플 리스트."""
    highs = [10.0, 11.0, 13.0, 11.0, 10.0]
    lows = [5.0, 4.0, 3.0, 4.0, 5.0]
    ph, pl = _find_pivots(highs, lows, half=2)
    for item in ph + pl:
        assert isinstance(item, tuple) and len(item) == 2
        assert isinstance(item[0], int)
