"""engine/execute/execution/pending_maker_finalizer.py — IMP-284 ③-C Slice2: pending maker 체결 finalize 판정(순수).

배경: leg2 지정가(또는 IMP-223B maker 초기진입)가 거래소에서 체결되면, **포지션 qty/entry 의 SSOT 는
거래소 positionRisk → reconcile_runtime → local Position** 이다(binance_virtual.py:1367 adopt /
:1393 entry sync). 따라서 본 finalizer 는 **포지션 수량/평단을 절대 변경하지 않는다.** finalizer 의
책임은 오직 (1) "거래소 체결이 이미 local Position 에 흡수됐는지" 멱등 판정 + (2) ledger attribution
+ registry 종결 갱신 신호 산출이다. (실제 registry write / ledger merge / Position 읽기는 호출자 책임 —
본 모듈은 부작용 0 순수 결정 로직.)

핵심 SSOT 규칙(GPT-Pro 2026-06-05 설계 확정):
- Position qty/entry SSOT = exchange positionRisk → reconcile_runtime.
- attribution SSOT       = registry `applied_executed_qty` (= ledger 귀속 완료 수량, **local mutation 수량 아님**).
- 멱등: D = executed_qty − applied_executed_qty. D≤tol → no-op. D>tol → 흡수 확인 후 FINALIZE.
- over-expected(local.qty > parent+executed) → **ambiguous → FAIL_CLOSED**(외부진입/중복 fill 혼입 가능).
- reconcile 미흡수(local.qty < expected) → NOOP(다음 폴링까지 대기 — fallback 보충 병합 금지).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

from engine.execute.execution.maker_order_registry import (
    INTENT_LADDER_LEG2,
    INTENT_MAKER_ENTRY,
    MakerOrderRecord,
)
from engine.execute.execution.order_query import OrderQueryResult

# 결정 action 상수.
ACT_NOOP = "NOOP"               # 상태 변화 없음(미체결/이미 종결/reconcile 대기/조회에러).
ACT_FINALIZE = "FINALIZE"       # 흡수 확인 → ledger attribution + registry 갱신.
ACT_FAIL_CLOSED = "FAIL_CLOSED" # 모호/위험 → 종결 금지 + 차단 유지(수동/다음틱 재판정).


@dataclass(frozen=True)
class PendingMakerFinalizeDecision:
    action: str                     # ACT_NOOP / ACT_FINALIZE / ACT_FAIL_CLOSED
    reason: str
    delta_qty: Decimal = Decimal("0")            # 이번에 새로 귀속할 체결 수량 (E − A)
    added_price: Decimal = Decimal("0")          # 귀속 체결 평단 (avg_price 우선)
    new_applied_executed_qty: Decimal = Decimal("0")  # FINALIZE 성공 시 registry 에 기록할 누계(=E)
    set_terminal: bool = False      # 주문이 종결(FILLED/CANCELED/EXPIRED)이라 더 이상 체결 없음.


def _same_side(position_side: Any, record_side: str) -> bool:
    """Position.side(enum/str) 와 record.side("BUY"/"SELL") 동일 방향 여부."""
    ps = str(getattr(position_side, "value", position_side) or "").upper()
    rs = str(record_side or "").upper()
    if rs == "BUY":
        return ps in ("LONG", "BUY")
    if rs == "SELL":
        return ps in ("SHORT", "SELL")
    return False


def _weighted_avg(
    parent_entry: Decimal, parent_qty: Decimal, fill_price: Decimal, fill_qty: Decimal
) -> Decimal:
    total = parent_qty + fill_qty
    if total <= 0:
        return fill_price
    return (parent_entry * parent_qty + fill_price * fill_qty) / total


def evaluate_pending_maker_absorption(
    record: MakerOrderRecord,
    query: OrderQueryResult,
    local_position: Optional[Any],
    *,
    qty_tol: Decimal = Decimal("0.00000001"),
    entry_tol_bps: Decimal = Decimal("5"),
) -> PendingMakerFinalizeDecision:
    """거래소 체결이 local Position 에 흡수됐는지 멱등 판정(순수, 부작용 0).

    Args:
        record: registry 의 working maker 주문(intent/parent snapshot/applied_executed_qty 보유).
        query: 거래소 주문 조회 정규화 결과(executed_qty/avg_price/status/final).
        local_position: 현재 local Position(없으면 None). qty/entry/side 만 읽음 — 변경 안 함.
        qty_tol: 수량 비교 허용오차(거래소 lot/부동소수 잡음).
        entry_tol_bps: 평단 비교 허용오차(basis points).

    Returns:
        PendingMakerFinalizeDecision. action=FINALIZE 일 때만 호출자가 ledger 귀속 + registry 갱신.
    """
    # 0) 조회 실패 → 상태 불명 → 절대 종결/귀속 금지(차단 유지, 다음 폴링 재시도).
    if not getattr(query, "ok", False):
        return PendingMakerFinalizeDecision(
            ACT_NOOP, f"query_not_ok:{getattr(query, 'error_type', None)}")

    E = Decimal(query.executed_qty or 0)
    A = Decimal(record.applied_executed_qty or 0)

    # 1) 아직 체결 0 → 대기.
    if E <= 0:
        return PendingMakerFinalizeDecision(ACT_NOOP, "no_fill_yet")

    # 2) 회귀(executed < applied) → registry/query 불일치 → 은폐 금지(차단 유지). (Codex S2)
    delta = E - A
    if delta < -qty_tol:
        return PendingMakerFinalizeDecision(
            ACT_FAIL_CLOSED, f"executed_regressed_below_applied:E={E}<A={A}")

    # 2b) 멱등: 새 귀속분 없음(이미 finalize 완료) → no-op.
    if delta <= qty_tol:
        return PendingMakerFinalizeDecision(ACT_NOOP, "already_finalized")

    is_terminal = bool(getattr(query, "final", False))

    # 2c) 비종결 부분체결은 귀속 보류 — terminal(FILLED/CANCELED/EXPIRED)에서만 1회 귀속.
    # (Codex S2: 비종결 partial 을 누적 귀속하면 added_price=누적 avgPrice 가 구간가와 달라
    # ledger drift. terminal-only 귀속이면 delta=전체 체결, added_price=최종 avg = 정확.)
    if not is_terminal:
        return PendingMakerFinalizeDecision(ACT_NOOP, "partial_awaiting_terminal")
    fill_price = Decimal(query.avg_price or 0)
    if fill_price <= 0:
        fill_price = Decimal(record.price or 0)
    if fill_price <= 0:
        # 평단 불명 → 귀속 가격 산정 불가 → 차단 유지(다음 폴링에서 avgPrice 채워지길).
        return PendingMakerFinalizeDecision(ACT_FAIL_CLOSED, "fill_price_unavailable")

    intent = record.intent or INTENT_MAKER_ENTRY  # legacy(None) = maker_entry 취급.

    # 3) intent 별 기대 흡수 상태 산출.
    if intent == INTENT_LADDER_LEG2:
        if record.parent_position_qty_before is None or record.parent_entry_before is None:
            return PendingMakerFinalizeDecision(ACT_FAIL_CLOSED, "ladder_parent_snapshot_missing")
        parent_qty = Decimal(record.parent_position_qty_before)
        parent_entry = Decimal(record.parent_entry_before)
        expected_qty = parent_qty + E
        expected_entry = _weighted_avg(parent_entry, parent_qty, fill_price, E)
    elif intent == INTENT_MAKER_ENTRY:
        expected_qty = E
        expected_entry = fill_price
    else:
        return PendingMakerFinalizeDecision(ACT_FAIL_CLOSED, f"unknown_intent:{intent}")

    # 4) local Position 흡수 여부.
    if local_position is None:
        # 거래소 체결이 났는데 local 에 포지션이 아직 없음 → reconcile orphan-adopt 대기.
        return PendingMakerFinalizeDecision(ACT_NOOP, "awaiting_reconcile_absorption_no_local")
    if not _same_side(getattr(local_position, "side", None), record.side):
        # 방향 불일치 → 다른 포지션/side drift → 모호 → 차단 유지.
        return PendingMakerFinalizeDecision(ACT_FAIL_CLOSED, "side_mismatch")

    local_qty = Decimal(str(getattr(local_position, "quantity", 0) or 0))
    local_entry = Decimal(str(getattr(local_position, "entry_price", 0) or 0))

    # 4a) over-expected → 외부진입/중복 fill/수동주문 혼입 가능 → 흡수로 간주 금지(S1 차단).
    if local_qty > expected_qty + qty_tol:
        return PendingMakerFinalizeDecision(
            ACT_FAIL_CLOSED,
            f"over_expected_qty:local={local_qty} > expected={expected_qty}")

    # 4b) reconcile 가 아직 흡수 안 함(local < expected) → 대기(보충 병합 금지).
    if local_qty + qty_tol < expected_qty:
        return PendingMakerFinalizeDecision(ACT_NOOP, "awaiting_reconcile_absorption_qty")

    # 4c) qty 흡수됨 — 평단도 기대값과 일치하는지(tol 내) 확인.
    if expected_entry > 0:
        entry_diff_bps = abs(local_entry - expected_entry) / expected_entry * Decimal("10000")
        if entry_diff_bps > entry_tol_bps:
            return PendingMakerFinalizeDecision(
                ACT_NOOP, f"awaiting_reconcile_absorption_entry:{entry_diff_bps:.2f}bps")

    # 5) 흡수 확인 → 귀속(attribution) 진행(terminal 만 도달). delta=미귀속 전량, added_price=최종 avg.
    # ⚠️ 호출자 exactly-once 계약(Slice3 lifecycle, Codex S1): ledger merge 는 client_order_id 기준
    # 멱등이어야 하고, registry `applied_executed_qty`=E 는 **ledger merge 성공 후에만** 갱신한다.
    # (ledger 성공↔registry 갱신 사이 crash 시 재호출 → 같은 FINALIZE 재산출 → ledger 멱등이 이중귀속 차단.)
    return PendingMakerFinalizeDecision(
        ACT_FINALIZE,
        reason="filled",
        delta_qty=delta,
        added_price=fill_price,
        new_applied_executed_qty=E,
        set_terminal=True,
    )


__all__ = [
    "PendingMakerFinalizeDecision",
    "ACT_NOOP",
    "ACT_FINALIZE",
    "ACT_FAIL_CLOSED",
    "evaluate_pending_maker_absorption",
]
