"""P0-3 회귀 가드 (IR-P0-3 — binance_virtual SHORT 진입 PositionSide 미설정).

LEAD.md IR-P0-3 진단:
    SELL non-reduce SHORT entry 시 `Position(... side=PositionSide.SHORT)` 미지정
    → 기본값 LONG 으로 저장되어 local broker state 가 실제 testnet state 와 어긋남.
    SHORT 가 LONG 으로 인식되어 PnL/TP/SL/Telegram 표시 모두 틀어졌다.

영구 해결:
    `_apply_local_position_update()` SELL/non-reduce 분기에서 명시적으로
    `side=PositionSide.SHORT` 지정. one-way mode preflight 에서 반대 방향 포지션
    존재 시 신규 진입 차단.

본 테스트는 다음을 검증한다:
    1. SHORT 신규 진입 후 broker.positions[symbol].side == PositionSide.SHORT.
    2. LONG 신규 진입 후 broker.positions[symbol].side == PositionSide.LONG (대조).
    3. 같은 심볼 SHORT 보유 중 BUY non-reduce (LONG 신규) 는 one-way mode 로 거부.
    4. 같은 심볼 LONG 보유 중 SELL non-reduce (SHORT 신규) 는 one-way mode 로 거부.
    5. SHORT 보유 후 reduce-only BUY (숏 청산) 후 포지션 제거 (side 오염 없이).

회귀 조건:
    - SELL/non-reduce 분기에서 PositionSide.SHORT 누락 시 (1) fail.
    - one-way mode preflight 제거 시 (3)/(4) fail.
"""

from __future__ import annotations

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    PositionSide,
)
from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker


class FakeBinanceClient:
    """기존 test_binance_virtual_broker.py 헬퍼와 동일 인터페이스."""

    def __init__(self, status="FILLED"):
        self.status = status
        self.calls = []

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        self.calls.append(("margin", symbol, margin_type))
        return {"symbol": symbol, "marginType": margin_type}

    def change_leverage(self, symbol, leverage):
        self.calls.append(("leverage", symbol, leverage))
        return {"symbol": symbol, "leverage": leverage}

    def new_order(self, params):
        self.calls.append(("order", dict(params)))
        return {
            "status": self.status,
            "clientOrderId": params["newClientOrderId"],
            "executedQty": params["quantity"],
            "avgPrice": "65000",
        }


def _make_settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "virtual_orders.jsonl",
    ).validate()


def test_p0_3_short_entry_records_position_side_short(tmp_path):
    """SHORT 진입 시 local Position.side == PositionSide.SHORT (P0-3 핵심 회귀)."""
    settings = _make_settings(tmp_path)
    broker = BinanceFuturesVirtualBroker(settings, client=FakeBinanceClient())

    result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            quantity=0.01,
            leverage=1,
        ),
        market_price=65000,
    )

    assert result.status == OrderStatus.FILLED
    assert "BTCUSDT" in broker.positions

    pos = broker.positions["BTCUSDT"]
    assert pos.side == PositionSide.SHORT, (
        f"P0-3 회귀: SHORT entry 의 local side 가 {pos.side} 로 저장됨 "
        f"(PositionSide.SHORT 여야 함)"
    )
    assert abs(pos.quantity - 0.01) < 1e-9


def test_p0_3_long_entry_records_position_side_long(tmp_path):
    """대조 — LONG 진입은 PositionSide.LONG (BUY 분기는 기존 동작 유지)."""
    settings = _make_settings(tmp_path)
    broker = BinanceFuturesVirtualBroker(settings, client=FakeBinanceClient())

    result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            leverage=1,
        ),
        market_price=65000,
    )

    assert result.status == OrderStatus.FILLED
    pos = broker.positions["BTCUSDT"]
    assert pos.side == PositionSide.LONG


def test_p0_3_one_way_mode_blocks_long_while_short_open(tmp_path):
    """SHORT 보유 중 BUY non-reduce LONG 진입은 one-way mode 로 차단."""
    settings = _make_settings(tmp_path)
    broker = BinanceFuturesVirtualBroker(settings, client=FakeBinanceClient())

    # 1) SHORT 진입
    first = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, leverage=1),
        market_price=65000,
    )
    assert first.status == OrderStatus.FILLED
    assert broker.positions["BTCUSDT"].side == PositionSide.SHORT

    # 2) 같은 심볼 BUY non-reduce → 차단
    second = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            leverage=1,
            reduce_only=False,
        ),
        market_price=65000,
    )
    assert second.status == OrderStatus.REJECTED
    assert "one-way" in (second.reason or "").lower()
    # SHORT 포지션은 그대로 유지되어야 함
    assert broker.positions["BTCUSDT"].side == PositionSide.SHORT


def test_p0_3_one_way_mode_blocks_short_while_long_open(tmp_path):
    """LONG 보유 중 SELL non-reduce SHORT 진입은 one-way mode 로 차단."""
    settings = _make_settings(tmp_path)
    broker = BinanceFuturesVirtualBroker(settings, client=FakeBinanceClient())

    # 1) LONG 진입
    first = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=1),
        market_price=65000,
    )
    assert first.status == OrderStatus.FILLED
    assert broker.positions["BTCUSDT"].side == PositionSide.LONG

    # 2) 같은 심볼 SELL non-reduce → 차단
    second = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            quantity=0.01,
            leverage=1,
            reduce_only=False,
        ),
        market_price=65000,
    )
    assert second.status == OrderStatus.REJECTED
    assert "one-way" in (second.reason or "").lower()
    assert broker.positions["BTCUSDT"].side == PositionSide.LONG


def test_p0_3_short_close_with_reduce_only_buy_clears_position(tmp_path):
    """SHORT 보유 → reduce-only BUY 로 청산 → 포지션 제거. side 오염 없이 정상 동작."""
    settings = _make_settings(tmp_path)
    broker = BinanceFuturesVirtualBroker(settings, client=FakeBinanceClient())

    # 1) SHORT 진입
    open_result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, leverage=1),
        market_price=65000,
    )
    assert open_result.status == OrderStatus.FILLED
    assert broker.positions["BTCUSDT"].side == PositionSide.SHORT

    # 2) reduce-only BUY (숏 청산)
    close_result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            leverage=1,
            reduce_only=True,
        ),
        market_price=64000,
    )
    assert close_result.status == OrderStatus.FILLED
    assert "BTCUSDT" not in broker.positions
