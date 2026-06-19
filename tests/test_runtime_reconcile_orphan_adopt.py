"""Gap1 (2026-06-04 codex-safety) — runtime reconcile 의 거래소-only orphan adopt 검증.

원인: 부팅 reconcile(_reconcile_with_exchange)은 거래소→로컬 전체 rebuild 로 orphan(외부진입/
크래시생존/오삭제후재출현)을 흡수하지만, runtime reconcile_runtime 은 로컬 symbol 만 순회 →
거래소엔 nonzero 인데 로컬에 없는 포지션이 PositionMonitor·risk 회계 밖에 영구히 남았다.

해결: reconcile_runtime 이 거래소-only nonzero symbol 을 bare Position(stop_loss=None,
signal_engine="")으로 로컬 편입 → scan-loop IMP-101(position_adopter)이 ATR SL/TP 부여하고,
그 전까지 find_orphan_position_symbols 가 신규진입을 차단한다(이중 안전망).
플래그 CRYPTO_RECONCILE_ADOPT_ORPHANS (default ON).
"""
from __future__ import annotations

import time

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import PositionSide
from engine.execute.execution.binance_virtual import (
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
)
from engine.execute.execution.position_adopter import (
    find_orphan_position_symbols,
    is_entry_block_on_orphan_enabled,
)


class _Client:
    """positionRisk 응답을 런타임에 바꿀 수 있는 가짜 클라이언트."""

    def __init__(self, position_risk=None, raise_position_risk=False):
        self._position_risk = position_risk or []
        self._raise = raise_position_risk
        self.calls = []

    def set_position_risk(self, rows):
        self._position_risk = rows

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        return {"symbol": symbol}

    def change_leverage(self, symbol, leverage):
        return {"symbol": symbol, "leverage": leverage}

    def get_position_risk(self, symbol=None, *, fast=False):
        self.calls.append(("position_risk", symbol, fast))
        if self._raise:
            raise BinanceVirtualError("forced failure")
        return list(self._position_risk)

    def get_account_balance(self, asset="USDT"):
        return None

    def new_order(self, params):
        return {
            "status": "FILLED",
            "clientOrderId": params.get("newClientOrderId"),
            "executedQty": params["quantity"],
            "avgPrice": "65000",
        }


def _settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()


def _broker_with_btc(monkeypatch, tmp_path):
    """BTCUSDT 롱 1개를 보유한 broker (부팅 reconcile 로 복원)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_RECONCILE_ADOPT_ORPHANS", "1")
    settings = _settings(tmp_path)
    client = _Client(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
    ])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    assert "BTCUSDT" in broker.positions
    return broker, client


# ── 핵심: 거래소-only orphan 편입 ────────────────────────────────────────────


def test_adopt_exchange_only_orphan_multisymbol(monkeypatch, tmp_path):
    """로컬 BTC + 거래소 BTC·ETH → ETH 를 bare Position 으로 편입."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "3200", "leverage": "10"},
    ])

    dropped = broker.reconcile_runtime()

    assert dropped == []  # BTC 살아있음, drop 없음
    assert "ETHUSDT" in broker.positions
    eth = broker.positions["ETHUSDT"]
    assert eth.side == PositionSide.LONG
    assert eth.quantity == pytest.approx(2.0)
    assert eth.entry_price == pytest.approx(3200)
    assert eth.leverage == 10
    # metadata-less → IMP-101 이 SL/TP 부여 전까지 orphan
    assert eth.stop_loss is None
    assert eth.signal_engine == ""


def test_adopted_orphan_recognized_by_imp101(monkeypatch, tmp_path):
    """편입된 orphan 은 find_orphan_position_symbols 가 잡아 신규진입 차단 대상이 된다."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        {"symbol": "ETHUSDT", "positionAmt": "-1.5", "entryPrice": "3200", "leverage": "8"},
    ])
    broker.reconcile_runtime()
    orphans = find_orphan_position_symbols(broker._positions)
    assert "ETHUSDT" in orphans
    # 숏 orphan 도 방향 보존
    assert broker.positions["ETHUSDT"].side == PositionSide.SHORT


def test_adopt_disabled_flag_off(monkeypatch, tmp_path):
    """CRYPTO_RECONCILE_ADOPT_ORPHANS=0 → 거래소-only 포지션 미편입(기존 동작)."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    monkeypatch.setenv("CRYPTO_RECONCILE_ADOPT_ORPHANS", "0")
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "3200", "leverage": "10"},
    ])

    dropped = broker.reconcile_runtime()

    assert dropped == []
    assert "ETHUSDT" not in broker.positions  # 미편입


def test_adopt_skips_invalid_entry_price(monkeypatch, tmp_path):
    """거래소 entryPrice<=0 orphan → 편입 skip (init reconcile 과 동일 정책)."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "0", "leverage": "10"},
    ])

    broker.reconcile_runtime()

    assert "ETHUSDT" not in broker.positions


def test_adopt_preserves_existing_local_object(monkeypatch, tmp_path):
    """편입은 기존 로컬 포지션 객체(세션 상태)를 건드리지 않는다."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    btc_id = id(broker._positions["BTCUSDT"])
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "3200", "leverage": "10"},
    ])

    broker.reconcile_runtime()

    assert id(broker._positions["BTCUSDT"]) == btc_id  # 동일 객체 유지


