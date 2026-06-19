"""런타임 포지션 정합 — reduce-only 청산 재발사 무한루프 차단 검증.

원인: 거래소 reconcile 은 부팅 시 1회뿐. 진입 후 거래소-네이티브 stop/외부
청산으로 포지션이 사라져도 로컬 _positions 는 stale → PositionMonitor 가 매 틱
market reduce_only 청산을 재발사 → 거래소 'ReduceOnly Order is rejected' 폭주
(실제 로그: 8개 유령 포지션이 4,944건 거부, ETH 단일 포지션 1,990회 재발사).

해결: BinanceFuturesVirtualBroker.reconcile_runtime() — 거래소 SSOT 에 없는
로컬 포지션만 제거(살아있는 포지션의 in-memory 상태는 보존).
"""
from __future__ import annotations

import io
import time
from urllib.error import HTTPError

import pytest

from config.settings import BINANCE_VIRTUAL_BASE_URL, BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.binance_virtual import (
    BinanceFuturesClient,
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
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
        self.calls.append(("position_risk", symbol))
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


def _broker_with_long(monkeypatch, tmp_path, qty="0.1"):
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _Client(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": qty, "entryPrice": "65000", "leverage": "5"},
    ])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    assert "BTCUSDT" in broker.positions  # 부팅 reconcile 로 복원됨
    return broker, client


def test_runtime_reconcile_drops_ghost_absent_on_exchange(monkeypatch, tmp_path):
    """거래소에서 포지션이 사라지면(외부/네이티브 청산) 로컬에서도 제거."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    # 거래소-네이티브 stop 체결 등으로 포지션 소멸 시뮬레이션
    client.set_position_risk([])

    dropped = broker.reconcile_runtime()

    assert dropped == ["BTCUSDT"]
    assert broker.positions == {}


def test_runtime_reconcile_keeps_live_position(monkeypatch, tmp_path):
    """거래소에 살아있으면 제거하지 않고 in-memory 상태 보존."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    pos_before = broker.positions["BTCUSDT"]
    pos_before_id = id(broker._positions["BTCUSDT"])

    dropped = broker.reconcile_runtime()

    assert dropped == []
    assert "BTCUSDT" in broker.positions
    # 동일 객체 유지 = 세션 상태(tp1_hit/ratcheted SL) 보존
    assert id(broker._positions["BTCUSDT"]) == pos_before_id
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(pos_before.quantity)


def test_runtime_reconcile_syncs_partial_fill_quantity(monkeypatch, tmp_path):
    """거래소 수량이 로컬보다 작으면(부분 청산) 로컬을 낮춰 'qty exceeds' 거부 예방."""
    broker, client = _broker_with_long(monkeypatch, tmp_path, qty="0.1")
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.04", "entryPrice": "65000", "leverage": "5"},
    ])

    dropped = broker.reconcile_runtime()

    assert dropped == []
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.04)


def test_runtime_reconcile_keeps_state_on_fetch_failure(monkeypatch, tmp_path):
    """positionRisk fetch 실패 시 로컬 포지션 보존 (silent wipe 금지)."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client._raise = True

    dropped = broker.reconcile_runtime()

    assert dropped == []
    assert "BTCUSDT" in broker.positions


def test_runtime_reconcile_noop_when_no_local_positions(monkeypatch, tmp_path):
    """로컬 포지션 없으면 API 호출 없이 즉시 반환."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    settings = _settings(tmp_path)
    client = _Client(position_risk=[])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    client.calls.clear()

    dropped = broker.reconcile_runtime()

    assert dropped == []
    assert client.calls == []  # 빈 장부면 positionRisk 조회 skip


# ── S1-4: background reconciler (fast fetch + snapshot cache + freshness guard) ──

def test_s1_4_refresh_snapshot_success(monkeypatch, tmp_path):
    """refresh_reconcile_snapshot: 성공 시 cache 에 raw 저장(error None) + True."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    ok = broker.refresh_reconcile_snapshot()
    assert ok is True
    snap = broker._reconcile_snapshot
    assert snap is not None and snap["error"] is None
    assert snap["raw"] and snap["raw"][0]["symbol"] == "BTCUSDT"
    assert snap["fetch_started_mono"] > 0


def test_s1_4_refresh_snapshot_failure_stores_error(monkeypatch, tmp_path):
    """fast fetch 실패(429/network) 시 error snapshot 저장 + False (raw=None)."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client._raise = True
    ok = broker.refresh_reconcile_snapshot()
    assert ok is False
    assert broker._reconcile_snapshot["raw"] is None
    assert broker._reconcile_snapshot["error"]


