from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import OrderRequest, OrderSide, OrderStatus, Position, PositionSide
from engine.execute.execution.binance_virtual import (
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
    apply_lot_size,
)


class FakeBinanceClient:
    def __init__(self, status="FILLED", margin_error=None, partial_qty=None):
        self.status = status
        self.margin_error = margin_error
        self.partial_qty = partial_qty  # PARTIALLY_FILLED 시 실제 체결 수량
        self.calls = []

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        self.calls.append(("margin", symbol, margin_type))
        if self.margin_error is not None:
            raise self.margin_error
        return {"symbol": symbol, "marginType": margin_type}

    def change_leverage(self, symbol, leverage):
        self.calls.append(("leverage", symbol, leverage))
        return {"symbol": symbol, "leverage": leverage}

    def new_order(self, params):
        self.calls.append(("order", dict(params)))
        executed = (
            str(self.partial_qty)
            if self.partial_qty is not None
            else params["quantity"]
        )
        return {
            "status": self.status,
            "clientOrderId": params["newClientOrderId"],
            "executedQty": executed,
            "avgPrice": "65000",
        }


def make_settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "virtual_orders.jsonl",
    ).validate()


def test_apply_lot_size_snaps_float_residue_to_exchange_step():
    assert apply_lot_size(0.009999999999994458, 0.01) == 0.01
    assert apply_lot_size(27.799999999999997, 0.01) == 27.8


def test_apply_lot_size_keeps_conservative_floor_for_real_fraction():
    assert apply_lot_size(0.019, 0.01) == 0.01


def test_reduce_only_dust_close_skips_min_notional_but_keeps_lot_size(monkeypatch, tmp_path):
    settings = make_settings(tmp_path)
    client = FakeBinanceClient()
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    broker._positions["SOLUSDT"] = Position(
        symbol="SOLUSDT",
        quantity=0.009999999999994458,
        entry_price=85.92,
        leverage=3,
        side=PositionSide.LONG,
    )
    monkeypatch.setattr(
        broker,
        "_get_symbol_filter_values",
        lambda symbol: {
            "step_size": 0.01,
            "min_qty": 0.01,
            "tick_size": 0.01,
            "min_notional": 5.0,
        },
    )

    result = broker.submit_order(
        OrderRequest(
            symbol="SOLUSDT",
            side=OrderSide.SELL,
            quantity=0.009999999999994458,
            leverage=3,
            reduce_only=True,
        ),
        market_price=86.15,
    )

    assert result.status == OrderStatus.FILLED
    assert result.fill is not None
    assert result.fill.quantity == 0.01
    assert "SOLUSDT" not in broker.positions
    assert client.calls[-1][1]["quantity"] == "0.01"


def test_binance_virtual_broker_places_risk_configured_testnet_order(tmp_path):
    settings = make_settings(tmp_path)
    client = FakeBinanceClient()
    broker = BinanceFuturesVirtualBroker(settings, client=client)

    result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            leverage=1,
            stop_loss=64000,
        ),
        market_price=65000,
    )

    assert result.status == OrderStatus.FILLED
    assert client.calls[0] == ("margin", "BTCUSDT", "ISOLATED")
    assert client.calls[1] == ("leverage", "BTCUSDT", 1)
    assert client.calls[2][0] == "order"
    assert client.calls[2][1]["reduceOnly"] == "false"
    assert "BTCUSDT" in broker.positions
    assert settings.binance_virtual_order_log.read_text(encoding="utf-8").strip()


def test_fill_slippage_bps_zero_when_fill_equals_reference(tmp_path):
    """IMP-310 Slice4: avgPrice == market_price → slippage_bps == 0."""
    broker = BinanceFuturesVirtualBroker(make_settings(tmp_path), client=FakeBinanceClient())
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=1),
        market_price=65000,  # FakeBinanceClient avgPrice 도 65000
    )
    assert result.fill is not None
    assert result.fill.slippage_bps == 0.0


def test_fill_slippage_bps_buy_adverse_measured(tmp_path):
    """IMP-310 Slice4: BUY avgPrice(65000) > market_price(64935) = adverse → ≈+10bps
    (구 하드코딩 0.0 이 아니라 실측, nonnegative adverse 규약)."""
    broker = BinanceFuturesVirtualBroker(make_settings(tmp_path), client=FakeBinanceClient())
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=1),
        market_price=64935.0,
    )
    assert result.fill is not None
    expected = (65000.0 - 64935.0) / 64935.0 * 10_000.0  # ≈ +10.01
    assert abs(result.fill.slippage_bps - expected) < 0.01
    assert result.fill.slippage_bps > 0


