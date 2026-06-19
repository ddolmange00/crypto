"""codex S2 (2026-06-03): binance_virtual _positions RLock race guard 검증.

scan(_apply_local_position_update) ↔ monitor(reconcile_runtime) 가 별도 스레드에서
broker._positions dict / Position 필드를 lock 없이 동시 수정하던 read-modify-write race
(add-on qty/entry 갱신 ↔ reconcile qty 축소)를 RLock 으로 직렬화한 변경의 회귀/효과 검증.

검증축:
  A. flag ON  → _position_guard() == RLock (재진입 가능)
  B. flag OFF → _position_guard() == no-op nullcontext (기존 동작 그대로, 롤백)
  C. ON/OFF 동작 동치 — entry/add-on/partial-reduce/reconcile-qty-sync 결과 동일(회귀 0)
  D. reconcile ghost drop 은 ON/OFF 양쪽에서 동일 작동
  E. _apply / _save / reconcile 동시 실행(3 thread) 시 'dict changed size' 등 크래시 없음

⚠️ lock 범위는 '_positions dict 구조 + Position 필드 조작'만 — REST/디스크 I/O 는 lock 밖
(monitor SL 집행이 네트워크 대기에 묶이는 S1 역효과 방지). testnet/binance_virtual 전용.
"""
from __future__ import annotations

import threading
import time

import pytest

from config.settings import BINANCE_VIRTUAL_MODE, Settings
from engine.execute.execution.base import OrderRequest, OrderSide, PositionSide, Position
from engine.execute.execution import binance_virtual as bv
from engine.execute.execution.binance_virtual import (
    BinanceFuturesVirtualBroker,
    BinanceVirtualError,
)


class _FakeClient:
    """진입/청산 new_order + 부팅 reconcile 용 가짜 클라이언트 (REST 없음)."""

    def __init__(self):
        self.calls = []
        self.avg_price = "65000"  # new_order 응답 avgPrice (테스트가 주문 직전 변경)

    def change_margin_type(self, symbol, margin_type="ISOLATED"):
        return {"symbol": symbol, "marginType": margin_type}

    def change_leverage(self, symbol, leverage):
        return {"symbol": symbol, "leverage": leverage}

    def get_position_risk(self, symbol=None, *, fast=False):
        return []  # 부팅 reconcile → 빈 포지션

    def get_account_balance(self, asset="USDT"):
        return None  # starting_balance 유지

    def new_order(self, params):
        self.calls.append(dict(params))
        return {
            "status": "FILLED",
            "clientOrderId": params.get("newClientOrderId"),
            "executedQty": params["quantity"],
            "avgPrice": self.avg_price,
        }


def _settings(tmp_path):
    return Settings(
        mode=BINANCE_VIRTUAL_MODE,
        binance_virtual_order_log=tmp_path / "orders.jsonl",
        binance_virtual_positions_path=tmp_path / "positions.json",
    ).validate()


_NO_FILTERS = {"step_size": 0.0, "min_qty": 0.0, "tick_size": 0.0, "min_notional": 0.0}


def _make_broker(monkeypatch, tmp_path, lock="1", client=None):
    # lock flag 는 __init__ 에서 1회 읽히므로 생성 전에 설정해야 한다.
    monkeypatch.setenv("CRYPTO_POSITIONS_LOCK_ENABLED", lock)
    monkeypatch.setenv("CRYPTO_POSITION_RECONCILE_ENABLED", "1")
    # native protective order(REST) 비활성 — 주문 카운트 결정적 유지.
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_PROTECTION_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED", "0")
    client = client or _FakeClient()
    broker = BinanceFuturesVirtualBroker(_settings(tmp_path), client=client)
    # 거래소 필터 조회(network) 차단 — 정규화 없이 결정적.
    monkeypatch.setattr(broker, "_get_symbol_filter_values", lambda symbol: dict(_NO_FILTERS))
    return broker, client


