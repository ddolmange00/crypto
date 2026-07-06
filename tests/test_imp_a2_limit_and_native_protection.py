"""IMP-A2 — LIMIT 주문 + Exchange-native STOP/TP 단위 테스트.

옵션 default ON(2026-07-02 도리: 검증완료=default ON) + 명시 OFF(rollback) 동작 검증.

PaperBroker:
- LIMIT 가격이 mark 대비 favorable → 즉시 체결, 슬리피지 0
- 그 외 → REJECTED (IOC 시뮬)
- place_protective_orders → 시뮬 (position.stop_loss 갱신)

BinanceFuturesVirtualBroker:
- LIMIT 옵션 OFF → preflight 거부
- LIMIT 옵션 ON → new_order params 에 price/timeInForce 포함
- place_protective_orders → STOP_MARKET + TAKE_PROFIT_MARKET 2회 발주
- 자동 hook: 진입 성공 + 옵션 ON 시 자동 protective 발주
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

from config.settings import BINANCE_VIRTUAL_BASE_URL, BINANCE_VIRTUAL_MODE, PAPER_MODE, Settings
from engine.execute.execution.base import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    PositionSide,
)
from engine.execute.execution.paper_broker import (
    PaperBroker,
    is_exchange_native_protection_enabled,
    is_limit_order_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_LIMIT_ORDER_ENABLED",
        "CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED",
        "CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED",
        "CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS",
        "CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


def _paper_settings(tmp_path: Path) -> Settings:
    return Settings(
        mode=PAPER_MODE,
        symbols=("BTCUSDT",),
        starting_balance_usdt=100_000.0,
        paper_order_log=tmp_path / "paper_orders.jsonl",
    ).validate()


def _virtual_settings(tmp_path: Path) -> Settings:
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        symbols=("BTCUSDT",),
        starting_balance_usdt=100_000.0,
        binance_virtual_base_url=BINANCE_VIRTUAL_BASE_URL,
        binance_virtual_order_log=tmp_path / "virtual_orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()


# ── 옵션 플래그 ──────────────────────────────────────────────────────────

def test_limit_default_on():
    # 2026-07-02 도리: 검증완료 기능 = 미설정(default) ON.
    assert is_limit_order_enabled() is True


def test_limit_explicit_off_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "0")
    assert is_limit_order_enabled() is False


def test_protection_default_on():
    assert is_exchange_native_protection_enabled() is True


def test_protection_explicit_off_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    assert is_exchange_native_protection_enabled() is False


def test_limit_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    assert is_limit_order_enabled() is True


def test_protection_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "1")
    assert is_exchange_native_protection_enabled() is True


def test_disaster_stop_default_on():
    from engine.execute.execution.binance_virtual import (
        get_exchange_native_disaster_stop_buffer_bps,
        is_exchange_native_disaster_stop_enabled,
    )

    assert is_exchange_native_disaster_stop_enabled() is True
    assert get_exchange_native_disaster_stop_buffer_bps() == 50.0


def test_disaster_stop_env_on(monkeypatch):
    from engine.execute.execution.binance_virtual import (
        get_exchange_native_disaster_stop_buffer_bps,
        is_exchange_native_disaster_stop_enabled,
    )

    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS", "50")
    assert is_exchange_native_disaster_stop_enabled() is True
    assert get_exchange_native_disaster_stop_buffer_bps() == pytest.approx(50.0)


# ── PaperBroker LIMIT 시뮬 ──────────────────────────────────────────────

def test_paper_limit_explicit_off_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "0")  # rollback 경로 보존
    broker = PaperBroker(_paper_settings(tmp_path))
    req = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        order_type=OrderType.LIMIT,
        price=100_000.0,
        leverage=3,
    )
    result = broker.submit_order(req, market_price=100_000.0)
    assert result.status == OrderStatus.REJECTED
    assert "CRYPTO_LIMIT_ORDER_ENABLED=0" in (result.reason or "")


def test_paper_limit_buy_cross_fills_at_limit_price(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    broker = PaperBroker(_paper_settings(tmp_path))
    # LIMIT BUY price (100_001) >= mark (100_000) → cross OK
    req = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        order_type=OrderType.LIMIT,
        price=100_001.0,
        leverage=3,
    )
    result = broker.submit_order(req, market_price=100_000.0)
    assert result.status == OrderStatus.FILLED
    assert result.fill is not None
    assert result.fill.price == pytest.approx(100_001.0)  # LIMIT 가격에 체결 (슬리피지 0)


def test_paper_limit_buy_no_cross_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    broker = PaperBroker(_paper_settings(tmp_path))
    # LIMIT BUY price (99_999) < mark (100_000) → no cross
    req = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        order_type=OrderType.LIMIT,
        price=99_999.0,
        leverage=3,
    )
    result = broker.submit_order(req, market_price=100_000.0)
    assert result.status == OrderStatus.REJECTED
    assert "LIMIT IOC" in (result.reason or "")


def test_paper_limit_sell_cross_fills_at_limit_price(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    broker = PaperBroker(_paper_settings(tmp_path))
    # LIMIT SELL price (99_999) <= mark (100_000) → cross OK
    req = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.SELL,
        quantity=0.01,
        order_type=OrderType.LIMIT,
        price=99_999.0,
        leverage=3,
    )
    result = broker.submit_order(req, market_price=100_000.0)
    assert result.status == OrderStatus.FILLED
    assert result.fill.price == pytest.approx(99_999.0)


def test_paper_limit_no_price_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    broker = PaperBroker(_paper_settings(tmp_path))
    # price=None → OrderRequest 자체에서 검증 (LIMIT requires price)
    with pytest.raises(ValueError, match="Limit orders require a price"):
        OrderRequest(
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=0.01,
            order_type=OrderType.LIMIT,
            price=None,
            leverage=3,
        )


# ── PaperBroker place_protective_orders ─────────────────────────────────

def test_paper_protective_orders_no_position_returns_empty(tmp_path):
    broker = PaperBroker(_paper_settings(tmp_path))
    result = broker.place_protective_orders("BTCUSDT", stop_price=99_000.0)
    assert result == {"stop_order_id": None, "tp_order_id": None}


def test_paper_protective_orders_updates_position(tmp_path):
    broker = PaperBroker(_paper_settings(tmp_path))
    # 진입
    req = OrderRequest(
        symbol="BTCUSDT",
        side=OrderSide.BUY,
        quantity=0.01,
        leverage=3,
    )
    broker.submit_order(req, market_price=100_000.0)
    result = broker.place_protective_orders(
        "BTCUSDT", stop_price=99_000.0, take_profit_price=101_000.0,
    )
    assert result["stop_order_id"] == "paper-stop-BTCUSDT"
    assert result["tp_order_id"] == "paper-tp-BTCUSDT"
    pos = broker.positions["BTCUSDT"]
    assert pos.stop_loss == 99_000.0
    assert pos.take_profit_1 == 101_000.0


# ── BinanceFuturesClient — protective methods ─────────────────────────

def test_futures_client_place_stop_market_payload():
    from engine.execute.execution.binance_virtual import BinanceFuturesClient

    captured: Dict[str, Any] = {}

    def fake_signed_request(method, path, params):
        captured["method"] = method
        captured["path"] = path
        captured["params"] = params
        return {"orderId": 12345, "clientOrderId": "sl-x", "status": "NEW"}

    client = BinanceFuturesClient(
        api_key="k", api_secret="s", base_url=BINANCE_VIRTUAL_BASE_URL,
    )
    client.signed_request = fake_signed_request  # type: ignore
    resp = client.place_stop_market_order(
        symbol="BTCUSDT",
        side="sell",
        quantity=0.01,
        stop_price=99_000.0,
        reduce_only=True,
        client_order_id="sl-test",
    )
    # IMP-346: default ON → POST /fapi/v1/algoOrder with algoType=CONDITIONAL,
    # triggerPrice (NOT stopPrice), clientAlgoId (NOT newClientOrderId).
    assert resp["orderId"] == 12345
    assert captured["method"] == "POST"
    assert captured["path"] == "/fapi/v1/algoOrder"
    p = captured["params"]
    assert p["algoType"] == "CONDITIONAL"
    assert p["symbol"] == "BTCUSDT"
    assert p["side"] == "SELL"
    assert p["type"] == "STOP_MARKET"
    assert p["reduceOnly"] == "true"
    assert p["workingType"] == "MARK_PRICE"
    assert p["clientAlgoId"] == "sl-test"
    assert "triggerPrice" in p
    assert "stopPrice" not in p
    assert "newClientOrderId" not in p


def test_futures_client_place_stop_market_legacy_when_flag_off(monkeypatch):
    """IMP-346: CRYPTO_BINANCE_ALGO_ORDER_ENABLED=0 → legacy /fapi/v1/order path
    (diagnostic rollback; Binance rejects with -4120, but the request shape must
    revert to stopPrice/newClientOrderId for clean rollback parity)."""
    from engine.execute.execution.binance_virtual import BinanceFuturesClient

    monkeypatch.setenv("CRYPTO_BINANCE_ALGO_ORDER_ENABLED", "0")
    captured: Dict[str, Any] = {}

    def fake_signed_request(method, path, params):
        captured["method"] = method
        captured["path"] = path
        captured["params"] = params
        return {"orderId": 7, "clientOrderId": "sl-x", "status": "NEW"}

    client = BinanceFuturesClient(
        api_key="k", api_secret="s", base_url=BINANCE_VIRTUAL_BASE_URL,
    )
    client.signed_request = fake_signed_request  # type: ignore
    client.place_stop_market_order(
        symbol="BTCUSDT", side="sell", quantity=0.01, stop_price=99_000.0,
        client_order_id="sl-test",
    )
    assert captured["path"] == "/fapi/v1/order"
    p = captured["params"]
    assert p["type"] == "STOP_MARKET"
    assert p["stopPrice"]  # legacy field
    assert p["newClientOrderId"] == "sl-test"
    assert "algoType" not in p
    assert "triggerPrice" not in p


def test_futures_client_algo_response_aliases_ids(monkeypatch):
    """IMP-346: real algo response carries algoId/clientAlgoId; we alias to
    orderId/clientOrderId so legacy id consumers stay unchanged."""
    from engine.execute.execution.binance_virtual import BinanceFuturesClient

    def fake_signed_request(method, path, params):
        # Mimic the real algo response shape (no orderId/clientOrderId).
        return {"algoId": 555, "clientAlgoId": "sl-test", "algoStatus": "NEW"}

    client = BinanceFuturesClient(
        api_key="k", api_secret="s", base_url=BINANCE_VIRTUAL_BASE_URL,
    )
    client.signed_request = fake_signed_request  # type: ignore
    resp = client.place_stop_market_order(
        symbol="BTCUSDT", side="sell", quantity=0.01, stop_price=99_000.0,
        client_order_id="sl-test",
    )
    assert resp["orderId"] == 555          # aliased from algoId
    assert resp["clientOrderId"] == "sl-test"  # aliased from clientAlgoId
    assert resp["algoId"] == 555           # raw preserved
    assert resp["clientAlgoId"] == "sl-test"


def test_futures_client_cancel_algo_order_payload():
    from engine.execute.execution.binance_virtual import (
        BinanceFuturesClient,
        BinanceVirtualError,
    )

    captured: Dict[str, Any] = {}

    def fake_signed_request(method, path, params):
        captured["method"] = method
        captured["path"] = path
        captured["params"] = params
        return {"algoId": 1}

    client = BinanceFuturesClient(api_key="k", api_secret="s",
                                   base_url=BINANCE_VIRTUAL_BASE_URL)
    client.signed_request = fake_signed_request  # type: ignore
    # by clientAlgoId — no symbol param per official spec
    client.cancel_algo_order(client_algo_id="sl-abc")
    assert captured["method"] == "DELETE"
    assert captured["path"] == "/fapi/v1/algoOrder"
    assert captured["params"] == {"clientAlgoId": "sl-abc"}
    # by algoId
    client.cancel_algo_order(algo_id=42)
    assert captured["params"] == {"algoId": 42}
    # requires one of them
    with pytest.raises(BinanceVirtualError):
        client.cancel_algo_order()


def test_futures_client_place_take_profit_market_payload():
    from engine.execute.execution.binance_virtual import BinanceFuturesClient

    captured: Dict[str, Any] = {}

    def fake_signed_request(method, path, params):
        captured["params"] = params
        return {"orderId": 999, "clientOrderId": "tp-x", "status": "NEW"}

    client = BinanceFuturesClient(api_key="k", api_secret="s",
                                   base_url=BINANCE_VIRTUAL_BASE_URL)
    client.signed_request = fake_signed_request  # type: ignore
    resp = client.place_take_profit_market_order(
        symbol="BTCUSDT", side="sell", quantity=0.01, stop_price=101_000.0,
    )
    assert resp["orderId"] == 999
    assert captured["params"]["type"] == "TAKE_PROFIT_MARKET"


def test_futures_client_cancel_order_requires_id():
    from engine.execute.execution.binance_virtual import (
        BinanceFuturesClient,
        BinanceVirtualError,
    )

    client = BinanceFuturesClient(api_key="k", api_secret="s",
                                   base_url=BINANCE_VIRTUAL_BASE_URL)
    with pytest.raises(BinanceVirtualError):
        client.cancel_order("BTCUSDT")


def test_futures_client_cancel_order_passes_client_id():
    from engine.execute.execution.binance_virtual import BinanceFuturesClient

    captured: Dict[str, Any] = {}

    def fake_signed_request(method, path, params):
        captured["method"] = method
        captured["path"] = path
        captured["params"] = params
        return {"orderId": 1}

    client = BinanceFuturesClient(api_key="k", api_secret="s",
                                   base_url=BINANCE_VIRTUAL_BASE_URL)
    client.signed_request = fake_signed_request  # type: ignore
    client.cancel_order("BTCUSDT", orig_client_order_id="sl-abc")
    assert captured["method"] == "DELETE"
    assert captured["params"]["origClientOrderId"] == "sl-abc"


# ── BinanceFuturesVirtualBroker — LIMIT + protective ───────────────────

def _make_virtual_broker(tmp_path, fake_client) -> "BinanceFuturesVirtualBroker":
    from engine.execute.execution.binance_virtual import (
        BinanceFuturesVirtualBroker,
    )
    settings = _virtual_settings(tmp_path)
    # live_client mock
    live = MagicMock()
    live.get_symbol_filters.return_value = {
        "step_size": 0.001,
        "min_qty": 0.001,
        "tick_size": 0.1,
        "min_notional": 5.0,
    }
    broker = BinanceFuturesVirtualBroker(
        settings=settings,
        client=fake_client,
        log_path=tmp_path / "vlog.jsonl",
        live_client=live,
    )
    # Don't talk to network for risk setup
    broker._configured_symbols.add("BTCUSDT")
    return broker


def test_virtual_limit_explicit_off_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "0")  # rollback 경로 보존
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        order_type=OrderType.LIMIT, price=100_000.0, leverage=3,
    )
    result = broker.submit_order(req, market_price=100_000.0)
    assert result.status == OrderStatus.REJECTED
    assert "CRYPTO_LIMIT_ORDER_ENABLED=0" in (result.reason or "")


def test_virtual_limit_on_sends_price_and_tif(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED",
        "executedQty": "0.01",
        "avgPrice": "100000",
        "clientOrderId": "x",
        "orderId": 1,
    }
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        order_type=OrderType.LIMIT, price=100_000.0, leverage=3,
    )
    broker.submit_order(req, market_price=100_000.0)
    args, _ = fake_client.new_order.call_args
    payload = args[0]
    assert payload["type"] == "LIMIT"
    assert payload["timeInForce"] == "GTC"
    assert "price" in payload


def test_virtual_limit_on_normalizes_price_to_tick_size(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_LIMIT_ORDER_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED",
        "executedQty": "0.01",
        "avgPrice": "100000",
        "clientOrderId": "x",
        "orderId": 1,
    }
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        order_type=OrderType.LIMIT, price=100_000.04, leverage=3,
    )

    result = broker.submit_order(req, market_price=100_000.0)

    args, _ = fake_client.new_order.call_args
    payload = args[0]
    assert result.request.price == pytest.approx(100_000.0)
    assert payload["price"] == "100000"


def test_virtual_place_protective_orders_calls_both(tmp_path):
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-x", "orderId": 1}
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-x", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    # seed a position manually
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG,
    )
    result = broker.place_protective_orders(
        "BTCUSDT", stop_price=99_000.0, take_profit_price=101_000.0,
    )
    fake_client.place_stop_market_order.assert_called_once()
    fake_client.place_take_profit_market_order.assert_called_once()
    # reduce side = SELL (long position)
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["side"] == "SELL"
    assert kwargs["reduce_only"] is True
    assert result["stop_order_id"] == "sl-x"
    assert result["tp_order_id"] == "tp-x"


def test_virtual_place_protective_orders_normalizes_long_prices_to_tick(tmp_path):
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-n", "orderId": 1}
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-n", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG,
    )

    broker.place_protective_orders(
        "BTCUSDT", stop_price=99_000.04, take_profit_price=101_000.06,
    )

    stop_kwargs = fake_client.place_stop_market_order.call_args.kwargs
    tp_kwargs = fake_client.place_take_profit_market_order.call_args.kwargs
    assert stop_kwargs["stop_price"] == pytest.approx(99_000.1)
    assert tp_kwargs["stop_price"] == pytest.approx(101_000.0)
    pos = broker._positions["BTCUSDT"]
    assert pos.stop_loss == pytest.approx(99_000.1)
    assert pos.take_profit_1 == pytest.approx(101_000.0)


def test_virtual_place_protective_orders_short_uses_buy_side(tmp_path):
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-s", "orderId": 1}
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.SHORT,
    )
    broker.place_protective_orders("BTCUSDT", stop_price=101_000.0)
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["side"] == "BUY"


# ── IMP-PWBG: place_protective_orders write-back race guard ────────────────
# codex-safety 2026-06-04: REST in-flight(guard 밖) 중 monitor/LLM 이 공유 Position 을
# 변이할 수 있다. 늦은 write-back 이 (S1) SL 을 후퇴(보호방향 반대)시키거나 (S2) TP1
# re-anchor 를 clobber 하면 안 된다. 단일 flag CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED
# (default ON)로 SL no-retreat + TP no-clobber 를 함께 가드.

def _seed_long(broker, stop_loss):
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG, stop_loss=stop_loss,
    )
    return broker._positions["BTCUSDT"]


def _seed_short(broker, stop_loss):
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.SHORT, stop_loss=stop_loss,
    )
    return broker._positions["BTCUSDT"]


def test_virtual_protective_no_retreat_long_keeps_concurrent_tighter_sl(tmp_path):
    """LONG: REST 중 monitor 가 SL 을 상향(99_000→99_500)으로 tighten → 늦은 write-back
    이 99_000 으로 후퇴시키지 않고 99_500 유지."""
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    pos = _seed_long(broker, 99_000.0)

    def _tighten_during_rest(*args, **kwargs):
        pos.stop_loss = 99_500.0  # 상향 = LONG 보호방향
        return {"clientOrderId": "sl-x", "orderId": 1}

    fake_client.place_stop_market_order.side_effect = _tighten_during_rest
    broker.place_protective_orders("BTCUSDT", stop_price=99_000.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_500.0)


def test_virtual_protective_no_retreat_short_keeps_concurrent_tighter_sl(tmp_path):
    """SHORT: REST 중 monitor 가 SL 을 하향(101_000→100_500)으로 tighten → 늦은 write-back
    이 101_000 으로 후퇴시키지 않고 100_500 유지."""
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    pos = _seed_short(broker, 101_000.0)

    def _tighten_during_rest(*args, **kwargs):
        pos.stop_loss = 100_500.0  # 하향 = SHORT 보호방향
        return {"clientOrderId": "sl-s", "orderId": 1}

    fake_client.place_stop_market_order.side_effect = _tighten_during_rest
    broker.place_protective_orders("BTCUSDT", stop_price=101_000.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(100_500.0)


def test_virtual_protective_no_retreat_allows_initial_set(tmp_path):
    """최초 세팅: stop_loss=None → write-back 허용(진입 시 None 채우기)."""
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-i", "orderId": 1}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_long(broker, None)
    broker.place_protective_orders("BTCUSDT", stop_price=99_000.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_000.0)


def test_virtual_protective_no_retreat_allows_protective_move(tmp_path):
    """보호방향 이동: 기존 98_000(느슨) → 발주 99_000(타이트, LONG 상향) write-back 허용."""
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-p", "orderId": 1}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_long(broker, 98_000.0)
    broker.place_protective_orders("BTCUSDT", stop_price=99_000.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_000.0)


def test_virtual_protective_no_retreat_flag_off_reverts_to_overwrite(tmp_path, monkeypatch):
    """flag OFF: 기존 무조건 덮어쓰기로 롤백 → REST 중 tighten 된 99_500 이 99_000 으로 후퇴.

    IMP-SLLOCK(set_stop_loss) 도 독립적으로 후퇴를 막으므로, '순수 legacy 덮어쓰기'를 검증하려면
    두 플래그를 모두 OFF 해야 한다(SLLOCK ON 이면 PWBG 와 무관하게 후퇴가 구조적으로 차단됨).
    """
    monkeypatch.setenv("CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_SL_MUTATION_LOCK_ENABLED", "0")
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    pos = _seed_long(broker, 99_000.0)

    def _tighten_during_rest(*args, **kwargs):
        pos.stop_loss = 99_500.0
        return {"clientOrderId": "sl-off", "orderId": 1}

    fake_client.place_stop_market_order.side_effect = _tighten_during_rest
    broker.place_protective_orders("BTCUSDT", stop_price=99_000.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_000.0)


def test_virtual_protective_no_retreat_skip_persists_tighter_sl(tmp_path):
    """codex-safety S2 finding 6: SL skip(no-TP)에도 영속(_save_positions_to_disk)을 호출해
    더 타이트한 현재 SL 이 디스크에 남게 한다(재시작 restore 갭 차단). conftest 가 reconcile 을
    꺼 _save 가 no-op 이므로 호출 자체를 spy 로 검증."""
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    pos = _seed_long(broker, 99_000.0)
    broker._save_positions_to_disk = MagicMock()  # spy

    def _tighten_during_rest(*args, **kwargs):
        pos.stop_loss = 99_500.0
        return {"clientOrderId": "sl-p", "orderId": 1}

    fake_client.place_stop_market_order.side_effect = _tighten_during_rest
    broker.place_protective_orders("BTCUSDT", stop_price=99_000.0)
    # skip 이어도 영속 호출 1회(현재 in-memory tighter SL=99_500 을 디스크로 내보냄).
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_500.0)
    broker._save_positions_to_disk.assert_called_once()


def test_virtual_protective_tp_no_clobber_keeps_concurrent_reanchor(tmp_path):
    """codex-safety S2 finding 7: REST 중 TP1 re-anchor(101_000→102_000) 발생 시 늦은
    write-back 이 덮어쓰지 않고 re-anchor 값(102_000) 유지."""
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-x", "orderId": 1}
    broker = _make_virtual_broker(tmp_path, fake_client)
    pos = _seed_long(broker, 99_000.0)
    pos.take_profit_1 = 101_000.0

    def _reanchor_tp_during_rest(*args, **kwargs):
        pos.take_profit_1 = 102_000.0  # promote_to_swing 류 re-anchor
        return {"clientOrderId": "tp-x", "orderId": 2}

    fake_client.place_take_profit_market_order.side_effect = _reanchor_tp_during_rest
    broker.place_protective_orders(
        "BTCUSDT", stop_price=99_000.0, take_profit_price=101_000.0,
    )
    assert broker._positions["BTCUSDT"].take_profit_1 == pytest.approx(102_000.0)


def test_virtual_protective_tp_writes_when_unchanged(tmp_path):
    """TP1 이 REST 중 변하지 않으면(스냅샷 동일) 정규화된 발주 TP 를 정상 write-back."""
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-x", "orderId": 1}
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-x", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    pos = _seed_long(broker, 99_000.0)
    pos.take_profit_1 = 101_000.0
    broker.place_protective_orders(
        "BTCUSDT", stop_price=99_000.0, take_profit_price=101_000.0,
    )
    assert broker._positions["BTCUSDT"].take_profit_1 == pytest.approx(101_000.0)


def test_virtual_place_disaster_stop_long_widens_without_overwriting_strategy_sl(tmp_path):
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "dsl-l", "orderId": 1}
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG, stop_loss=99_000.0,
    )

    result = broker.place_disaster_stop_order(
        "BTCUSDT", stop_price=99_000.0, buffer_bps=50.0,
    )

    fake_client.place_stop_market_order.assert_called_once()
    fake_client.place_take_profit_market_order.assert_not_called()
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["side"] == "SELL"
    assert kwargs["reduce_only"] is True
    assert kwargs["stop_price"] == pytest.approx(98_505.0)
    assert kwargs["client_order_id"].startswith("dsl-")
    assert result["stop_order_id"] == "dsl-l"
    assert result["stop_price"] == "98505"
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_000.0)


def test_virtual_place_disaster_stop_short_widens_above_strategy_sl(tmp_path):
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "dsl-s", "orderId": 1}
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.SHORT, stop_loss=101_000.0,
    )

    broker.place_disaster_stop_order(
        "BTCUSDT", stop_price=101_000.0, buffer_bps=50.0,
    )

    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["side"] == "BUY"
    assert kwargs["reduce_only"] is True
    assert kwargs["stop_price"] == pytest.approx(101_505.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(101_000.0)


def test_virtual_place_disaster_stop_invalid_price_skips_order(tmp_path):
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG, stop_loss=101_000.0,
    )

    result = broker.place_disaster_stop_order(
        "BTCUSDT", stop_price=101_000.0, buffer_bps=0.0,
    )

    assert result == {"stop_order_id": None, "stop_price": None}
    fake_client.place_stop_market_order.assert_not_called()


def test_virtual_place_protective_orders_normalizes_short_prices_to_tick(tmp_path):
    fake_client = MagicMock()
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-s", "orderId": 1}
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-s", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.SHORT,
    )

    broker.place_protective_orders(
        "BTCUSDT", stop_price=101_000.06, take_profit_price=99_000.04,
    )

    stop_kwargs = fake_client.place_stop_market_order.call_args.kwargs
    tp_kwargs = fake_client.place_take_profit_market_order.call_args.kwargs
    assert stop_kwargs["side"] == "BUY"
    assert stop_kwargs["stop_price"] == pytest.approx(101_000.0)
    assert tp_kwargs["stop_price"] == pytest.approx(99_000.1)


def test_virtual_auto_protection_hook_explicit_off(tmp_path, monkeypatch):
    """explicit OFF rollback — 진입 성공해도 protective 호출 X (protection+disaster 둘 다 OFF)."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "0")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0, take_profit=101_000.0,
    )
    broker.submit_order(req, market_price=100_000.0)
    fake_client.place_stop_market_order.assert_not_called()
    fake_client.place_take_profit_market_order.assert_not_called()


