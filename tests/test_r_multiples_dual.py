"""IMP-297: dual-R 좌표계 (strategy_r / execution_r) 단위 테스트.

add-on 후 두 R 분기 + Position.initial_entry_price 보존/영속 검증.
"""
from __future__ import annotations

import pytest

from engine.execute.execution.base import Position, PositionSide
from engine.execute.execution.r_multiples import strategy_r, execution_r, r_snapshot, R_BASIS_VERSION


def _pos(side=PositionSide.LONG, entry=100.0, isl=95.0, initial_entry=None):
    return Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=5, side=side,
        stop_loss=isl, initial_stop_loss=isl, initial_entry_price=initial_entry,
    )


def test_initial_entry_price_defaults_to_entry():
    """__post_init__: initial_entry_price 미지정 → entry_price 복사."""
    p = _pos(entry=100.0)
    assert p.initial_entry_price == pytest.approx(100.0)


def test_pre_addon_strategy_equals_execution():
    """add-on 전(initial==avg) 두 R 동일."""
    p = _pos(entry=100.0, isl=95.0)  # initial_entry=100 (auto)
    assert strategy_r(p, 110.0) == pytest.approx(execution_r(p, 110.0))
    assert strategy_r(p, 110.0) == pytest.approx(2.0)  # +10 / risk5


def test_post_addon_divergence_long():
    """add-on 으로 avg 가 바뀌면 strategy(초기 100) vs execution(avg 95) 분기."""
    # 1차 100 진입(risk 5, isl 95) → 2차 추가로 avg 97.5 로 하락 가정
    p = _pos(entry=97.5, isl=95.0, initial_entry=100.0)
    # strategy_r: (110-100)/(100-95)=2.0  /  execution_r: (110-97.5)/(97.5-95)=12.5/2.5=5.0
    assert strategy_r(p, 110.0) == pytest.approx(2.0)
    assert execution_r(p, 110.0) == pytest.approx(5.0)
    assert strategy_r(p, 110.0) != execution_r(p, 110.0)


def test_short_side():
    p = _pos(side=PositionSide.SHORT, entry=100.0, isl=105.0)  # risk 5
    # SHORT 이익 = 가격 하락. mark 90 → (100-90)/5 = 2.0
    assert strategy_r(p, 90.0) == pytest.approx(2.0)
    assert execution_r(p, 90.0) == pytest.approx(2.0)


def test_invalid_inputs_return_none():
    p = _pos()
    assert strategy_r(p, 0.0) is None        # mark<=0
    assert execution_r(p, -1.0) is None
    # initial_sl 없음
    p2 = Position(symbol="X", quantity=1.0, entry_price=100.0, leverage=5,
                  side=PositionSide.LONG, stop_loss=None)
    p2.initial_stop_loss = None
    assert strategy_r(p2, 110.0) is None
    assert execution_r(p2, 110.0) is None


def test_zero_risk_returns_none():
    """entry==initial_sl → risk 0 → None (분모 0 보호)."""
    p = _pos(entry=100.0, isl=100.0)
    assert execution_r(p, 110.0) is None


def test_r_snapshot_carries_basis_no_naked_r():
    """r_snapshot 은 항상 basis/version 동반 (naked r_multiple 금지)."""
    p = _pos(entry=97.5, isl=95.0, initial_entry=100.0)
    snap = r_snapshot(p, 110.0)
    assert snap["r_basis_version"] == R_BASIS_VERSION
    assert snap["strategy_r"] == pytest.approx(2.0)
    assert snap["execution_r"] == pytest.approx(5.0)
    assert snap["initial_entry_price"] == pytest.approx(100.0)
    assert snap["avg_entry_price"] == pytest.approx(97.5)


def test_addon_preserves_initial_entry_price():
    """add-on(broker 가 entry_price 가중평균으로 변경) 후에도 initial_entry_price 불변."""
    p = _pos(entry=100.0, isl=95.0)
    assert p.initial_entry_price == pytest.approx(100.0)
    # broker add-on 시뮬: 가중평균으로 entry_price 만 갱신
    p.entry_price = 97.5
    p.quantity = 2.0
    assert p.initial_entry_price == pytest.approx(100.0)  # 첫 진입가 보존
    # strategy_r 는 여전히 초기 100 기준
    assert strategy_r(p, 110.0) == pytest.approx(2.0)


def test_strategy_r_fallback_when_initial_entry_missing():
    """initial_entry_price None(legacy/rehydrate) → entry_price fallback."""
    p = Position(symbol="X", quantity=1.0, entry_price=100.0, leverage=5,
                 side=PositionSide.LONG, stop_loss=95.0, initial_stop_loss=95.0)
    p.initial_entry_price = None  # 강제 미설정
    # entry_price(100) fallback → (110-100)/5 = 2.0
    assert strategy_r(p, 110.0) == pytest.approx(2.0)