# ─────────────────────────────────────────────────────────────────────────────
# A. flag ON → RLock (재진입)
# ─────────────────────────────────────────────────────────────────────────────
def test_position_guard_uses_rlock_when_enabled(monkeypatch, tmp_path):
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1")
    assert broker._positions_lock_enabled is True
    guard = broker._position_guard()
    assert guard is broker._positions_lock
    # RLock = 같은 스레드 재진입 안전 (중첩 with + 추가 acquire 비블로킹 성공)
    with guard:
        with broker._position_guard():
            acquired = broker._positions_lock.acquire(blocking=False)
            assert acquired is True
            broker._positions_lock.release()


# ─────────────────────────────────────────────────────────────────────────────
# B. flag OFF → no-op nullcontext (롤백 경로 = 기존 동작)
# ─────────────────────────────────────────────────────────────────────────────
def test_position_guard_is_noop_when_disabled(monkeypatch, tmp_path):
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="0")
    assert broker._positions_lock_enabled is False
    guard = broker._position_guard()
    assert guard is bv._NULL_POSITION_GUARD
    # no-op: 진입/탈출 부작용 없음 + 재사용(중첩) 가능
    with guard:
        with broker._position_guard():
            pass


@pytest.mark.parametrize("flag,expected", [
    ("0", False), ("false", False), ("off", False), ("no", False),
    ("1", True), ("true", True), ("anything", True),
])
def test_positions_lock_enabled_env_parsing(monkeypatch, flag, expected):
    monkeypatch.setenv("CRYPTO_POSITIONS_LOCK_ENABLED", flag)
    assert bv._positions_lock_enabled() is expected


def test_positions_lock_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_POSITIONS_LOCK_ENABLED", raising=False)
    assert bv._positions_lock_enabled() is True  # 정합성 fix → default ON


# ─────────────────────────────────────────────────────────────────────────────
# C. ON/OFF 동작 동치 — lock 은 동작을 바꾸지 않는다 (회귀 0)
# ─────────────────────────────────────────────────────────────────────────────
def _run_sequence(broker, client):
    """entry → add-on → partial reduce → reconcile qty-sync. 결정적 시퀀스."""
    client.avg_price = "65000"
    broker.submit_order(
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.10, leverage=1),
        market_price=65000,
    )
    client.avg_price = "67000"
    broker.submit_order(  # add-on → avg entry 66000, qty 0.20
        OrderRequest(symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.10, leverage=1),
        market_price=67000,
    )
    broker.submit_order(  # partial reduce → qty 0.15
        OrderRequest(symbol="BTCUSDT", side=OrderSide.SELL, quantity=0.05,
                     leverage=1, reduce_only=True),
        market_price=70000,
    )
    # reconcile: 거래소 qty 0.10 < 로컬 0.15 → drift sync 로 0.10 으로 축소.
    # fetch_started_mono 를 submit 이후 시각으로 주어 freshness guard 통과(stale 아님).
    fs = time.monotonic()
    broker.reconcile_runtime(snapshot={
        "raw": [{"symbol": "BTCUSDT", "positionAmt": "0.10",
                 "entryPrice": "66000", "leverage": "1"}],
        "fetch_started_mono": fs,
    })


def _snapshot_state(broker):
    p = broker.positions["BTCUSDT"]
    return (
        round(p.quantity, 10),
        round(p.entry_price, 6),
        p.side,
        p.leverage,
        round(broker.cash_balance, 8),
        len(broker.orders),
    )


def test_lock_on_off_functional_equivalence(monkeypatch, tmp_path):
    broker_on, client_on = _make_broker(monkeypatch, tmp_path / "on", lock="1")
    broker_off, client_off = _make_broker(monkeypatch, tmp_path / "off", lock="0")

    _run_sequence(broker_on, client_on)
    _run_sequence(broker_off, client_off)

    state_on = _snapshot_state(broker_on)
    state_off = _snapshot_state(broker_off)
    assert state_on == state_off, (state_on, state_off)

    # 절대값 sanity — 시퀀스가 의도대로 끝났는지(qty 0.10, avg entry 66000, LONG).
    assert broker_on.positions["BTCUSDT"].quantity == pytest.approx(0.10)
    assert broker_on.positions["BTCUSDT"].entry_price == pytest.approx(66000.0)
    assert broker_on.positions["BTCUSDT"].side == PositionSide.LONG


