"""retest_reclaim_confirmed 확증 게이트 primitive (ENTRY_ARCHITECTURE_REDESIGN §2 불가침 게이트).

핵심 불변식(EV 하니스 검증 2026-07-14):
- 확증 = 돌파레벨로 되돌림(retest) + 레벨 완전 재복귀(reclaim, strict) 한 최초 봉 index.
- 거짓돌파(되돌아와 레벨 반대편 마감)·runaway(되돌림 없이 달아남) 둘 다 배제 → None.
- long/short 미러. window 밖 확증 미인정. lookahead 0(각 봉 마감만).
"""
from __future__ import annotations

from types import SimpleNamespace

from trade.strategy.engines.setup_primitives import retest_reclaim_confirmed


def _c(low, high, close):
    return SimpleNamespace(low=float(low), high=float(high), close=float(close))


def test_long_confirmed_retest_reclaim():
    # level=100. 봉1: 안 되돌아옴(low 101). 봉2: 되돌림(low 99.5) + 재복귀(close 100.5) → 확증 index 1.
    fwd = [_c(101, 103, 102), _c(99.5, 101, 100.5), _c(100, 102, 101)]
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=True, window=8) == 1


def test_long_runaway_no_retest_none():
    # 되돌림 없이 달아남(전 봉 low>level) → 미확증 None(runaway 배제).
    fwd = [_c(101, 104, 103), _c(103, 106, 105), _c(105, 108, 107)]
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=True, window=8) is None


def test_long_false_break_close_below_none():
    # 되돌아왔으나 레벨 아래로 마감(close<level) = 거짓돌파 → 미확증 None.
    fwd = [_c(99.0, 101, 99.5), _c(98.0, 99.8, 98.5)]
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=True, window=8) is None


def test_short_confirmed_mirror():
    # level=100 하향돌파. 봉2: 되돌림 위로(high 100.5) + 레벨 아래 재복귀(close 99.5) → 확증 index 1.
    fwd = [_c(97, 99, 98), _c(99, 100.5, 99.5), _c(97, 99, 98)]
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=False, window=8) == 1


def test_window_respected():
    # 확증봉이 window 밖(index 3)이면 미인정(window=2).
    fwd = [_c(101, 103, 102), _c(101, 103, 102), _c(101, 103, 102), _c(99.5, 101, 100.5)]
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=True, window=2) is None
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=True, window=8) == 3


def test_empty_or_zero_window_none():
    assert retest_reclaim_confirmed([], 100.0, is_long=True, window=8) is None
    assert retest_reclaim_confirmed([_c(99.5, 101, 100.5)], 100.0, is_long=True, window=0) is None


def test_strict_reclaim_boundary():
    # close == level 은 재복귀 인정(>=), low == level 은 되돌림 인정(<=) — 경계 포함.
    fwd = [_c(100.0, 101, 100.0)]
    assert retest_reclaim_confirmed(fwd, 100.0, is_long=True, window=8) == 0
