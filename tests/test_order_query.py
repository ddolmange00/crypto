"""IMP-223B Slice1 — 주문 상태 조회 정규화 + client.get_order 래퍼 검증.

핵심 안전 불변식(주인님 승인):
- 네트워크/타임아웃/429/5xx/timestamp/-2013 오류를 CANCELED 나 final 로 오판하지 않는다.
- executed_qty(부분체결 포함)가 Decimal 로 정확히 파싱된다.
- 조회 primary key = origClientOrderId (orderId 는 보조).

본 슬라이스 범위 밖(미구현 확인용으로도 테스트 X): registry / monitor / duplicate blocking / live submit.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from config.settings import BINANCE_VIRTUAL_BASE_URL
from engine.execute.execution.binance_virtual import BinanceFuturesClient, BinanceVirtualError
from engine.execute.execution.order_query import (
    OrderQueryResult,
    classify_order_query_error,
    error_result,
    normalize_order_response,
)


# ── 순수 정규화: 상태 매핑 ──────────────────────────────────────────────

def _raw(status: str, *, executed="0", orig="1", **extra) -> dict:
    base = {
        "symbol": "BTCUSDT",
        "orderId": 555,
        "clientOrderId": "cpv-abc123",
        "status": status,
        "origQty": orig,
        "executedQty": executed,
        "price": "60000.0",
        "avgPrice": "0",
        "side": "BUY",
        "type": "LIMIT",
        "timeInForce": "GTX",
    }
    base.update(extra)
    return base


def test_normalize_new_not_final():
    r = normalize_order_response(_raw("NEW"))
    assert r.ok and r.status == "NEW"
    assert r.final is False
    assert r.client_order_id == "cpv-abc123"
    assert r.order_id == 555
    assert r.time_in_force == "GTX"


def test_normalize_partial_parses_executed_qty():
    r = normalize_order_response(_raw("PARTIALLY_FILLED", executed="0.37", orig="1.0"))
    assert r.ok and r.is_partial
    assert r.final is False                       # 부분체결은 아직 working
    assert r.executed_qty == Decimal("0.37")      # Decimal 정확 파싱
    assert r.orig_qty == Decimal("1.0")


def test_normalize_filled_final():
    r = normalize_order_response(_raw("FILLED", executed="1.0", avgPrice="60010.5"))
    assert r.ok and r.is_filled and r.final is True
    assert r.executed_qty == Decimal("1.0")
    assert r.avg_price == Decimal("60010.5")


@pytest.mark.parametrize("status", ["CANCELED", "EXPIRED", "REJECTED", "EXPIRED_IN_MATCH"])
def test_normalize_terminal_statuses_final(status):
    r = normalize_order_response(_raw(status))
    assert r.ok and r.final is True and r.status == status


def test_normalize_unknown_status_not_final():
    """미인식 status 는 보수적으로 final=False (종결 오판 금지)."""
    r = normalize_order_response(_raw("SOME_NEW_STATUS"))
    assert r.ok and r.final is False


def test_normalize_non_dict_is_unknown_not_final():
    r = normalize_order_response(["unexpected"])  # type: ignore[arg-type]
    assert r.ok is False and r.final is False and r.error_type == "UNKNOWN"


def test_normalize_bad_numeric_fields_default_zero():
    r = normalize_order_response(_raw("NEW", executed="garbage", orig=None))
    assert r.executed_qty == Decimal("0") and r.orig_qty == Decimal("0")


# ── 에러 분류: 절대 final/CANCELED 로 환원하지 않음 ──────────────────────

def test_classify_not_found_code():
    assert classify_order_query_error({"code": -2013, "msg": "Order does not exist."}) == "NOT_FOUND"


def test_classify_timestamp_code():
    assert classify_order_query_error({"code": -1021, "msg": "recvWindow"}) == "TIMESTAMP"


def test_classify_rate_limit_code():
    assert classify_order_query_error({"code": -1003}) == "RATE_LIMIT"


def test_classify_timeout_message():
    assert classify_order_query_error(None, "Binance virtual API timeout") == "TIMEOUT"


def test_classify_network_message():
    assert classify_order_query_error(None, "Binance virtual API network error: x") == "NETWORK"


def test_classify_server_5xx_message():
    assert classify_order_query_error(None, "Binance virtual API HTTP 503: {}") == "SERVER"


def test_classify_retry_exhausted_transport_is_network():
    """Codex S3: 429/5xx 재시도 소진 후 transport 실패 → NETWORK(UNKNOWN 방지)."""
    assert classify_order_query_error(None, "Binance virtual API retry failed: x") == "NETWORK"


def test_classify_unknown_default():
    assert classify_order_query_error(None, "weird") == "UNKNOWN"


def test_error_result_never_final():
    for et in ("TIMEOUT", "NETWORK", "RATE_LIMIT", "SERVER", "TIMESTAMP", "NOT_FOUND", "UNKNOWN"):
        r = error_result(symbol="BTCUSDT", error_type=et)
        assert r.ok is False
        assert r.final is False                   # ⚠️ 불변식: 에러는 결코 final 아님
        assert r.status is None
        assert r.error_type == et


# ── client.get_order 래퍼: primary=origClientOrderId, 에러 정규화 ────────

def _client():
    return BinanceFuturesClient(api_key="k", api_secret="s", base_url=BINANCE_VIRTUAL_BASE_URL)


def test_get_order_requires_id():
    with pytest.raises(BinanceVirtualError):
        _client().get_order("BTCUSDT")


def test_get_order_uses_orig_client_order_id_primary():
    captured = {}

    def fake_signed_request(method, path, params):
        captured["method"], captured["path"], captured["params"] = method, path, params
        return _raw("NEW")

    c = _client()
    c.signed_request = fake_signed_request  # type: ignore
    r = c.get_order("BTCUSDT", orig_client_order_id="cpv-abc123", order_id=999)
    assert captured["method"] == "GET" and captured["path"] == "/fapi/v1/order"
    # primary key 우선: origClientOrderId 가 들어가고 orderId 는 무시
    assert captured["params"]["origClientOrderId"] == "cpv-abc123"
    assert "orderId" not in captured["params"]
    assert r.ok and r.status == "NEW"


def test_get_order_order_id_secondary():
    captured = {}

    def fake_signed_request(method, path, params):
        captured["params"] = params
        return _raw("FILLED", executed="1.0")

    c = _client()
    c.signed_request = fake_signed_request  # type: ignore
    r = c.get_order("BTCUSDT", order_id=12345)
    assert captured["params"]["orderId"] == 12345
    assert r.is_filled and r.final is True


def test_get_order_not_found_error_not_final():
    def fake_signed_request(method, path, params):
        raise BinanceVirtualError("HTTP 400", {"code": -2013, "msg": "Order does not exist."})

    c = _client()
    c.signed_request = fake_signed_request  # type: ignore
    r = c.get_order("BTCUSDT", orig_client_order_id="cpv-x")
    assert r.ok is False and r.final is False and r.error_type == "NOT_FOUND"


def test_get_order_timeout_error_not_final():
    def fake_signed_request(method, path, params):
        raise BinanceVirtualError("Binance virtual API timeout")

    c = _client()
    c.signed_request = fake_signed_request  # type: ignore
    r = c.get_order("BTCUSDT", orig_client_order_id="cpv-x")
    assert r.ok is False and r.final is False and r.error_type == "TIMEOUT"


def test_get_order_rate_limit_error_not_final():
    def fake_signed_request(method, path, params):
        raise BinanceVirtualError("err", {"code": -1003})

    c = _client()
    c.signed_request = fake_signed_request  # type: ignore
    r = c.get_order("BTCUSDT", orig_client_order_id="cpv-x")
    assert r.ok is False and r.final is False and r.error_type == "RATE_LIMIT"
