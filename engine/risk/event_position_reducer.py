"""IMP-049: FOMC/CPI 이벤트 전 포지션 자동 축소.

고충격 매크로 이벤트(FOMC/CPI) 발표 X분 전 열린 포지션을 일정 비율 축소.
이벤트 후 가격 변동성 급등 전 리스크 선제 감축이 목적.

정책
----
- impact >= CRYPTO_EVENT_REDUCE_MIN_IMPACT (기본 4) 이벤트에만 반응
- FOMC impact=5, CPI impact=4~5 → 모두 해당
- 발표 N분 전 (CRYPTO_EVENT_REDUCE_MINUTES_BEFORE, 기본 30) 트리거
- 트리거 시 각 포지션을 CRYPTO_EVENT_REDUCE_PCT (기본 0.5 = 50%) 축소
- 동일 이벤트 중복 축소 방지 — event_key + 날짜로 dedup
- 이벤트 직후(발표 후 60분 이내) 에는 신규 진입 차단 (선택, 별도 toggle)

환경변수
--------
CRYPTO_EVENT_REDUCE_ENABLED        (기본 1)
CRYPTO_EVENT_REDUCE_MINUTES_BEFORE (기본 30)
CRYPTO_EVENT_REDUCE_PCT            (기본 0.5 = 50%)
CRYPTO_EVENT_REDUCE_MIN_IMPACT     (기본 4)

핵심 API
--------
    reducer = EventPositionReducer(broker, event_calendar, risk_engine)
    results = reducer.check_and_reduce(mark_prices)
    # results: List[ReduceResult]
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

logger = logging.getLogger(__name__)


# ── 환경변수 ──────────────────────────────────────────────────────────────────

def _env_flag(key: str, default: bool = True) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


# ── 결과 dataclass ────────────────────────────────────────────────────────────

@dataclass
class ReduceResult:
    """단일 포지션 축소 결과."""
    symbol: str
    event_name: str
    minutes_to_event: float
    original_qty: float
    reduced_qty: float           # 청산한 수량
    remaining_qty: float
    reduce_pct: float            # 실제 축소 비율 (0~1)
    success: bool
    reason: str                  # 실패 시 오류 사유


# ── 핵심 클래스 ──────────────────────────────────────────────────────────────

class EventPositionReducer:
    """FOMC/CPI 이벤트 전 포지션 자동 축소기.

    Parameters
    ----------
    broker
        PaperBroker 또는 BinanceFuturesVirtualBroker 인스턴스.
        `positions` 속성(Dict[str, Position])과 `submit_order(request, market_price)`
        (Broker protocol — engine/execution/base.py) 필요.
    event_calendar
        EventCalendarClient 인스턴스. `get_macro_events(lookahead_hours)` 제공.
    risk_engine
        RiskEngine 인스턴스(또는 None). 전달되면 reduce_only 청산을
        `submit_order_with_risk_gate` 로 라우팅해 다른 청산 경로
        (position_monitor SL/TP·action_executor)와 동일한 게이트를 거친다.
        None 이면 broker.submit_order 직접 호출(테스트/페이퍼 smoke 경로).
    """

    def __init__(self, broker, event_calendar, risk_engine=None, trade_logger=None) -> None:
        self._broker = broker
        self._event_calendar = event_calendar
        self._risk_engine = risk_engine
        # R4-1: 청산 close 원장 기록용(누락 봉합). None 이면 기록 skip(기존 동작).
        self._trade_logger = trade_logger
        # dedup set: 축소 완료한 이벤트 key (event_key + YYYY-MM-DD)
        self._reduced_events: Set[str] = set()

    def is_enabled(self) -> bool:
        return _env_flag("CRYPTO_EVENT_REDUCE_ENABLED", default=True)

    def _dedup_key(self, event: dict) -> str:
        """event_key + 날짜 → 중복 방지 키."""
        ts = event.get("timestamp", "")
        date_part = ts[:10] if ts else datetime.now(timezone.utc).date().isoformat()
        return f"{event.get('event_key', 'unknown')}:{date_part}"

    def check_and_reduce(self, mark_prices: Dict[str, float]) -> List[ReduceResult]:
        """이벤트 감지 후 필요 시 포지션 축소 실행.

        Parameters
        ----------
        mark_prices
            현재가 dict (symbol → price). 포지션 청산 가격 기준.

        Returns
        -------
        List[ReduceResult]
            축소 실행 결과 목록. 이벤트 없거나 비활성이면 빈 리스트.
        """
        if not self.is_enabled():
            return []

        positions = getattr(self._broker, "positions", {})
        if not positions:
            return []

        minutes_before = _env_float("CRYPTO_EVENT_REDUCE_MINUTES_BEFORE", 30.0)
        reduce_pct = max(0.0, min(1.0, _env_float("CRYPTO_EVENT_REDUCE_PCT", 0.5)))
        min_impact = _env_int("CRYPTO_EVENT_REDUCE_MIN_IMPACT", 4)

        # lookahead = minutes_before + 5분 여유 (캐시 주기 고려)
        lookahead_h = max(1, int((minutes_before + 10) / 60) + 1)

        try:
            events = self._event_calendar.get_macro_events(lookahead_hours=lookahead_h)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[event_reducer] get_macro_events failed: %s", exc)
            return []

        results: List[ReduceResult] = []
        for event in events:
            impact = event.get("impact", 0)
            if impact < min_impact:
                continue

            minutes_to = event.get("minutes_to_release", float("inf"))
            # 트리거 조건: 0 < minutes_to <= minutes_before (이미 지난 이벤트 제외)
            if not (0 < minutes_to <= minutes_before):
                continue

            dedup_key = self._dedup_key(event)
            if dedup_key in self._reduced_events:
                logger.debug("[event_reducer] already reduced for %s", dedup_key)
                continue

            event_name = event.get("name", event.get("event_key", "MACRO_EVENT"))
            logger.info(
                "[event_reducer] 🚨 %s in %.1f min — reducing positions by %.0f%%",
                event_name, minutes_to, reduce_pct * 100,
            )

            # 포지션 축소 실행
            reduced_any = False
            for sym, pos in list(positions.items()):
                result = self._reduce_position(
                    sym, pos, mark_prices.get(sym), reduce_pct, event_name, minutes_to
                )
                results.append(result)
                if result.success:
                    reduced_any = True

            if reduced_any:
                self._reduced_events.add(dedup_key)

        return results

    def _reduce_position(
        self,
        symbol: str,
        pos,
        mark_price: Optional[float],
        reduce_pct: float,
        event_name: str,
        minutes_to: float,
    ) -> ReduceResult:
        """단일 포지션 축소 실행."""
        from engine.execution.base import OrderRequest, OrderSide, order_has_fill

        original_qty = getattr(pos, "quantity", 0.0)
        if original_qty <= 0:
            return ReduceResult(
                symbol=symbol, event_name=event_name,
                minutes_to_event=minutes_to,
                original_qty=original_qty, reduced_qty=0.0, remaining_qty=0.0,
                reduce_pct=0.0, success=False, reason="position qty <= 0",
            )

        if mark_price is None or mark_price <= 0:
            return ReduceResult(
                symbol=symbol, event_name=event_name,
                minutes_to_event=minutes_to,
                original_qty=original_qty, reduced_qty=0.0,
                remaining_qty=original_qty,
                reduce_pct=0.0, success=False, reason="no mark price available",
            )

        reduce_qty = round(original_qty * reduce_pct, 8)
        if reduce_qty <= 0:
            return ReduceResult(
                symbol=symbol, event_name=event_name,
                minutes_to_event=minutes_to,
                original_qty=original_qty, reduced_qty=0.0,
                remaining_qty=original_qty,
                reduce_pct=0.0, success=False, reason="reduce_qty rounds to 0",
            )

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
            if self._risk_engine is not None:
                from engine.execution.risk_submit import submit_order_with_risk_gate
                result = submit_order_with_risk_gate(
                    self._broker, self._risk_engine, req, mark_price,
                )
            else:
                result = self._broker.submit_order(req, mark_price)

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
            if self._risk_engine is not None and realized != 0.0:
                self._risk_engine.record_trade_result(realized)

            # R4-1: 청산 close 원장 기록(누락 봉합) — build_learning_positions net-R cohort 에
            # event-reduce 청산 반영. fill 가격/수수료 SSOT. fail-soft(헬퍼 내부). pair_id 자동매칭.
            if self._trade_logger is not None:
                from engine.execution.exit_accounting import log_position_exit, broker_mode
                log_position_exit(
                    self._trade_logger,
                    symbol=symbol,
                    direction="LONG" if pos_side_val == "long" else "SHORT",
                    qty=filled_qty,
                    price=float(getattr(fill, "price", mark_price) or mark_price),
                    mode=broker_mode(self._broker),
                    signal=getattr(pos, "signal_engine", "") or "",
                    partial=(remaining > 0),
                    fee=getattr(fill, "fee", None),
                    slippage_bps=getattr(fill, "slippage_bps", None),
                    exit_reason=f"EVENT_REDUCE:{event_name}",
                    leverage=getattr(pos, "leverage", None),
                    trade_style=str(getattr(pos, "trade_style", "scalp") or "scalp"),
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

    def reset_for_testing(self) -> None:
        """단위 테스트용 — dedup 상태 초기화."""
        self._reduced_events.clear()
