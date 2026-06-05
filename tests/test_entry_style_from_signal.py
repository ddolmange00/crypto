"""별건 IMP (2026-06-01): 진입 시 Position.trade_style 신호기반 (하드코딩 제거).

- swing 신호 → broker Position.trade_style == SWING (flag ON, default)
- scalp 신호 → SCALP
- flag OFF → 기존 SCALP 고정 (롤백 parity)
- paper + binance_virtual 양쪽 broker passthrough
- grade_resolves_to_style 는 항상 enum-safe(scalp/swing) — 'day' 입력도 크래시 X
"""
from __future__ import annotations

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, PAPER_MODE, Settings
from engine.execution.base import OrderRequest, OrderSide, TradeStyle
from engine.execution.paper_broker import PaperBroker
from engine.signal.grade import (
    GRADE_A, GRADE_A_PLUS, GRADE_B, grade_resolves_to_style,
)


def _paper_settings():
    return Settings(mode=PAPER_MODE).validate()


def _req(trade_style):
    return OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=5,
        stop_loss=64000.0, take_profit=66000.0, take_profit_2=67000.0,
        signal_engine="CVDDivergence", trade_style=trade_style,
    )


def test_paper_swing_signal_enters_swing(monkeypatch):
    monkeypatch.delenv("CRYPTO_POSITION_STYLE_FROM_SIGNAL_ENABLED", raising=False)
    broker = PaperBroker(_paper_settings())
    broker.submit_order(_req("swing"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SWING


def test_paper_scalp_signal_enters_scalp(monkeypatch):
    monkeypatch.delenv("CRYPTO_POSITION_STYLE_FROM_SIGNAL_ENABLED", raising=False)
    broker = PaperBroker(_paper_settings())
    broker.submit_order(_req("scalp"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


def test_paper_flag_off_forces_scalp(monkeypatch):
    monkeypatch.setenv("CRYPTO_POSITION_STYLE_FROM_SIGNAL_ENABLED", "0")
    broker = PaperBroker(_paper_settings())
    broker.submit_order(_req("swing"), market_price=65000.0)
    # flag OFF → 기존 동작: swing 신호여도 SCALP
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


def test_binance_virtual_swing_signal_enters_swing(monkeypatch, tmp_path):
    monkeypatch.delenv("CRYPTO_POSITION_STYLE_FROM_SIGNAL_ENABLED", raising=False)
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")
    from tests.test_imp100_position_reconcile import _ReconcileClient
    settings = Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()
    broker = __import__(
        "engine.execution.binance_virtual", fromlist=["BinanceFuturesVirtualBroker"]
    ).BinanceFuturesVirtualBroker(settings, client=_ReconcileClient(position_risk=[]))
    broker.submit_order(_req("swing"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SWING


def test_binance_virtual_flag_off_forces_scalp(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_POSITION_STYLE_FROM_SIGNAL_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")
    from tests.test_imp100_position_reconcile import _ReconcileClient
    settings = Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()
    broker = __import__(
        "engine.execution.binance_virtual", fromlist=["BinanceFuturesVirtualBroker"]
    ).BinanceFuturesVirtualBroker(settings, client=_ReconcileClient(position_risk=[]))
    broker.submit_order(_req("swing"), market_price=65000.0)
    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


@pytest.mark.parametrize("raw", ["scalp", "swing", "day", "", None])
@pytest.mark.parametrize("grade", [GRADE_A_PLUS, GRADE_A, GRADE_B])
def test_resolved_style_always_enum_safe(raw, grade):
    """grade_resolves_to_style 결과는 항상 TradeStyle enum-safe ('day' 입력도 OK)."""
    resolved = grade_resolves_to_style(grade, raw)
    # 크래시 없이 enum 변환 가능해야 함 (Position.__post_init__ 가 하는 것)
    assert TradeStyle(resolved) in (TradeStyle.SCALP, TradeStyle.SWING)


def test_day_signal_resolves_not_day():
    """'day' 신호는 resolved 단계에서 scalp/swing 으로 정규화 → Position 'day' 크래시 회피."""
    assert grade_resolves_to_style(GRADE_A_PLUS, "day") == "swing"
    assert grade_resolves_to_style(GRADE_B, "day") == "scalp"
