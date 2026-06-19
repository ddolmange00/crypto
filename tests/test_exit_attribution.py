"""IMP-222 — exit 주문에 signal_engine attribution 전파 검증.

기존: 청산(reduce_only) 주문은 signal_engine 빈값 → 주문 로그에서 per-engine 분해 불가
(주문 로그 청산 6,347건 전부 empty). 수정: _close_full/_close_partial 이 position 의
signal_engine/trade_style 를 OrderRequest 에 전파.
"""
from __future__ import annotations

import engine.execute.execution.position_monitor as pm
import pytest
from engine.execute.execution.base import OrderStatus, PositionSide


class _Pos:
    side = PositionSide.LONG
    quantity = 1.0
    leverage = 5
    signal_engine = "Scalp1m"
    trade_style = "scalp"
    stop_loss = 95.0
    entry_price = 100.0


def _spy(monkeypatch):
    captured = {}

    def fake_submit(broker, risk, req, mark):
        captured["req"] = req
        return object()

    monkeypatch.setattr(pm, "submit_order_with_risk_gate", fake_submit)
    monkeypatch.setattr(pm, "order_has_fill", lambda r: False)
    return captured


def test_close_full_propagates_attribution(monkeypatch):
    captured = _spy(monkeypatch)
    mon = pm.PositionMonitor(broker=object(), settings=object())
    ok = mon._close_full("BTCUSDT", _Pos(), 100.0, exit_reason="HARD_SL_HIT")
    assert ok is False  # spy → no fill
    assert captured["req"].reduce_only is True
    assert captured["req"].signal_engine == "Scalp1m"
    assert captured["req"].trade_style == "scalp"


def test_close_partial_propagates_attribution(monkeypatch):
    captured = _spy(monkeypatch)
    mon = pm.PositionMonitor(broker=object(), settings=object())
    ok = mon._close_partial("BTCUSDT", _Pos(), 100.0, qty=0.5, exit_reason="TP1_HIT")
    assert ok is False
    assert captured["req"].signal_engine == "Scalp1m"
    assert captured["req"].quantity == 0.5


def test_missing_attribution_falls_back_to_empty(monkeypatch):
    """position 에 signal_engine 없으면 빈 문자열(회귀 안전)."""
    captured = _spy(monkeypatch)

    class _Bare:
        side = PositionSide.LONG
        quantity = 1.0
        leverage = 5
        stop_loss = 95.0
        entry_price = 100.0

    mon = pm.PositionMonitor(broker=object(), settings=object())
    mon._close_full("BTCUSDT", _Bare(), 100.0)
    assert captured["req"].signal_engine == ""
    assert captured["req"].trade_style == "scalp"


def test_close_partial_logs_trigger_and_fill_gap(monkeypatch):
    class _Logger:
        def __init__(self):
            self.kwargs = None

        def log_trade(self, **kwargs):
            self.kwargs = kwargs

    fill = type(
        "Fill",
        (),
        {"quantity": 0.5, "price": 101.0, "fee": 0.01, "slippage_bps": 0.0},
    )()
    result = type(
        "Result",
        (),
        {"status": OrderStatus.FILLED, "fill": fill, "reason": None},
    )()

    monkeypatch.setattr(pm, "submit_order_with_risk_gate", lambda broker, risk, req, mark: result)
    logger = _Logger()
    mon = pm.PositionMonitor(broker=object(), settings=object(), trade_logger=logger)

    ok = mon._close_partial("BTCUSDT", _Pos(), 100.0, qty=0.5, exit_reason="TP1_HIT")

    assert ok is True
    assert logger.kwargs["trigger_price"] == 100.0
    assert logger.kwargs["fill_vs_trigger_bps"] == pytest.approx(100.0)
