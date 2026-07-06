"""engine/execute/execution/pending_maker_submit.py — IMP-284 ③-C Slice6: post-only LIMIT 발주 + registry 예약(공유).

ladder leg2(및 향후 IMP-223B maker 진입)가 공유하는 **reserve→submit→registry transition** 헬퍼.
부작용은 주입된 콜러블(submit_fn)로 격리 → 단위 테스트 가능. broker/risk 직접 의존 없음.

흐름(GPT-Pro 설계 + Codex 안전감사):
1. check_and_reserve(SUBMITTING) — 같은 symbol blocking 있으면 reserve 실패(중복/orphan 차단).
2. submit_fn(LIMIT, post_only=True) — risk gate 통과한 발주(executor 가 주입).
3. NEW(resting)  → registry WORKING + order_id (lifecycle 가 체결 추적).
   REJECTED(GTX cross/filter) → registry remove(reserve cleanup) — leg1 은 유지(degraded).
   FILLED/PARTIAL 즉시 → registry WORKING 유지(executor 가 직접 merge 금지) → lifecycle finalizer 위임.

⚠️ 실거래 차단: 본 헬퍼는 submit_fn 을 호출만 — mode==binance_virtual·lifecycle ON·trade_logger
존재 preflight 는 호출자(executor) 책임(S0 불변식). reserve 성공 전 발주 금지.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Optional

from engine.execute.execution.base import OrderRequest, OrderSide, OrderType, OrderStatus
from engine.execute.execution.maker_order_registry import (
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_SUBMITTING,
    STATUS_WORKING,
    to_decimal,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MakerSubmitResult:
    ok: bool                 # working resting(또는 즉시체결) 주문이 거래소에 올라갔나
    reason: str              # reserved_working / rejected / reserve_blocked / submit_error / ...
    client_order_id: Optional[str] = None
    order_id: Optional[int] = None
    status: Optional[str] = None      # registry 최종 status


def submit_post_only_limit_and_reserve(
    registry: MakerWorkingOrderRegistry,
    *,
    client_order_id: str,
    symbol: str,
    side: OrderSide,
    quantity: float,
    limit_price: float,
    intent: str,
    parent_qty: Optional[float],
    parent_entry: Optional[float],
    parent_trade_log_id: Optional[str],
    stop_loss: Optional[float],
    take_profit_1: Optional[float],
    take_profit_2: Optional[float],
    leverage: int,
    signal_engine: str,
    decision_id: Optional[str],
    ttl_deadline_ms: Optional[int],
    submit_fn: Callable[[OrderRequest], Any],
    strategy_id: str = "",
    fire_mode: str = "",
) -> MakerSubmitResult:
    """post-only LIMIT reserve→submit→registry transition. submit_fn(OrderRequest)→OrderResult."""
    side_str = "BUY" if side == OrderSide.BUY else "SELL"
    # 1) reserve (SUBMITTING). 같은 symbol blocking/ unhealthy → 발주 금지.
    record = MakerOrderRecord(
        client_order_id=client_order_id, symbol=symbol, side=side_str,
        status=STATUS_SUBMITTING, price=to_decimal(limit_price), orig_qty=to_decimal(quantity),
        intent=intent,
        parent_trade_log_id=parent_trade_log_id,
        parent_position_qty_before=(to_decimal(parent_qty) if parent_qty is not None else None),
        parent_entry_before=(to_decimal(parent_entry) if parent_entry is not None else None),
        stop_loss=(to_decimal(stop_loss) if stop_loss is not None else None),
        take_profit_1=(to_decimal(take_profit_1) if take_profit_1 is not None else None),
        take_profit_2=(to_decimal(take_profit_2) if take_profit_2 is not None else None),
        leverage=int(leverage), signal_engine=signal_engine or "", decision_id=decision_id,
        ttl_deadline_ms=ttl_deadline_ms,
    )
    try:
        reserve = registry.check_and_reserve(record)
    except Exception as exc:  # noqa: BLE001 — reserve 예외 → 발주 금지(fail-closed)
        logger.warning("[pending_maker_submit] reserve error %s: %s", client_order_id, exc)
        return MakerSubmitResult(False, "reserve_error", client_order_id)
    if not reserve.reserved:
        logger.info("[pending_maker_submit] reserve blocked %s: %s", client_order_id, reserve.reason)
        return MakerSubmitResult(False, f"reserve_blocked:{reserve.reason}", client_order_id)

    # 2) submit (post-only LIMIT). reserve 성공 후에만.
    request = OrderRequest(
        symbol=symbol, side=side, quantity=quantity, order_type=OrderType.LIMIT,
        price=limit_price, post_only=True, leverage=int(leverage),
        stop_loss=stop_loss, take_profit=take_profit_1, take_profit_2=take_profit_2,
        signal_engine=signal_engine or "", client_order_id=client_order_id,
        # P3-1: leg2 재발주도 birth 태그 carry(signal_engine 선례 동일). 정상 leg2 체결은
        # parent add-on(broker 가 leg1 태그 보존)이라 무영향, leg1 부재 즉시-fresh-open 엣지만 태깅.
        strategy_id=strategy_id or "",
        fire_mode=fire_mode or "",
    )
    try:
        result = submit_fn(request)
    except Exception as exc:  # noqa: BLE001 — submit 실패 → reserve cleanup(차단 영구화 방지)
        logger.warning("[pending_maker_submit] submit error %s: %s — reserve cleanup", client_order_id, exc)
        registry.remove(client_order_id)
        return MakerSubmitResult(False, "submit_error", client_order_id)

    status = getattr(getattr(result, "status", None), "value", None) or str(getattr(result, "status", ""))
    status = str(status).lower()
    order_id = getattr(result, "order_id", None)
    try:
        order_id_int = int(order_id) if order_id is not None and str(order_id).isdigit() else None
    except (TypeError, ValueError):
        order_id_int = None

    if status in ("new",):
        # resting working order — lifecycle 가 체결 추적.
        registry.update(client_order_id, status=STATUS_WORKING, order_id=order_id_int)
        return MakerSubmitResult(True, "reserved_working", client_order_id, order_id_int, STATUS_WORKING)
    if status in ("filled", "partially_filled"):
        # 즉시 (부분)체결 — executor 가 직접 merge 하지 않는다(이중계상 방지). **terminal 로 저장하면
        # lifecycle 이 skip → ledger 귀속 누락(Codex S2)** → WORKING(non-terminal blocking)으로 두어
        # 다음 lifecycle pass 가 get_order 로 흡수확인 후 귀속/종결하게 한다.
        registry.update(client_order_id, status=STATUS_WORKING, order_id=order_id_int)
        return MakerSubmitResult(True, f"immediate_{status}", client_order_id, order_id_int, STATUS_WORKING)

    # REJECTED / 기타 → reserve cleanup (leg1 은 유지; degraded mode).
    registry.remove(client_order_id)
    reason = getattr(result, "reason", None) or status
    logger.info("[pending_maker_submit] submit rejected %s: %s — reserve removed", client_order_id, reason)
    return MakerSubmitResult(False, f"rejected:{reason}", client_order_id)


__all__ = ["MakerSubmitResult", "submit_post_only_limit_and_reserve"]
