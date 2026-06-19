"""진입 시 Position.trade_style = 신호-owns resolved style (broker passthrough).

TF_STYLE_SR_REDESIGN(2026-06-14): position_style_from_signal_enabled 토글 + SCALP 하드코딩
OFF 분기 폐기. broker(paper/binance_virtual)는 항상 OrderRequest.trade_style(executor 가 넣은
신호-owns resolved style)을 Position.trade_style 로 설정. 'day' 도 enum-safe(TradeStyle.DAY, P1).
"""
from __future__ import annotations

from config.settings import BINANCE_VIRTUAL_MODE, PAPER_MODE, Settings
from engine.execute.execution.base import OrderRequest, OrderSide, TradeStyle
from engine.execute.execution.paper_broker import PaperBroker


def _paper_settings():
    return Settings(mode=PAPER_MODE).validate()


def _req(trade_style):
    return OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=5,
        stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0,
        signal_engine="CVDDivergence", trade_style=trade_style,
    )


def _bv_broker(tmp_path):
    from tests.test_imp100_position_reconcile import _ReconcileClient
    settings = Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()
    return __import__(
        "engine.execute.execution.binance_virtual", fromlist=["BinanceFuturesVirtualBroker"]
    ).BinanceFuturesVirtualBroker(settings, client=_ReconcileClient(position_risk=[]))


# ── paper broker: 신호 style 그대로 Position 에 (토글 없음) ──
def test_paper_swing_signal_enters_swing(monkeypatch):
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")
    broker = PaperBroker(_paper_settings())
    broker.submit_order(_req("swing"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SWING


def test_paper_scalp_signal_enters_scalp():
    broker = PaperBroker(_paper_settings())
    broker.submit_order(_req("scalp"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


def test_paper_day_signal_enters_day():
    # ⭐ 'day' 도 broker passthrough → Position.DAY (P1 enum, 과거엔 ValueError/collapse).
    broker = PaperBroker(_paper_settings())
    broker.submit_order(_req("day"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.DAY


# ── binance_virtual broker: 동일 passthrough ──
def test_binance_virtual_swing_signal_enters_swing(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")
    broker = _bv_broker(tmp_path)
    broker.submit_order(_req("swing"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SWING


def test_binance_virtual_day_signal_enters_day(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")
    broker = _bv_broker(tmp_path)
    broker.submit_order(_req("day"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.DAY
