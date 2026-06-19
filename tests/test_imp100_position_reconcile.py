"""IMP-100 — 부팅 시 거래소 reconcile + 디스크 metadata persist 검증.

원인: BinanceFuturesVirtualBroker._positions 는 in-memory only → 봇 재시작 시 wipe.
거래소엔 살아있는 포지션도 봇 장부에서 사라지고, 청산 주문이 신규 진입으로 오인됨.
"""
from __future__ import annotations

import json

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import OrderRequest, OrderSide
from engine.execute.execution.binance_virtual import (
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
)


class _ReconcileClient:
    """positionRisk 응답 + new_order 응답 모두 지원하는 가짜 클라이언트."""

    def __init__(
        self,
        position_risk=None,
        raise_position_risk=False,
        account_balance=None,
        raise_account_balance=False,
    ):
        self._position_risk = position_risk or []
        self._raise = raise_position_risk
        self._account_balance = account_balance
        self._raise_balance = raise_account_balance
        self.calls = []

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        self.calls.append(("margin", symbol))
        return {"symbol": symbol}

    def change_leverage(self, symbol, leverage):
        self.calls.append(("leverage", symbol, leverage))
        return {"symbol": symbol, "leverage": leverage}

    def get_position_risk(self, symbol=None):
        self.calls.append(("position_risk", symbol))
        if self._raise:
            raise BinanceVirtualError("forced failure")
        return list(self._position_risk)

    def get_account_balance(self, asset="USDT"):
        self.calls.append(("account_balance", asset))
        if self._raise_balance:
            raise BinanceVirtualError("forced balance failure")
        return self._account_balance

    def new_order(self, params):
        self.calls.append(("order", dict(params)))
        return {
            "status": "FILLED",
            "clientOrderId": params["newClientOrderId"],
            "executedQty": params["quantity"],
            "avgPrice": "65000",
        }


def _settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()


def test_reconcile_restores_long_position_from_exchange(monkeypatch, tmp_path):
    """거래소에 BTC LONG 살아있으면 봇 _positions 에 복원."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "76799.0", "leverage": "5"},
    ])

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert "BTCUSDT" in broker.positions
    pos = broker.positions["BTCUSDT"]
    assert pos.side.value == "long"
    assert pos.quantity == pytest.approx(0.1)
    assert pos.entry_price == pytest.approx(76799.0)
    assert pos.leverage == 5


def test_reconcile_restores_short_from_negative_amount(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": "-0.05", "entryPrice": "76780", "leverage": "4"},
    ])

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    pos = broker.positions["BTCUSDT"]
    assert pos.side.value == "short"
    assert pos.quantity == pytest.approx(0.05)


def test_reconcile_drops_ghost_position_not_on_exchange(monkeypatch, tmp_path):
    """디스크엔 있고 거래소엔 없는 포지션 → 유령으로 무시.

    주인님 사고 시나리오 그대로: 텔레그램엔 BTC SHORT 있는데 거래소엔 없음.
    """
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    # 디스크에 유령 BTC SHORT 사전 기록
    (tmp_path / "positions.json").write_text(json.dumps({
        "positions": {
            "BTCUSDT": {
                "symbol": "BTCUSDT", "quantity": 0.05, "entry_price": 76780,
                "leverage": 5, "side": "short",
            }
        }
    }))
    client = _ReconcileClient(position_risk=[])  # 거래소는 빈 응답

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert broker.positions == {}


def test_reconcile_merges_disk_metadata_into_exchange_position(monkeypatch, tmp_path):
    """거래소엔 qty/entry/leverage 만 있음. SL/TP/signal_engine 는 디스크 metadata 에서 복원."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    (tmp_path / "positions.json").write_text(json.dumps({
        "positions": {
            "ETHUSDT": {
                "symbol": "ETHUSDT", "quantity": 3.53, "entry_price": 2122.29,
                "leverage": 4, "side": "long",
                "stop_loss": 2080.0, "take_profit_1": 2160.0,
                "signal_engine": "TrendPullback",
                "trail_atr_mult": 1.5,
            }
        }
    }))
    client = _ReconcileClient(position_risk=[
        {"symbol": "ETHUSDT", "positionAmt": "3.53", "entryPrice": "2122.29", "leverage": "4"},
    ])

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    pos = broker.positions["ETHUSDT"]
    assert pos.signal_engine == "TrendPullback"
    assert pos.stop_loss == pytest.approx(2080.0)
    assert pos.take_profit_1 == pytest.approx(2160.0)
    assert pos.trail_atr_mult == pytest.approx(1.5)
    # initial_stop_loss 는 __post_init__ 에서 stop_loss 복사
    assert pos.initial_stop_loss == pytest.approx(2080.0)


def test_reconcile_restores_promoted_swing_trade_style(monkeypatch, tmp_path):
    """Track D fix: 승격된 SWING 스타일이 재시작 후에도 보존되어야 한다.

    버그: trade_style 미영속 → 복원 시 SCALP 퇴행 → swing 포지션이 60min
    time-stop 으로 조기청산. 디스크에 trade_style="swing" 이면 SWING 복원 확인.
    """
    from engine.execute.execution.base import TradeStyle

    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    (tmp_path / "positions.json").write_text(json.dumps({
        "positions": {
            "ETHUSDT": {
                "symbol": "ETHUSDT", "quantity": 3.53, "entry_price": 2122.29,
                "leverage": 4, "side": "long",
                "trade_style": "swing",
            }
        }
    }))
    client = _ReconcileClient(position_risk=[
        {"symbol": "ETHUSDT", "positionAmt": "3.53", "entryPrice": "2122.29", "leverage": "4"},
    ])

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert broker.positions["ETHUSDT"].trade_style == TradeStyle.SWING