def test_virtual_auto_protection_hook_on(tmp_path, monkeypatch):
    """옵션 ON — 진입 성공 직후 자동 protective 발주."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-a", "orderId": 2}
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-a", "orderId": 3}
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0, take_profit=101_000.0,
    )
    broker.submit_order(req, market_price=100_000.0)
    fake_client.place_stop_market_order.assert_called_once()
    fake_client.place_take_profit_market_order.assert_called_once()


def test_virtual_auto_disaster_stop_hook_on_without_take_profit(tmp_path, monkeypatch):
    """disaster STOP 옵션 ON (full protection 명시 OFF) — 진입 성공 직후 STOP 전용 fail-safe 발주."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS", "50")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "dsl-a", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0, take_profit=101_000.0,
    )

    broker.submit_order(req, market_price=100_000.0)

    fake_client.place_stop_market_order.assert_called_once()
    fake_client.place_take_profit_market_order.assert_not_called()
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["stop_price"] == pytest.approx(98_505.0)
    assert broker._positions["BTCUSDT"].stop_loss == pytest.approx(99_000.0)


def test_virtual_auto_full_protection_takes_precedence_over_disaster_stop(tmp_path, monkeypatch):
    """STOP+TP 옵션이 켜져 있으면 disaster STOP을 추가 중복 발주하지 않는다."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS", "50")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-a", "orderId": 2}
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-a", "orderId": 3}
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0, take_profit=101_000.0,
    )

    broker.submit_order(req, market_price=100_000.0)

    fake_client.place_stop_market_order.assert_called_once()
    fake_client.place_take_profit_market_order.assert_called_once()
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["client_order_id"].startswith("sl-")
    assert kwargs["stop_price"] == pytest.approx(99_000.0)


def test_virtual_auto_protection_skipped_on_reduce_only(tmp_path, monkeypatch):
    """reduce_only 청산 시 protective 발주 안함 (포지션 종료)."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    broker = _make_virtual_broker(tmp_path, fake_client)
    # seed position
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG,
    )
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
        leverage=3, reduce_only=True,
    )
    broker.submit_order(req, market_price=100_000.0)
    fake_client.place_stop_market_order.assert_not_called()


