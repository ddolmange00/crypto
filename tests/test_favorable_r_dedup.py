"""tests/test_favorable_r_dedup.py — R3 dedup: favorable_r SSOT (2026-06-13).

검증: 2개 verbatim copy(pre_tp_profit_trail·stop_tighten_guard)가 r_multiples.favorable_r 로 통합
+ inline 동작(abs risk·initial_stop_loss||stop_loss 폴백) 보존.
"""
import pytest

from engine.execute.execution.base import PositionSide
from engine.execute.execution.r_multiples import favorable_r
from engine.execute.execution.pre_tp_profit_trail import _favorable_r as pre_tp_fav
from engine.execute.execution.stop_tighten_guard import _favorable_r as guard_fav


class _Pos:
    def __init__(self, side=PositionSide.LONG, entry=100.0, init_sl=95.0, sl=95.0):
        self.side = side
        self.entry_price = entry
        self.initial_stop_loss = init_sl
        self.stop_loss = sl


def test_all_three_are_same_ssot():
    # 2 copy 가 r_multiples SSOT 로 통합 = 동일 객체(드리프트 불가)
    assert favorable_r is pre_tp_fav is guard_fav


def test_long_basic():
    assert favorable_r(_Pos(), 110.0) == pytest.approx(2.0)   # (110-100)/5


def test_short_basic():
    p = _Pos(side=PositionSide.SHORT, entry=100.0, init_sl=105.0, sl=105.0)
    assert favorable_r(p, 90.0) == pytest.approx(2.0)         # (100-90)/5


def test_initial_sl_fallback_to_current():
    # initial_stop_loss None → 현 stop_loss 폴백(execution_r 과 차이점)
    p = _Pos(init_sl=None, sl=96.0)
    assert favorable_r(p, 104.0) == pytest.approx(1.0)        # (104-100)/4


def test_risk_zero_none():
    assert favorable_r(_Pos(entry=100.0, init_sl=100.0, sl=100.0), 110.0) is None


def test_invalid_none():
    assert favorable_r(_Pos(entry=None, init_sl=None, sl=None), 110.0) is None
    assert favorable_r(_Pos(entry=0.0), 110.0) is None        # entry<=0


def test_negative_fav_when_underwater():
    # 손실 중이면 음수 R (inline 동작 — abs risk, 부호는 fav 가 결정)
    assert favorable_r(_Pos(), 98.0) == pytest.approx(-0.4)   # (98-100)/5
