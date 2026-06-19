"""IMP-284 ③-C Slice2 — pending maker fill finalize 멱등 판정(순수) 검증.

핵심 불변식:
- finalizer 는 Position 을 변경하지 않는다(qty/entry SSOT = reconcile).
- D = executed − applied. D≤tol → no-op(멱등). 조회에러 → no-op(차단 유지).
- over-expected(local > parent+executed) → FAIL_CLOSED. reconcile 미흡수 → NOOP(보충 병합 금지).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from engine.execute.execution.maker_order_registry import (
    INTENT_LADDER_LEG2,
    INTENT_MAKER_ENTRY,
    MakerOrderRecord,
    STATUS_WORKING,
)
from engine.execute.execution.order_query import OrderQueryResult
from engine.execute.execution.pending_maker_finalizer import (
    ACT_FAIL_CLOSED,
    ACT_FINALIZE,
    ACT_NOOP,
    evaluate_pending_maker_absorption,
)


@dataclass
class _Pos:
    side: str
    quantity: float
    entry_price: float


def _rec(intent=INTENT_LADDER_LEG2, side="BUY", **kw):
    base = dict(
        client_order_id="leg2-1", symbol="BTCUSDT", side=side, status=STATUS_WORKING,
        price=Decimal("59000"), orig_qty=Decimal("0.01"), executed_qty=Decimal("0"),
        intent=intent, applied_executed_qty=Decimal("0"),
        parent_position_qty_before=Decimal("0.01"), parent_entry_before=Decimal("60000"),
    )
    base.update(kw)
    return MakerOrderRecord(**base)


def _query(ok=True, status="FILLED", executed="0.01", avg="59000", final=True, side="BUY"):
    return OrderQueryResult(
        ok=ok, final=final, status=status, error_type=None,
        symbol="BTCUSDT", client_order_id="leg2-1", order_id=1,
        orig_qty=Decimal("0.01"), executed_qty=Decimal(executed),
        price=Decimal("59000"), avg_price=Decimal(avg),
        side=side, type="LIMIT", time_in_force="GTX", raw={},
    )


# ── 멱등/대기/에러 ───────────────────────────────────────────────────────

def test_query_error_is_noop():
    d = evaluate_pending_maker_absorption(_rec(), _query(ok=False, status=None, final=False), None)
    assert d.action == ACT_NOOP and "query_not_ok" in d.reason


def test_no_fill_yet_noop():
    d = evaluate_pending_maker_absorption(_rec(), _query(status="NEW", executed="0", final=False), None)
    assert d.action == ACT_NOOP and d.reason == "no_fill_yet"


def test_already_finalized_idempotent():
    # applied 가 이미 executed 와 같음 → delta 0 → no-op.
    rec = _rec(applied_executed_qty=Decimal("0.01"))
    d = evaluate_pending_maker_absorption(rec, _query(executed="0.01"), _Pos("LONG", 0.02, 59500.0))
    assert d.action == ACT_NOOP and d.reason == "already_finalized"


# ── ladder_leg2 흡수 ──────────────────────────────────────────────────────

def test_ladder_absorbed_finalize():
    # parent 0.01@60000 + leg2 0.01@59000 → expected 0.02 @ 59500. local 일치 → FINALIZE.
    d = evaluate_pending_maker_absorption(_rec(), _query(executed="0.01", avg="59000"),
                                          _Pos("LONG", 0.02, 59500.0))
    assert d.action == ACT_FINALIZE and d.set_terminal is True
    assert d.delta_qty == Decimal("0.01") and d.new_applied_executed_qty == Decimal("0.01")
    assert d.added_price == Decimal("59000")


def test_ladder_awaiting_reconcile_qty_noop():
    # 거래소 체결났지만 local 아직 leg1 qty(0.01)만 — reconcile 미흡수 → NOOP(보충 병합 금지).
    d = evaluate_pending_maker_absorption(_rec(), _query(executed="0.01"), _Pos("LONG", 0.01, 60000.0))
    assert d.action == ACT_NOOP and "awaiting_reconcile_absorption_qty" in d.reason


def test_ladder_over_expected_fail_closed():
    # local 이 expected(0.02)보다 큼 → 외부진입/중복 혼입 가능 → FAIL_CLOSED.
    d = evaluate_pending_maker_absorption(_rec(), _query(executed="0.01"), _Pos("LONG", 0.03, 59500.0))
    assert d.action == ACT_FAIL_CLOSED and "over_expected_qty" in d.reason


def test_ladder_entry_mismatch_noop():
    # qty 는 맞지만 평단이 기대(59500)와 크게 다름 → 아직 흡수 안 본 것으로 대기.
    d = evaluate_pending_maker_absorption(_rec(), _query(executed="0.01"), _Pos("LONG", 0.02, 60000.0))
    assert d.action == ACT_NOOP and "awaiting_reconcile_absorption_entry" in d.reason


def test_ladder_side_mismatch_fail_closed():
    d = evaluate_pending_maker_absorption(_rec(side="BUY"), _query(executed="0.01"),
                                          _Pos("SHORT", 0.02, 59500.0))
    assert d.action == ACT_FAIL_CLOSED and d.reason == "side_mismatch"


def test_ladder_no_local_awaiting():
    d = evaluate_pending_maker_absorption(_rec(), _query(executed="0.01"), None)
    assert d.action == ACT_NOOP and "no_local" in d.reason


def test_ladder_parent_snapshot_missing_fail_closed():
    rec = _rec(parent_position_qty_before=None)
    d = evaluate_pending_maker_absorption(rec, _query(executed="0.01"), _Pos("LONG", 0.02, 59500.0))
    assert d.action == ACT_FAIL_CLOSED and d.reason == "ladder_parent_snapshot_missing"


def test_ladder_partial_nonterminal_awaits_terminal():
    # 비종결 부분체결(0.006) → 귀속 보류(terminal-only). reconcile 가 qty 는 흡수해도 ledger 는 대기.
    exp_entry = (Decimal("60000") * Decimal("0.01") + Decimal("59000") * Decimal("0.006")) / Decimal("0.016")
    d = evaluate_pending_maker_absorption(
        _rec(), _query(executed="0.006", status="PARTIALLY_FILLED", final=False),
        _Pos("LONG", 0.016, float(exp_entry)))
    assert d.action == ACT_NOOP and d.reason == "partial_awaiting_terminal"


def test_ladder_partial_then_canceled_terminal_finalizes_filled():
    # 부분체결 후 CANCELED(terminal) → 체결분(0.006)만 귀속. expected = parent 0.01 + 0.006.
    exp_entry = (Decimal("60000") * Decimal("0.01") + Decimal("59000") * Decimal("0.006")) / Decimal("0.016")
    d = evaluate_pending_maker_absorption(
        _rec(), _query(executed="0.006", status="CANCELED", final=True),
        _Pos("LONG", 0.016, float(exp_entry)))
    assert d.action == ACT_FINALIZE and d.set_terminal is True
    assert d.delta_qty == Decimal("0.006") and d.new_applied_executed_qty == Decimal("0.006")


def test_executed_regressed_below_applied_fail_closed():
    # registry applied=0.01 인데 거래소 executed=0.006 → 회귀(불일치) → FAIL_CLOSED(은폐 금지).
    rec = _rec(applied_executed_qty=Decimal("0.01"))
    d = evaluate_pending_maker_absorption(rec, _query(executed="0.006"), _Pos("LONG", 0.02, 59500.0))
    assert d.action == ACT_FAIL_CLOSED and "executed_regressed_below_applied" in d.reason


def test_add_on_over_expected_coexist_fail_closed():
    # leg2 pending 중 add-on 이 먼저 qty 를 더해 local 이 expected(0.02) 초과 → 모호 → FAIL_CLOSED.
    # (Slice6 선행조건: add-on 경로가 maker working order 존재 시 ADD_PARTIAL skip 해야 이 상황 예방.)
    d = evaluate_pending_maker_absorption(_rec(), _query(executed="0.01"), _Pos("LONG", 0.025, 59600.0))
    assert d.action == ACT_FAIL_CLOSED and "over_expected_qty" in d.reason


# ── maker_entry(신규진입) 흡수 ─────────────────────────────────────────────

def test_maker_entry_absorbed_finalize():
    rec = _rec(intent=INTENT_MAKER_ENTRY, parent_position_qty_before=None, parent_entry_before=None)
    d = evaluate_pending_maker_absorption(rec, _query(executed="0.01", avg="59000"),
                                          _Pos("LONG", 0.01, 59000.0))
    assert d.action == ACT_FINALIZE and d.new_applied_executed_qty == Decimal("0.01")


def test_legacy_intent_none_treated_as_maker_entry():
    rec = _rec(intent=None, parent_position_qty_before=None, parent_entry_before=None)
    d = evaluate_pending_maker_absorption(rec, _query(executed="0.01", avg="59000"),
                                          _Pos("LONG", 0.01, 59000.0))
    assert d.action == ACT_FINALIZE


def test_fill_price_unavailable_fail_closed():
    # avg=0 이고 record.price=0 → 귀속가 산정 불가 → FAIL_CLOSED.
    rec = _rec(price=Decimal("0"))
    d = evaluate_pending_maker_absorption(rec, _query(executed="0.01", avg="0"),
                                          _Pos("LONG", 0.02, 59500.0))
    assert d.action == ACT_FAIL_CLOSED and d.reason == "fill_price_unavailable"


def test_finalizer_does_not_mutate_position():
    pos = _Pos("LONG", 0.02, 59500.0)
    evaluate_pending_maker_absorption(_rec(), _query(executed="0.01"), pos)
    assert pos.quantity == 0.02 and pos.entry_price == 59500.0  # 불변