def test_virtual_cancel_protective_orders_passes_symbol(tmp_path):
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    ok = broker.cancel_protective_orders("BTCUSDT")
    assert ok is True
    fake_client.cancel_all_orders.assert_called_once_with("BTCUSDT")


# ── IMP-327 (검수 S1 orphan STOP): full close 시 거래소 잔존 보호주문 정리 ──

def _filled_close_resp(qty: str = "0.01"):
    return {
        "status": "FILLED", "executedQty": qty, "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }


def test_imp327_full_close_cancels_orphan_when_native_on(tmp_path, monkeypatch):
    """native disaster ON → reduce_only full close 로 flat 되면 거래소 orphan
    STOP 을 cancel_all_orders 로 정리한다."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = _filled_close_resp("0.01")
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG,
    )
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
        leverage=3, reduce_only=True,
    )
    broker.submit_order(req, market_price=100_000.0)
    assert "BTCUSDT" not in broker._positions  # flat
    fake_client.cancel_all_orders.assert_called_once_with("BTCUSDT")


def test_imp327_full_close_skips_cancel_when_native_off(tmp_path, monkeypatch):
    """native OFF(protection+disaster 둘 다 명시 OFF) → 거래소 보호주문 자체가 없으므로 cancel skip (불필요 API 회피)."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "0")
    fake_client = MagicMock()
    fake_client.new_order.return_value = _filled_close_resp("0.01")
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG,
    )
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
        leverage=3, reduce_only=True,
    )
    broker.submit_order(req, market_price=100_000.0)
    assert "BTCUSDT" not in broker._positions
    fake_client.cancel_all_orders.assert_not_called()


