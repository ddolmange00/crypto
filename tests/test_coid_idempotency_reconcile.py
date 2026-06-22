"""미러 스윕 #11 확정 S1 — coid 멱등 double-fill 회귀 테스트.

확정 결함 경로(Codex thread 019eebf0):
  market entry 가 client_order_id 미전달 → broker uuid 생성 → lost-response(주문은 매칭됐는데
  응답 유실)→ BinanceVirtualError → REJECTED → scenario_queue 가 무주문 오판 revert/재발주 →
  *새 coid* 로 중복체결(double-fill).

수정 2축:
  A. deterministic coid (scenario_fire._scenario_entry_coid) — 같은 의도(동일 rec·leg)면 같은 coid.
  B. lost-response 정산 (broker._reconcile_lost_response) — 예외 시 origClientOrderId 로 실체결을
     조회해 *종결 체결*이면 진실(FILLED)을 반환 → 재발주 체인 차단.

본 테스트는 (A) coid 의 결정성·무충돌·leg 분리, (B) 정산이 실체결을 FILLED 로 보고하고 미체결/조회
실패/미종결/플래그OFF 에서는 보수적으로 REJECTED 를 유지함을 고정한다.
"""
import re

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
)
from engine.execute.execution.binance_virtual import (
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
)
from engine.execute.execution.order_query import (
    normalize_order_response,
    error_result,
)
from engine.decide.scenario.scenario_fire import (
    _scenario_entry_coid,
    build_scenario_signal,
)


# ─────────────────────────────── Fix A: deterministic coid ───────────────────────────────

def _rec(**over):
    base = {
        "scenario_id": "abc123def456",
        "decision_id": "dec789ghi012",
        "symbol": "SOLUSDT",
        "side": "long",
    }
    base.update(over)
    return base


def test_scenario_entry_coid_is_deterministic():
    """같은 rec + 같은 leg → 항상 같은 coid (재발주가 같은 coid 로 거래소 dedup 되게 하는 핵심)."""
    rec = _rec()
    assert _scenario_entry_coid(rec, "leg1") == _scenario_entry_coid(rec, "leg1")


def test_scenario_entry_coid_distinguishes_legs():
    """leg1 / leg2 는 decision_id·scenario_id 를 공유 → leg 를 빼면 false-collision. leg 분리 확인."""
    rec = _rec()
    assert _scenario_entry_coid(rec, "leg1") != _scenario_entry_coid(rec, "leg2")


def test_scenario_entry_coid_distinguishes_scenarios():
    """서로 다른 scenario_id(다른 의도된 주문) → 다른 coid (false-collision 금지)."""
    assert _scenario_entry_coid(_rec(scenario_id="aaaa"), "leg1") != \
        _scenario_entry_coid(_rec(scenario_id="bbbb"), "leg1")


def test_scenario_entry_coid_none_without_scenario_id():
    """scenario_id 부재 = 안정 앵커 없음 → None(broker uuid 폴백). decision_id 유무 무관."""
    assert _scenario_entry_coid(_rec(scenario_id=""), "leg1") is None
    # volatile decision_id 는 앵커로 쓰지 않으므로 scenario_id 없으면 여전히 None.
    assert _scenario_entry_coid(_rec(scenario_id="", decision_id="dec1"), "leg1") is None


def test_scenario_entry_coid_stable_across_decision_id_change():
    """⭐ Codex 검수3 S1 #1 fix: decision_id 가 바뀌어도(우월후보 replace 병합) scenario_id 가
    같으면 같은 coid. decision_id 는 scenario_queue replace preserve-list 에 없어 교체될 수 있으므로
    coid seed 에서 제외 → lost-response 후 재발주가 항상 같은 coid 로 거래소 dedup 되게 보장."""
    before = _rec(scenario_id="zone-XYZ", decision_id="dec-A")
    after_replace = _rec(scenario_id="zone-XYZ", decision_id="dec-B")  # replace 가 decision_id 만 교체
    assert _scenario_entry_coid(before, "leg1") == _scenario_entry_coid(after_replace, "leg1")


def test_scenario_entry_coid_charset_and_length():
    """Binance newClientOrderId 제약(≤36, 안전 charset) — sc-<sha1[:24]> = 27자 영숫자+'-'."""
    coid = _scenario_entry_coid(_rec(), "leg1")
    assert len(coid) <= 36
    assert re.fullmatch(r"sc-[0-9a-f]{24}", coid)