def test_fill_slippage_bps_buy_favorable_clamped_to_zero(tmp_path):
    """BUY avgPrice(65000) < market_price(65100) = favorable → 0 클램프 (adverse 규약)."""
    broker = BinanceFuturesVirtualBroker(make_settings(tmp_path), client=FakeBinanceClient())
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=1),
        market_price=65100.0,
    )
    assert result.fill is not None
    assert result.fill.slippage_bps == 0.0


def test_fill_slippage_bps_sell_adverse_measured(tmp_path):
    """SELL avgPrice(65000) < market_price(65100) = adverse → (ref-fill)/ref ≈ +15bps."""
    broker = BinanceFuturesVirtualBroker(make_settings(tmp_path), client=FakeBinanceClient())
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01, leverage=1),
        market_price=65100.0,
    )
    assert result.fill is not None
    expected = (65100.0 - 65000.0) / 65100.0 * 10_000.0  # ≈ +15.36
    assert abs(result.fill.slippage_bps - expected) < 0.01
    assert result.fill.slippage_bps > 0


def test_binance_virtual_broker_partial_fill_updates_local_position(tmp_path):
    """PARTIALLY_FILLED 시 실제 체결 수량만큼 로컬 포지션에 반영된다."""
    settings = make_settings(tmp_path)
    broker = BinanceFuturesVirtualBroker(
        settings,
        client=FakeBinanceClient(status="PARTIALLY_FILLED", partial_qty=0.005),
    )

    result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            leverage=1,
            stop_loss=64000,
        ),
        market_price=65000,
    )

    assert result.status == OrderStatus.PARTIALLY_FILLED
    # 체결된 0.005만큼 포지션에 반영돼야 한다
    assert "BTCUSDT" in broker.positions
    assert abs(broker.positions["BTCUSDT"].quantity - 0.005) < 1e-9
    assert result.fill is not None
    assert abs(result.fill.quantity - 0.005) < 1e-9


def test_binance_virtual_broker_accepts_margin_already_isolated(tmp_path):
    settings = make_settings(tmp_path)
    margin_error = BinanceVirtualError(
        "No need to change margin type",
        payload={"code": -4046},
    )
    client = FakeBinanceClient(margin_error=margin_error)
    broker = BinanceFuturesVirtualBroker(settings, client=client)

    result = broker.submit_order(
        OrderRequest(
            symbol="ETHUSDT",
            side=OrderSide.BUY,
            quantity=0.1,
            leverage=1,
            stop_loss=3000,
        ),
        market_price=3200,
    )

    assert result.status == OrderStatus.FILLED
    assert ("leverage", "ETHUSDT", 1) in client.calls


def test_binance_virtual_broker_allows_short_entry(tmp_path):
    settings = make_settings(tmp_path)
    client = FakeBinanceClient()
    broker = BinanceFuturesVirtualBroker(settings, client=client)

    # SELL + reduce_only=False = SHORT 신규 진입 — 허용되어야 함
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01),
        market_price=65000,
    )

    assert result.status == OrderStatus.FILLED
    assert ("leverage", "BTCUSDT", 1) in client.calls


def test_short_addon_does_not_report_realized_loss(tmp_path):
    settings = make_settings(tmp_path)
    client = FakeBinanceClient()
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT",
        quantity=0.031,
        entry_price=71516.0348,
        leverage=5,
        side=PositionSide.SHORT,
    )

    result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            quantity=0.015,
            leverage=5,
            reduce_only=False,
        ),
        market_price=71314.4,
    )

    assert result.status == OrderStatus.FILLED
    assert result.fill is not None
    assert result.fill.realized_pnl == 0.0
    assert broker.positions["BTCUSDT"].quantity == 0.046


def test_reduce_only_order_skips_margin_and_leverage_reconfigure(tmp_path):
    settings = make_settings(tmp_path)
    client = FakeBinanceClient()
    broker = BinanceFuturesVirtualBroker(settings, client=client)

    open_result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            leverage=1,
            stop_loss=64000,
        ),
        market_price=65000,
    )
    assert open_result.status == OrderStatus.FILLED

    client.calls.clear()
    broker._configured_symbols.clear()
    close_result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.SELL,
            quantity=0.01,
            leverage=99,
            reduce_only=True,
        ),
        market_price=66000,
    )

    assert close_result.status == OrderStatus.FILLED
    assert client.calls[0][0] == "order"
    assert client.calls[0][1]["reduceOnly"] == "true"
    assert not any(call[0] in {"margin", "leverage"} for call in client.calls)