def test_imp327_partial_close_keeps_protective_when_native_on(tmp_path, monkeypatch):
    """native ON + 부분청산(symbol 잔존) → STOP 유지, cancel 안 함."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = _filled_close_resp("0.01")
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.02, entry_price=100_000.0, leverage=3,
        side=PositionSide.LONG,
    )
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
        leverage=3, reduce_only=True,
    )
    broker.submit_order(req, market_price=100_000.0)
    assert "BTCUSDT" in broker._positions  # 0.01 잔존
    fake_client.cancel_all_orders.assert_not_called()


def test_imp327_native_stop_failure_logs_error_not_silent(tmp_path, monkeypatch, caplog):
    """검수 S1 #4: native ON 인데 거래소 STOP 발주 실패 → 포지션은 열렸으나 무방비.
    silent warning 으로 묻지 말고 ERROR 로 승격해 즉시 인지하게 한다."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    # 거래소 STOP_MARKET 발주가 실패 (place_disaster_stop_order 내부 except 가 잡아
    # stop_order_id=None 반환) → hook 이 미발주를 ERROR 로 승격해야 한다.
    fake_client.place_stop_market_order.side_effect = ValueError("exchange down")
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0,
    )
    with caplog.at_level("ERROR"):
        broker.submit_order(req, market_price=100_000.0)
    # 재시도(2회) 후에도 미발주 → ERROR 승격 (silent warning 금지)
    assert "거래소 보호 없음" in caplog.text
    assert "BTCUSDT" in broker._positions  # 진입 자체는 성공(보호만 실패)