def test_s1_4_reconcile_with_snapshot_no_rest(monkeypatch, tmp_path):
    """snapshot 인자 주면 REST(client.get_position_risk) 안 타고 그 raw 로 apply."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client.calls.clear()
    snap = {
        "raw": [],  # 거래소 flat → ghost drop 되어야(REST 호출 없이)
        "fetch_started_mono": time.monotonic(),
        "fetched_at_mono": time.monotonic(),
        "error": None,
    }
    dropped = broker.reconcile_runtime(snapshot=snap)
    assert dropped == ["BTCUSDT"]
    assert broker.positions == {}
    assert client.calls == []  # REST 미호출


def test_s1_4_allow_fetch_false_cache_miss_noop(monkeypatch, tmp_path):
    """allow_fetch=False + cache 없음 → no-op([]), REST 미호출, 포지션 보존."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client.calls.clear()
    broker._reconcile_snapshot = None
    dropped = broker.reconcile_runtime(allow_fetch=False)
    assert dropped == []
    assert "BTCUSDT" in broker.positions
    assert client.calls == []  # hot path REST 미호출(60s sleep 회피)


def test_s1_4_freshness_guard_blocks_stale_snapshot(monkeypatch, tmp_path):
    """snapshot fetch 가 마지막 mutation 보다 과거면 stale → destructive(ghost drop) 보류."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    broker._last_position_mutation_mono = time.monotonic()  # 방금 진입/추매했다고 가정
    stale_snap = {
        "raw": [],  # flat — guard 없으면 ghost drop 될 것
        "fetch_started_mono": broker._last_position_mutation_mono - 1.0,  # mutation 이전(stale)
        "fetched_at_mono": time.monotonic(),
        "error": None,
    }
    dropped = broker.reconcile_runtime(snapshot=stale_snap)
    assert dropped == []  # stale → drop 보류
    assert "BTCUSDT" in broker.positions  # 추매 직후 오삭제 방지


def test_s1_4_reconcile_no_args_backward_compat(monkeypatch, tmp_path):
    """무인자 reconcile_runtime() = 기존 동작(직접 fetch + apply) 하위호환."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client.set_position_risk([])  # 거래소 flat
    client.calls.clear()
    dropped = broker.reconcile_runtime()  # allow_fetch=True default
    assert dropped == ["BTCUSDT"]  # 직접 fetch 해서 ghost drop
    assert client.calls  # REST 호출됨


def test_s1_4_request_429_fast_fail_fast_no_sleep(monkeypatch):
    """get_position_risk(fast=True): 429 시 60s sleep 없이 즉시 raise (background 격리)."""
    def _raise_429(request, timeout):
        raise HTTPError("http://x", 429, "rate limit", {}, io.BytesIO(b'{"code":-1003}'))

    client = BinanceFuturesClient(
        api_key="k", api_secret="s",
        base_url=BINANCE_VIRTUAL_BASE_URL, transport=_raise_429,
    )
    slept: list = []
    monkeypatch.setattr("engine.execute.execution.binance_virtual.time.sleep", lambda s: slept.append(s))
    with pytest.raises(BinanceVirtualError):
        client.get_position_risk(fast=True)
    assert slept == []  # fail-fast — 60s 블로킹 없음(monitor hot path 무차단)


def test_s1_4_request_429_default_sleeps_60(monkeypatch):
    """fast=False(기존): 429 시 60s sleep 후 1회 재시도 — 회귀(주문 경로 정책 보존)."""
    def _raise_429(request, timeout):
        raise HTTPError("http://x", 429, "rate limit", {}, io.BytesIO(b'{}'))

    client = BinanceFuturesClient(
        api_key="k", api_secret="s",
        base_url=BINANCE_VIRTUAL_BASE_URL, transport=_raise_429,
    )
    slept: list = []
    monkeypatch.setattr("engine.execute.execution.binance_virtual.time.sleep", lambda s: slept.append(s))
    with pytest.raises(BinanceVirtualError):
        client.get_position_risk()  # fast=False → 60s sleep 후 재시도
    assert 60 in slept


