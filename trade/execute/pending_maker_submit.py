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

from trade.execute.base import OrderRequest, OrderSide, OrderType, OrderStatus
from trade.execute.maker_order_registry import (
    MakerOrderRecord,
    MakerWorkingOrderRegistry,
    STATUS_SUBMITTING,
    STATUS_WORKING,
    to_decimal,
)

logger = logging.getLogger(__name__)

# W5-S6b #1 (leg2-lost-ack-orphan): submit 예외 후 get_order 조회에서 "거래소에 살아있다/체결됐다"
# 로 인정하는 상태 집합. NEW/PARTIALLY_FILLED = live working(lifecycle 폴링이 흡수),
# FILLED = 즉시체결과 동일 취급(terminal 저장 시 lifecycle skip→ledger 귀속 누락이라 WORKING 유지
# — 아래 immediate_{filled} 경로와 동일 계약). 그 외 종결(CANCELED/EXPIRED/REJECTED)·조회실패·
# 부재는 기존 remove(차단 영구화 방지).
_LIVE_AFTER_SUBMIT_ERROR_STATUSES = ("NEW", "PARTIALLY_FILLED", "FILLED")


def _query_live_after_submit_error(
    query_fn: Optional[Callable[[], Any]], client_order_id: str,
) -> Optional[tuple]:
    """submit 예외 후 거래소 실접수 여부 확인 (W5-S6b #1).

    submit_fn 예외는 "미발주"가 아니라 **응답유실(거래소 실접수)** 일 수 있다 — 그때 무조건
    registry.remove() 하면 live LIMIT 이 registry 밖 orphan(lifecycle 폴링 대상 이탈)이 된다.
    binance_virtual._reconcile_lost_response 는 MARKET 전용 불변식(LIMIT 의도적 제외) — LIMIT
    의 lost-ack 은 여기 submit 층이 소유한다.

    반환: (status_str, order_id_int|None) — 거래소가 live/체결을 확인한 경우만.
          None — query_fn 미주입 / 조회 실패 / ok=False / 종결무체결 → 호출부 기존 remove(보수).
    """
    if query_fn is None:
        return None
    try:
        q = query_fn()
    except Exception as exc:  # noqa: BLE001 — 조회 실패 = 실접수 불명 → 기존 remove 계약 유지
        logger.warning(
            "[pending_maker_submit] lost-ack 조회 실패 %s: %s — 기존 remove(보수)",
            client_order_id, exc,
        )
        return None
    if q is None or not getattr(q, "ok", False):
        return None
    status = str(getattr(q, "status", "") or "").upper()
    if status not in _LIVE_AFTER_SUBMIT_ERROR_STATUSES:
        return None
    order_id = getattr(q, "order_id", None)
    try:
        order_id_int = int(order_id) if order_id is not None else None
    except (TypeError, ValueError):
        order_id_int = None
    return status, order_id_int


@dataclass(frozen=True)
class MakerSubmitResult:
    ok: bool                 # working resting(또는 즉시체결) 주문이 거래소에 올라갔나
    reason: str              # reserved_working / rejected / reserve_blocked / submit_error / ...
    client_order_id: Optional[str] = None
    order_id: Optional[int] = None
    status: Optional[str] = None      # registry 최종 status


def _keep_working_if_live(
    registry: "MakerWorkingOrderRegistry",
    client_order_id: str,
    query_fn: Optional[Callable[[], Any]],
    *,
    reason_prefix: str,
    log_ctx: str,
) -> Optional[MakerSubmitResult]:
    """submit 실패(예외 또는 REJECTED 반환) 후 거래소 실접수 확인 → live/체결이면 registry 를
    WORKING 유지하고 성공 결과 반환, 아니면 None(호출부가 기존 remove 계약 유지).

    binance_virtual 는 LIMIT lost-response(응답유실=실접수 가능)를 예외가 아닌 **REJECTED
    OrderResult 반환**으로 신호한다(MARKET 전용 reconcile — binance_virtual.py:1711). 따라서
    예외 경로뿐 아니라 REJECTED-반환 경로도 이 확인을 거쳐야 live LIMIT orphan 을 막는다
    (W5 마감 deep-review #3: S6b #1 이 예외만 처리해 명명 벡터 미커버였음).
    """
    live = _query_live_after_submit_error(query_fn, client_order_id)
    if live is None:
        return None
    _status_str, _oid = live
    registry.update(client_order_id, status=STATUS_WORKING, order_id=_oid)
    logger.warning(
        "[pending_maker_submit] %s %s — 거래소 실접수 확인(%s) → registry 유지",
        log_ctx, client_order_id, _status_str,
    )
    return MakerSubmitResult(
        True, f"{reason_prefix}:{_status_str.lower()}",
        client_order_id, _oid, STATUS_WORKING,
    )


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
    query_fn: Optional[Callable[[], Any]] = None,
    scenario_type: str = "",
    structural_sl: Optional[float] = None,
) -> MakerSubmitResult:
    """post-only LIMIT reserve→submit→registry transition. submit_fn(OrderRequest)→OrderResult.

    scenario_type/structural_sl: §8 Path B leg2 resting SetupValidityGate 입력 carry(취소 pass 재판정용)."""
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
        scenario_type=(scenario_type or None),
        structural_sl=(to_decimal(structural_sl) if structural_sl is not None else None),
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
    except Exception as exc:  # noqa: BLE001 — submit 실패 → 실접수 확인 후 remove 판정(W5-S6b #1)
        # 예외가 응답유실(거래소 실접수)이면 live LIMIT orphan — query_fn(get_order)으로 확인해
        # live/체결이면 registry 유지(WORKING, lifecycle 폴링 흡수). 조회 실패/부재/종결무체결은
        # 기존 remove(차단 영구화 방지 계약 유지 — coid dedup(-4116)+adopter 가 잔여 backstop).
        kept = _keep_working_if_live(
            registry, client_order_id, query_fn,
            reason_prefix="submit_error_live", log_ctx=f"submit error {exc} —",
        )
        if kept is not None:
            return kept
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

    # REJECTED / 기타 → 실접수 확인(W5 마감 #3: binance_virtual 는 LIMIT lost-response 를
    # 예외가 아닌 REJECTED 반환으로 신호 → live/체결이면 orphan 방지 위해 WORKING 유지).
    # 진성 reject(margin/-4116 등)는 거래소에 order 부재/종결 → query None → 아래 remove(구거동).
    kept = _keep_working_if_live(
        registry, client_order_id, query_fn,
        reason_prefix="rejected_but_live", log_ctx="submit rejected —",
    )
    if kept is not None:
        return kept
    # reserve cleanup (leg1 은 유지; degraded mode).
    registry.remove(client_order_id)
    reason = getattr(result, "reason", None) or status
    logger.info("[pending_maker_submit] submit rejected %s: %s — reserve removed", client_order_id, reason)
    return MakerSubmitResult(False, f"rejected:{reason}", client_order_id)


__all__ = ["MakerSubmitResult", "submit_post_only_limit_and_reserve"]
