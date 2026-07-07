"""F8 재판정 (c): snapshot_parent_position — leg2-orphan 방어 체인 공통 원자 단위 검증.

`base.snapshot_parent_position(broker, symbol)`가 L2(`_position_guard`) 스냅샷으로
parent position 을 원자 재조회하는지 확인:
  - parent 존재  → 필드 값 스냅샷 반환(guard 호출됨)
  - parent 부재  → None
  - 반대방향(SHORT) → side 보존
  - `_position_guard` 부재 broker(getattr None 분기) → 직접 read 스냅샷
"""
from __future__ import annotations

from contextlib import nullcontext

from engine.execute.execution.base import (
    ParentPositionSnapshot,
    Position,
    PositionSide,
    snapshot_parent_position,
)


class _GuardBroker:
    """L2 `_position_guard` 를 가진 broker(paper/binance_virtual 동형)."""

    def __init__(self, positions):
        self.positions = positions
        self.guard_calls = 0

    def _position_guard(self):
        self.guard_calls += 1
        return nullcontext()


class _NoGuardBroker:
    """`_position_guard` 미보유 broker — getattr None 분기(직접 read)."""

    def __init__(self, positions):
        self.positions = positions


def _pos(symbol, side, qty=1.0, entry=65000.0, sl=64000.0, lev=10):
    return Position(
        symbol=symbol, quantity=qty, entry_price=entry, leverage=lev,
        side=side, stop_loss=sl,
    )


def test_parent_present_long_snapshot_fields():
    broker = _GuardBroker({"BTCUSDT": _pos("BTCUSDT", PositionSide.LONG)})
    snap = snapshot_parent_position(broker, "BTCUSDT")
    assert isinstance(snap, ParentPositionSnapshot)
    assert snap.symbol == "BTCUSDT"
    assert snap.side == PositionSide.LONG
    assert float(snap.quantity) == 1.0
    assert float(snap.entry_price) == 65000.0
    assert float(snap.stop_loss) == 64000.0
    assert int(snap.leverage) == 10
    assert broker.guard_calls == 1  # L2 락 하에서 재조회


def test_parent_absent_returns_none():
    broker = _GuardBroker({})
    assert snapshot_parent_position(broker, "BTCUSDT") is None
    assert broker.guard_calls == 1  # 부재 판정도 락 하에서


def test_parent_opposite_direction_short_preserved():
    broker = _GuardBroker(
        {"ETHUSDT": _pos("ETHUSDT", PositionSide.SHORT, entry=3000.0, sl=3100.0)})
    snap = snapshot_parent_position(broker, "ETHUSDT")
    assert snap is not None
    assert snap.side == PositionSide.SHORT
    assert float(snap.entry_price) == 3000.0
    assert float(snap.stop_loss) == 3100.0


def test_parent_stop_loss_none_preserved():
    broker = _GuardBroker(
        {"BTCUSDT": _pos("BTCUSDT", PositionSide.LONG, sl=None)})
    snap = snapshot_parent_position(broker, "BTCUSDT")
    assert snap is not None
    assert snap.stop_loss is None  # raw 보존(coerce 없음)


def test_no_guard_broker_direct_read():
    broker = _NoGuardBroker({"BTCUSDT": _pos("BTCUSDT", PositionSide.LONG)})
    snap = snapshot_parent_position(broker, "BTCUSDT")
    assert snap is not None
    assert float(snap.quantity) == 1.0
    assert snapshot_parent_position(_NoGuardBroker({}), "BTCUSDT") is None