def test_build_scenario_signal_stamps_coid():
    """build_scenario_signal 이 deterministic coid 를 signal.client_order_id 에 실어야 한다."""
    rec = _rec(structural_sl=95.0, tp=110.0, trade_style="day")
    mark = 100.0  # long: sl(95) < mark(100) < tp(110)
    signal = build_scenario_signal(rec, "leg1", mark)
    assert signal is not None
    assert signal.client_order_id == _scenario_entry_coid(rec, "leg1")
    # leg2 는 같은 rec 라도 다른 coid (다른 의도된 주문)
    signal2 = build_scenario_signal(rec, "leg2", mark)
    assert signal2.client_order_id != signal.client_order_id


# ─────────────────────────────── Fix B: lost-response reconcile ───────────────────────────────

_TEST_COID = "sc-0123456789abcdef"


class _LostResponseClient:
    """new_order 가 lost-response(BinanceVirtualError)를 던지는 fake client.

    get_order_result 로 거래소 실상태(정산 조회 응답)를 주입한다. get_order 가 받은 coid 를
    기록해 deterministic coid 가 정산 조회로 전달되는지 검증.
    """

    def __init__(self, get_order_result):
        self._get_order_result = get_order_result
        self.queried_coid = None
        self.new_order_calls = 0

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        return {"symbol": symbol, "marginType": margin_type}

    def change_leverage(self, symbol, leverage):
        return {"symbol": symbol, "leverage": leverage}

    def new_order(self, params):
        self.new_order_calls += 1
        # 응답 유실 시뮬: 주문은 거래소에 매칭됐을 수 있으나 응답이 예외로 소실.
        raise BinanceVirtualError("Binance virtual API timeout")

    def get_order(self, symbol, *, order_id=None, orig_client_order_id=None):
        self.queried_coid = orig_client_order_id
        return self._get_order_result


def _settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "virtual_orders.jsonl",
    ).validate()


def _filled_query(coid=_TEST_COID, qty="1.0", avg="100.0"):
    return normalize_order_response({
        "status": "FILLED",
        "clientOrderId": coid,
        "orderId": 555,
        "executedQty": qty,
        "avgPrice": avg,
        "origQty": qty,
        "symbol": "SOLUSDT",
    })


def _entry_request():
    return OrderRequest(
        symbol="SOLUSDT",
        side=OrderSide.BUY,
        quantity=1.0,
        leverage=2,
        client_order_id=_TEST_COID,
        stop_loss=95.0,
        take_profit=110.0,
    )


@pytest.fixture(autouse=True)
def _no_native_protection(monkeypatch):
    # 진입(reduce_only=False) 시 거래소 native 보호주문 시도(REST)를 차단 — 정산 로직만 고립 검증.
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")


def test_reconcile_filled_reports_truth_and_prevents_double_fill(tmp_path, monkeypatch):
    """응답유실+거래소 실체결 → REJECTED 가 아니라 FILLED 보고 + 포지션 적용.

    이게 double-fill 차단의 핵심: broker 가 진실(FILLED)을 보고하면 scenario_queue 가 무주문으로
    오판하지 않아 revert/재발주(새 coid 신규주문) 자체가 발생하지 않는다.
    """
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "1")
    client = _LostResponseClient(_filled_query())
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    result = broker.submit_order(_entry_request(), market_price=100.0)

    assert result.status == OrderStatus.FILLED
    assert result.fill is not None
    assert result.fill.quantity == 1.0
    # 포지션이 실제 적용(local 회계 일치) — 정산이 정상 체결 경로와 동일 회계를 탐.
    assert "SOLUSDT" in broker.positions
    # deterministic coid 가 정산 조회로 전달됐는지(origClientOrderId).
    assert client.queried_coid == _TEST_COID
    # new_order 는 1회만(broker 가 스스로 재발주하지 않음 — 재발주는 상위 scenario_queue 책임).
    assert client.new_order_calls == 1


