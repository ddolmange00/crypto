"""engine/execute/execution/event_reduce_executor.py — 이벤트 전 포지션 축소 *실행* (P7 의존역전).

[2026-06-19 P7] IMP-049 이벤트 축소의 주문 실행 메커니즘을 Risk(event_position_reducer)에서
Execution 층으로 분리. event_position_reducer 는 *결정*(어떤 포지션을 reduce_qty 만큼)만 하고,
실행(OrderRequest 생성·submit_order_with_risk_gate·fill·record_trade_result·log_position_exit)은
본 함수에 위임(IoC 주입). → risk→execution 역방향 import 제거(Execution 이 Risk 의 ReduceResult 를
import = 정방향). behavior-preserving: 주문/게이트/로깅/손익기록 모두 원본 _reduce_position 과 byte-identical.
"""

from __future__ import annotations

from typing import Optional

from engine.risk.risk.event_position_reducer import ReduceResult


def execute_position_reduce(
    *,
    broker,
    risk_engine,
    trade_logger,
    symbol: str,
    pos,
    mark_price: Optional[float],
    reduce_qty: float,
    original_qty: float,
    event_name: str,
    minutes_to: float,
) -> ReduceResult:
    """단일 포지션 축소 *실행* — reduce_qty 는 Risk(reducer)가 이미 결정·검증함.

    원본 event_position_reducer._reduce_position 의 실행부(close_side~ReduceResult)를 byte-identical 이식.
    청산은 다른 exit 경로와 동일 risk gate 경유(reduce_only 면제 규약 불변).
    """
    import logging
    logger = logging.getLogger("engine.risk.risk.event_position_reducer")
    from engine.execute.execution.base import OrderRequest, OrderSide, order_has_fill

    pos_side = getattr(pos, "side", None)
    # PositionSide(str, Enum): .value == "long" or "short"
    pos_side_val = pos_side.value if hasattr(pos_side, "value") else str(pos_side).lower()
    # 롱 포지션 축소 = SELL / 숏 포지션 축소 = BUY
    if pos_side_val == "long":
        close_side = OrderSide.SELL
    else:
        close_side = OrderSide.BUY

    try:
        req = OrderRequest(
            symbol=symbol,
            side=close_side,
            quantity=reduce_qty,
            reduce_only=True,
            leverage=getattr(pos, "leverage", 1),
            # exit attribution 전파 (position_monitor 청산과 정합).
            signal_engine=getattr(pos, "signal_engine", "") or "",
            trade_style=str(getattr(pos, "trade_style", "scalp") or "scalp"),
        )
        # 청산은 다른 exit 경로(position_monitor SL/TP·action_executor)와 동일하게
        # risk gate 를 거친다(reduce_only 는 entry/leverage/loss/correlation 게이트
        # 면제 — ALL_BLOCK·심볼·equity 만 적용). risk_engine 미주입 시 broker 직접.
        if risk_engine is not None:
            from engine.execute.execution.risk_submit import submit_order_with_risk_gate
            result = submit_order_with_risk_gate(
                broker, risk_engine, req, mark_price,
            )
        else:
            # risk_engine 미주입(paper/test/smoke) 경로에서도 ALL_BLOCK 킬스위치는 존중한다.
            # production(risk_engine 주입, bot_loops.py:1304)은 submit_order_with_risk_gate
            # →evaluate_order 가 event-reduce(reduce_only·protective_sl_exit=False)를 ALL_BLOCK
            # 에서 차단하는데, 이 None-branch 만 그 불변식을 우회했다(미러 스윕 #9/#11 Codex+감사
            # S2 적발). broker 직접 발주 전 should_block_exit()로 ALL_BLOCK 만 동등 차단한다.
            # (나머지 reduce_only 면제 게이트는 청산 보존 위해 그대로 — 동작 변화 = ALL_BLOCK
            #  차단 추가 1건뿐, 발주 확대 0. de-risk 자체는 carve-out 철학상 막지 않으나 ALL_BLOCK
            #  긴급정지 시엔 production 과 동일하게 차단되어야 일관.)
            from engine.risk.risk.kill_switch import should_block_exit
            if should_block_exit():
                logger.info(
                    "[event_reducer] %s reduce skip — ALL_BLOCK kill active (no risk_engine)", symbol
                )
                return ReduceResult(
                    symbol=symbol, event_name=event_name, minutes_to_event=minutes_to,
                    original_qty=original_qty, reduced_qty=0.0, remaining_qty=original_qty,
                    reduce_pct=0.0, success=False, reason="all_block_kill",
                )
            result = broker.submit_order(req, mark_price)

        success = order_has_fill(result)
        if not success:
            reason = getattr(result, "reason", None) or "broker rejected reduce order"
            return ReduceResult(
                symbol=symbol, event_name=event_name,
                minutes_to_event=minutes_to,
                original_qty=original_qty, reduced_qty=0.0,
                remaining_qty=original_qty,
                reduce_pct=0.0, success=False, reason=reason,
            )

        # 실제 체결 수량 기준(부분체결 가능 — binance partial fill) reduced/remaining 산출.
        fill = getattr(result, "fill", None)
        filled_qty = float(getattr(fill, "quantity", reduce_qty) or reduce_qty)
        filled_qty = min(filled_qty, original_qty)
        remaining = max(0.0, original_qty - filled_qty)
        effective_pct = (filled_qty / original_qty) if original_qty > 0 else 0.0

        # 체결 실현손익을 risk_engine 일손익에 반영(position_monitor 청산과 정합).
        realized = float(getattr(fill, "realized_pnl", 0.0) or 0.0)
        if risk_engine is not None and realized != 0.0:
            risk_engine.record_trade_result(realized)

        # R4-1: 청산 close 원장 기록(누락 봉합) — build_learning_positions net-R cohort 에
        # event-reduce 청산 반영. fill 가격/수수료 SSOT. fail-soft(헬퍼 내부). pair_id 자동매칭.
        if trade_logger is not None:
            from engine.execute.execution.exit_accounting import log_position_exit, broker_mode
            log_position_exit(
                trade_logger,
                symbol=symbol,
                direction="LONG" if pos_side_val == "long" else "SHORT",
                qty=filled_qty,
                price=float(getattr(fill, "price", mark_price) or mark_price),
                mode=broker_mode(broker),
                signal=getattr(pos, "signal_engine", "") or "",
                partial=(remaining > 0),
                fee=getattr(fill, "fee", None),
                slippage_bps=getattr(fill, "slippage_bps", None),
                exit_reason=f"EVENT_REDUCE:{event_name}",
                leverage=getattr(pos, "leverage", None),
                trade_style=str(getattr(pos, "trade_style", "scalp") or "scalp"),
                # M-E: 진입 태그(승격 반영 안 됨) — close 레코드 재귀속 데이터.
                entry_trade_style=getattr(getattr(pos, "entry_trade_style", None), "value", None),
                # E5-잔여: 진입 시점 score — close 레코드 calibrate 재측정 데이터.
                entry_score=getattr(pos, "entry_score", None),
            )

        logger.info(
            "[event_reducer] %s %s reduced %.4f→%.4f (%.0f%%) for %s",
            symbol, pos_side, original_qty, remaining,
            effective_pct * 100, event_name,
        )
        return ReduceResult(
            symbol=symbol, event_name=event_name,
            minutes_to_event=minutes_to,
            original_qty=original_qty, reduced_qty=filled_qty,
            remaining_qty=remaining,
            reduce_pct=effective_pct, success=True, reason="",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[event_reducer] %s reduce failed: %s", symbol, exc)
        return ReduceResult(
            symbol=symbol, event_name=event_name,
            minutes_to_event=minutes_to,
            original_qty=original_qty, reduced_qty=0.0,
            remaining_qty=original_qty,
            reduce_pct=0.0, success=False, reason=str(exc),
        )
