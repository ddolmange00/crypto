"""Gap2 (2026-06-04 codex-safety) — 런타임 cash(_cash_balance) resync 검증.

원인: boot reconcile 은 init 1회뿐 → runtime 에는 _cash_balance 가 local delta(realized_pnl
- fee)로만 누적. funding fee 미반영·외부/native 청산 PnL 미기입·fee 라운딩으로 거래소 USDT
walletBalance 와 드리프트 → 이 equity 가 risk sizing/live_drawdown 에 쓰여 왜곡.

해결: resync_cash_balance_with_exchange() — 주기적으로 거래소 walletBalance 를 SSOT 로 덮어써
드리프트 제거. double-count race 가드: in-flight 주문(>0) 또는 fetch 이후 local mutation 이
있으면 write 보류. 플래그 CRYPTO_CASH_RESYNC_ENABLED (default ON).
"""
from __future__ import annotations

import time

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.binance_virtual import (
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
)


class _Client:
    """get_account_balance 응답을 제어할 수 있는 가짜 클라이언트."""

    def __init__(self, account_balance=5000.0, raise_balance=False):
        self._balance = account_balance
        self._raise = raise_balance
        self.balance_calls = 0

    def set_balance(self, value):
        self._balance = value

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        return {"symbol": symbol}

    def change_leverage(self, symbol, leverage):
        return {"symbol": symbol, "leverage": leverage}

    def get_position_risk(self, symbol=None, *, fast=False):
        return []

    def get_account_balance(self, asset="USDT"):
        self.balance_calls += 1
        if self._raise:
            raise BinanceVirtualError("forced balance failure")
        return self._balance


def _settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()


def _broker(monkeypatch, tmp_path, account_balance=5000.0, raise_balance=False):
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CASH_RESYNC_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _Client(account_balance=account_balance, raise_balance=raise_balance)
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    return broker, client


def test_resync_writes_wallet_when_clean(monkeypatch, tmp_path):
    """in-flight 없음 + 최근 mutation 없음 → 거래소 walletBalance 로 덮어쓴다."""
    broker, client = _broker(monkeypatch, tmp_path, account_balance=5000.0)
    # 로컬이 드리프트했다고 가정 (funding 등으로 4800 로 줄어듦)
    broker._cash_balance = 4800.0
    client.set_balance(4950.0)  # 거래소 SSOT

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)

    assert ok is True
    assert broker.cash_balance == pytest.approx(4950.0)


def test_resync_skips_when_inflight(monkeypatch, tmp_path):
    """체결-적용 창(in-flight 주문>0)에서는 write 보류 → double-count 차단."""
    broker, client = _broker(monkeypatch, tmp_path)
    broker._cash_balance = 4800.0
    client.set_balance(4950.0)
    broker._inflight_order_count = 1  # 주문 체결-적용 진행 중

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)

    assert ok is False
    assert broker.cash_balance == pytest.approx(4800.0)  # 변경 없음


def test_resync_skips_when_mutation_raced(monkeypatch, tmp_path):
    """fetch 이후 local mutation(last_mutation>=fetch_start)이면 보류."""
    broker, client = _broker(monkeypatch, tmp_path)
    broker._cash_balance = 4800.0
    client.set_balance(4950.0)
    # fetch_start 보다 미래 시각으로 mutation 마킹 → 항상 race 로 판정
    broker._last_position_mutation_mono = time.monotonic() + 100.0

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)

    assert ok is False
    assert broker.cash_balance == pytest.approx(4800.0)


def test_resync_throttle(monkeypatch, tmp_path):
    """min_interval_sec 내 재호출은 throttle → REST 미호출, 값 불변."""
    broker, client = _broker(monkeypatch, tmp_path)
    broker._cash_balance = 4800.0
    client.set_balance(4950.0)

    ok1 = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)
    assert ok1 is True
    assert broker.cash_balance == pytest.approx(4950.0)
    calls_after_first = client.balance_calls

    client.set_balance(4900.0)  # 거래소 값 또 바뀜
    ok2 = broker.resync_cash_balance_with_exchange(min_interval_sec=10_000.0)
    assert ok2 is False
    assert client.balance_calls == calls_after_first  # REST 미호출(throttle)
    assert broker.cash_balance == pytest.approx(4950.0)  # 직전 값 유지


def test_resync_flag_off(monkeypatch, tmp_path):
    """CRYPTO_CASH_RESYNC_ENABLED=0 → resync 미수행."""
    broker, client = _broker(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_CASH_RESYNC_ENABLED", "0")
    broker._cash_balance = 4800.0
    client.set_balance(4950.0)
    calls_before = client.balance_calls  # 부팅 reconcile 의 1회 호출은 제외

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)

    assert ok is False
    assert broker.cash_balance == pytest.approx(4800.0)
    assert client.balance_calls == calls_before  # resync 가 거래소 호출 추가 안 함


@pytest.mark.parametrize("bad", [None, 0.0, -10.0])
def test_resync_abnormal_wallet_keeps_local(monkeypatch, tmp_path, bad):
    """wallet None/0/음수(비정상) → 덮어쓰지 않고 로컬 유지(보수적, ERROR 로깅)."""
    broker, client = _broker(monkeypatch, tmp_path)
    broker._cash_balance = 4800.0
    client.set_balance(bad)

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)

    assert ok is False
    assert broker.cash_balance == pytest.approx(4800.0)


def test_resync_fetch_failure_keeps_local(monkeypatch, tmp_path):
    """거래소 fetch 예외 → 로컬 유지(봇 무중단)."""
    broker, client = _broker(monkeypatch, tmp_path, raise_balance=True)
    broker._cash_balance = 4800.0

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)

    assert ok is False
    assert broker.cash_balance == pytest.approx(4800.0)


def test_resync_then_apply_no_double_count(monkeypatch, tmp_path):
    """resync(overwrite) 후 정상 _apply(add) 가 더해져도 이중계상 없음.

    resync 는 _cash_balance 를 wallet 으로 '대체'하고, 이후 fill 의 delta 는 그 위에 '가산'
    된다 → 최종 = wallet + delta (정확). (resync 가 add 가 아니라 overwrite 임을 보장.)
    """
    broker, client = _broker(monkeypatch, tmp_path)
    broker._cash_balance = 4800.0
    client.set_balance(5000.0)

    ok = broker.resync_cash_balance_with_exchange(min_interval_sec=0.0)
    assert ok is True
    assert broker.cash_balance == pytest.approx(5000.0)

    # 이후 청산 fee 5 USDT 가 빠지는 _apply (overwrite 가 아니라 누적이어야 정상)
    before = broker.cash_balance
    with broker._position_guard():
        broker._cash_balance -= 5.0  # _apply 의 fee 차감을 모사
    assert broker.cash_balance == pytest.approx(before - 5.0)