def test_reconcile_query_failure_stays_rejected(tmp_path, monkeypatch):
    """정산 조회 자체가 실패(에러) → 체결 불명 → 보수적으로 REJECTED 유지(포지션 없음)."""
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "1")
    client = _LostResponseClient(error_result(symbol="SOLUSDT", error_type="TIMEOUT"))
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    result = broker.submit_order(_entry_request(), market_price=100.0)

    assert result.status == OrderStatus.REJECTED
    assert result.fill is None
    assert "SOLUSDT" not in broker.positions


def test_reconcile_non_final_stays_rejected(tmp_path, monkeypatch):
    """거래소 상태 NEW(미종결)는 final=False → FILLED 승격 금지(REJECTED 유지)."""
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "1")
    new_q = normalize_order_response({
        "status": "NEW", "clientOrderId": _TEST_COID, "orderId": 1,
        "executedQty": "0", "avgPrice": "0", "origQty": "1.0", "symbol": "SOLUSDT",
    })
    client = _LostResponseClient(new_q)
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    result = broker.submit_order(_entry_request(), market_price=100.0)
    assert result.status == OrderStatus.REJECTED
    assert "SOLUSDT" not in broker.positions


def test_reconcile_canceled_stays_rejected(tmp_path, monkeypatch):
    """거래소 CANCELED(종결이나 무체결) → 진짜 무주문 → REJECTED(정당 재시도 허용)."""
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "1")
    cxl_q = normalize_order_response({
        "status": "CANCELED", "clientOrderId": _TEST_COID, "orderId": 2,
        "executedQty": "0", "avgPrice": "0", "origQty": "1.0", "symbol": "SOLUSDT",
    })
    client = _LostResponseClient(cxl_q)
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    result = broker.submit_order(_entry_request(), market_price=100.0)
    assert result.status == OrderStatus.REJECTED
    assert "SOLUSDT" not in broker.positions


def test_reconcile_disabled_flag_rolls_back_to_rejected(tmp_path, monkeypatch):
    """플래그 OFF → 정산 안 함 = 기존 동작(예외→REJECTED). 깨끗한 롤백 보장."""
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "0")
    client = _LostResponseClient(_filled_query())  # 실체결이어도
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    result = broker.submit_order(_entry_request(), market_price=100.0)
    assert result.status == OrderStatus.REJECTED      # 정산 안 함
    assert client.queried_coid is None                # get_order 호출조차 안 함
    assert "SOLUSDT" not in broker.positions


def test_reconcile_skips_non_market_order(tmp_path, monkeypatch):
    """⭐ Codex 검수3 S1 #2 fix: post-only LIMIT(maker leg2) lost-response 는 정산 대상 아님.

    MARKET 만 정산(NEW resting 미종결 없음 → 안전). LIMIT 은 pending_maker registry + get_order
    폴링 lifecycle 이 소유 — 여기서 NEW working order 를 건드리면 orphan. 따라서 get_order 미호출 +
    기존 동작(REJECTED) 유지."""
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "1")
    client = _LostResponseClient(_filled_query())  # 실체결이어도 LIMIT 은 정산 안 함
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    limit_req = OrderRequest(
        symbol="SOLUSDT",
        side=OrderSide.BUY,
        quantity=1.0,
        leverage=2,
        order_type=OrderType.LIMIT,
        price=99.0,
        post_only=True,
        client_order_id=_TEST_COID,
    )
    result = broker.submit_order(limit_req, market_price=100.0)
    assert result.status == OrderStatus.REJECTED
    assert client.queried_coid is None      # LIMIT → 정산 조회 자체를 안 함
    assert "SOLUSDT" not in broker.positions


def test_normal_fill_path_does_not_query(tmp_path, monkeypatch):
    """new_order 정상 성공 시 정산 경로(get_order)를 타지 않는다(예외 경로 전용)."""
    monkeypatch.setenv("CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED", "1")

    class _OkClient(_LostResponseClient):
        def new_order(self, params):
            self.new_order_calls += 1
            # deterministic coid 가 newClientOrderId 로 발주되는지도 함께 검증.
            assert params["newClientOrderId"] == _TEST_COID
            return {
                "status": "FILLED",
                "clientOrderId": params["newClientOrderId"],
                "executedQty": params["quantity"],
                "avgPrice": "100.0",
            }

    client = _OkClient(_filled_query())
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)

    result = broker.submit_order(_entry_request(), market_price=100.0)
    assert result.status == OrderStatus.FILLED
    assert client.queried_coid is None   # 정상 경로 → 정산 조회 없음