def test_imp327_addon_cancels_old_stop_before_replacing(tmp_path, monkeypatch):
    """검수 S1 #2: native ON + add-on(reduce_only=False 재진입, aggressive 모드)
    → 진입 hook 이 place 전에 기존 STOP 을 cancel 하고 현재(증가된) 수량으로 재발주.
    신규 진입엔 cancel 이 no-op 이지만 호출은 된다(코드 단순화)."""
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "dsl", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    # 1차 진입
    req1 = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0,
    )
    broker.submit_order(req1, market_price=100_000.0)
    assert fake_client.cancel_all_orders.call_count == 1  # 신규: cancel no-op 1회
    assert fake_client.place_stop_market_order.call_count == 1
    # 2차 추매 (reduce_only=False)
    req2 = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0,
    )
    broker.submit_order(req2, market_price=100_000.0)
    assert fake_client.cancel_all_orders.call_count == 2  # 추매 전 옛 STOP cancel
    assert fake_client.place_stop_market_order.call_count == 2  # 증가 수량으로 재발주
    assert broker._positions["BTCUSDT"].quantity == pytest.approx(0.02)  # 합산


def test_imp327_cancel_failure_warns_but_still_places(tmp_path, monkeypatch, caplog):
    """검수 S1 #2: 기존 STOP cancel 이 실패해도 place 는 진행(중복 STOP < 무방비)하고
    경고를 남긴다. cancel 반환 False 를 무시하면 안 된다."""
    from engine.execute.execution.binance_virtual import BinanceVirtualError
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.new_order.return_value = {
        "status": "FILLED", "executedQty": "0.01", "avgPrice": "100000",
        "clientOrderId": "x", "orderId": 1,
    }
    fake_client.cancel_all_orders.side_effect = BinanceVirtualError("cancel boom")
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "dsl", "orderId": 2}
    broker = _make_virtual_broker(tmp_path, fake_client)
    req = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        leverage=3, stop_loss=99_000.0,
    )
    with caplog.at_level("WARNING"):
        broker.submit_order(req, market_price=100_000.0)
    assert "기존 보호주문 취소 실패" in caplog.text  # cancel 실패 경고
    fake_client.place_stop_market_order.assert_called()  # 그래도 place 는 진행


