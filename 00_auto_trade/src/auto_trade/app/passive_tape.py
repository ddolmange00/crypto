"""Active-maker-only aggTrades tape collector (maker E — 설계 SSOT §② 수집 방식).

한 tick = working passive 주문 전수(``working_passive_orders``)에 대해 각자의 durable
cursor 에서 REST `/fapi/v1/aggTrades` 를 이어 읽고(X7 incremental reducer 로 전진),
결과를 CAS 로 영속한다. **체결 사실은 여기서 기록하지 않는다** — 이 lane 은
``passive_order_projections``(큐 상태 축)만 전진시키고, delta fill 의 record_execution·
protection·reservation 전이는 entry lane(07 소비자)이 소유한다(mutation 단일경로,
구조확정 2). 그래서 이 lane 은 reducer-serialize 대상이 아니다: 같은 행을 만지는 entry
lane 의 cancel/terminal 과는 행 단위 CAS(version)가 직렬화한다.

Poll 대상은 코어 심볼 전수가 아니라 **working maker 가 있는 주문뿐**이다(설계 §②:
6심볼 상시 poll 은 720 weight/min — active-only 는 평시 0). 페이지 예산이 남긴 backlog
는 coverage 를 마지막 aggregate 까지만 전진시키고 다음 tick 이 이어받는다(as_of 를
앞질러 전진시키지 않음 = expiry 를 불완전 tape 로 선언하지 않는 보수 계약).

tape 무결성 위반(cursor gap·비회귀 위반·24h 초과 복구 등 reducer 의 fail-closed
ValueError)은 정상 빈 데이터가 아니라 **UNKNOWN_DATA** 다: 해당 주문을
``mark_passive_coverage_conflict`` 로 동결하고(추정 terminal 금지), 같은 심볼의 신규
risk-increase 는 claim 게이트가 거부한다(``passive_tape_unknown``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Protocol, Tuple

from auto_trade.execute.queue_model import PassiveOutcome, advance_passive_fill
from auto_trade.infra.effect_store import PassiveOrderRow, SqliteEffectStore
from auto_trade.observe.models import PublicAggregateTrade
from auto_trade.observe.sources.binance_rest import AGG_TRADES_MAX_LIMIT

logger = logging.getLogger(__name__)

#: 한 tick·한 주문의 최대 페이지 수. 예산 근거: full page 1,000건 × 3 = 3,000 체결 backlog
#: 를 한 tick 에 소화하고, GET 3회는 8s tick timeout 안에 여유(공개 GET 실측 수백 ms 급).
#: 남은 backlog 는 다음 tick(10s 기본)이 같은 cursor 규칙으로 이어받는다.
_MAX_PAGES_PER_ORDER = 3


class AggTradesSource(Protocol):
    """공개 aggTrades 단일 페이지 조회 (``BinancePublicRestSource.agg_trades``)."""

    def agg_trades(
        self,
        symbol: str,
        *,
        from_id: Optional[int] = None,
        start_time: Optional[datetime] = None,
        limit: int = AGG_TRADES_MAX_LIMIT,
    ) -> Tuple[PublicAggregateTrade, ...]: ...


@dataclass(frozen=True)
class PassiveTapeReport:
    """한 collect tick 의 구조화 결과 (관측 전용 — 어떤 판정도 이 리포트를 읽지 않는다)."""

    polled_orders: int = 0
    pages_fetched: int = 0
    advanced: int = 0
    terminals: int = 0
    conflicts: int = 0
    cas_misses: int = 0
    skipped_conflict_frozen: int = 0
    errors: Tuple[Tuple[str, str], ...] = field(default=())


class PassiveTapeCollector:
    """working maker 주문의 tape 를 전진시키는 poll collector (fetch 는 락 밖·영속은 CAS)."""

    def __init__(
        self,
        *,
        effect_store: SqliteEffectStore,
        source: AggTradesSource,
        max_pages_per_order: int = _MAX_PAGES_PER_ORDER,
    ) -> None:
        if max_pages_per_order < 1:
            raise ValueError("max_pages_per_order must be positive")
        self._effect_store = effect_store
        self._source = source
        self._max_pages = max_pages_per_order

    def collect_once(self, now: datetime) -> PassiveTapeReport:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        rows = self._effect_store.working_passive_orders()
        if not rows:
            return PassiveTapeReport()
        pages = advanced = terminals = conflicts = cas_misses = frozen = 0
        errors: list[Tuple[str, str]] = []
        for row in rows:
            if row.coverage_state != "ok":
                # 동결된 conflict 행: 전진 재시도는 무결성 증명 없이 불가(침묵 복구 금지).
                frozen += 1
                continue
            try:
                outcome = self._drive_order(row, now)
            except Exception as exc:  # noqa: BLE001 — per-order isolation (scan/entry lane 동일)
                errors.append((row.client_order_id, f"{type(exc).__name__}: {exc}"))
                continue
            pages += outcome.pages
            advanced += outcome.advanced
            terminals += 1 if outcome.terminal else 0
            conflicts += 1 if outcome.conflict else 0
            cas_misses += 1 if outcome.cas_miss else 0
        return PassiveTapeReport(
            polled_orders=len(rows),
            pages_fetched=pages,
            advanced=advanced,
            terminals=terminals,
            conflicts=conflicts,
            cas_misses=cas_misses,
            skipped_conflict_frozen=frozen,
            errors=tuple(errors),
        )

    @dataclass(frozen=True)
    class _OrderOutcome:
        pages: int = 0
        advanced: int = 0
        terminal: bool = False
        conflict: bool = False
        cas_miss: bool = False

    def _drive_order(self, row: PassiveOrderRow, now: datetime) -> "_OrderOutcome":
        state = row.state
        version = row.version
        pages = advanced = 0
        for _ in range(self._max_pages):
            if state.last_aggregate_id is None:
                # 첫 batch: accept 시각부터 (설계 §② pagination 1 — startTime inclusive,
                # reducer 가 event_time < accepted_at 을 거부하므로 경계는 이중 방어).
                batch = self._source.agg_trades(row.symbol, start_time=row.accepted_at)
            else:
                batch = self._source.agg_trades(
                    row.symbol, from_id=state.last_aggregate_id + 1
                )
            pages += 1
            full_page = len(batch) >= AGG_TRADES_MAX_LIMIT
            if batch:
                last_event = batch[-1].event_time
                # full page = 뒤에 backlog 가 남았을 수 있다 → coverage 는 관측된 마지막
                # aggregate 까지만(전진 과잉 금지). 부분 page = 요청 시점까지 tape 완결 →
                # poll 시각(단, 시계 skew 로 poll 시각이 마지막 체결보다 이르면 체결 시각).
                as_of = last_event if full_page else max(now, last_event)
            else:
                as_of = now
            try:
                advance = advance_passive_fill(
                    symbol=row.symbol,
                    side=row.side,
                    requested_quantity=row.requested_quantity,
                    limit_price=row.limit_price,
                    state=state,
                    aggregates=batch,
                    accepted_at=row.accepted_at,
                    deadline=row.deadline,
                    as_of=as_of,
                )
            except ValueError as exc:
                # reducer 의 fail-closed 거부 = tape 무결성 위반(UNKNOWN_DATA). 추정 진행
                # 대신 durable 동결 + 같은 심볼 신규 risk-increase 차단(claim 게이트).
                logger.error(
                    "passive tape conflict %s %s: %s — order frozen, same-symbol risk "
                    "increases blocked until resolved",
                    row.symbol,
                    row.client_order_id,
                    exc,
                )
                self._effect_store.mark_passive_coverage_conflict(
                    row.client_order_id,
                    detail=str(exc)[:200],
                    expected_version=version,
                )
                return self._OrderOutcome(pages=pages, advanced=advanced, conflict=True)
            terminal_reason = (
                advance.outcome.value if advance.outcome is not None else None
            )
            applied = self._effect_store.advance_passive_order(
                row.client_order_id,
                state=advance.state,
                coverage_as_of=as_of,
                expected_version=version,
                terminal_reason=terminal_reason,
            )
            if not applied:
                # 동시 writer(entry lane cancel/terminal)와의 CAS 경합 — 이 tick 은 물러난다.
                return self._OrderOutcome(pages=pages, advanced=advanced, cas_miss=True)
            version += 1
            state = advance.state
            advanced += 1
            if advance.outcome is not None:
                if advance.outcome is PassiveOutcome.FILLED:
                    logger.info(
                        "passive maker filled on tape %s %s qty=%.10g",
                        row.symbol, row.client_order_id, state.filled_quantity,
                    )
                return self._OrderOutcome(pages=pages, advanced=advanced, terminal=True)
            if not full_page:
                return self._OrderOutcome(pages=pages, advanced=advanced)
        # 페이지 예산 소진 — backlog 잔존. coverage 는 마지막 aggregate 에 멈춰 있고 다음
        # tick 이 같은 cursor 에서 이어받는다(설계 §② "as_of 를 전진시키지 않고 계속").
        return self._OrderOutcome(pages=pages, advanced=advanced)


__all__ = [
    "AggTradesSource",
    "PassiveTapeCollector",
    "PassiveTapeReport",
]