def test_reconcile_missing_trade_style_defaults_scalp(monkeypatch, tmp_path):
    """Track D fix 하위호환: trade_style 키 없는 구버전 디스크 → SCALP 기본."""
    from engine.execute.execution.base import TradeStyle

    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    (tmp_path / "positions.json").write_text(json.dumps({
        "positions": {
            "BTCUSDT": {
                "symbol": "BTCUSDT", "quantity": 0.1, "entry_price": 76799.0,
                "leverage": 5, "side": "long",
            }
        }
    }))
    client = _ReconcileClient(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "76799.0", "leverage": "5"},
    ])

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert broker.positions["BTCUSDT"].trade_style == TradeStyle.SCALP


def test_promoted_swing_trade_style_persisted_to_disk(monkeypatch, tmp_path):
    """Track D fix: 포지션 trade_style 을 SWING 으로 승격하면 디스크에 'swing' 기록."""
    from engine.execute.execution.base import TradeStyle

    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(position_risk=[])

    broker = BinanceFuturesVirtualBroker(settings, client=client)
    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=5,
        signal_engine="Day5m",
    )
    broker.submit_order(request, market_price=65000.0)

    # 승격 시뮬레이션 (style_manager.promote_to_swing 가 in-place 로 하는 것과 동일)
    broker.positions["BTCUSDT"].trade_style = TradeStyle.SWING
    broker._save_positions_to_disk()

    payload = json.loads((tmp_path / "positions.json").read_text())
    assert payload["positions"]["BTCUSDT"]["trade_style"] == "swing"


def test_reconcile_exchange_fetch_failure_falls_back_to_disk(monkeypatch, tmp_path):
    """positionRisk 실패 → degraded mode 로 디스크 metadata 만 복원."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    (tmp_path / "positions.json").write_text(json.dumps({
        "positions": {
            "SOLUSDT": {
                "symbol": "SOLUSDT", "quantity": 87.37, "entry_price": 85.76,
                "leverage": 3, "side": "long",
            }
        }
    }))
    client = _ReconcileClient(raise_position_risk=True)

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert "SOLUSDT" in broker.positions
    assert broker.positions["SOLUSDT"].side.value == "long"


def test_disk_persist_on_fill(monkeypatch, tmp_path):
    """체결 후 디스크 파일이 갱신되어야 다음 부팅 시 metadata 복구 가능."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(position_risk=[])

    broker = BinanceFuturesVirtualBroker(settings, client=client)
    assert broker.positions == {}

    request = OrderRequest(
        symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01, leverage=5,
        signal_engine="Day5m",
    )
    broker.submit_order(request, market_price=65000.0)

    # 디스크에 BTC LONG 기록 확인
    assert (tmp_path / "positions.json").exists()
    payload = json.loads((tmp_path / "positions.json").read_text())
    assert "BTCUSDT" in payload["positions"]
    assert payload["positions"]["BTCUSDT"]["signal_engine"] == "Day5m"


def test_reconcile_disabled_skips_both_load_and_save(tmp_path):
    """env=0 default 시 (테스트 conftest 기본) reconcile/save 양쪽 모두 skip."""
    settings = _settings(tmp_path)
    client = _ReconcileClient(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
    ])

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    # reconcile 안 했으니 빈 상태
    assert broker.positions == {}
    # position_risk 호출도 안 됨
    assert not any(c[0] == "position_risk" for c in client.calls)


# ── 잔고 reconcile (10000 USDT 하드코딩 버그 수정) ─────────────────────────


def test_cash_balance_synced_from_exchange(monkeypatch, tmp_path):
    """봇 시작 시 거래소 USDT walletBalance를 cash_balance에 반영.

    원인: __init__에서 _cash_balance=starting_balance_usdt(10000) 하드코딩 →
    봇 재시작마다 10000으로 리셋, 실제 testnet 잔고(5000 등)와 불일치.
    """
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(account_balance=4823.45)

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert broker.cash_balance == pytest.approx(4823.45)
    assert any(c[0] == "account_balance" for c in client.calls)


def test_cash_balance_fallback_when_api_fails(monkeypatch, tmp_path):
    """거래소 API 실패 시 starting_balance 유지 (봇 멈추지 않음)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(raise_account_balance=True)

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    # API 실패 → starting_balance_usdt (default 10000) 유지
    assert broker.cash_balance == pytest.approx(settings.starting_balance_usdt)


def test_cash_balance_fallback_when_balance_none(monkeypatch, tmp_path):
    """거래소가 USDT 자산 미반환 → starting 유지."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(account_balance=None)

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert broker.cash_balance == pytest.approx(settings.starting_balance_usdt)


def test_cash_balance_fallback_when_balance_zero_or_negative(monkeypatch, tmp_path):
    """거래소가 0 또는 음수 반환 → 비정상으로 보고 starting 유지."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _ReconcileClient(account_balance=0.0)

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    assert broker.cash_balance == pytest.approx(settings.starting_balance_usdt)


def test_cash_balance_not_synced_when_reconcile_disabled(monkeypatch, tmp_path):
    """reconcile OFF → 거래소 호출 자체 X, starting_balance 유지."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "0")
    settings = _settings(tmp_path)
    client = _ReconcileClient(account_balance=7777.0)

    broker = BinanceFuturesVirtualBroker(settings, client=client)

    # 거래소 호출 안 함
    assert not any(c[0] == "account_balance" for c in client.calls)
    assert broker.cash_balance == pytest.approx(settings.starting_balance_usdt)
