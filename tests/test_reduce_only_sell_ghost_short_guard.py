"""codex S1 (2026-06-03 codex-safety): reduce_only SELL → ghost SHORT 오생성 fail-closed 검증.

진단:
    `_apply_local_position_update_locked` 의 SELL 분기는 `current is None` 일 때
    `request.reduce_only` 를 확인하지 않고 PositionSide.SHORT 를 신규 생성했다(거짓 숏).
    BUY 분기(숏 청산)는 reduce_only + None 시 `return` 으로 fail-closed 하는데 SELL
    분기에만 그 대칭 가드가 없던 비대칭 버그.

재현(드물지만 실재):
    1. submit_order → _preflight_rejection 통과 (그 시점 로컬 LONG 존재 → reduce_only SELL 허용).
    2. self._client.new_order(REST) 진행 중 — 거래소엔 LONG 이 남아 reduce_only SELL 체결.
    3. 그 REST 윈도우 동안 monitor reconcile_runtime 이 stale-flat 스냅샷으로 symbol 을
       ghost-drop(del _positions[symbol]).
    4. 체결 후 _apply 가 current=None 으로 실행 → (버그) SHORT 오생성 + realized_pnl 유실.

영구 해결:
    SELL 분기 맨 앞에 `if current is None and request.reduce_only: return` (BUY 대칭
    fail-closed). + submit_order 에서 _build_fill(realized_pnl 읽기) ~ local apply 를
    단일 _position_guard() 홀드로 묶어 동일 스냅샷 평가.

본 테스트는 다음을 검증한다:
    1. reduce_only SELL 인데 로컬 포지션 없음 → no-op(거짓 SHORT 생성 X, cash 무변동).
    2. 대조: non-reduce SELL 인데 로컬 포지션 없음 → 정상 SHORT 진입(가드가 과차단 X).
    3. submit_order race — new_order REST 윈도우 중 포지션이 ghost-drop 되어도
       거짓 SHORT 미생성 + cash 정합(유실 PnL 을 cash 에 잘못 반영 안 함).
    4. 정상 reduce_only SELL(롱 청산, 포지션 존재) 은 그대로 동작(PnL/포지션 제거 회귀 0).
    5. 정상 부분 청산(qty < position) 은 qty 감소 + 잔존(회귀 0).

회귀 조건:
    - SELL 분기 fail-closed 가드 제거 시 (1)/(3) fail (symbol 이 SHORT 로 오생성됨).
    - 가드를 reduce_only 무관하게 박으면 (2) fail (정상 SHORT 진입 차단).
"""

from __future__ import annotations

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    PositionSide,
)
from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker


class _FakeClient:
    """test_p0_3 헬퍼와 동일 인터페이스 + new_order 훅(REST 중 reconcile 시뮬레이션)."""

    def __init__(self, avg_price="65000"):
        self.avg_price = avg_price
        self.calls = []
        # new_order(REST) 내부에서 호출되는 훅 — 거래소 체결 윈도우 동안 monitor
        # reconcile_runtime 의 ghost-drop 을 결정적으로 재현하는 데 쓴다(테스트 3).
        self.on_new_order = None

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        self.calls.append(("margin", symbol, margin_type))
        return {"symbol": symbol, "marginType": margin_type}

    def change_leverage(self, symbol, leverage):
        self.calls.append(("leverage", symbol, leverage))
        return {"symbol": symbol, "leverage": leverage}

    def new_order(self, params):
        self.calls.append(("order", dict(params)))
        if self.on_new_order is not None:
            self.on_new_order(params)
        return {
            "status": "FILLED",
            "clientOrderId": params["newClientOrderId"],
            "executedQty": params["quantity"],
            "avgPrice": self.avg_price,
        }


def _make_settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "virtual_orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()


def _make_broker(monkeypatch, tmp_path, avg_price="65000"):
    # 테스트 격리: native/disaster 보호주문 자동발주 OFF(기본값과 동일, env 누수 방지).
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "0")
    settings = _make_settings(tmp_path)
    client = _FakeClient(avg_price=avg_price)
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    return broker, client


def _open_long(broker, qty=0.01, price=65000):
    result = broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=qty, leverage=1),
        market_price=price,
    )
    assert result.status == OrderStatus.FILLED
    assert broker.positions["BTCUSDT"].side == PositionSide.LONG
    return result


# ── 1. reduce_only SELL + 로컬 포지션 없음 → no-op (거짓 SHORT 미생성) ──────────

def test_reduce_only_sell_no_local_position_is_noop_not_ghost_short(monkeypatch, tmp_path):
    """reduce_only SELL 인데 _positions 비어있으면 fail-closed no-op — SHORT 오생성 X."""
    broker, _ = _make_broker(monkeypatch, tmp_path)
    assert broker.positions == {}
    cash_before = broker.cash_balance

    # realized_pnl/fee 를 nonzero 로 줘도 no-op 이라 cash 에 반영되면 안 된다.
    broker._apply_local_position_update(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
            leverage=1, reduce_only=True,
        ),
        fill_price=64000.0,
        realized_pnl=5.0,
        fee=1.0,
    )

    assert "BTCUSDT" not in broker.positions, (
        "회귀: reduce_only SELL 이 로컬 포지션 없을 때 거짓 SHORT 를 생성함"
    )
    assert broker.cash_balance == pytest.approx(cash_before), (
        "no-op 이어야 하는데 realized_pnl/fee 가 cash 에 반영됨"
    )


