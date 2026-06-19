"""IMP-064a: Signal Attribution — engine_name flows entry → exit via Position.

Wires the trade_logger entry hook in Executor and exit hook in
PositionMonitor; verifies that the signal-engine string is preserved
across the open→close lifecycle so per-engine PF/WR aggregation
(IMP-064b) becomes possible.
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from engine.execute.execution.base import OrderRequest, OrderSide, Position, PositionSide
from engine.execute.execution.paper_broker import PaperBroker
from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker
from engine.execute.execution.position_monitor import PositionMonitor
from engine.risk.risk.risk_engine import RiskEngine
from config.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        paper_order_log=tmp_path / "orders.jsonl",
    ).validate()


# ── Position dataclass ───────────────────────────────────────────────

def test_position_default_signal_engine_empty():
    p = Position(symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=1)
    assert p.signal_engine == ""


def test_position_signal_engine_explicit():
    p = Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=100.0, leverage=1,
        signal_engine="TrendPullback",
    )
    assert p.signal_engine == "TrendPullback"


# ── OrderRequest dataclass ────────────────────────────────────────────

def test_order_request_default_signal_engine_empty():
    r = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0)
    assert r.signal_engine == ""


def test_order_request_signal_engine_explicit():
    r = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=1.0,
        signal_engine="BreakdownSignal",
    )
    assert r.signal_engine == "BreakdownSignal"


# ── paper_broker: Position 생성 시 signal_engine 복사 ────────────────────

def test_paper_broker_copies_signal_engine_on_long_open(settings):
    broker = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1, leverage=1,
        stop_loss=98.0, take_profit=110.0,
        signal_engine="ElliottWave",
    )
    broker.submit_order(req, market_price=100.0)
    pos = broker.positions["BTCUSDT"]
    assert pos.signal_engine == "ElliottWave"


def test_paper_broker_copies_signal_engine_on_short_open(settings):
    broker = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.1, leverage=1,
        stop_loss=102.0, take_profit=90.0,
        signal_engine="BreakdownSignal",
    )
    broker.submit_order(req, market_price=100.0)
    pos = broker.positions["BTCUSDT"]
    assert pos.signal_engine == "BreakdownSignal"
    assert pos.side == PositionSide.SHORT


def test_paper_broker_empty_signal_engine_default(settings):
    broker = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1, leverage=1,
        stop_loss=98.0,
    )
    broker.submit_order(req, market_price=100.0)
    pos = broker.positions["BTCUSDT"]
    assert pos.signal_engine == ""


# ── PositionMonitor: exit 후크가 trade_logger.log_trade(signal=...) 호출 ─

def test_position_monitor_exit_hook_passes_signal_engine(settings, monkeypatch):
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_ENABLED", raising=False)
    broker = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1, leverage=1,
        stop_loss=98.0, take_profit=110.0,
        signal_engine="MyEngine",
    )
    broker.submit_order(req, market_price=100.0)

    fake_logger = MagicMock()
    monitor = PositionMonitor(
        broker, settings, risk_engine=RiskEngine(settings), trade_logger=fake_logger,
    )
    # Drop mark below SL → should trigger full close.
    monitor.check_and_act({"BTCUSDT": 97.0})

    # log_trade was called with signal="MyEngine".
    fake_logger.log_trade.assert_called()
    kwargs = fake_logger.log_trade.call_args.kwargs
    assert kwargs.get("signal") == "MyEngine"
    assert kwargs.get("direction") == "LONG"
    assert kwargs.get("side") == "SELL"  # exit-side for LONG
    assert kwargs.get("exit_reason") == "HARD_SL_HIT"
    assert kwargs.get("slippage_bps") is not None
    fake_logger.update_position_price.assert_called_with("BTCUSDT", 97.0, "long")


def test_position_monitor_be_stop_exit_reason(settings, monkeypatch):
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_ENABLED", raising=False)
    broker = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1, leverage=1,
        stop_loss=98.0, take_profit=110.0,
        signal_engine="Scalp1m",
    )
    broker.submit_order(req, market_price=100.0)
    pos = broker.positions["BTCUSDT"]
    pos.stop_loss = pos.entry_price
    pos.be_moved_by_r = True

    fake_logger = MagicMock()
    monitor = PositionMonitor(
        broker, settings, risk_engine=RiskEngine(settings), trade_logger=fake_logger,
    )
    monitor.check_and_act({"BTCUSDT": 99.9})

    fake_logger.log_trade.assert_called()
    kwargs = fake_logger.log_trade.call_args.kwargs
    assert kwargs.get("exit_reason") == "BREAKEVEN_SL_HIT"


def test_position_monitor_no_logger_no_crash(settings, monkeypatch):
    """trade_logger 미주입 시 exit 흐름 정상."""
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_ENABLED", raising=False)
    broker = PaperBroker(settings)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1, leverage=1,
        stop_loss=98.0,
        signal_engine="MyEngine",
    )
    broker.submit_order(req, market_price=100.0)
    monitor = PositionMonitor(broker, settings, risk_engine=RiskEngine(settings))
    actions = monitor.check_and_act({"BTCUSDT": 97.0})
    # SL fired → position closed → no error.
    assert "BTCUSDT" not in broker.positions