def test_s1_4_user_stream_snapshot_to_reconcile(monkeypatch, tmp_path):
    """C-3: user stream snapshot → _reconcile_snapshot(positionRisk raw, leverage local 보충).
    그 snapshot 으로 reconcile(allow_fetch=False) 시 qty 일치 → live 유지(REST 미호출)."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)  # BTCUSDT local(lev 5)
    client.calls.clear()
    broker.update_reconcile_snapshot_from_user_stream(
        {"BTCUSDT": {"qty": 0.1, "side": "LONG", "entry": 65000.0}},
    )
    snap = broker._reconcile_snapshot
    assert snap["raw"][0]["symbol"] == "BTCUSDT"
    assert float(snap["raw"][0]["positionAmt"]) == 0.1  # LONG → +
    # ACCOUNT_UPDATE 에 leverage 없음 → local 보충(drift sync no-op)
    assert int(float(snap["raw"][0]["leverage"])) == broker._positions["BTCUSDT"].leverage
    dropped = broker.reconcile_runtime(allow_fetch=False)
    assert dropped == []  # qty 일치 → live 유지
    assert "BTCUSDT" in broker.positions
    assert client.calls == []  # REST 미호출(user stream snapshot 사용)


def test_s1_4_user_stream_empty_drops_ghost(monkeypatch, tmp_path):
    """user stream snapshot 이 비면(전 포지션 청산) → reconcile(allow_fetch=False) ghost drop."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    broker.update_reconcile_snapshot_from_user_stream({})  # 거래소 flat
    dropped = broker.reconcile_runtime(allow_fetch=False)
    assert dropped == ["BTCUSDT"]
    assert broker.positions == {}


def test_s1_4_stale_snapshot_ttl_blocks_destructive(monkeypatch, tmp_path):
    """codex S1: 오래된 _reconcile_snapshot(TTL 초과)으로 destructive(ghost drop) 금지.
    user stream stale/끊김 + REST 백스톱 지연 상황 — local 보존(background 갱신까지 보류)."""
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    broker._reconcile_snapshot = {
        "raw": [],  # flat — TTL 없으면 ghost drop 될 것
        "fetch_started_mono": time.monotonic() - 200.0,
        "fetched_at_mono": time.monotonic() - 200.0,  # 200초 전 → TTL(60s) 초과
        "error": None,
    }
    dropped = broker.reconcile_runtime(allow_fetch=False, max_snapshot_age_sec=60.0)
    assert dropped == []                       # TTL 초과 → no-op
    assert "BTCUSDT" in broker.positions       # 보존(stale 오삭제 차단)


# ─── IMP(2026-06-01 S1) — fresh-position ghost-drop grace ──────────────────

def test_fresh_position_not_dropped_within_grace(monkeypatch, tmp_path):
    """방금 연 포지션은 거래소 propagation lag 동안(grace 내) 유령드롭 보류 →
    중복 재진입(라이브 실증 BNBUSDT 2배) 방지."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_DROP_GRACE_SEC", "180")
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    broker.positions["BTCUSDT"].opened_at = broker._clock()  # 방금 진입
    client.set_position_risk([])  # 거래소 아직 미반영(lag)
    dropped = broker.reconcile_runtime()
    assert "BTCUSDT" not in dropped
    assert "BTCUSDT" in broker.positions  # 보존됨


def test_old_position_dropped_after_grace(monkeypatch, tmp_path):
    """grace 경과 후에도 거래소에 없으면 정상 유령드롭(진짜 외부/네이티브 청산)."""
    from datetime import timedelta
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_DROP_GRACE_SEC", "180")
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    broker.positions["BTCUSDT"].opened_at = broker._clock() - timedelta(seconds=300)
    client.set_position_risk([])
    dropped = broker.reconcile_runtime()
    assert "BTCUSDT" in dropped
    assert "BTCUSDT" not in broker.positions


def test_grace_zero_legacy_immediate_drop(monkeypatch, tmp_path):
    """grace=0 → legacy(즉시 드롭). 방금 연 포지션도 드롭."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_DROP_GRACE_SEC", "0")
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    broker.positions["BTCUSDT"].opened_at = broker._clock()
    client.set_position_risk([])
    dropped = broker.reconcile_runtime()
    assert "BTCUSDT" in dropped