# ── IMP-346: Algo Order 마이그레이션 — cancel 경로 ──────────────────────

def test_imp346_cancel_protective_orders_cancels_algo(tmp_path):
    """cancel_protective_orders(default ON) → 일반 cancel_all_orders + algo open 주문
    조회 후 개별 cancel_algo_order 둘 다 수행한다."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {"algoId": 11, "clientAlgoId": "sl-aaa", "symbol": "BTCUSDT"},
        {"algoId": 22, "clientAlgoId": "tp-bbb", "symbol": "BTCUSDT"},
    ]
    broker = _make_virtual_broker(tmp_path, fake_client)
    ok = broker.cancel_protective_orders("BTCUSDT")
    assert ok is True
    fake_client.cancel_all_orders.assert_called_once_with("BTCUSDT")
    fake_client.list_open_algo_orders.assert_called_once_with("BTCUSDT")
    assert fake_client.cancel_algo_order.call_count == 2
    fake_client.cancel_algo_order.assert_any_call(algo_id=11, client_algo_id="sl-aaa")
    fake_client.cancel_algo_order.assert_any_call(algo_id=22, client_algo_id="tp-bbb")


def test_imp346_cancel_protective_orders_no_algo_when_flag_off(tmp_path, monkeypatch):
    """flag OFF → algo 조회/취소 경로 미사용(legacy 일반 cancel 만)."""
    monkeypatch.setenv("CRYPTO_BINANCE_ALGO_ORDER_ENABLED", "0")
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    ok = broker.cancel_protective_orders("BTCUSDT")
    assert ok is True
    fake_client.cancel_all_orders.assert_called_once_with("BTCUSDT")
    fake_client.list_open_algo_orders.assert_not_called()
    fake_client.cancel_algo_order.assert_not_called()


def test_imp346_orphan_cancel_uses_algo_cancel(tmp_path):
    """_cancel_orphan_protective_orders(default ON) → coid 를 clientAlgoId 로 algo cancel."""
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    broker._cancel_orphan_protective_orders("BTCUSDT", ["sl-zzz", None, "tp-yyy"])
    # None 은 skip, 나머지 2개 algo cancel
    assert fake_client.cancel_algo_order.call_count == 2
    fake_client.cancel_algo_order.assert_any_call(client_algo_id="sl-zzz")
    fake_client.cancel_algo_order.assert_any_call(client_algo_id="tp-yyy")
    fake_client.cancel_order.assert_not_called()  # legacy 경로 미사용


# ── boot protection re-arm (GAP-A/B) — _rearm_protective_orders_on_boot ─────
# 진입 시 protective 발주 실패(GAP-B) 또는 ratchet 후 wider 거래소 STOP 고정(GAP-A)을
# 재시작 reconcile 성공 경로에서 정합화. disaster STOP('dsl-')은 backstop 이므로 불가침.

def _seed_pos(broker, side, stop_loss, tp=None):
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100_000.0, leverage=3,
        side=side, stop_loss=stop_loss, take_profit_1=tp,
    )
    return broker._positions["BTCUSDT"]


def test_boot_rearm_places_stop_when_absent(tmp_path):
    """(i) 거래소 STOP 부재(GAP-B) → 디스크 SL 로 STOP 재발주(취소 없음)."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = []  # STOP 부재
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-new", "orderId": 9}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.place_stop_market_order.assert_called_once()
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["side"] == "SELL"  # LONG 청산방향
    assert kwargs["reduce_only"] is True
    assert kwargs["stop_price"] == pytest.approx(99_000.0)
    assert kwargs["client_order_id"].startswith("sl-")
    fake_client.cancel_algo_order.assert_not_called()


