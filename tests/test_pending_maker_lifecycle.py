"""IMP-284 ③-C Slice3 — pending maker lifecycle 1-pass + ledger 멱등 병합 검증.

핵심 불변식:
- 흡수 확인 시 ledger 귀속 → registry 종결(applied=E + terminal + finalized_at) 원자 갱신.
- exactly-once: 같은 leg 재pass → already_finalized NOOP, ledger 재호출 안 함.
- ledger opener 부재 → defer(applied 미전진). over-expected → fail_closed(차단 유지).
- ledger merge_ladder_leg_entry 는 client_order_id 멱등.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal

from engine.execute.execution.maker_order_registry import (
    INTENT_LADDER_LEG2,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_FILLED,
    STATUS_WORKING,
    TERMINAL_STATUSES,
)
from engine.execute.execution.order_query import OrderQueryResult
from engine.execute.execution.pending_maker_lifecycle import run_pending_maker_fill_pass
from engine.learn.review.trade_logger import TradeLogger


@dataclass
class _Pos:
    side: str
    quantity: float
    entry_price: float


class _FakeLedger:
    """merge_ladder_leg_entry 호출 기록 + client_order_id 멱등 모사."""
    def __init__(self, opener_exists=True):
        self.calls = []
        self.applied_coids = set()
        self.opener_exists = opener_exists

    def merge_ladder_leg_entry(self, *, symbol, direction, client_order_id, added_qty, added_price, fee=None):
        if not self.opener_exists:
            return None
        if client_order_id in self.applied_coids:
            return "opener-1"  # 멱등 — 재가산 안 함
        self.applied_coids.add(client_order_id)
        self.calls.append((symbol, direction, client_order_id, added_qty, added_price))
        return "opener-1"


def _reg(tmp_path):
    return MakerWorkingOrderRegistry(tmp_path / "maker_orders.json")


def _leg2_rec(coid="leg2-1", **kw):
    base = dict(
        client_order_id=coid, symbol="BTCUSDT", side="BUY", status=STATUS_WORKING,
        price=Decimal("59000"), orig_qty=Decimal("0.01"), executed_qty=Decimal("0"),
        intent=INTENT_LADDER_LEG2, applied_executed_qty=Decimal("0"), order_id=111,
        parent_position_qty_before=Decimal("0.01"), parent_entry_before=Decimal("60000"),
    )
    base.update(kw)
    return MakerOrderRecord(**base)


def _query(status="FILLED", executed="0.01", avg="59000", final=True, ok=True):
    return OrderQueryResult(
        ok=ok, final=final, status=status, error_type=None,
        symbol="BTCUSDT", client_order_id="leg2-1", order_id=111,
        orig_qty=Decimal("0.01"), executed_qty=Decimal(executed),
        price=Decimal("59000"), avg_price=Decimal(avg),
        side="BUY", type="LIMIT", time_in_force="GTX", raw={},
    )


# expected: parent 0.01@60000 + leg2 0.01@59000 → 0.02 @ 59500.
def _absorbed_pos():
    return _Pos("LONG", 0.02, 59500.0)


# ── lifecycle pass ─────────────────────────────────────────────────────────

def test_pass_finalizes_absorbed_fill(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger()
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(), get_local_position=lambda s: _absorbed_pos(),
        ledger=ledger, now_iso="2026-06-05T00:00:00+09:00")
    assert summ.finalized == 1 and summ.fail_closed == 0
    # ledger 1회 귀속 (delta 0.01 @ 59000).
    assert len(ledger.calls) == 1 and ledger.calls[0][2] == "leg2-1"
    # registry: 종결(FILLED) + applied=E → prune_terminal 로 제거됨.
    assert reg.get("leg2-1") is None and summ.pruned == 1


def test_pass_idempotent_no_double_finalize(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger()
    q = lambda r: _query()
    p = lambda s: _absorbed_pos()
    run_pending_maker_fill_pass(reg, query_order=q, get_local_position=p, ledger=ledger,
                                now_iso="2026-06-05T00:00:00+09:00")
    # 종결된 record 는 prune 됨 → 2nd pass 는 polled 0, ledger 추가호출 0.
    summ2 = run_pending_maker_fill_pass(reg, query_order=q, get_local_position=p, ledger=ledger,
                                        now_iso="2026-06-05T00:01:00+09:00")
    assert summ2.polled == 0 and summ2.finalized == 0
    assert len(ledger.calls) == 1  # 재귀속 없음


def test_pass_defers_when_opener_missing(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger(opener_exists=False)
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(), get_local_position=lambda s: _absorbed_pos(),
        ledger=ledger, now_iso="2026-06-05T00:00:00+09:00")
    assert summ.finalized == 0 and summ.deferred == 1
    # applied 미전진 → record 여전히 working(차단 유지).
    rec = reg.get("leg2-1")
    assert rec is not None and rec.status not in TERMINAL_STATUSES
    assert rec.applied_executed_qty == Decimal("0") and rec.finalized_at is None


def test_pass_defers_when_reconcile_not_absorbed(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger()
    # local 아직 leg1 qty(0.01)만 — reconcile 미흡수 → NOOP defer, ledger 미호출.
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(), get_local_position=lambda s: _Pos("LONG", 0.01, 60000.0),
        ledger=ledger, now_iso="2026-06-05T00:00:00+09:00")
    assert summ.finalized == 0 and summ.deferred == 1 and len(ledger.calls) == 0


def test_pass_fail_closed_on_over_expected(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger()
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(), get_local_position=lambda s: _Pos("LONG", 0.03, 59500.0),
        ledger=ledger, now_iso="2026-06-05T00:00:00+09:00")
    assert summ.fail_closed == 1 and summ.finalized == 0 and len(ledger.calls) == 0
    # 차단 유지 — record 여전히 존재.
    assert reg.get("leg2-1") is not None


def test_pass_terminal_query_but_not_absorbed_not_pruned(tmp_path):
    # 거래소 FILLED(terminal)인데 local 미흡수(leg1 qty 0.01만) → NOOP. terminal status 쓰지
    # 않음 + prune 안 됨(attribution 前 record 삭제 차단, Codex S1).
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger()
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(status="FILLED", executed="0.01", final=True),
        get_local_position=lambda s: _Pos("LONG", 0.01, 60000.0),
        ledger=ledger, now_iso="2026-06-05T00:00:00+09:00")
    assert summ.finalized == 0 and summ.deferred == 1 and summ.pruned == 0
    rec = reg.get("leg2-1")
    assert rec is not None and rec.status not in TERMINAL_STATUSES
    assert rec.applied_executed_qty == Decimal("0") and rec.finalized_at is None


def test_pyramid_add_blocked_by_pending_leg2(monkeypatch):
    # IMP-284 Slice6: pending leg2(working maker) 존재 시 monitor 추매 fail-closed skip.
    import types
    import engine.execute.execution.position_monitor as pm
    import engine.execute.execution.pending_maker_lifecycle as pml
    import engine.execute.execution.maker_order_registry as mor

    monkeypatch.setattr(pml, "is_pending_maker_lifecycle_enabled", lambda: True)

    class _FakeReg:
        def has_blocking_entry(self, sym, *, fail_closed=True):
            return True

    monkeypatch.setattr(mor, "get_maker_working_order_registry", lambda: _FakeReg())
    mon = pm.PositionMonitor(broker=object(), settings=object())
    pos = types.SimpleNamespace(
        side=None, leverage=1, stop_loss=None, take_profit_1=None,
        take_profit_2=None, signal_engine="", trade_style="scalp")
    # 가드가 _pyramid_policy_qty 전에 False 반환(추매 차단).
    assert mon._pyramid_add("BTCUSDT", pos, 100.0, 0.01) is False


def test_merge_ladder_leg_idempotent_after_opener_closed(tmp_path):
    # leg merge 후 opener 가 청산(pair_id 세팅)돼도 coid 기병합을 인지 → opener id 반환(None 아님).
    log = tmp_path / "trade_log.json"
    log.write_text(json.dumps([{
        "id": "op1", "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY",
        "qty": 0.02, "price": 59500.0, "pair_id": "closer-9", "mode": "binance_virtual",
        "ladder_leg_ids": ["leg2-1"], "ladder_leg_count": 1,
    }]), encoding="utf-8")
    tl = TradeLogger(log_path=str(log))
    rid = tl.merge_ladder_leg_entry(symbol="BTCUSDT", direction="LONG", client_order_id="leg2-1",
                                    added_qty=0.01, added_price=59000.0)
    assert rid == "op1"   # 청산된 opener 라도 already-merged 인지 → 재가산 없음
    op = json.loads(log.read_text())[0]
    assert op["qty"] == 0.02 and op["ladder_leg_count"] == 1   # 불변(재병합 안 함)


def test_pass_query_error_defers(tmp_path):
    reg = _reg(tmp_path)
    reg.add(_leg2_rec())
    ledger = _FakeLedger()
    summ = run_pending_maker_fill_pass(
        reg, query_order=lambda r: _query(ok=False, status=None, final=False),
        get_local_position=lambda s: _absorbed_pos(), ledger=ledger,
        now_iso="2026-06-05T00:00:00+09:00")
    assert summ.deferred == 1 and summ.finalized == 0


# ── ledger merge_ladder_leg_entry 멱등 ─────────────────────────────────────

def _write_opener(path, symbol="BTCUSDT", direction="LONG", qty=0.01, price=60000.0):
    side = "BUY" if direction == "LONG" else "SELL"
    path.write_text(json.dumps([{
        "id": "op1", "symbol": symbol, "direction": direction, "side": side,
        "qty": qty, "price": price, "pair_id": None, "mode": "binance_virtual",
    }]), encoding="utf-8")


def test_merge_ladder_leg_weighted_avg(tmp_path):
    log = tmp_path / "trade_log.json"
    _write_opener(log)
    tl = TradeLogger(log_path=str(log))
    rid = tl.merge_ladder_leg_entry(
        symbol="BTCUSDT", direction="LONG", client_order_id="leg2-1",
        added_qty=0.01, added_price=59000.0)
    assert rid == "op1"
    rows = json.loads(log.read_text())
    op = rows[0]
    assert op["qty"] == 0.02 and op["price"] == 59500.0          # 가중평균
    assert op["ladder_leg_count"] == 1 and op["ladder_leg_ids"] == ["leg2-1"]
    assert "addon_count" not in op                                # 추매 카운터 미증가


def test_merge_ladder_leg_idempotent_by_coid(tmp_path):
    log = tmp_path / "trade_log.json"
    _write_opener(log)
    tl = TradeLogger(log_path=str(log))
    tl.merge_ladder_leg_entry(symbol="BTCUSDT", direction="LONG", client_order_id="leg2-1",
                              added_qty=0.01, added_price=59000.0)
    # 같은 client_order_id 재호출 → no-op(qty 재가산 안 함).
    tl.merge_ladder_leg_entry(symbol="BTCUSDT", direction="LONG", client_order_id="leg2-1",
                              added_qty=0.01, added_price=59000.0)
    op = json.loads(log.read_text())[0]
    assert op["qty"] == 0.02 and op["ladder_leg_count"] == 1      # 1회만 반영
