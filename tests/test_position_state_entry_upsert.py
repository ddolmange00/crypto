from types import SimpleNamespace

import bot
from engine.execute.execution.base import PositionSide
from engine.infra.state.position_state import PositionStateStore


def test_entry_position_state_upsert_uses_broker_ssot(tmp_path):
    store = PositionStateStore(tmp_path / "position_state.json")
    signal = SimpleNamespace(
        symbol="SOLUSDT",
        side="long",
        entry_price=85.0,
        stop_loss=84.5,
        take_profit_1=86.0,
        take_profit_2=87.0,
    )
    broker = SimpleNamespace(
        positions={
            "SOLUSDT": SimpleNamespace(
                side=PositionSide.LONG,
                quantity=41.19,
                entry_price=85.91,
                stop_loss=85.86,
                take_profit_1=85.99,
                take_profit_2=86.04,
            )
        }
    )

    assert bot._upsert_position_state_from_broker(
        position_store=store,
        broker=broker,
        signal=signal,
        log_prefix="test",
    )

    records = store.load()
    record = records["SOLUSDT"]
    assert record.side == "long"
    assert record.quantity == 41.19
    assert record.avg_entry == 85.91
    assert record.stop_loss == 85.86
    assert record.take_profit_1 == 85.99
    assert record.take_profit_2 == 86.04


# [B5 제거] test_ws_entry_alert_uses_entry_notifier_contract — _send_ws_entry_alert 함수 폐기(WS-scalp
# 즉시진입 삭제로 dead). zone 진입 알림은 _fire_fn 의 notifier.send_entry_alert(동일 계약)가 담당.


def test_position_state_sync_after_management_updates_remaining_qty(tmp_path):
    store = PositionStateStore(tmp_path / "position_state.json")
    signal = SimpleNamespace(symbol="SOLUSDT", side="long", entry_price=85.0)
    broker = SimpleNamespace(
        positions={
            "SOLUSDT": SimpleNamespace(
                side=PositionSide.LONG,
                quantity=55.6,
                entry_price=85.91,
                stop_loss=85.86,
                take_profit_1=86.0,
                take_profit_2=86.1,
            )
        }
    )
    bot._upsert_position_state_from_broker(
        position_store=store,
        broker=broker,
        signal=signal,
    )

    broker.positions["SOLUSDT"].quantity = 27.81
    broker.positions["SOLUSDT"].stop_loss = 85.91
    assert bot._sync_position_state_from_broker(
        position_store=store,
        broker=broker,
        log_prefix="test",
    )

    record = store.load()["SOLUSDT"]
    assert record.quantity == 27.81
    assert record.stop_loss == 85.91