def test_boot_rearm_tightens_wider_stop_then_cancels_old(tmp_path):
    """(ii) wider 거래소 STOP + tighter 디스크 SL(GAP-A) → 신규 발주 후 구주문 취소(순서 검증)."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "98000", "algoId": 111,
            "clientAlgoId": "sl-old",
        },
    ]
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-new", "orderId": 9}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)  # 99_000 > 98_000 = LONG 타이트
    broker._rearm_protective_orders_on_boot()
    # 신규 tighter STOP 발주
    fake_client.place_stop_market_order.assert_called_once()
    assert fake_client.place_stop_market_order.call_args.kwargs["stop_price"] == pytest.approx(99_000.0)
    # 구 STOP 취소(algoId 우선)
    fake_client.cancel_algo_order.assert_called_once_with(algo_id=111)
    # fail-safe 순서: 발주가 취소보다 먼저.
    names = [c[0] for c in fake_client.mock_calls]
    assert names.index("place_stop_market_order") < names.index("cancel_algo_order")


def test_boot_rearm_multiple_stops_uses_tightest_and_cancels_all(tmp_path):
    """2-lens S2 fix: 동일 심볼 protective STOP 다중 잔존(wider 2건) → 비교 기준 =
    가장 타이트한 trigger(LONG=max), GAP-A 참이면 신규 발주 성공 후 수집분 *전부* 취소."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {   # wider #1 (98_500, 둘 중 타이트) — 순회 첫 건(마지막 순회분만 보존하던 구 결함 검출용)
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "98500", "algoId": 201,
            "clientAlgoId": "sl-old1",
        },
        {   # wider #2 (98_000) — 마지막 순회분. 기준은 이것(98_000)이 아니라 max=98_500.
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "98000", "algoId": 202,
            "clientAlgoId": "sl-old2",
        },
    ]
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-new", "orderId": 9}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)  # 디스크 SL 99_000 > 98_500(최타이트 기준)
    broker._rearm_protective_orders_on_boot()
    # 신규 tighter STOP 1건 발주
    fake_client.place_stop_market_order.assert_called_once()
    assert fake_client.place_stop_market_order.call_args.kwargs["stop_price"] == pytest.approx(99_000.0)
    # 수집된 protective STOP *전부*(2건) 취소 — algoId 우선
    assert fake_client.cancel_algo_order.call_count == 2
    fake_client.cancel_algo_order.assert_any_call(algo_id=201)
    fake_client.cancel_algo_order.assert_any_call(algo_id=202)
    # fail-safe 순서: 발주가 모든 취소보다 먼저.
    names = [c[0] for c in fake_client.mock_calls]
    place_idx = names.index("place_stop_market_order")
    cancel_indices = [i for i, n in enumerate(names) if n == "cancel_algo_order"]
    assert cancel_indices and all(place_idx < i for i in cancel_indices)