def test_adopt_and_ghost_drop_together(monkeypatch, tmp_path):
    """동일 reconcile 에서 사라진 로컬(ghost drop) + 새 거래소-only(adopt) 동시 처리."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    # BTC 는 거래소에서 사라지고(ghost), ETH 가 새로 등장(orphan)
    client.set_position_risk([
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "3200", "leverage": "10"},
    ])

    dropped = broker.reconcile_runtime()

    assert dropped == ["BTCUSDT"]           # ghost drop
    assert "BTCUSDT" not in broker.positions
    assert "ETHUSDT" in broker.positions    # orphan adopt


# ── empty-local: snapshot/cache 경로로만 편입(새 fetch 트리거 금지) ──────────


def test_adopt_empty_local_via_snapshot(monkeypatch, tmp_path):
    """빈 장부라도 snapshot 인자로 raw 가 주어지면 orphan 편입(REST 미호출)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_RECONCILE_ADOPT_ORPHANS", "1")
    settings = _settings(tmp_path)
    client = _Client(position_risk=[])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    assert broker.positions == {}
    client.calls.clear()

    snap = {
        "raw": [{"symbol": "ETHUSDT", "positionAmt": "2.0",
                 "entryPrice": "3200", "leverage": "10"}],
        "fetch_started_mono": time.monotonic(),
        "fetched_at_mono": time.monotonic(),
        "error": None,
    }
    dropped = broker.reconcile_runtime(snapshot=snap)

    assert dropped == []
    assert "ETHUSDT" in broker.positions
    assert client.calls == []  # snapshot 사용 → REST 미호출


def test_empty_local_no_new_fetch_preserved(monkeypatch, tmp_path):
    """빈 장부 + snapshot 없음 + allow_fetch=True → 기존 계약 유지(REST 0회)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_RECONCILE_ADOPT_ORPHANS", "1")
    settings = _settings(tmp_path)
    client = _Client(position_risk=[
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "3200", "leverage": "10"},
    ])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    # 부팅 reconcile 이 ETH 를 이미 로컬에 넣었으므로 비우고 cache 도 비운다
    broker._positions.clear()
    broker._reconcile_snapshot = None
    client.calls.clear()

    dropped = broker.reconcile_runtime()  # allow_fetch=True, snapshot None

    assert dropped == []
    assert client.calls == []  # adopt-ON 이어도 빈 장부에서 새 fetch 금지


# ── WS-path orphan entry-block (codex S1: scan path 와 동일 불변식을 WS 경로에도) ──


def test_ws_orphan_entry_block_flag_default_on(monkeypatch):
    """CRYPTO_WS_ORPHAN_ENTRY_BLOCK default ON, OFF 토글 동작."""
    monkeypatch.delenv("CRYPTO_WS_ORPHAN_ENTRY_BLOCK", raising=False)
    assert is_entry_block_on_orphan_enabled() is True
    monkeypatch.setenv("CRYPTO_WS_ORPHAN_ENTRY_BLOCK", "0")
    assert is_entry_block_on_orphan_enabled() is False
    monkeypatch.setenv("CRYPTO_WS_ORPHAN_ENTRY_BLOCK", "1")
    assert is_entry_block_on_orphan_enabled() is True


def test_ws_entry_block_contract_detects_adopted_orphan(monkeypatch, tmp_path):
    """WS 가드가 쓰는 find_orphan_position_symbols 가 runtime-편입 orphan 을 잡는다 →
    WS 신규 진입이 차단됨을 보장(엔드투엔드 계약)."""
    broker, client = _broker_with_btc(monkeypatch, tmp_path)
    # BTC 는 관리 metadata 부여(정상), ETH 는 거래소-only orphan 으로 등장
    broker._positions["BTCUSDT"].stop_loss = 64000.0
    broker._positions["BTCUSDT"].signal_engine = "trend_pullback"
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        {"symbol": "ETHUSDT", "positionAmt": "2.0", "entryPrice": "3200", "leverage": "10"},
    ])
    broker.reconcile_runtime()

    orphans = find_orphan_position_symbols(broker._positions)
    # 관리되는 BTC 는 제외, 편입된 ETH 만 orphan → WS 가드가 이때 신규 진입 차단
    assert orphans == ["ETHUSDT"]
    assert is_entry_block_on_orphan_enabled() is True


def test_adopt_empty_local_stale_snapshot_skips(monkeypatch, tmp_path):
    """빈 장부 + stale snapshot(fetch_started<last_mutation) → 편입 보류."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_RECONCILE_ADOPT_ORPHANS", "1")
    settings = _settings(tmp_path)
    client = _Client(position_risk=[])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    broker._positions.clear()
    broker._last_position_mutation_mono = time.monotonic()  # 방금 mutation 있었다고 가정
    stale = {
        "raw": [{"symbol": "ETHUSDT", "positionAmt": "2.0",
                 "entryPrice": "3200", "leverage": "10"}],
        "fetch_started_mono": broker._last_position_mutation_mono - 1.0,  # 과거(stale)
        "fetched_at_mono": time.monotonic(),
        "error": None,
    }
    dropped = broker.reconcile_runtime(snapshot=stale)

    assert dropped == []
    assert "ETHUSDT" not in broker.positions  # stale → 편입 안 함