# ─── IMP(2026-06-01 S1) — exchange qty > local adopt (orphan heal) ─────────

def test_exchange_qty_gt_local_adopts(monkeypatch, tmp_path):
    """거래소 qty > 로컬(ghost-race 중복진입 잔재) → adopt 로 흡수 → full-close 전량 flatten."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_ADOPT_EXCHANGE_QTY", "1")
    broker, client = _broker_with_long(monkeypatch, tmp_path)  # local BTCUSDT qty 0.1
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.2", "entryPrice": "65000", "leverage": "5"},
    ])  # 거래소엔 2배
    broker.reconcile_runtime()
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.2)  # adopt


def test_exchange_qty_gt_local_no_adopt_when_off(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_ADOPT_EXCHANGE_QTY", "0")
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.2", "entryPrice": "65000", "leverage": "5"},
    ])
    broker.reconcile_runtime()
    assert broker.positions["BTCUSDT"].quantity == pytest.approx(0.1)  # 미adopt(경고만)


# ── IMP-292: side / entry_price / leverage drift sync ──────────────────────

from engine.execute.execution.base import PositionSide


def test_imp292_side_mismatch_rebuilds_from_exchange(monkeypatch, tmp_path):
    """로컬 LONG vs 거래소 SHORT → 거래소 기준 rebuild (wrong-side 관리 차단)."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "1")
    broker, client = _broker_with_long(monkeypatch, tmp_path)  # local LONG 0.1 @65000
    # 세션 상태 오염시켜 rebuild 시 reset 되는지 확인
    broker._positions["BTCUSDT"].tp1_hit = True
    broker._positions["BTCUSDT"].stop_loss = 64000.0
    old_id = id(broker._positions["BTCUSDT"])
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "-0.3", "entryPrice": "64000", "leverage": "7"},
    ])  # 거래소는 SHORT
    broker.reconcile_runtime()
    p = broker.positions["BTCUSDT"]
    assert p.side == PositionSide.SHORT
    assert p.quantity == pytest.approx(0.3)
    assert p.entry_price == pytest.approx(64000)
    assert p.leverage == 7
    assert p.tp1_hit is False          # 세션상태 reset
    assert p.stop_loss is None
    assert id(broker._positions["BTCUSDT"]) != old_id  # 새 객체


def test_imp292_side_mismatch_invalid_entry_keeps_local(monkeypatch, tmp_path):
    """side drift 이나 거래소 entryPrice<=0 → rebuild 보류, 로컬 유지."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "1")
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "-0.3", "entryPrice": "0", "leverage": "7"},
    ])
    broker.reconcile_runtime()
    p = broker.positions["BTCUSDT"]
    # Codex S1 fix: rebuild 불가 시 wrong-side local 을 전혀 손대지 않고 skip
    assert p.side == PositionSide.LONG          # 유지
    assert p.quantity == pytest.approx(0.1)     # qty sync 안 됨
    assert p.entry_price == pytest.approx(65000)
    assert p.leverage == 5                       # leverage sync 안 됨


def test_imp292_entry_price_drift_synced(monkeypatch, tmp_path):
    """same-side entry drift > 1bps → 거래소 avg entry 로 sync."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "1")
    broker, client = _broker_with_long(monkeypatch, tmp_path)  # entry 65000
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65500", "leverage": "5"},
    ])  # 0.77% drift
    broker.reconcile_runtime()
    assert broker.positions["BTCUSDT"].entry_price == pytest.approx(65500)