def test_boot_rearm_multiple_stops_noop_when_tightest_already_tighter(tmp_path):
    """다중 STOP 중 최타이트(99_500)가 디스크 SL(99_000)보다 이미 타이트 → no-op.
    wider 1건(98_000)이 남아 있어도 기준은 최타이트 — 중복/wider 잔존은 no-op 시
    허용(IMP-327 후속 정리, 과설계 금지)."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "98000", "algoId": 301,
            "clientAlgoId": "sl-w",
        },
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "99500", "algoId": 302,
            "clientAlgoId": "sl-t",
        },
    ]
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.place_stop_market_order.assert_not_called()
    fake_client.cancel_algo_order.assert_not_called()


def test_boot_rearm_noop_when_stop_equal_or_tighter(tmp_path):
    """(iii) 거래소 STOP 이 디스크 SL 과 동가/이미 더 타이트 → no-op(재발주·취소 없음)."""
    fake_client = MagicMock()
    # equal(99_000) 케이스
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "99000", "algoId": 1, "clientAlgoId": "sl-a",
        },
    ]
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.place_stop_market_order.assert_not_called()
    fake_client.cancel_algo_order.assert_not_called()

    # 거래소 STOP 이 이미 더 타이트(99_500 > 99_000 = LONG 더 타이트)한 경우도 no-op.
    fake_client2 = MagicMock()
    fake_client2.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "99500", "algoId": 2, "clientAlgoId": "sl-b",
        },
    ]
    broker2 = _make_virtual_broker(tmp_path, fake_client2)
    _seed_pos(broker2, PositionSide.LONG, 99_000.0)
    broker2._rearm_protective_orders_on_boot()
    fake_client2.place_stop_market_order.assert_not_called()
    fake_client2.cancel_algo_order.assert_not_called()


def test_boot_rearm_list_query_failure_soft(tmp_path):
    """(iv) list_open_algo_orders 예외 → crash 없이 warning, 발주/취소 시도 안 함."""
    from engine.execute.execution.binance_virtual import BinanceVirtualError
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.side_effect = BinanceVirtualError("boom")
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)
    broker._rearm_protective_orders_on_boot()  # 예외 전파 없어야 함
    fake_client.place_stop_market_order.assert_not_called()
    fake_client.cancel_algo_order.assert_not_called()


def test_boot_rearm_env_off_noop(tmp_path, monkeypatch):
    """(v) CRYPTO_BOOT_PROTECTION_REARM_ENABLED=0 → 조회조차 안 함(rollback)."""
    monkeypatch.setenv("CRYPTO_BOOT_PROTECTION_REARM_ENABLED", "0")
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.list_open_algo_orders.assert_not_called()
    fake_client.place_stop_market_order.assert_not_called()


def test_boot_rearm_skips_position_without_stop_loss(tmp_path):
    """(vi) stop_loss=None 포지션 → 대상 제외(조회조차 불필요)."""
    fake_client = MagicMock()
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, None)
    broker._rearm_protective_orders_on_boot()
    fake_client.list_open_algo_orders.assert_not_called()
    fake_client.place_stop_market_order.assert_not_called()


def test_boot_rearm_leaves_disaster_stop_intact(tmp_path):
    """disaster STOP('dsl-')만 있고 protective STOP 부재 → protective 재발주(GAP-B),
    disaster backstop 은 취소하지 않는다(coexist)."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "95000", "algoId": 77, "clientAlgoId": "dsl-x",
        },
    ]
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-new", "orderId": 9}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.place_stop_market_order.assert_called_once()  # protective 재발주
    fake_client.cancel_algo_order.assert_not_called()  # disaster 유지


def test_boot_rearm_short_uses_buy_and_tightens_down(tmp_path):
    """SHORT: 청산방향 BUY, 디스크 SL 이 거래소 STOP 보다 아래(=SHORT 타이트)면 tighten."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "BUY", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "102000", "algoId": 5, "clientAlgoId": "sl-s",
        },
    ]
    fake_client.place_stop_market_order.return_value = {"clientOrderId": "sl-new", "orderId": 9}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.SHORT, 101_000.0)  # 101_000 < 102_000 = SHORT 타이트
    broker._rearm_protective_orders_on_boot()
    kwargs = fake_client.place_stop_market_order.call_args.kwargs
    assert kwargs["side"] == "BUY"
    assert kwargs["stop_price"] == pytest.approx(101_000.0)
    fake_client.cancel_algo_order.assert_called_once_with(algo_id=5)


def test_boot_rearm_places_tp_only_when_absent(tmp_path):
    """TP 부재 + STOP 존재(동가)면 TP 만 재발주, STOP 은 no-op."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "99000", "algoId": 1, "clientAlgoId": "sl-a",
        },
    ]
    fake_client.place_take_profit_market_order.return_value = {"clientOrderId": "tp-new", "orderId": 8}
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0, tp=101_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.place_stop_market_order.assert_not_called()  # STOP 동가 no-op
    fake_client.place_take_profit_market_order.assert_called_once()
    tp_kwargs = fake_client.place_take_profit_market_order.call_args.kwargs
    assert tp_kwargs["side"] == "SELL"
    assert tp_kwargs["stop_price"] == pytest.approx(101_000.0)
    assert tp_kwargs["client_order_id"].startswith("tp-")


def test_boot_rearm_skips_tp_when_present(tmp_path):
    """TP 존재 → 중복 발주 금지(no-op)."""
    fake_client = MagicMock()
    fake_client.list_open_algo_orders.return_value = [
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "STOP_MARKET",
            "reduceOnly": True, "triggerPrice": "99000", "algoId": 1, "clientAlgoId": "sl-a",
        },
        {
            "symbol": "BTCUSDT", "side": "SELL", "type": "TAKE_PROFIT_MARKET",
            "reduceOnly": True, "triggerPrice": "101000", "algoId": 2, "clientAlgoId": "tp-a",
        },
    ]
    broker = _make_virtual_broker(tmp_path, fake_client)
    _seed_pos(broker, PositionSide.LONG, 99_000.0, tp=101_000.0)
    broker._rearm_protective_orders_on_boot()
    fake_client.place_take_profit_market_order.assert_not_called()
    fake_client.place_stop_market_order.assert_not_called()


def test_boot_rearm_disk_only_path_does_not_rearm(tmp_path, monkeypatch):
    """거래소 통신 실패(disk-only 폴백)에서는 re-arm 미호출(거래소 상태 미확인 → verify 불가)."""
    from engine.execute.execution.binance_virtual import BinanceVirtualError
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")  # conftest OFF 재정의
    fake_client = MagicMock()
    fake_client.get_position_risk.side_effect = BinanceVirtualError("down")
    fake_client.get_account_balance.return_value = 100_000.0
    called = {"rearm": 0}

    def _spy(self):
        called["rearm"] += 1

    monkeypatch.setattr(
        "engine.execute.execution.binance_virtual.BinanceFuturesVirtualBroker."
        "_rearm_protective_orders_on_boot",
        _spy,
    )
    # 디스크 메타 없음 → _restore_from_disk_only 는 즉시 return, re-arm 미호출.
    _make_virtual_broker(tmp_path, fake_client)
    assert called["rearm"] == 0


def test_boot_rearm_invoked_on_exchange_success_reconcile(tmp_path, monkeypatch):
    """거래소 통신 성공 reconcile 경로 끝에서 re-arm 호출됨(배선 검증)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    fake_client = MagicMock()
    fake_client.get_position_risk.return_value = []  # 성공(포지션 0)
    fake_client.get_account_balance.return_value = 100_000.0
    called = {"rearm": 0}

    def _spy(self):
        called["rearm"] += 1

    monkeypatch.setattr(
        "engine.execute.execution.binance_virtual.BinanceFuturesVirtualBroker."
        "_rearm_protective_orders_on_boot",
        _spy,
    )
    _make_virtual_broker(tmp_path, fake_client)
    assert called["rearm"] == 1
