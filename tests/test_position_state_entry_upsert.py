from types import SimpleNamespace

import bot
from engine.execution.base import PositionSide
from engine.state.position_state import PositionStateStore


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


def test_ws_entry_alert_uses_entry_notifier_contract():
    calls = []

    class Notifier:
        # Track C: contract 에 position 추가 (broker SSOT 표시용, optional).
        def send_entry_alert(self, signal, report, *, mode, position=None):
            calls.append((signal.symbol, report.status, mode, position))

    signal = SimpleNamespace(symbol="SOLUSDT")
    report = SimpleNamespace(status="filled")
    settings = SimpleNamespace(mode="binance_virtual")
    pos = SimpleNamespace(symbol="SOLUSDT")

    assert bot._send_ws_entry_alert(
        notifier=Notifier(),
        bot_ref=None,
        settings=settings,
        signal=signal,
        report=report,
        fallback_message="fallback",
        position=pos,
    )

    assert calls == [("SOLUSDT", "filled", "binance_virtual", pos)]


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
