"""tp_policy.py 단위 테스트."""

from __future__ import annotations

from trade.levels.targets import (
    TRAIL_DONCHIAN,
    TRAIL_NONE,
    compute_donchian_trail_long,
    compute_donchian_trail_short,
    resolve_tp_policy,
)
from engine.decide.signal.grade import GRADE_A, GRADE_A_PLUS, GRADE_B


def test_a_plus_policy_uses_trailing():
    p = resolve_tp_policy(GRADE_A_PLUS)
    assert p.tp1_qty_pct == 0.5
    assert p.close_at_tp1 is False
    assert p.move_to_be_at_tp1 is True
    assert p.trail_mode == TRAIL_DONCHIAN
    assert p.trail_lookback == 5


def test_a_policy_no_trailing_be_at_tp1():
    p = resolve_tp_policy(GRADE_A)
    assert p.tp1_qty_pct == 0.5
    assert p.close_at_tp1 is False
    assert p.move_to_be_at_tp1 is True
    assert p.trail_mode == TRAIL_NONE


def test_b_policy_closes_at_tp1():
    """B 등급: TP1에서 100% 청산 (욕심 X)."""
    p = resolve_tp_policy(GRADE_B)
    assert p.tp1_qty_pct == 1.0
    assert p.close_at_tp1 is True


def test_unknown_grade_falls_back_to_safe_default():
    p = resolve_tp_policy("UNKNOWN")
    assert p.tp1_qty_pct == 0.5
    assert p.close_at_tp1 is False


def test_tp_policy_table_grade_style_fields():
    """F15: grade×style 테이블 필드 고정(tp1_qty_pct·trail_mode·trail_lookback) — 드리프트 가드.
    day 스타일은 swing 테이블로 라우팅(resolve_tp_policy: trade_style in {swing,day})."""
    aps = resolve_tp_policy("A+", "swing")
    assert (aps.tp1_qty_pct, aps.trail_mode, aps.trail_lookback) == (0.3, TRAIL_DONCHIAN, 20)
    ad = resolve_tp_policy("A", "day")   # day → swing 테이블
    assert (ad.tp1_qty_pct, ad.trail_mode, ad.trail_lookback) == (0.5, TRAIL_DONCHIAN, 10)
    bs = resolve_tp_policy("B", "scalp")
    assert (bs.tp1_qty_pct, bs.trail_mode, bs.trail_lookback) == (1.0, TRAIL_NONE, 0)


# ── donchian trailing ────────────────────────────────────────────────────

def test_donchian_long_trail_raises_sl():
    """Long: trail SL이 직전 N봉 최저 위로 올라옴."""
    recent_lows = [100, 102, 104, 105, 106]
    sl = compute_donchian_trail_long(recent_lows, current_sl=99, lookback=5)
    assert sl == 100  # 최근 5봉 중 최저


def test_donchian_long_trail_never_drops():
    """SL은 절대 내려가지 않는다."""
    recent_lows = [100, 95, 90]
    sl = compute_donchian_trail_long(recent_lows, current_sl=110, lookback=3)
    assert sl == 110  # current_sl이 더 높으므로 유지


def test_donchian_short_trail_drops_sl():
    """Short: trail SL이 직전 N봉 최고 아래로 내려옴."""
    recent_highs = [100, 98, 96, 95, 94]
    sl = compute_donchian_trail_short(recent_highs, current_sl=105, lookback=5)
    assert sl == 100


def test_donchian_short_trail_never_rises():
    recent_highs = [100, 105, 110]
    sl = compute_donchian_trail_short(recent_highs, current_sl=95, lookback=3)
    assert sl == 95


def test_donchian_empty_lookback_keeps_sl():
    assert compute_donchian_trail_long([], current_sl=100, lookback=5) == 100
    assert compute_donchian_trail_short([], current_sl=100, lookback=5) == 100


def test_donchian_zero_lookback_keeps_sl():
    assert compute_donchian_trail_long([1, 2, 3], current_sl=100, lookback=0) == 100
