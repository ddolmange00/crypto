"""IMP-284 ③-C Slice6 — post-only LIMIT 발주 + registry 예약 헬퍼 검증.

핵심 불변식:
- reserve(SUBMITTING) 성공 후에만 submit. 같은 symbol blocking → 발주 금지(no submit).
- NEW → WORKING+order_id. REJECTED/submit예외 → reserve cleanup(차단 영구화 방지).
- 즉시체결 → executor 직접 merge 안 함(registry working, lifecycle 위임).
"""
from __future__ import annotations

import types
from decimal import Decimal

from engine.execute.execution.base import OrderRequest, OrderSide, OrderStatus, OrderType
from engine.execute.execution.maker_order_registry import (
    INTENT_LADDER_LEG2,
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_FILLED,
    STATUS_WORKING,
)
from engine.execute.execution.pending_maker_submit import submit_post_only_limit_and_reserve


def _reg(tmp_path):
    return MakerWorkingOrderRegistry(tmp_path / "maker_orders.json")


def _result(status, order_id="555", reason=None):
    return types.SimpleNamespace(status=status, order_id=order_id, fill=None, reason=reason)


def _submit(registry, submit_fn, coid="leg2-1", **kw):
    base = dict(
        client_order_id=coid, symbol="BTCUSDT", side=OrderSide.BUY, quantity=0.01,
        limit_price=59000.0, intent=INTENT_LADDER_LEG2, parent_qty=0.01, parent_entry=60000.0,
        parent_trade_log_id="tl-1", stop_loss=58000.0, take_profit_1=62000.0,
        take_profit_2=64000.0, leverage=5, signal_engine="TrendPullback", decision_id="d1",
        ttl_deadline_ms=9999999999999, submit_fn=submit_fn,
    )
    base.update(kw)
    return submit_post_only_limit_and_reserve(registry, **base)


def test_new_resting_becomes_working(tmp_path):
    reg = _reg(tmp_path)
    submitted = []
    r = _submit(reg, lambda req: submitted.append(req) or _result(OrderStatus.NEW, "555"))
    assert r.ok and r.reason == "reserved_working" and r.status == STATUS_WORKING
    rec = reg.get("leg2-1")
    assert rec.status == STATUS_WORKING and rec.order_id == 555
    assert rec.intent == INTENT_LADDER_LEG2 and rec.parent_position_qty_before == Decimal("0.01")
    # 발주된 주문은 LIMIT + post_only.
    assert submitted[0].order_type == OrderType.LIMIT and submitted[0].post_only is True
    assert submitted[0].client_order_id == "leg2-1"


def test_rejected_cleans_reservation(tmp_path):
    reg = _reg(tmp_path)
    r = _submit(reg, lambda req: _result(OrderStatus.REJECTED, reason="GTX would cross"))
    assert not r.ok and r.reason.startswith("rejected")
    assert reg.get("leg2-1") is None  # reserve cleanup → 차단 영구화 방지


def test_reserve_blocked_no_submit(tmp_path):
    reg = _reg(tmp_path)
    # 같은 symbol 에 이미 working maker.
    reg.add(MakerOrderRecord(
        client_order_id="other", symbol="BTCUSDT", side="BUY", status=STATUS_WORKING,
        price=Decimal("59000"), orig_qty=Decimal("0.01")))
    called = []
    r = _submit(reg, lambda req: called.append(req) or _result(OrderStatus.NEW))
    assert not r.ok and r.reason.startswith("reserve_blocked")
    assert called == []  # reserve 실패 → 발주 안 함
    assert reg.get("leg2-1") is None


def test_submit_exception_cleans_reservation(tmp_path):
    reg = _reg(tmp_path)
    def _boom(req):
        raise RuntimeError("network")
    r = _submit(reg, _boom)
    assert not r.ok and r.reason == "submit_error"
    assert reg.get("leg2-1") is None  # cleanup


def test_immediate_fill_left_for_lifecycle(tmp_path):
    reg = _reg(tmp_path)
    r = _submit(reg, lambda req: _result(OrderStatus.FILLED, "777"))
    assert r.ok and r.reason == "immediate_filled"
    # Codex S2: 즉시체결도 WORKING(non-terminal)으로 — terminal 이면 lifecycle skip→귀속 누락.
    # lifecycle 이 get_order 로 FILLED 확인 후 귀속/종결.
    rec = reg.get("leg2-1")
    assert rec.status == STATUS_WORKING and rec.order_id == 777


def test_leg2_carries_birth_strategy_id(tmp_path):
    # P3-1: birth strategy_id/fire_mode 가 leg2 재발주 OrderRequest 로 carry(signal_engine 선례 동일).
    reg = _reg(tmp_path)
    submitted = []
    _submit(reg, lambda req: submitted.append(req) or _result(OrderStatus.NEW, "555"),
            strategy_id="A_pullback_swing", fire_mode="E")
    assert submitted[0].strategy_id == "A_pullback_swing"
    assert submitted[0].fire_mode == "E"


def test_leg2_untagged_strategy_id_defaults_empty(tmp_path):
    # 미태깅(default) → "" (무영향, broker getattr 폴백과 거동 동일).
    reg = _reg(tmp_path)
    submitted = []
    _submit(reg, lambda req: submitted.append(req) or _result(OrderStatus.NEW, "555"))
    assert submitted[0].strategy_id == ""
    assert submitted[0].fire_mode == ""