# ─────────────────────────────────────────────────────────────────────────────
# D. reconcile ghost drop — ON/OFF 양쪽에서 동일 작동 (helper 추출 회귀)
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("lock", ["1", "0"])
def test_reconcile_ghost_drop_with_lock_flag(monkeypatch, tmp_path, lock):
    broker, _ = _make_broker(monkeypatch, tmp_path, lock=lock)
    # 거래소엔 없는 로컬 포지션 1개 시드. drop-grace 0 으로 즉시 드롭 허용(fresh 보호 비활성).
    monkeypatch.setenv("CRYPTO_RUNTIME_RECONCILE_DROP_GRACE_SEC", "0")
    broker._positions["BTCUSDT"] = Position(
        symbol="BTCUSDT", quantity=0.1, entry_price=65000, leverage=1, side=PositionSide.LONG,
    )
    fs = time.monotonic()
    dropped = broker.reconcile_runtime(snapshot={"raw": [], "fetch_started_mono": fs})
    assert dropped == ["BTCUSDT"]
    assert broker.positions == {}


# ─────────────────────────────────────────────────────────────────────────────
# E. race 시나리오 — _apply(add/del) / _save(iterate) / reconcile(iterate) 동시 실행.
#    lock ON 이면 '_positions dict 구조' 조작이 직렬화 → 'dictionary changed size during
#    iteration' 등 크래시 없음. (lock OFF 는 비결정적이라 크래시를 단언하지 않음.)
# ─────────────────────────────────────────────────────────────────────────────
def test_concurrent_apply_save_reconcile_no_crash_under_lock(monkeypatch, tmp_path):
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1")
    # 안정 포지션 3개 시드 (saver iteration 길이 확보 + reconcile 가 유지).
    stable = {"BTCUSDT": 65000.0, "ETHUSDT": 3500.0, "SOLUSDT": 150.0}
    for sym, px in stable.items():
        broker._positions[sym] = Position(
            symbol=sym, quantity=1.0, entry_price=px, leverage=1, side=PositionSide.LONG,
        )

    iters = 400
    errors: list = []

    def saver():
        try:
            for _ in range(iters):
                broker._save_positions_to_disk()  # snapshot build(lock) + 디스크 I/O(lock 밖)
        except Exception as exc:  # noqa: BLE001
            errors.append(("saver", repr(exc)))

    def mutator():
        # locked _apply 로 RACEUSDT 를 추가→완전청산 반복 → dict size 진동.
        try:
            for _ in range(iters):
                broker._apply_local_position_update(
                    OrderRequest(symbol="RACEUSDT", side=OrderSide.BUY, quantity=1.0,
                                 leverage=1, reduce_only=False),
                    10.0, 0.0, 0.0,
                )
                broker._apply_local_position_update(
                    OrderRequest(symbol="RACEUSDT", side=OrderSide.SELL, quantity=1.0,
                                 leverage=1, reduce_only=True),
                    10.0, 0.0, 0.0,
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(("mutator", repr(exc)))

    def reconciler():
        raw = [
            {"symbol": s, "positionAmt": "1.0", "entryPrice": str(px), "leverage": "1"}
            for s, px in stable.items()
        ]
        try:
            for _ in range(iters):
                fs = time.monotonic()
                broker.reconcile_runtime(snapshot={"raw": raw, "fetch_started_mono": fs})
        except Exception as exc:  # noqa: BLE001
            errors.append(("reconciler", repr(exc)))

    threads = [threading.Thread(target=fn) for fn in (saver, mutator, reconciler)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not any(t.is_alive() for t in threads), "thread join timeout (deadlock 의심)"
    assert errors == [], errors
    # 안정 포지션 3개는 reconcile snapshot(qty 1.0 일치)로 유지·미손상.
    for sym, px in stable.items():
        assert sym in broker._positions
        assert broker._positions[sym].quantity == pytest.approx(1.0)
        assert broker._positions[sym].entry_price == pytest.approx(px)


# ─────────────────────────────────────────────────────────────────────────────
# F. place_protective_orders S2 race (2026-06-03 codex-safety pre-existing).
#    snapshot(guard) 캡처 → REST(guard 밖, SL 집행 무차단) → 재-guard 하여
#    self._positions[symbol] 가 스냅샷과 동일한 Position(identity)+side+qty 일 때만
#    stop_loss/take_profit_1 write-back. 발주 중 reconcile rebuild(객체 교체)/ghost-drop
#    (삭제)/qty 축소가 끼면 stale(분리된) 객체에 메타를 쓰지 않는다(유실/혼합 방지).
# ─────────────────────────────────────────────────────────────────────────────
class _ProtectiveReconcileClient(_FakeClient):
    """place_stop/tp_market_order 호출 시점(=REST 진행 중)에 on_place 훅을 1회 실행 →
    place_protective_orders 의 snapshot 캡처와 write-back 사이에 동시 reconcile 가
    _positions 를 교체/삭제/축소하는 interleaving 을 결정적으로 재현한다."""

    def __init__(self):
        super().__init__()
        self.on_place = None
        self._fired = False
        self.protective_calls = []
        # codex-safety 2026-06-04 S1 (orphan-cancel, surgical): 발주 coid 와 정밀 취소 추적.
        self.placed_coids = []           # place_* 에 전달된 client_order_id (sl-/tp-/dsl-)
        self.cancel_order_calls = []     # (symbol, orig_client_order_id) — surgical cancel 인자
        self.cancel_order_side_effect = None  # 주입식 cancel 실패(BinanceVirtualError) 재현용

    def _maybe_fire(self):
        if self.on_place is not None and not self._fired:
            self._fired = True
            self.on_place()

    def place_stop_market_order(self, **kwargs):
        self.protective_calls.append(("stop", kwargs))
        self.placed_coids.append(kwargs.get("client_order_id"))
        self._maybe_fire()
        # clientOrderId 는 고정값 반환(기존 result 단언 보존) — 취소는 우리가 생성한
        # client_order_id(placed_coids)로 surgical 하게 이뤄진다.
        return {"clientOrderId": "sl-x", "orderId": 1}

    def place_take_profit_market_order(self, **kwargs):
        self.protective_calls.append(("tp", kwargs))
        self.placed_coids.append(kwargs.get("client_order_id"))
        self._maybe_fire()
        return {"clientOrderId": "tp-x", "orderId": 2}

    def cancel_order(self, symbol, order_id=None, orig_client_order_id=None):
        # codex-safety 2026-06-04 S1 (orphan-cancel): surgical 취소(coid 단위). write-back skip
        # (identity 깨짐) 경로에서만 불려야 한다(happy/qty-reduce 에서 X). symbol-wide cancel_all
        # 은 더 이상 쓰지 않는다(codex S1: 정상 보호주문 오취소 방지).
        # IMP-346: algo 마이그레이션 ON(기본)에서는 orphan 취소가 cancel_algo_order 로 라우팅됨.
        # 이 경로(legacy)는 flag OFF 일 때만 사용된다.
        self.cancel_order_calls.append((symbol, orig_client_order_id))
        if self.cancel_order_side_effect is not None:
            raise self.cancel_order_side_effect
        return {}

    def cancel_algo_order(self, *, algo_id=None, client_algo_id=None):
        # IMP-346: orphan protective 취소가 algo 엔드포인트(clientAlgoId=우리 coid)로 이뤄진다.
        # 공식 spec 상 symbol 파라미터 없음 → (None, coid) 로 기록(surgical-by-coid 불변식 유지).
        self.cancel_order_calls.append((None, client_algo_id))
        if self.cancel_order_side_effect is not None:
            raise self.cancel_order_side_effect
        return {}


def _seed_long(broker, qty=0.10):
    pos = Position(
        symbol="BTCUSDT", quantity=qty, entry_price=65000, leverage=1,
        side=PositionSide.LONG,
    )
    broker._positions["BTCUSDT"] = pos
    return pos


def test_protective_writeback_happy_path_when_identity_stable(monkeypatch, tmp_path):
    """동시 변경 없음 → identity 유지 → 정상 write-back(신구조 회귀)."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    pos = _seed_long(broker)
    result = broker.place_protective_orders(
        "BTCUSDT", stop_price=64000.0, take_profit_price=66000.0,
    )
    assert result == {"stop_order_id": "sl-x", "tp_order_id": "tp-x"}
    assert pos.stop_loss == pytest.approx(64000.0)
    assert pos.take_profit_1 == pytest.approx(66000.0)
    # REST quantity 는 스냅샷 qty 로 발주.
    stop_call = next(c for c in client.protective_calls if c[0] == "stop")
    assert stop_call[1]["quantity"] == pytest.approx(0.10)
    assert stop_call[1]["side"] == "SELL"


def test_protective_writeback_skipped_when_position_rebuilt_during_rest(
    monkeypatch, tmp_path, caplog,
):
    """발주(REST) 중 reconcile 가 IMP-292 side-mismatch rebuild(객체 교체) → stale(분리된)
    old 객체에 stop_loss/take_profit_1 을 쓰지 않고 skip. 교체본(new)도 우리가 안 씀."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    old = _seed_long(broker)
    new = Position(
        symbol="BTCUSDT", quantity=0.20, entry_price=64000, leverage=1,
        side=PositionSide.SHORT,
    )
    client.on_place = lambda: broker._positions.__setitem__("BTCUSDT", new)

    with caplog.at_level("WARNING"):
        result = broker.place_protective_orders(
            "BTCUSDT", stop_price=64000.0, take_profit_price=66000.0,
        )

    # 거래소 발주 자체는 됨(id 보존) — protection 발주는 성공.
    assert result["stop_order_id"] == "sl-x"
    # 핵심: stale(분리된) old 객체에 메타 미기록.
    assert old.stop_loss is None
    assert old.take_profit_1 is None
    # 교체본(new) 도 우리가 갱신하지 않음(거래소 STOP 은 old side 기준 → 정합은 reconcile 몫).
    assert broker._positions["BTCUSDT"] is new
    assert new.stop_loss is None
    assert new.take_profit_1 is None
    assert "write-back skip" in caplog.text


def test_protective_writeback_skipped_when_position_dropped_during_rest(
    monkeypatch, tmp_path,
):
    """발주(REST) 중 reconcile ghost-drop(삭제) → stale 객체 미기록 + drop 유지(부활 X)."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    old = _seed_long(broker)
    client.on_place = lambda: broker._positions.pop("BTCUSDT", None)

    result = broker.place_protective_orders("BTCUSDT", stop_price=64000.0)

    assert result["stop_order_id"] == "sl-x"
    assert old.stop_loss is None               # stale 미기록
    assert "BTCUSDT" not in broker._positions  # write-back 이 drop 을 부활시키지 않음


def test_protective_writeback_written_when_only_qty_reduced_same_object(
    monkeypatch, tmp_path,
):
    """발주(REST) 중 reconcile 부분청산(같은 객체 in-place qty 축소) → identity 는 유지되므로
    write-back 한다(codex-safety 2026-06-04 S1 fix: qty 게이트 제거). SL 가격은 qty 무관이고
    객체가 살아 있어, 여기서 skip 하면 stop_loss=None 으로 남아 position_monitor 가 관리에서
    빼는(no stop_loss → management skipped) 회귀가 난다. 그래서 identity 만 게이트한다."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    pos = _seed_long(broker, qty=0.10)
    client.on_place = lambda: setattr(broker._positions["BTCUSDT"], "quantity", 0.05)

    result = broker.place_protective_orders("BTCUSDT", stop_price=64000.0)

    assert result["stop_order_id"] == "sl-x"
    assert broker._positions["BTCUSDT"] is pos        # 같은 객체(identity 유지)
    assert pos.quantity == pytest.approx(0.05)        # reconcile 의 in-place 축소는 유지
    assert pos.stop_loss == pytest.approx(64000.0)    # identity 유지 → SL 기록(관리 유지)
    # REST 발주 수량은 스냅샷 qty(0.10) — 발주는 스냅샷 시점 기준.
    stop_call = next(c for c in client.protective_calls if c[0] == "stop")
    assert stop_call[1]["quantity"] == pytest.approx(0.10)


def test_protective_writeback_off_flag_legacy_happy_path(monkeypatch, tmp_path):
    """flag OFF(롤백 경로) → _position_guard()=no-op. 동시 변경 없는 정상 경로에서
    write-back 이 레거시와 동일하게 동작(회귀 0)."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="0", client=client)
    pos = _seed_long(broker)
    result = broker.place_protective_orders(
        "BTCUSDT", stop_price=64000.0, take_profit_price=66000.0,
    )
    assert result == {"stop_order_id": "sl-x", "tp_order_id": "tp-x"}
    assert pos.stop_loss == pytest.approx(64000.0)
    assert pos.take_profit_1 == pytest.approx(66000.0)


# ─────────────────────────────────────────────────────────────────────────────
# G. orphan-cancel (codex-safety 2026-06-04 S1, pre-existing 별건).
#    place_protective_orders / place_disaster_stop_order 가 REST 발주 후 재-guard 에서
#    identity 가 깨졌으면(rebuild/ghost-drop) 방금 발주한 거래소 reduce-only STOP/TP 는
#    old-qty/wrong-side orphan 으로 남는다 → guard 밖에서 *우리 client_order_id 로만* 정밀
#    취소(symbol-wide cancel_all 금지, codex S1: 동시 재진입/새 포지션의 정상 보호주문 오취소
#    방지). 핵심 회귀: write-back skip(identity 깨짐) 경로에서만 cancel 이 호출되고(happy/
#    qty-reduce 에서는 X), 취소 대상은 발주한 coid 와 정확히 일치하며, 실패는 경고로 남는다.
# ─────────────────────────────────────────────────────────────────────────────
def test_protective_orphan_cancel_called_when_rebuilt_during_rest(monkeypatch, tmp_path):
    """발주 중 reconcile rebuild(객체 교체) → write-back skip + 방금 발주한 STOP/TP coid 만
    surgical 취소(symbol-wide cancel_all 아님)."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    old = _seed_long(broker)
    new = Position(
        symbol="BTCUSDT", quantity=0.20, entry_price=64000, leverage=1,
        side=PositionSide.SHORT,
    )
    client.on_place = lambda: broker._positions.__setitem__("BTCUSDT", new)

    result = broker.place_protective_orders(
        "BTCUSDT", stop_price=64000.0, take_profit_price=66000.0,
    )

    assert result["stop_order_id"] == "sl-x"      # 발주 자체는 성공(id 보존)
    # 발주한 sl/tp coid 2개를 정확히 그 coid 로만 취소.
    assert len(client.placed_coids) == 2
    assert [c[1] for c in client.cancel_order_calls] == client.placed_coids
    # IMP-346: algo cancel 은 clientAlgoId 전역 식별자 사용 — symbol 파라미터 없음(spec).
    assert all(sym is None for sym, _ in client.cancel_order_calls)
    assert old.stop_loss is None and new.stop_loss is None  # 어느 객체에도 메타 미기록


def test_protective_orphan_cancel_called_when_dropped_during_rest(monkeypatch, tmp_path):
    """발주 중 reconcile ghost-drop(삭제) → write-back skip + 발주한 STOP coid surgical 취소."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    _seed_long(broker)
    client.on_place = lambda: broker._positions.pop("BTCUSDT", None)

    result = broker.place_protective_orders("BTCUSDT", stop_price=64000.0)

    assert result["stop_order_id"] == "sl-x"
    assert client.placed_coids[0].startswith("sl-")            # 발주한 sl coid
    assert [c[1] for c in client.cancel_order_calls] == client.placed_coids  # 그 coid 만 취소
    assert "BTCUSDT" not in broker._positions       # cancel 이 drop 을 부활시키지 않음


def test_protective_no_orphan_cancel_on_happy_path(monkeypatch, tmp_path):
    """동시 변경 없음(identity 유지) → write-back 정상 + orphan cancel 호출 안 함."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    pos = _seed_long(broker)
    broker.place_protective_orders("BTCUSDT", stop_price=64000.0, take_profit_price=66000.0)
    assert pos.stop_loss == pytest.approx(64000.0)
    assert client.cancel_order_calls == []          # happy path → cancel 0회


def test_protective_no_orphan_cancel_when_only_qty_reduced(monkeypatch, tmp_path):
    """발주 중 부분청산(같은 객체 in-place qty 축소) → identity 유지 → write-back 하고
    orphan cancel 안 함(reduce-only STOP 은 잔량만큼만 발동, orphan 아님)."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    pos = _seed_long(broker, qty=0.10)
    client.on_place = lambda: setattr(broker._positions["BTCUSDT"], "quantity", 0.05)

    broker.place_protective_orders("BTCUSDT", stop_price=64000.0)

    assert broker._positions["BTCUSDT"] is pos      # identity 유지
    assert pos.stop_loss == pytest.approx(64000.0)  # write-back 됨
    assert client.cancel_order_calls == []          # qty 축소만 → cancel 안 함


def test_protective_orphan_cancel_failure_logs_not_silent(monkeypatch, tmp_path, caplog):
    """rebuild 후 surgical cancel REST 가 실패(BinanceVirtualError) → silent 금지, 경고를 남긴다
    (orphan STOP < 무방비 — 다음 entry/close IMP-327 정리 대기)."""
    client = _ProtectiveReconcileClient()
    client.cancel_order_side_effect = BinanceVirtualError("cancel boom")
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    _seed_long(broker)
    new = Position(
        symbol="BTCUSDT", quantity=0.20, entry_price=64000, leverage=1,
        side=PositionSide.SHORT,
    )
    client.on_place = lambda: broker._positions.__setitem__("BTCUSDT", new)

    with caplog.at_level("WARNING"):
        broker.place_protective_orders("BTCUSDT", stop_price=64000.0)

    assert client.cancel_order_calls                        # cancel 시도는 함
    assert "orphan 보호주문 cancel 실패" in caplog.text       # 실패를 경고로 남김(silent X)


def test_disaster_orphan_cancel_called_when_rebuilt_during_rest(monkeypatch, tmp_path):
    """place_disaster_stop_order: 발주 중 rebuild → 발주된 disaster STOP coid 만 surgical
    취소. 이 함수는 position.stop_loss 를 mutate 하지 않는다."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    _seed_long(broker)
    new = Position(
        symbol="BTCUSDT", quantity=0.20, entry_price=64000, leverage=1,
        side=PositionSide.SHORT,
    )
    client.on_place = lambda: broker._positions.__setitem__("BTCUSDT", new)

    result = broker.place_disaster_stop_order("BTCUSDT", stop_price=64000.0, buffer_bps=50.0)

    assert result["stop_order_id"] == "sl-x"        # 발주 자체는 성공
    assert client.placed_coids[0].startswith("dsl-")           # 발주한 disaster coid
    assert [c[1] for c in client.cancel_order_calls] == client.placed_coids  # 그 coid 만 취소
    # IMP-346: algo cancel 은 clientAlgoId 전역 식별자 사용 — symbol 파라미터 없음(spec).
    assert all(sym is None for sym, _ in client.cancel_order_calls)
    assert new.stop_loss is None                     # disaster 는 stop_loss mutate 안 함


def test_disaster_orphan_cancel_called_when_dropped_during_rest(monkeypatch, tmp_path):
    """place_disaster_stop_order: 발주 중 ghost-drop → 발주한 disaster coid surgical 취소 + drop 유지."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    _seed_long(broker)
    client.on_place = lambda: broker._positions.pop("BTCUSDT", None)

    result = broker.place_disaster_stop_order("BTCUSDT", stop_price=64000.0, buffer_bps=50.0)

    assert result["stop_order_id"] == "sl-x"
    assert [c[1] for c in client.cancel_order_calls] == client.placed_coids
    assert "BTCUSDT" not in broker._positions


def test_disaster_no_orphan_cancel_on_happy_path(monkeypatch, tmp_path):
    """place_disaster_stop_order: identity 유지 → orphan cancel 안 함 + stop_loss 미변경."""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    pos = _seed_long(broker)
    result = broker.place_disaster_stop_order("BTCUSDT", stop_price=64000.0, buffer_bps=50.0)
    assert result["stop_order_id"] == "sl-x"
    assert client.cancel_order_calls == []          # happy path → cancel 0회
    assert pos.stop_loss is None                    # disaster 는 stop_loss 안 건드림


def test_disaster_orphan_cancel_failure_logs_not_silent(monkeypatch, tmp_path, caplog):
    """place_disaster_stop_order: rebuild 후 surgical cancel 실패 → silent 금지, 경고."""
    client = _ProtectiveReconcileClient()
    client.cancel_order_side_effect = BinanceVirtualError("cancel boom")
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    _seed_long(broker)
    new = Position(
        symbol="BTCUSDT", quantity=0.20, entry_price=64000, leverage=1,
        side=PositionSide.SHORT,
    )
    client.on_place = lambda: broker._positions.__setitem__("BTCUSDT", new)

    with caplog.at_level("WARNING"):
        broker.place_disaster_stop_order("BTCUSDT", stop_price=64000.0, buffer_bps=50.0)

    assert client.cancel_order_calls
    assert "orphan 보호주문 cancel 실패" in caplog.text


def test_disaster_validate_uses_snapshot_entry_not_live(monkeypatch, tmp_path):
    """codex-safety 2026-06-04 S1(F2): compute~validate 사이(발주 전)에 같은 객체 entry_price 가
    in-place 변이(add-on 평균/same-side reconcile drift, identity 유지라 재-guard 미탐지)되어도,
    validate 는 guard 에서 캡처한 snap_entry_price 로 수행한다. live entry 로 검증했다면 LONG
    entry 가 disaster_stop 아래로 내려가 'stop must be below entry' 로 부당 skip 됐을 케이스 →
    snap 기준이라 정상 발주. (이 테스트는 F2 fix 전 코드에서 실패한다 — live entry 사용 시 skip.)"""
    client = _ProtectiveReconcileClient()
    broker, _ = _make_broker(monkeypatch, tmp_path, lock="1", client=client)
    pos = _seed_long(broker)  # entry 65000, LONG. disaster_stop = 64000*(1-50/1e4) = 63680.

    # normalize(=compute 직후·validate 직전)에서 entry 를 disaster_stop(63680) 아래로 in-place 변이.
    # live entry(63000)로 validate 하면 63680 >= 63000 → "LONG stop must be below entry" 로 raise.
    orig_norm = broker._normalize_protective_price

    def _mutating_norm(symbol, price, position, *, purpose):
        out = orig_norm(symbol, price, position, purpose=purpose)
        broker._positions["BTCUSDT"].entry_price = 63000.0  # add-on 평균 모사(같은 객체 in-place)
        return out

    monkeypatch.setattr(broker, "_normalize_protective_price", _mutating_norm)

    result = broker.place_disaster_stop_order("BTCUSDT", stop_price=64000.0, buffer_bps=50.0)

    assert result["stop_order_id"] == "sl-x"        # snap entry(65000) 기준 validate → 정상 발주
    assert broker._positions["BTCUSDT"] is pos       # identity 유지(in-place 변이)
    assert client.cancel_order_calls == []           # identity 유지 → orphan 아님 → cancel 0