def test_imp292_entry_price_micro_drift_ignored(monkeypatch, tmp_path):
    """1bps 미만 rounding drift 는 무시(churn 방지)."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "1")
    broker, client = _broker_with_long(monkeypatch, tmp_path)  # entry 65000
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000.3", "leverage": "5"},
    ])  # 0.0005% < 1bps
    broker.reconcile_runtime()
    assert broker.positions["BTCUSDT"].entry_price == pytest.approx(65000)


def test_imp292_leverage_drift_synced(monkeypatch, tmp_path):
    """same-side leverage drift → 거래소 leverage 로 sync."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "1")
    broker, client = _broker_with_long(monkeypatch, tmp_path)  # lev 5
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "10"},
    ])
    broker.reconcile_runtime()
    assert broker.positions["BTCUSDT"].leverage == 10


def test_imp292_sync_drift_disabled_legacy(monkeypatch, tmp_path):
    """플래그 OFF → side/entry/leverage drift 모두 무시(legacy qty-only)."""
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "0")
    broker, client = _broker_with_long(monkeypatch, tmp_path)
    client.set_position_risk([
        {"symbol": "BTCUSDT", "positionAmt": "-0.3", "entryPrice": "64000", "leverage": "10"},
    ])
    broker.reconcile_runtime()
    p = broker.positions["BTCUSDT"]
    assert p.side == PositionSide.LONG      # 미변경
    assert p.entry_price == pytest.approx(65000)
    assert p.leverage == 5


# ── IMP-346 (Codex S2 test gap): ghost-drop → 거래소 algo 보호주문 정리 ──

class _CancelTrackingClient(_Client):
    """ghost-drop 시 호출되는 cancel 경로(일반 + algo)를 기록하는 가짜 클라이언트."""

    def __init__(self, *args, open_algos=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._open_algos = open_algos or []
        self.cancel_all_orders_calls = []
        self.list_open_algo_calls = []
        self.cancel_algo_calls = []

    def cancel_all_orders(self, symbol):
        self.cancel_all_orders_calls.append(symbol)
        return {}

    def list_open_algo_orders(self, symbol=None):
        self.list_open_algo_calls.append(symbol)
        return list(self._open_algos)

    def cancel_algo_order(self, *, algo_id=None, client_algo_id=None):
        self.cancel_algo_calls.append((algo_id, client_algo_id))
        return {}


def test_imp346_ghost_drop_cancels_native_protection(monkeypatch, tmp_path):
    """native disaster ON + algo flag ON 에서 ghost-drop 시, 사라진 심볼의 거래소
    잔존 algo 보호주문(positionRisk reconcile 에 안 잡힘)을 cancel_protective_orders
    경로로 정리한다(Codex S1 → 구현, S2 테스트 갭 해소)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "1")
    # algo flag 는 default ON (CRYPTO_BINANCE_ALGO_ORDER_ENABLED 미설정)
    settings = _settings(tmp_path)
    client = _CancelTrackingClient(
        position_risk=[
            {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
        ],
        open_algos=[{"algoId": 77, "clientAlgoId": "sl-ghost", "symbol": "BTCUSDT"}],
    )
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    assert "BTCUSDT" in broker.positions
    # 거래소-네이티브/외부 청산으로 포지션 소멸 → ghost-drop 유발.
    client.set_position_risk([])
    dropped = broker.reconcile_runtime()
    assert dropped == ["BTCUSDT"]
    # ghost-drop 후 거래소 보호주문 정리 호출됨(일반 + algo 둘 다).
    assert "BTCUSDT" in client.cancel_all_orders_calls
    assert "BTCUSDT" in client.list_open_algo_calls
    assert (77, "sl-ghost") in client.cancel_algo_calls


def test_imp346_ghost_drop_no_cancel_when_native_off(monkeypatch, tmp_path):
    """native/disaster 보호 OFF → ghost-drop 시 거래소 cancel 호출 안 함(불필요 API 회피)."""
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    settings = _settings(tmp_path)
    client = _CancelTrackingClient(position_risk=[
        {"symbol": "BTCUSDT", "positionAmt": "0.1", "entryPrice": "65000", "leverage": "5"},
    ])
    broker = BinanceFuturesVirtualBroker(settings, client=client)
    client.set_position_risk([])
    dropped = broker.reconcile_runtime()
    assert dropped == ["BTCUSDT"]
    assert client.cancel_all_orders_calls == []
    assert client.cancel_algo_calls == []
