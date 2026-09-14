"""Bounded maker-order and independent MODEL-measurement aggTrades collector.

한 tick = working passive 주문을 round-robin 순회하며 각자의 durable cursor 에서
REST `/fapi/v1/aggTrades` 를 이어 읽고(X7 incremental reducer 로 전진),
결과를 CAS 로 영속한다. **체결 사실은 여기서 기록하지 않는다** — 이 lane 은
``passive_order_projections``(큐 상태 축)만 전진시키고, delta fill 의 record_execution·
protection·reservation 전이는 entry lane(07 소비자)이 소유한다(mutation 단일경로,
구조확정 2). 그래서 이 lane 은 reducer-serialize 대상이 아니다: 같은 행을 만지는 entry
lane 의 cancel/terminal 과는 행 단위 CAS(version)가 직렬화한다.

Order poll 대상은 코어 심볼 전수가 아니라 **working maker 가 있는 주문뿐**이다(설계 §②:
6심볼 상시 poll 은 720 weight/min — active-only 는 평시 0). 페이지 예산이 남긴 backlog
는 coverage 를 마지막 aggregate 까지만 전진시키고 다음 tick 이 이어받는다(as_of 를
앞질러 전진시키지 않음 = expiry 를 불완전 tape 로 선언하지 않는 보수 계약).

tape 무결성 위반(cursor gap·비회귀 위반·24h 초과 복구 등 reducer 의 fail-closed
ValueError)은 정상 빈 데이터가 아니라 **UNKNOWN_DATA** 다: 해당 주문을
``mark_passive_coverage_conflict`` 로 동결하고(추정 terminal 금지), 같은 심볼의 신규
risk-increase 는 claim 게이트가 거부한다(``passive_tape_unknown``).

Independent measurements run after orders, under the same lock and request budget,
even when there are no working orders. Their own durable cursors, fixed deadlines,
and failures belong only to the measurement store, never the effect/risk store.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Protocol, Tuple

from auto_trade.execution.queue_model import PassiveOutcome, advance_passive_fill
from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.storage.effect_store import (
    PassiveConflictResolutionAction,
    PassiveOrderRow,
    PassiveRecoveryProof,
    SqliteEffectStore,
    passive_recovery_proof_digest,
)
from auto_trade.storage.passive_measurement_store import (
    SqlitePassiveMeasurementStore, StoredPassiveMeasurement,
)
from auto_trade.market_data.models import OrderBookSnapshot, PublicAggregateTrade
from auto_trade.market_data.sources.binance_rest import AGG_TRADES_MAX_LIMIT
from auto_trade.market_data.sources.urllib_transport import DEFAULT_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

#: 한 tick·한 주문의 최대 페이지 수. full page 1,000건 × 3 = 3,000 체결 backlog
#: 를 상한으로 하되, 실제 GET 시작은 tick deadline 안에 transport timeout 전체가
#: 들어갈 때만 허용한다. 남은 backlog와 주문은 다음 round-robin tick이 이어받는다.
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


class MeasurementBookSource(Protocol):
    def depth(self, symbol: str, limit: int) -> OrderBookSnapshot: ...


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
    deadline_deferred: int = 0
    overlap_skipped: int = 0
    errors: Tuple[Tuple[str, str], ...] = field(default=())
    polled_measurements: int = 0
    measurement_pages_fetched: int = 0
    measurement_books_fetched: int = 0
    measurement_advanced: int = 0
    measurement_completed: int = 0
    measurement_unmeasured: int = 0
    measurement_deferred: int = 0
    measurement_cas_misses: int = 0
    measurement_errors: Tuple[Tuple[str, str], ...] = field(default=())


class PassiveTapeCollector:
    """working maker 주문의 tape 를 전진시키는 poll collector (fetch 는 락 밖·영속은 CAS)."""

    def __init__(
        self,
        *,
        effect_store: SqliteEffectStore,
        source: AggTradesSource,
        max_pages_per_order: int = _MAX_PAGES_PER_ORDER,
        request_timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        measurement_store: SqlitePassiveMeasurementStore | None = None,
        book_source: MeasurementBookSource | None = None,
        knowledge_clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_pages_per_order < 1:
            raise ValueError("max_pages_per_order must be positive")
        if (
            not math.isfinite(request_timeout_seconds)
            or request_timeout_seconds <= 0
        ):
            raise ValueError("request_timeout_seconds must be finite and positive")
        self._effect_store = effect_store
        self._source = source
        self._max_pages = max_pages_per_order
        self._request_timeout_seconds = float(request_timeout_seconds)
        self._monotonic = monotonic
        self._measurement_store = measurement_store
        self._book_source = book_source
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        self._run_lock = threading.Lock()
        self._next_order_index = 0
        self._last_measurement_id: str | None = None

    def collect_once(
        self, now: datetime, deadline_monotonic: Optional[float] = None
    ) -> PassiveTapeReport:
        if not self._run_lock.acquire(blocking=False):
            logger.warning(
                "passive tape collect skipped: prior executor call is still running"
            )
            return PassiveTapeReport(overlap_skipped=1)
        try:
            return self._collect_once_locked(now, deadline_monotonic)
        finally:
            self._run_lock.release()

    def _collect_once_locked(
        self, now: datetime, deadline_monotonic: Optional[float]
    ) -> PassiveTapeReport:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if deadline_monotonic is not None and not math.isfinite(deadline_monotonic):
            raise ValueError("deadline_monotonic must be finite when provided")
        measurement_rows = ()
        measurement_errors = ()
        if self._measurement_store is not None:
            try:
                measurement_rows = self._measurement_store.pending()
            except Exception as exc:
                measurement_errors = (("pending", f"{type(exc).__name__}: {exc}"),)
        order_deadline = deadline_monotonic
        if (measurement_rows and deadline_monotonic is not None
                and self._monotonic() + 2 * self._request_timeout_seconds <= deadline_monotonic):
            # Orders still go first. When at least two requests fit, reserve one
            # measurement request so continuously working makers cannot consume
            # the entire lane every tick. Each population rotates independently.
            order_deadline -= self._request_timeout_seconds
        report = self._collect_orders(now, order_deadline)
        report = replace(report, measurement_errors=measurement_errors)
        return self._collect_measurements(report, measurement_rows, now, deadline_monotonic)

    def _collect_orders(
        self, now: datetime, deadline_monotonic: Optional[float]
    ) -> PassiveTapeReport:
        raw_rows = self._effect_store.working_passive_orders()
        if not raw_rows:
            return PassiveTapeReport()
        start = self._next_order_index % len(raw_rows)
        rows = raw_rows[start:] + raw_rows[:start]
        pages = advanced = terminals = conflicts = cas_misses = frozen = 0
        deadline_deferred = attempted = 0
        errors: list[Tuple[str, str]] = []
        for row in rows:
            if not self._request_fits(deadline_monotonic):
                deadline_deferred = len(rows) - attempted
                break
            attempted += 1
            if row.coverage_state != "ok":
                request = self._effect_store.pending_passive_conflict_resolution(
                    row.client_order_id
                )
                proof = (
                    None
                    if request is None
                    else self._effect_store.passive_recovery_proof(request.command_id)
                )
                if (
                    request is not None
                    and request.action is PassiveConflictResolutionAction.RECOVER
                    and proof is None
                ):
                    try:
                        proof_pages = self._prove_recovery(
                            row, request.command_id, now, deadline_monotonic
                        )
                        pages += proof_pages
                    except Exception as exc:  # proof failure never mutates tape truth
                        errors.append(
                            (row.client_order_id, f"{type(exc).__name__}: {exc}")
                        )
                elif (
                    request is not None
                    and request.action is PassiveConflictResolutionAction.RECOVER
                    and proof is not None
                    and row.cancel_requested_at is not None
                    and row.coverage_as_of < row.cancel_requested_at
                ):
                    # Recovery proof may end before a later kill/invalidation cancel request.
                    # Keep the row in the explicit recovery state, but extend tape completeness
                    # only through that latched cutoff. Without this narrow continuation both the
                    # entry lane (needs coverage>=cutoff for historical settlement) and collector
                    # (formerly froze every proof-bearing conflict) wait forever.
                    try:
                        outcome = self._drive_order(
                            row,
                            now,
                            deadline_monotonic,
                            recovery_command_id=request.command_id,
                        )
                    except Exception as exc:  # noqa: BLE001 — same per-order isolation
                        errors.append(
                            (row.client_order_id, f"{type(exc).__name__}: {exc}")
                        )
                    else:
                        pages += outcome.pages
                        advanced += outcome.advanced
                        terminals += 1 if outcome.terminal else 0
                        conflicts += 1 if outcome.conflict else 0
                        cas_misses += 1 if outcome.cas_miss else 0
                else:
                    # 동결된 conflict 행: 전진 재시도는 명시 request+완전 증명 없이는 불가.
                    frozen += 1
                continue
            try:
                outcome = self._drive_order(row, now, deadline_monotonic)
            except Exception as exc:  # noqa: BLE001 — per-order isolation (scan/entry lane 동일)
                errors.append((row.client_order_id, f"{type(exc).__name__}: {exc}"))
                continue
            pages += outcome.pages
            advanced += outcome.advanced
            terminals += 1 if outcome.terminal else 0
            conflicts += 1 if outcome.conflict else 0
            cas_misses += 1 if outcome.cas_miss else 0
            if outcome.deadline_deferred:
                deadline_deferred = len(rows) - attempted + 1
                break
        if attempted:
            self._next_order_index = (start + attempted) % len(raw_rows)
        return PassiveTapeReport(
            polled_orders=len(raw_rows),
            pages_fetched=pages,
            advanced=advanced,
            terminals=terminals,
            conflicts=conflicts,
            cas_misses=cas_misses,
            skipped_conflict_frozen=frozen,
            deadline_deferred=deadline_deferred,
            errors=tuple(errors),
        )

    def _collect_measurements(
        self, report: PassiveTapeReport, rows: tuple[StoredPassiveMeasurement, ...], now: datetime,
        deadline_monotonic: Optional[float],
    ) -> PassiveTapeReport:
        if not rows:
            return report
        # Identity rather than an array index preserves fairness when completed
        # rows disappear or new candidates arrive between ticks.
        rows = tuple(sorted(rows, key=lambda row: row.state.spec.observation_id))
        start = next((i for i, row in enumerate(rows) if self._last_measurement_id is None
                      or row.state.spec.observation_id > self._last_measurement_id), 0)
        rows = rows[start:] + rows[:start]
        pages = books = advanced = completed = unmeasured = deferred = cas_misses = 0
        errors: list[Tuple[str, str]] = []
        for index, row in enumerate(rows):
            if not self._request_fits(deadline_monotonic):
                deferred += len(rows) - index
                break
            self._last_measurement_id = row.state.spec.observation_id
            outcome = self._drive_measurement(row, now, deadline_monotonic)
            pages += outcome.pages
            books += outcome.books
            advanced += outcome.advanced
            completed += outcome.completed
            unmeasured += outcome.unmeasured
            deferred += outcome.deferred
            cas_misses += outcome.cas_miss
            if outcome.error is not None:
                errors.append((row.state.spec.observation_id, outcome.error))
        return replace(
            report, polled_measurements=len(rows), measurement_pages_fetched=pages,
            measurement_books_fetched=books, measurement_advanced=advanced,
            measurement_completed=completed, measurement_unmeasured=unmeasured,
            measurement_deferred=deferred, measurement_cas_misses=cas_misses,
            measurement_errors=tuple(errors),
        )

    @dataclass
    class _MeasurementOutcome:
        pages: int = 0
        books: int = 0
        advanced: int = 0
        completed: int = 0
        unmeasured: int = 0
        deferred: int = 0
        cas_miss: int = 0
        error: str | None = None

    def _measurement_clock(self, *boundaries: datetime) -> datetime:
        instant = self._knowledge_clock()
        if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("knowledge_clock must return a timezone-aware datetime")
        return max(instant, *boundaries)

    @staticmethod
    def _completion_book(symbol: str, depth: OrderBookSnapshot) -> ShadowBook:
        if depth.received_at is None:
            raise ValueError("measurement depth requires its actual received_at")
        return ShadowBook(
            bids=tuple(ShadowLevel(level.price, level.quantity) for level in depth.bids),
            asks=tuple(ShadowLevel(level.price, level.quantity) for level in depth.asks),
            source_frame_id=f"depth:{symbol}:{depth.last_update_id}:{depth.received_at.isoformat()}",
            as_of=depth.received_at,
        )

    @staticmethod
    def _measurement_needs_tape(row: StoredPassiveMeasurement) -> bool:
        state = row.state
        # A contiguous event strictly beyond the inclusive cutoff proves the
        # entire horizon even on a full page. At equality the durable completeness
        # flag distinguishes a short/empty poll from an inclusive full-page tail.
        return not (
            state.coverage_as_of > state.spec.deadline
            or (state.coverage_as_of == state.spec.deadline
                and row.coverage_complete)
        )

    def _drive_measurement(
        self, row: StoredPassiveMeasurement, now: datetime,
        deadline_monotonic: Optional[float],
    ) -> _MeasurementOutcome:
        outcome = self._MeasurementOutcome()
        store = self._measurement_store
        spec = row.state.spec
        observed_at = now

        def advance(batch, as_of, *, book=None, coverage_complete=True):
            nonlocal row, observed_at
            boundaries = [now, as_of, observed_at]
            if row.available_at is not None:
                boundaries.append(row.available_at)
            if book is not None:
                boundaries.append(book.as_of)
            for aggregate in batch:
                boundaries.append(aggregate.event_time)
                if aggregate.available_at is not None:
                    boundaries.append(aggregate.available_at)
            observed_at = self._measurement_clock(*boundaries)
            if not store.advance(
                spec.observation_id, row.version, batch, as_of, book,
                available_at=observed_at, evaluation_at=observed_at,
                coverage_complete=coverage_complete,
            ):
                outcome.cas_miss += 1
                return False
            outcome.advanced += 1
            current = store.read(spec.observation_id)
            if current is None or current.version != row.version + 1:
                # Another collector won after our successful commit. Never
                # consume another page using an unowned/version-guessed cursor.
                outcome.cas_miss += 1
                return False
            row = current
            outcome.completed += int(row.status == "completed")
            outcome.unmeasured += int(row.status in ("unmeasured", "failed"))
            return row.status == "pending"

        try:
            observed_at = self._measurement_clock(now, row.as_of)
            if self._measurement_needs_tape(row) and (
                observed_at - row.state.coverage_as_of > timedelta(hours=24)
            ):
                raise ValueError("aggregate tape recovery exceeds 24h")
            # Capture and CAS the first actual postdeadline book BEFORE chasing
            # a backlog. Staging it independently survives page failure/restart.
            if (observed_at >= spec.deadline and row.completion_book is None
                    and row.state.tape_state.filled_quantity < spec.requested_quantity
                    and self._book_source is not None):
                if not self._request_fits(deadline_monotonic):
                    outcome.deferred = 1
                    return outcome
                depth = self._book_source.depth(spec.symbol, 100)
                outcome.books += 1
                book = self._completion_book(spec.symbol, depth)
                observed_at = self._measurement_clock(observed_at, book.as_of)
                if book.as_of < spec.deadline:
                    outcome.deferred = 1
                    outcome.error = "completion depth predates the original measurement deadline"
                    return outcome
                if not advance(
                    (), row.state.coverage_as_of, book=book,
                    coverage_complete=not self._measurement_needs_tape(row),
                ):
                    return outcome

            for _ in range(self._max_pages):
                if not self._measurement_needs_tape(row):
                    # Tape beyond the original cutoff is irrelevant. Once its
                    # completeness is proven, evaluate the retained depth without
                    # requesting more trades just to reach its receive timestamp.
                    if row.completion_book is None and (
                        row.state.tape_state.filled_quantity < spec.requested_quantity
                    ):
                        outcome.deferred = 1
                        return outcome
                    # The book has its own receipt/evaluation clock; an empty
                    # advance cannot extend the already proven tape watermark.
                    advance((), row.state.coverage_as_of)
                    return outcome
                if not self._request_fits(deadline_monotonic):
                    outcome.deferred = 1
                    return outcome
                request_at = self._measurement_clock(now, observed_at)
                cursor = row.state.tape_state.last_aggregate_id
                batch = (
                    self._source.agg_trades(spec.symbol, start_time=spec.accepted_at)
                    if cursor is None else
                    self._source.agg_trades(spec.symbol, from_id=cursor + 1)
                )
                outcome.pages += 1
                full_page = len(batch) >= AGG_TRADES_MAX_LIMIT
                as_of = batch[-1].event_time if full_page else max(
                    request_at, batch[-1].event_time if batch else request_at,
                )
                as_of = max(row.state.coverage_as_of, as_of)
                if not advance(batch, as_of, coverage_complete=not full_page):
                    return outcome
                if not full_page:
                    outcome.deferred = int(row.state.coverage_as_of >= spec.deadline)
                    return outcome
            outcome.deferred = 1  # bounded pages left a durable continuation
            return outcome
        except Exception as exc:
            outcome.error = f"{type(exc).__name__}: {exc}"
            try:
                available_at = self._measurement_clock(now, observed_at, row.as_of)
                freeze = store.mark_unmeasured if isinstance(exc, ValueError) else store.fail
                if freeze(spec.observation_id, row.version, outcome.error[:200], available_at=available_at):
                    outcome.unmeasured += 1
                else:
                    outcome.cas_miss += 1
            except Exception as freeze_error:
                outcome.error += f"; freeze failed: {type(freeze_error).__name__}: {freeze_error}"
            return outcome

    def _request_fits(self, deadline_monotonic: Optional[float]) -> bool:
        return (
            deadline_monotonic is None
            or self._monotonic() + self._request_timeout_seconds
            <= deadline_monotonic
        )

    @dataclass(frozen=True)
    class _OrderOutcome:
        pages: int = 0
        advanced: int = 0
        terminal: bool = False
        conflict: bool = False
        cas_miss: bool = False
        deadline_deferred: bool = False

    def _drive_order(
        self,
        row: PassiveOrderRow,
        now: datetime,
        deadline_monotonic: Optional[float],
        *,
        recovery_command_id: str | None = None,
    ) -> "_OrderOutcome":
        state = row.state
        version = row.version
        durable_coverage_as_of = row.coverage_as_of
        effective_deadline = (
            min(row.deadline, row.cancel_requested_at)
            if row.cancel_requested_at is not None
            else row.deadline
        )
        pages = advanced = 0
        for _ in range(self._max_pages):
            if not self._request_fits(deadline_monotonic):
                return self._OrderOutcome(
                    pages=pages,
                    advanced=advanced,
                    deadline_deferred=True,
                )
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
                    deadline=effective_deadline,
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
                kind, expected_id, observed_id, target_id = self._conflict_metadata(
                    state, batch
                )
                if recovery_command_id is None:
                    frozen = self._effect_store.mark_passive_coverage_conflict(
                        row.client_order_id,
                        detail=str(exc)[:200],
                        expected_version=version,
                        conflict_kind=kind,
                        expected_aggregate_id=expected_id,
                        observed_aggregate_id=observed_id,
                        target_aggregate_id=target_id,
                    )
                else:
                    frozen = self._effect_store.supersede_passive_recovery_with_conflict(
                        recovery_command_id,
                        detail=str(exc)[:200],
                        expected_version=version,
                        conflict_kind=kind,
                        expected_aggregate_id=expected_id,
                        observed_aggregate_id=observed_id,
                        target_aggregate_id=target_id,
                        observed_at=now,
                    )
                if not frozen:
                    logger.warning(
                        "passive tape coverage conflict CAS lost %s %s version=%d — "
                        "concurrent writer won; retrying from durable state next tick",
                        row.symbol,
                        row.client_order_id,
                        version,
                    )
                    return self._OrderOutcome(
                        pages=pages, advanced=advanced, cas_miss=True
                    )
                return self._OrderOutcome(pages=pages, advanced=advanced, conflict=True)
            terminal_reason = (
                advance.outcome.value if advance.outcome is not None else None
            )
            if (
                advance.outcome is PassiveOutcome.EXPIRED
                and row.cancel_requested_at is not None
                and row.cancel_requested_at <= row.deadline
            ):
                terminal_reason = f"canceled:{row.cancel_reason or 'requested'}"
            applied = self._effect_store.advance_passive_order(
                row.client_order_id,
                state=advance.state,
                # A prior partial page may already have proved coverage through its poll
                # clock. A later full page can carry slightly older exchange timestamps
                # (clock skew / delayed publication); use its last event for the reducer's
                # backlog-safe expiry decision above, but never regress durable coverage.
                coverage_as_of=max(durable_coverage_as_of, as_of),
                expected_version=version,
                terminal_reason=terminal_reason,
            )
            if not applied:
                # 동시 writer(entry lane cancel/terminal)와의 CAS 경합 — 이 tick 은 물러난다.
                return self._OrderOutcome(pages=pages, advanced=advanced, cas_miss=True)
            version += 1
            state = advance.state
            durable_coverage_as_of = max(durable_coverage_as_of, as_of)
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

    @staticmethod
    def _conflict_metadata(
        state, batch: Tuple[PublicAggregateTrade, ...]
    ) -> tuple[str, int | None, int | None, int | None]:
        previous = state.last_aggregate_id
        for aggregate in batch:
            if previous is not None and aggregate.aggregate_id != previous + 1:
                return "aggregate_gap", previous + 1, aggregate.aggregate_id, batch[-1].aggregate_id
            previous = aggregate.aggregate_id
        return (
            "integrity",
            None if state.last_aggregate_id is None else state.last_aggregate_id + 1,
            None if not batch else batch[0].aggregate_id,
            None if not batch else batch[-1].aggregate_id,
        )

    def _prove_recovery(
        self,
        row: PassiveOrderRow,
        command_id: str,
        now: datetime,
        deadline_monotonic: Optional[float],
    ) -> int:
        """Refetch a frozen interval and attach proof; economic state stays untouched."""
        target = row.conflict_target_aggregate_id
        if target is None:
            raise ValueError("conflict has no stored aggregate target; recovery is unprovable")
        state = row.state
        coverage_as_of = row.coverage_as_of
        effective_deadline = (
            min(row.deadline, row.cancel_requested_at)
            if row.cancel_requested_at is not None
            else row.deadline
        )
        proof_aggregates: list[PublicAggregateTrade] = []
        terminal_reason: str | None = None
        pages = 0
        for _ in range(self._max_pages):
            if not self._request_fits(deadline_monotonic):
                return pages
            if state.last_aggregate_id is None:
                batch = self._source.agg_trades(row.symbol, start_time=row.accepted_at)
            else:
                batch = self._source.agg_trades(
                    row.symbol, from_id=state.last_aggregate_id + 1
                )
            pages += 1
            if not batch:
                raise ValueError("recovery tape ended before the stored conflict target")
            full_page = len(batch) >= AGG_TRADES_MAX_LIMIT
            last_event = batch[-1].event_time
            as_of = last_event if full_page else max(now, last_event)
            advance = advance_passive_fill(
                symbol=row.symbol,
                side=row.side,
                requested_quantity=row.requested_quantity,
                limit_price=row.limit_price,
                state=state,
                aggregates=batch,
                accepted_at=row.accepted_at,
                deadline=effective_deadline,
                as_of=as_of,
            )
            proof_aggregates.extend(batch)
            state = advance.state
            coverage_as_of = max(coverage_as_of, as_of)
            terminal_reason = None if advance.outcome is None else advance.outcome.value
            if (
                advance.outcome is PassiveOutcome.EXPIRED
                and row.cancel_requested_at is not None
                and row.cancel_requested_at <= row.deadline
            ):
                terminal_reason = f"canceled:{row.cancel_reason or 'requested'}"
            if state.last_aggregate_id is not None and state.last_aggregate_id >= target:
                digest = passive_recovery_proof_digest(
                    client_order_id=row.client_order_id,
                    base_version=row.version,
                    base_coverage_state=row.coverage_state,
                    target_aggregate_id=target,
                    aggregates=proof_aggregates,
                )
                self._effect_store.record_passive_recovery_proof(
                    PassiveRecoveryProof(
                        command_id=command_id,
                        state=state,
                        coverage_as_of=coverage_as_of,
                        proof_digest=digest,
                        proven_through_aggregate_id=state.last_aggregate_id,
                        terminal_reason=terminal_reason,
                        aggregates=tuple(proof_aggregates),
                    )
                )
                return pages
        return pages


__all__ = [
    "AggTradesSource",
    "PassiveTapeCollector",
    "PassiveTapeReport",
]
