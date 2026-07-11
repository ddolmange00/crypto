"""engine/execute/execution/exit_accounting.py — 청산 close 원장 기록 SSOT (R4-1, 2026-06-13).

학습원장 구멍(PIPELINE_RESTRUCTURE R4-1) 봉합: LLM FULL/PARTIAL_EXIT(action_executor)·
event_reducer 청산이 trade_logger close 레코드를 안 써서, build_learning_positions 가 그 청산을
*미청산*으로 간주해 net-R cohort 에서 누락하던 결함. 세 청산 경로(position_monitor._log_exit·
action_executor·event_reducer)가 **단일 close-logger** 를 경유하도록 통일한다(미래 분기 = R4-1
재현 방지). U2-C(exits/accounting) 승격 시 본 모듈이 그 씨앗.

pair_id 자동 페어링은 trade_logger.log_trade 가 (symbol+direction+mode+미매칭 opener)로 수행
(trade_logger.py:919-933) → 본 helper 는 close-side 인자만 정확히 넘긴다. ⚠️ mode 가 opener 의
mode 와 일치해야 페어됨(broker_mode 로 venue 도출). fail-soft: 기록 실패가 청산/실행 흐름 차단 금지.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def broker_mode(broker: Any, default: str = "paper") -> str:
    """broker 인스턴스에서 venue mode 추출(pair_id 매칭용). paper/binance_virtual broker 모두
    self._settings.mode 보유(paper_broker.py:97 · binance_virtual.py:676). 없으면 default."""
    return getattr(getattr(broker, "_settings", None), "mode", default) or default


def log_position_exit(
    trade_logger: Any,
    *,
    symbol: str,
    direction: str,                       # "LONG" | "SHORT" (포지션 방향)
    qty: float,
    price: float,
    mode: str = "paper",
    signal: str = "",
    partial: bool = False,
    trigger_price: Optional[float] = None,
    fill_vs_trigger_bps: Optional[float] = None,
    fee: Optional[float] = None,
    slippage_bps: Optional[float] = None,
    exit_reason: str = "",
    exit_vol_state: Optional[str] = None,
    leverage: Optional[int] = None,
    trade_style: Optional[str] = None,
    entry_trade_style: Optional[str] = None,
    entry_score: Optional[int] = None,
) -> bool:
    """청산 close 원장 1건 기록. 성공 T/F. trade_logger None/잘못된 direction/qty·price≤0 → False(no-op).

    side 는 direction 으로부터 close 규약 도출(LONG 청산=SELL / SHORT 청산=BUY, trade_logger 규약).
    note=partial_close 면 opener 가 pair_id 미설정으로 잔량 유지(부분청산), full_close 면 opener 매칭.
    """
    if trade_logger is None:
        return False
    dir_u = str(direction or "").upper()
    if dir_u not in ("LONG", "SHORT"):
        return False
    try:
        q = float(qty)
        p = float(price)
    except (TypeError, ValueError):
        return False
    if not (q > 0 and p > 0):
        return False
    side_str = "SELL" if dir_u == "LONG" else "BUY"
    try:
        trade_logger.log_trade(
            symbol=symbol,
            side=side_str,
            direction=dir_u,
            qty=q,
            price=p,
            signal=signal or "unknown",
            mode=mode,
            note="partial_close" if partial else "full_close",
            trigger_price=trigger_price,
            fill_vs_trigger_bps=fill_vs_trigger_bps,
            fee=fee,
            slippage_bps=slippage_bps,
            exit_reason=exit_reason or ("PARTIAL_CLOSE" if partial else "FULL_CLOSE"),
            exit_vol_state=exit_vol_state,
            leverage=leverage,
            trade_style=trade_style,
            entry_trade_style=entry_trade_style,  # M-E: 진입 태그 close 레코드 스탬프(재귀속용)
            entry_score=entry_score,  # E5-잔여: 진입 시점 score close 레코드 스탬프(calibrate 재측정용)
        )
        return True
    except Exception as exc:  # noqa: BLE001 — fail-soft: 기록 실패가 청산 흐름 차단 금지
        logger.warning("exit_accounting log_position_exit failed %s: %s", symbol, exc)
        return False


__all__ = ["log_position_exit", "broker_mode"]