# ── 2. 대조 — non-reduce SELL + 포지션 없음 → 정상 SHORT 진입(과차단 X) ─────────

def test_non_reduce_sell_no_local_position_still_opens_short(monkeypatch, tmp_path):
    """가드는 reduce_only 에만 적용 — 정상 SHORT 신규 진입은 그대로 열려야 한다."""
    broker, _ = _make_broker(monkeypatch, tmp_path)
    assert broker.positions == {}

    result = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
            leverage=1, reduce_only=False,
        ),
        market_price=65000,
    )

    assert result.status == OrderStatus.FILLED
    assert broker.positions["BTCUSDT"].side == PositionSide.SHORT, (
        "과차단 회귀: 정상 non-reduce SELL SHORT 진입이 막힘"
    )
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.01)


# ── 3. submit_order race — REST 중 ghost-drop 되어도 거짓 SHORT 미생성 ──────────

def test_reduce_only_sell_vs_reconcile_ghost_drop_during_rest_no_ghost_short(
    monkeypatch, tmp_path
):
    """전파 경로 재현: preflight 통과 → new_order REST 윈도우 중 monitor 가 포지션을
    ghost-drop → 체결 후 _apply 가 current=None. 거짓 SHORT 미생성 + cash 정합."""
    broker, client = _make_broker(monkeypatch, tmp_path, avg_price="65000")
    _open_long(broker, qty=0.01, price=65000)
    cash_before_sell = broker.cash_balance

    # reduce_only SELL 의 new_order(REST) 진행 중 monitor reconcile_runtime 이 stale-flat
    # 스냅샷으로 로컬 포지션을 ghost-drop 하는 상황을 결정적으로 재현한다.
    def _ghost_drop_during_rest(params):
        if params.get("reduceOnly") in (True, "true", "True"):
            broker._positions.pop("BTCUSDT", None)

    client.on_new_order = _ghost_drop_during_rest

    close = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
            leverage=1, reduce_only=True,
        ),
        market_price=65000,
    )

    # 거래소는 체결(FILLED) — 로컬은 fail-closed no-op.
    assert close.status == OrderStatus.FILLED
    # 핵심 회귀: 거짓 SHORT 가 생기면 안 된다(가드 제거 시 symbol 이 SHORT 로 남음).
    assert "BTCUSDT" not in broker.positions, (
        "S1 회귀: ghost-drop race 에서 reduce_only SELL 이 거짓 SHORT 를 생성함"
    )
    # cash 정합: 로컬 포지션이 없어 청산 PnL 을 귀속할 수 없으므로 no-op(이후 balance-sync
    # 가 거래소 SSOT 로 치유). 유실 PnL 을 cash 에 잘못 반영하지 않아야 한다.
    assert broker.cash_balance == pytest.approx(cash_before_sell)
    assert close.fill is not None
    assert close.fill.realized_pnl == pytest.approx(0.0), (
        "position=None 인데 realized_pnl 이 nonzero 로 로깅됨(스냅샷 불일치)"
    )


# ── 4. 정상 reduce_only SELL(롱 청산) 회귀 — 포지션 존재 시 그대로 동작 ──────────

def test_reduce_only_sell_normal_long_close_still_works(monkeypatch, tmp_path):
    """포지션 존재 시 reduce_only SELL 은 정상 청산(PnL 계산 + 포지션 제거)."""
    broker, client = _make_broker(monkeypatch, tmp_path, avg_price="65000")
    _open_long(broker, qty=0.01, price=65000)
    # 진입 entry_price 는 fill avgPrice(65000). 청산가 66000 → 롱 이익.
    cash_after_entry = broker.cash_balance
    client.avg_price = "66000"  # 청산 체결가만 66000 으로 변경

    close = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
            leverage=1, reduce_only=True,
        ),
        market_price=66000,
    )

    assert close.status == OrderStatus.FILLED
    assert "BTCUSDT" not in broker.positions  # 전량 청산 → 제거
    expected_pnl = (66000 - 65000) * 0.01
    assert close.fill.realized_pnl == pytest.approx(expected_pnl)
    expected_fee = 0.01 * 66000 * broker._settings.fee_rate
    assert broker.cash_balance == pytest.approx(
        cash_after_entry + expected_pnl - expected_fee
    )


# ── 5. 정상 부분 청산(qty < position) 회귀 — qty 감소 + 잔존 ────────────────────

def test_reduce_only_sell_partial_long_close_still_works(monkeypatch, tmp_path):
    """부분 reduce_only SELL — 포지션 잔존 + qty 감소(전량청산/제거 분기와 구분)."""
    broker, client = _make_broker(monkeypatch, tmp_path, avg_price="65000")
    _open_long(broker, qty=0.02, price=65000)
    client.avg_price = "66000"  # 청산 체결가만 66000 으로 변경

    close = broker.submit_order(
        OrderRequest(
            symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.01,
            leverage=1, reduce_only=True,
        ),
        market_price=66000,
    )

    assert close.status == OrderStatus.FILLED
    assert "BTCUSDT" in broker.positions  # 부분 청산 → 잔존
    assert broker.positions["BTCUSDT"].side == PositionSide.LONG
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.01)
