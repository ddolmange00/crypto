"""IMP-284 MVP③-C① — post_only primitive + binance_virtual GTX 번역 테스트."""
from __future__ import annotations

from engine.execute.execution.base import OrderRequest, OrderSide, OrderType
from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker


def _bp(request):
    return BinanceFuturesVirtualBroker._build_order_params(request, "cpv-test")


def test_order_request_post_only_default_false():
    r = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1)
    assert r.post_only is False


def test_limit_default_gtc():
    r = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1,
                     order_type=OrderType.LIMIT, price=100.0)
    p = _bp(r)
    assert p["timeInForce"] == "GTC" and p["type"] == "LIMIT" and p["price"] == "100"


def test_limit_post_only_uses_gtx():
    r = OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.1,
                     order_type=OrderType.LIMIT, price=100.0, post_only=True)
    p = _bp(r)
    assert p["timeInForce"] == "GTX"  # Binance Futures post-only (maker)


def test_market_has_no_tif_or_price():
    r = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.1, post_only=True)
    p = _bp(r)
    # MARKET 은 post_only 무관 — TIF/price 없음
    assert "timeInForce" not in p and "price" not in p and p["type"] == "MARKET"


def test_reduce_only_flag_preserved():
    r = OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.1,
                     order_type=OrderType.LIMIT, price=100.0, reduce_only=True)
    p = _bp(r)
    assert p["reduceOnly"] == "true"
