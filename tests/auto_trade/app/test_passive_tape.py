"""maker E — tape collector 잠금 (설계 SSOT §② RED '입력' 목록의 collector 절반).

잠금 대상: cursor pagination(첫 batch=start_time·이후 from_id=cursor+1·restart N→N+1) ·
full-page backlog 의 coverage 보수 전진(as_of 과잉 전진 금지) · 페이지 예산 · 빈 tape 의
coverage 전진과 deadline 만료 · full fill terminal · reducer fail-closed(gap)의 durable
동결 + 같은 심볼 claim 차단 축 · page-2 실패의 partial-success 금지(1페이지 진행은 durable,
coverage 는 그 지점에 정지) · CAS 경합 후퇴.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Optional, Tuple

import pytest

from auto_trade.app.passive_tape import PassiveTapeCollector
from auto_trade.app.types import DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS
from auto_trade.execution.passive_measurement import PassiveMeasurementSpec
from auto_trade.execution.queue_model import PassiveTapeState
from auto_trade.execution.shadow import ShadowBook, ShadowLevel
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.passive_measurement_store import SqlitePassiveMeasurementStore
from auto_trade.market_data.models import BookLevel, OrderBookSnapshot, PublicAggregateTrade
from auto_trade.market_data.sources.binance_rest import AGG_TRADES_MAX_LIMIT
from auto_trade.market_data.sources.urllib_transport import DEFAULT_TIMEOUT_SECONDS
from auto_trade.strategies.models import Side

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
COID = "entry-mkr-1"


def _store(tmp_path) -> SqliteEffectStore:
    return SqliteEffectStore(tmp_path / "effects.db")


def _accept(store, *, queue: float = 5.0, deadline_s: float = 300.0, **overrides):
    kwargs = dict(
        client_order_id=COID, symbol="BTCUSDT", side=Side.LONG,
        requested_quantity=2.0, limit_price=100.0,
        accepted_at=NOW, deadline=NOW + timedelta(seconds=deadline_s),
        book_frame_id="frame-1",
        state=PassiveTapeState(
            effective_queue_remaining=queue, filled_quantity=0.0,
            worst_markout_bps=None, last_aggregate_id=None, last_event_time=None,
        ),
    )
    kwargs.update(overrides)
    return store.accept_passive_order(**kwargs)


def _agg(aggregate_id: int, *, seconds: float, price: float = 100.0, qty: float = 1.0,
         buyer_is_maker: bool = True, symbol: str = "BTCUSDT") -> PublicAggregateTrade:
    return PublicAggregateTrade(
        symbol=symbol, aggregate_id=aggregate_id,
        first_trade_id=aggregate_id * 10, last_trade_id=aggregate_id * 10,
        price=price, quantity=qty,
        event_time=NOW + timedelta(seconds=seconds), buyer_is_maker=buyer_is_maker,
    )


class _FakeSource:
    """페이지 시퀀스를 재생하는 소스 — 호출 인자를 전부 기록해 cursor 계약을 잠근다."""

    def __init__(self, pages):
        self._pages = list(pages)
        self.calls: list[tuple[str, Optional[int], Optional[datetime]]] = []

    def agg_trades(self, symbol, *, from_id=None, start_time=None,
                   limit=AGG_TRADES_MAX_LIMIT) -> Tuple[PublicAggregateTrade, ...]:
        self.calls.append((symbol, from_id, start_time))
        if not self._pages:
            return ()
        page = self._pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return tuple(page)


def test_first_fetch_uses_accept_time_and_next_uses_cursor_plus_one(tmp_path):
    store = _store(tmp_path)
    _accept(store, queue=5.0)
    source = _FakeSource([[_agg(17, seconds=5, qty=2.0)]])
    collector = PassiveTapeCollector(effect_store=store, source=source)

    report = collector.collect_once(NOW + timedelta(seconds=10))
    assert report.polled_orders == 1 and report.advanced == 1
    assert source.calls == [("BTCUSDT", None, NOW)]  # 첫 batch = start_time=accepted_at
    row = store.read_passive_order(COID)
    assert row.state.last_aggregate_id == 17
    assert row.state.effective_queue_remaining == 3.0  # 5 - 2 (queue 소비, fill 0)

    # restart 계약: 다음 tick 은 durable cursor+1 에서 이어받는다.
    source2 = _FakeSource([[]])
    collector2 = PassiveTapeCollector(effect_store=store, source=source2)
    collector2.collect_once(NOW + timedelta(seconds=20))
    assert source2.calls == [("BTCUSDT", 18, None)]


def test_full_page_advances_coverage_only_to_the_last_aggregate(tmp_path):
    """backlog 보수 계약: full page 는 tape 끝을 모른다 — coverage 를 poll 시각으로 앞질러
    전진시키면 불완전 tape 로 expiry 를 선언할 수 있다(설계 §② pagination 7)."""
    store = _store(tmp_path)
    _accept(store, queue=10_000.0)
    full_page = [
        _agg(i, seconds=1 + i * 0.001, qty=0.001) for i in range(1, AGG_TRADES_MAX_LIMIT + 1)
    ]
    tail_page = [_agg(AGG_TRADES_MAX_LIMIT + 1, seconds=3.0, qty=0.001)]
    source = _FakeSource([full_page, tail_page])
    collector = PassiveTapeCollector(effect_store=store, source=source)

    collector.collect_once(NOW + timedelta(seconds=30))

    # 두 페이지 모두 이번 tick 에 소화(예산 3), coverage = 마지막 관측 지점 이후 poll 시각
    assert source.calls[1] == ("BTCUSDT", AGG_TRADES_MAX_LIMIT + 1, None)
    row = store.read_passive_order(COID)
    assert row.state.last_aggregate_id == AGG_TRADES_MAX_LIMIT + 1
    assert row.coverage_as_of == NOW + timedelta(seconds=30)


def test_late_full_page_does_not_regress_the_durable_coverage_watermark(tmp_path):
    """A full backlog page can have event times behind an earlier complete poll."""
    store = _store(tmp_path)
    _accept(store, queue=10_000.0)
    first = _FakeSource([[_agg(1, seconds=1.0, qty=0.001)]])
    PassiveTapeCollector(effect_store=store, source=first).collect_once(
        NOW + timedelta(seconds=30)
    )
    before = store.read_passive_order(COID)
    assert before.coverage_as_of == NOW + timedelta(seconds=30)

    late_full = [
        _agg(i, seconds=2.0 + i * 0.001, qty=0.001)
        for i in range(2, AGG_TRADES_MAX_LIMIT + 2)
    ]
    source = _FakeSource([late_full])
    report = PassiveTapeCollector(
        effect_store=store, source=source, max_pages_per_order=1
    ).collect_once(NOW + timedelta(seconds=40))

    assert report.errors == ()
    assert report.advanced == 1
    row = store.read_passive_order(COID)
    assert row.state.last_aggregate_id == AGG_TRADES_MAX_LIMIT + 1
    assert row.coverage_as_of == before.coverage_as_of


def test_page_budget_leaves_backlog_for_the_next_tick(tmp_path):
    store = _store(tmp_path)
    _accept(store, queue=10_000.0)
    pages = []
    for page_index in range(3):
        start = page_index * AGG_TRADES_MAX_LIMIT + 1
        pages.append([
            _agg(i, seconds=1 + i * 0.0001, qty=0.0001)
            for i in range(start, start + AGG_TRADES_MAX_LIMIT)
        ])
    source = _FakeSource(pages)
    collector = PassiveTapeCollector(effect_store=store, source=source, max_pages_per_order=2)

    report = collector.collect_once(NOW + timedelta(seconds=60))

    assert report.pages_fetched == 2 and len(source.calls) == 2
    row = store.read_passive_order(COID)
    assert row.state.last_aggregate_id == 2 * AGG_TRADES_MAX_LIMIT
    # coverage 는 마지막 aggregate 시각에 정지(backlog 잔존 — 다음 tick 이 이어받는다)
    assert row.coverage_as_of < NOW + timedelta(seconds=60)
    assert row.working is True


def test_empty_tape_advances_coverage_and_expires_past_deadline(tmp_path):
    store = _store(tmp_path)
    _accept(store, deadline_s=30.0)
    source = _FakeSource([[]])
    collector = PassiveTapeCollector(effect_store=store, source=source)

    report = collector.collect_once(NOW + timedelta(seconds=60))  # deadline(30s) 경과

    assert report.terminals == 1
    row = store.read_passive_order(COID)
    assert row.working is False and row.terminal_reason == "expired"
    assert row.state.filled_quantity == 0.0


def test_cancel_cutoff_counts_pre_request_but_never_post_request_fills(tmp_path):
    store = _store(tmp_path)
    _accept(store, queue=5.0)
    cancel_at = NOW + timedelta(seconds=5)
    assert store.cancel_passive_order(
        COID, reason="invalidation", expected_version=0, requested_at=cancel_at
    ) is False
    source = _FakeSource(
        [[
            _agg(1, seconds=2, qty=5.0),  # clears queue before cancel, fills none
            _agg(2, seconds=6, qty=1.0),  # would fill, but is after the latched cutoff
        ]]
    )

    report = PassiveTapeCollector(effect_store=store, source=source).collect_once(
        NOW + timedelta(seconds=10)
    )

    assert report.terminals == 1
    row = store.read_passive_order(COID)
    assert row.working is False
    assert row.terminal_reason == "canceled:invalidation"
    assert row.state.filled_quantity == 0.0
    assert row.state.last_aggregate_id == 2  # coverage includes the first post-cutoff proof


def test_full_fill_closes_terminal_filled(tmp_path):
    store = _store(tmp_path)
    _accept(store, queue=1.0)  # 요청 2.0, 큐 1.0
    source = _FakeSource([[_agg(5, seconds=2, qty=4.0)]])  # 큐 1 소비 후 2.0 충전
    collector = PassiveTapeCollector(effect_store=store, source=source)

    report = collector.collect_once(NOW + timedelta(seconds=10))

    assert report.terminals == 1
    row = store.read_passive_order(COID)
    assert row.working is False and row.terminal_reason == "filled"
    assert row.state.filled_quantity == 2.0


def test_tape_gap_freezes_the_order_and_blocks_the_symbol(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    # cursor 를 5 로 전진시킨 뒤 7 부터 오는 batch = gap
    source = _FakeSource([[_agg(5, seconds=1)], [_agg(7, seconds=2)]])
    collector = PassiveTapeCollector(effect_store=store, source=source, max_pages_per_order=1)

    collector.collect_once(NOW + timedelta(seconds=5))  # cursor=5 (full_page 아님 → stop)
    report = collector.collect_once(NOW + timedelta(seconds=15))  # 7 도착 → gap

    assert report.conflicts == 1
    row = store.read_passive_order(COID)
    assert row.working is True  # 추정 terminal 금지
    assert row.coverage_state.startswith("conflict:")
    assert store.passive_tape_conflict_symbols() == frozenset({"BTCUSDT"})
    # 동결 후 tick 은 그 행을 건드리지 않는다(침묵 복구 금지)
    report3 = collector.collect_once(NOW + timedelta(seconds=25))
    assert report3.skipped_conflict_frozen == 1 and report3.pages_fetched == 0


def test_conflict_cas_miss_is_logged_and_reported_for_retry(tmp_path, caplog):
    store = _store(tmp_path)
    _accept(store)

    class _ConflictCasMissStore(SqliteEffectStore):
        def mark_passive_coverage_conflict(self, *args, **kwargs):
            return False

    racing_store = _ConflictCasMissStore(tmp_path / "effects.db")
    source = _FakeSource([[_agg(5, seconds=1)], [_agg(7, seconds=2)]])
    collector = PassiveTapeCollector(
        effect_store=racing_store, source=source, max_pages_per_order=1
    )
    collector.collect_once(NOW + timedelta(seconds=5))

    with caplog.at_level(logging.WARNING):
        report = collector.collect_once(NOW + timedelta(seconds=15))

    assert report.conflicts == 0
    assert report.cas_misses == 1
    assert "coverage conflict CAS lost" in caplog.text


def test_second_page_failure_keeps_first_page_progress_without_expiry(tmp_path):
    store = _store(tmp_path)
    _accept(store, deadline_s=30.0, queue=10_000.0)
    full_page = [
        _agg(i, seconds=1 + i * 0.001, qty=0.001) for i in range(1, AGG_TRADES_MAX_LIMIT + 1)
    ]
    source = _FakeSource([full_page, RuntimeError("page-2 transport down")])
    collector = PassiveTapeCollector(effect_store=store, source=source)

    report = collector.collect_once(NOW + timedelta(seconds=120))  # deadline 훨씬 경과

    assert len(report.errors) == 1
    row = store.read_passive_order(COID)
    # 1페이지 진행은 durable, 그러나 coverage 는 그 지점에 멈춰 EXPIRED 를 선언하지 않는다
    assert row.state.last_aggregate_id == AGG_TRADES_MAX_LIMIT
    assert row.working is True and row.terminal_reason is None


def test_cas_race_with_a_concurrent_writer_backs_off(tmp_path):
    store = _store(tmp_path)
    _accept(store)

    class _RacingSource(_FakeSource):
        def __init__(self, store):
            super().__init__([[_agg(3, seconds=1)]])
            self._race_store = store
            self._raced = False

        def agg_trades(self, symbol, **kwargs):
            if not self._raced:
                self._raced = True
                # Fetch 도중 entry lane 이 future cutoff를 latch(working 유지+버전 소모) —
                # 이 collector snapshot은 물러나고 새 버전/cutoff로 재시작해야 한다.
                assert self._race_store.cancel_passive_order(
                    COID,
                    reason="kill",
                    expected_version=0,
                    requested_at=NOW + timedelta(seconds=5),
                ) is False
            return super().agg_trades(symbol, **kwargs)

    # collect_once가 진입 시점 row(version=0)를 쥔 뒤 fetch 안에서 latch(version=1)가 낀다.
    source = _RacingSource(store)
    collector = PassiveTapeCollector(effect_store=store, source=source)
    report = collector.collect_once(NOW + timedelta(seconds=5))

    # stale advance는 CAS miss. Working row와 latch는 보존되어 restart collector가 cutoff까지
    # coverage를 전진하고, 그 뒤에만 terminal cancel이 가능하다.
    assert report.advanced == 0
    assert report.cas_misses == 1
    pending = store.read_passive_order(COID)
    assert pending.working is True and pending.version == 1
    resumed = PassiveTapeCollector(
        effect_store=SqliteEffectStore(tmp_path / "effects.db"),
        source=_FakeSource([[]]),
    ).collect_once(NOW + timedelta(seconds=5))
    assert resumed.advanced == 1
    covered = store.read_passive_order(COID)
    assert store.cancel_passive_order(
        COID,
        reason="changed",
        expected_version=covered.version,
        requested_at=NOW + timedelta(seconds=5),
    )
    terminal = store.read_passive_order(COID)
    assert terminal.terminal_reason == "canceled:kill"
    assert terminal.state.filled_quantity == 0.0
    row = store.read_passive_order(COID)
    assert row.working is False and row.terminal_reason == "canceled:kill"


def test_tick_deadline_bounds_requests_and_round_robins_deferred_orders(tmp_path):
    store = _store(tmp_path)
    _accept(store, client_order_id="entry-a", symbol="BTCUSDT")
    _accept(store, client_order_id="entry-b", symbol="ETHUSDT")
    clock = [0.0]

    class _BudgetSource(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            result = super().agg_trades(symbol, **kwargs)
            clock[0] = 6.0
            return result

    source = _BudgetSource([[], []])
    collector = PassiveTapeCollector(
        effect_store=store,
        source=source,
        request_timeout_seconds=10.0,
        monotonic=lambda: clock[0],
    )

    first = collector.collect_once(NOW, deadline_monotonic=15.0)
    assert first.pages_fetched == 1
    assert first.deadline_deferred == 1
    assert [call[0] for call in source.calls] == ["BTCUSDT"]

    clock[0] = 0.0
    second = collector.collect_once(
        NOW + timedelta(seconds=10), deadline_monotonic=15.0
    )
    assert second.pages_fetched == 1
    assert [call[0] for call in source.calls] == ["BTCUSDT", "ETHUSDT"]


def test_concurrent_collect_once_is_skipped_without_overlapping_source_calls(tmp_path):
    store = _store(tmp_path)
    _accept(store)
    entered = threading.Event()
    release = threading.Event()

    class _BlockingSource(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            entered.set()
            assert release.wait(timeout=2.0)
            return super().agg_trades(symbol, **kwargs)

    source = _BlockingSource([[]])
    collector = PassiveTapeCollector(effect_store=store, source=source)
    first_result = []
    worker = threading.Thread(
        target=lambda: first_result.append(collector.collect_once(NOW)),
        daemon=True,
    )
    worker.start()
    assert entered.wait(timeout=1.0)

    overlapping = collector.collect_once(NOW + timedelta(seconds=1))

    assert overlapping.overlap_skipped == 1
    assert len(source.calls) == 0  # blocked call records only after release
    release.set()
    worker.join(timeout=2.0)
    assert not worker.is_alive()
    assert first_result[0].pages_fetched == 1


@pytest.fixture
def measurement_lane(tmp_path):
    """Every persistent component is explicitly rooted in pytest's temp directory."""
    clock = [NOW]
    effects = _store(tmp_path)
    measurements = SqlitePassiveMeasurementStore(
        tmp_path / "measurements.db", knowledge_clock=lambda: clock[0],
    )
    yield effects, measurements, clock
    measurements.close()
    effects.close()


def _open_measurement(store, *, observation_id="measure-1", deadline_s=30, symbol="BTCUSDT"):
    spec = PassiveMeasurementSpec(
        observation_id=observation_id, symbol=symbol, side=Side.LONG,
        requested_quantity=2.0, limit_price=100.0, accepted_at=NOW,
        deadline=NOW + timedelta(seconds=deadline_s),
        decision_book=ShadowBook(
            bids=(ShadowLevel(100.0, 1.0),), asks=(ShadowLevel(102.0, 10.0),),
            source_frame_id="decision-actual", as_of=NOW,
        ),
        context_key="test:model-context", taker_fee_rate=0.001,
        maker_fee_rate=0.0002, latency_adverse_move_bps=0.0,
    )
    assert store.open(spec, available_at=NOW)
    return spec


def _depth(seconds, *, ask=104.0, quantity=10.0):
    return OrderBookSnapshot(
        last_update_id=123, bids=(BookLevel(100.0, 10.0),),
        asks=(BookLevel(ask, quantity),), received_at=NOW + timedelta(seconds=seconds),
    )


class _DepthSource:
    def __init__(self, *depths):
        self.depths = list(depths)
        self.calls = []

    def depth(self, symbol, limit):
        self.calls.append((symbol, limit))
        assert self.depths, "unexpected extra depth request"
        return self.depths.pop(0)


def _measurement_collector(lane, source, **kwargs):
    effects, measurements, clock = lane
    return PassiveTapeCollector(
        effect_store=effects, source=source, measurement_store=measurements,
        knowledge_clock=lambda: clock[0], **kwargs,
    )


def test_taker_candidate_measurement_runs_without_working_effects(measurement_lane):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    source = _FakeSource([[]])
    depth = _DepthSource(_depth(32))

    report = _measurement_collector(measurement_lane, source, book_source=depth).collect_once(clock[0])

    row = measurements.read(spec.observation_id)
    assert report.polled_orders == report.advanced == report.conflicts == 0
    assert report.polled_measurements == report.measurement_completed == 1
    assert row.status == "completed" and row.sample.filled_quantity == 0
    assert row.sample.initial_taker_price == 102
    assert row.sample.fallback_taker_price == 104
    assert effects.working_passive_orders() == ()
    assert effects.passive_tape_conflict_symbols() == frozenset()
    assert source.calls == [("BTCUSDT", None, NOW)]


def test_measurement_full_fill_keeps_raw_tape_through_original_markout_horizon(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    source = _FakeSource([
        [_agg(1, seconds=2, qty=3)],
        [_agg(2, seconds=20, price=95, buyer_is_maker=False)],
        [_agg(3, seconds=30, price=94), _agg(4, seconds=31, price=50)],
    ])
    collector = _measurement_collector(measurement_lane, source)
    for tick in (10, 25):
        clock[0] = NOW + timedelta(seconds=tick)
        report = collector.collect_once(clock[0])
        row = measurements.read(spec.observation_id)
        assert report.measurement_completed == 0 and not row.state.closed
        assert row.state.tape_state.filled_quantity == 2.0
    clock[0] = NOW + timedelta(seconds=32)
    report = collector.collect_once(clock[0])

    row = measurements.read(spec.observation_id)
    assert report.measurement_completed == 1
    assert row.sample.worst_markout_bps == pytest.approx(-600)
    assert row.state.spec.deadline == spec.deadline
    assert source.calls[1:] == [("BTCUSDT", 2, None), ("BTCUSDT", 3, None)]
    assert collector.collect_once(clock[0]).polled_measurements == 0


def test_partial_measurement_uses_actual_depth_receipt_and_availability_not_tick(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    received = NOW + timedelta(seconds=35)
    aggregate = replace(_agg(1, seconds=20, qty=2), available_at=NOW + timedelta(seconds=36))
    depth = _DepthSource(_depth(35, ask=106))
    report = _measurement_collector(
        measurement_lane, _FakeSource([[aggregate]]), book_source=depth,
    ).collect_once(clock[0])

    row = measurements.read(spec.observation_id)
    assert report.measurement_errors == () and report.measurement_completed == 1
    assert row.state.completion_book.as_of == received
    assert row.sample.filled_quantity == 1.0 and row.sample.fallback_taker_price == 106
    assert row.available_at >= aggregate.available_at
    assert row.evaluation_at >= aggregate.available_at
    assert row.as_of >= received


def test_measurement_backlog_stages_first_depth_and_restarts_without_reselection(measurement_lane, tmp_path):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    full = [replace(_agg(i, seconds=1 + i / 1000, qty=0.0001), available_at=clock[0])
            for i in range(1, AGG_TRADES_MAX_LIMIT + 1)]
    depth = _DepthSource(_depth(32, ask=104))
    first = _measurement_collector(
        measurement_lane, _FakeSource([full]), book_source=depth, max_pages_per_order=1,
    ).collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert first.measurement_deferred == 1 and row.status == "pending"
    assert row.state.coverage_as_of == full[-1].event_time
    assert row.completion_book.as_of == NOW + timedelta(seconds=32)
    assert not row.state.closed

    reopened = SqlitePassiveMeasurementStore(tmp_path / "measurements.db", knowledge_clock=lambda: clock[0])
    try:
        clock[0] = NOW + timedelta(seconds=40)
        later_depth = _DepthSource(_depth(40, ask=108))
        source = _FakeSource([[_agg(1001, seconds=20, qty=0.001)]])
        report = PassiveTapeCollector(
            effect_store=effects, measurement_store=reopened, source=source,
            book_source=later_depth, knowledge_clock=lambda: clock[0],
        ).collect_once(clock[0])
        closed = reopened.read(spec.observation_id)
        assert report.measurement_completed == 1 and report.measurement_errors == ()
        assert source.calls == [("BTCUSDT", 1001, None)]
        assert later_depth.calls == []
        assert closed.sample.fallback_taker_price == 104
        assert closed.state.completion_book.as_of == NOW + timedelta(seconds=32)
    finally:
        reopened.close()


def test_measurement_full_page_at_inclusive_deadline_cannot_hide_tail_markout(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    full = [_agg(i, seconds=30, qty=3 if i == 1 else 0.001)
            for i in range(1, AGG_TRADES_MAX_LIMIT + 1)]
    source = _FakeSource([full, [_agg(1001, seconds=30, price=90)]])
    collector = _measurement_collector(
        measurement_lane, source, book_source=_DepthSource(_depth(31)), max_pages_per_order=1,
    )
    first = collector.collect_once(clock[0])
    assert first.measurement_completed == 0
    assert measurements.read(spec.observation_id).status == "pending"
    second = collector.collect_once(clock[0])
    assert second.measurement_completed == 1
    assert measurements.read(spec.observation_id).sample.worst_markout_bps == pytest.approx(-1000)


def test_measurement_shared_budget_counts_depth_and_defers_tape_without_request(measurement_lane):
    effects, measurements, clock = measurement_lane
    _accept(effects, deadline_s=300)
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    elapsed = [0.0]

    class BudgetTape(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            page = super().agg_trades(symbol, **kwargs)
            elapsed[0] += 6.0
            return page

    class BudgetDepth(_DepthSource):
        def depth(self, symbol, limit):
            book = super().depth(symbol, limit)
            elapsed[0] += 6.0
            return book

    source = BudgetTape([[]])
    depth = BudgetDepth(_depth(32))
    report = _measurement_collector(
        measurement_lane, source, book_source=depth,
        request_timeout_seconds=10, monotonic=lambda: elapsed[0],
    ).collect_once(clock[0], deadline_monotonic=20.0)
    assert report.pages_fetched == report.measurement_books_fetched == 1
    assert report.measurement_pages_fetched == 0 and report.measurement_deferred == 1
    assert len(source.calls) == len(depth.calls) == 1
    assert measurements.read(spec.observation_id).state.coverage_as_of == NOW


def test_measurement_request_must_fit_whole_shared_timeout(measurement_lane):
    _, measurements, clock = measurement_lane
    _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    source, depth = _FakeSource([]), _DepthSource(_depth(31))
    report = _measurement_collector(
        measurement_lane, source, book_source=depth,
        request_timeout_seconds=10, monotonic=lambda: 0,
    ).collect_once(clock[0], deadline_monotonic=9.99)
    assert report.measurement_deferred == 1
    assert source.calls == depth.calls == []


def test_measurement_cursor_is_fair_when_earlier_completed_rows_disappear(measurement_lane):
    _, measurements, clock = measurement_lane
    for name in ("a", "b", "c"):
        _open_measurement(measurements, observation_id=name)
    clock[0] = NOW + timedelta(seconds=10)
    elapsed = [0.0]

    class BudgetSource(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            result = super().agg_trades(symbol, **kwargs)
            elapsed[0] += 6
            return result

    collector = _measurement_collector(
        measurement_lane, BudgetSource([[], [], []]),
        monotonic=lambda: elapsed[0], request_timeout_seconds=10,
    )
    first = collector.collect_once(clock[0], deadline_monotonic=15)
    assert first.measurement_advanced == 1 and first.measurement_deferred == 2
    assert measurements.mark_unmeasured("a", 1, "test removed", available_at=clock[0])
    elapsed[0] = 0
    collector.collect_once(clock[0], deadline_monotonic=15)
    assert measurements.read("b").version == 1
    assert measurements.read("c").version == 0
    elapsed[0] = 0
    collector.collect_once(clock[0], deadline_monotonic=15)
    assert measurements.read("c").version == 1


def test_measurement_gap_freezes_only_measurement_and_records_failure(measurement_lane):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    source = _FakeSource([[_agg(5, seconds=1)], [_agg(7, seconds=2)]])
    collector = _measurement_collector(measurement_lane, source)
    clock[0] = NOW + timedelta(seconds=5)
    collector.collect_once(clock[0])
    clock[0] = NOW + timedelta(seconds=10)
    report = collector.collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert report.measurement_unmeasured == 1 and "gap" in report.measurement_errors[0][1]
    assert row.status == "unmeasured" and "gap" in row.reason
    assert row.state.tape_state.last_aggregate_id == 5 and row.sample is None
    assert effects.passive_tape_conflict_symbols() == frozenset()
    assert report.conflicts == 0 and effects.working_passive_orders() == ()
    assert collector.collect_once(clock[0]).polled_measurements == 0


def test_measurement_24h_recovery_freezes_without_fetching_or_blocking_risk(measurement_lane):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(hours=24, seconds=1)
    source = _FakeSource([])
    report = _measurement_collector(measurement_lane, source).collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert report.measurement_unmeasured == 1 and "24h" in row.reason
    assert source.calls == [] and row.sample is None
    assert effects.passive_tape_conflict_symbols() == frozenset()


def test_measurement_cas_race_restarts_from_durable_cursor_without_duplicate_advance(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=10)
    aggregate = _agg(1, seconds=2, qty=1)

    class RacingSource(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            assert measurements.advance(
                spec.observation_id, 0, (aggregate,), clock[0], available_at=clock[0],
            )
            return super().agg_trades(symbol, **kwargs)

    report = _measurement_collector(measurement_lane, RacingSource([[aggregate]])).collect_once(clock[0])
    assert report.measurement_cas_misses == 1 and report.measurement_advanced == 0
    source = _FakeSource([[_agg(2, seconds=11, qty=1)]])
    clock[0] = NOW + timedelta(seconds=15)
    _measurement_collector(measurement_lane, source).collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert source.calls == [("BTCUSDT", 2, None)]
    assert row.state.tape_state.filled_quantity == 1 and row.version == 2
    assert len(measurements.revisions(spec.observation_id)) == 3


@pytest.mark.parametrize("received_seconds", [None, 29])
def test_measurement_never_stamps_missing_or_predeadline_depth_as_current(measurement_lane, received_seconds):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    depth = _depth(29)
    if received_seconds is None:
        depth = replace(depth, received_at=None)
    source = _FakeSource([])
    report = _measurement_collector(
        measurement_lane, source, book_source=_DepthSource(depth),
    ).collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert report.measurement_errors
    assert row.sample is None and row.completion_book is None and source.calls == []
    assert row.status == ("unmeasured" if received_seconds is None else "pending")


def test_first_thin_completion_depth_is_permanently_unmeasured(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    depths = _DepthSource(_depth(31, quantity=0.1), _depth(40, quantity=10))
    collector = _measurement_collector(measurement_lane, _FakeSource([[]]), book_source=depths)
    report = collector.collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert report.measurement_unmeasured == 1 and row.status == "unmeasured"
    assert row.state.unevaluable_reason == "residual_taker_unmeasured" and row.sample is None
    collector.collect_once(NOW + timedelta(seconds=40))
    assert len(depths.calls) == 1


def test_measurement_original_deadline_survives_actual_order_cancellation(measurement_lane):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    _accept(effects, queue=1)
    assert not effects.cancel_passive_order(
        COID, reason="invalidation", expected_version=0, requested_at=NOW + timedelta(seconds=5),
    )
    clock[0] = NOW + timedelta(seconds=10)
    source = _FakeSource([[], [_agg(1, seconds=8, qty=3)]])
    report = _measurement_collector(measurement_lane, source).collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert report.terminals == 1 and effects.read_passive_order(COID).state.filled_quantity == 0
    assert row.state.tape_state.filled_quantity == 2 and row.status == "pending"
    assert row.state.spec.deadline == spec.deadline


@pytest.mark.parametrize("get_seconds", [7.1, DEFAULT_TIMEOUT_SECONDS])
@pytest.mark.parametrize("historical_budget", [False, True])
def test_actual_default_budget_preserves_order_first_measurement_progress(
    measurement_lane, monkeypatch, get_seconds, historical_budget,
):
    effects, measurements, clock = measurement_lane
    for index in range(3):
        _accept(effects, client_order_id=f"order-{index}", queue=1000)
    spec = _open_measurement(measurements, symbol="ETHUSDT")
    clock[0] = NOW + timedelta(seconds=10)
    elapsed = [0.0]

    class FullTimeoutSource(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            result = super().agg_trades(symbol, **kwargs)
            elapsed[0] += get_seconds
            return result

    order_advance = effects.advance_passive_order
    measurement_advance = measurements.advance

    def timed_order_advance(*args, **kwargs):
        result = order_advance(*args, **kwargs)
        elapsed[0] += 0.2  # finite DB processing inside the same tick deadline
        return result

    def timed_measurement_advance(*args, **kwargs):
        result = measurement_advance(*args, **kwargs)
        elapsed[0] += 0.2
        return result

    monkeypatch.setattr(effects, "advance_passive_order", timed_order_advance)
    monkeypatch.setattr(measurements, "advance", timed_measurement_advance)
    source = FullTimeoutSource([[], [], [], []])
    collector = _measurement_collector(
        measurement_lane, source, monotonic=lambda: elapsed[0],
    )
    budget = 15.0 if historical_budget else DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS
    for expected_version in (1, 2):
        elapsed[0] = 0
        start = len(source.calls)
        report = collector.collect_once(clock[0], deadline_monotonic=budget)
        assert report.pages_fetched == 1
        assert report.deadline_deferred == 2
        assert elapsed[0] <= budget
        if historical_budget:
            # The former 15s lane cannot reserve two actual 8s request slots;
            # after a 7.1s working GET even the first cost request is impossible.
            assert report.measurement_pages_fetched == 0
            assert report.measurement_deferred == 1
            assert measurements.read(spec.observation_id).version == 0
            assert [call[0] for call in source.calls[start:]] == ["BTCUSDT"]
        else:
            assert report.measurement_pages_fetched == 1
            assert measurements.read(spec.observation_id).version == expected_version
            assert [call[0] for call in source.calls[start:]] == ["BTCUSDT", "ETHUSDT"]
    assert effects.read_passive_order("order-0").version == 1
    assert effects.read_passive_order("order-1").version == 1
    assert effects.read_passive_order("order-2").version == 0


def test_complete_original_horizon_needs_no_tape_to_reach_later_depth(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)
    first = _measurement_collector(measurement_lane, _FakeSource([[]])).collect_once(clock[0])
    assert first.measurement_deferred == 1
    assert measurements.read(spec.observation_id).state.unevaluable_reason == "completion_book_missing"
    # Even a very late book must not restart an already completed tape window.
    clock[0] = NOW + timedelta(hours=25)
    late_depth = replace(_depth(32), received_at=clock[0])
    source = _FakeSource([AssertionError("no tape after complete original cutoff")])
    report = _measurement_collector(
        measurement_lane, source, book_source=_DepthSource(late_depth),
    ).collect_once(clock[0])
    assert report.measurement_completed == 1 and report.measurement_errors == ()
    assert source.calls == []
    row = measurements.read(spec.observation_id)
    assert row.state.completion_book.as_of == clock[0]
    assert row.state.coverage_as_of == NOW + timedelta(seconds=31)
    assert row.as_of == row.state.coverage_as_of


@pytest.mark.parametrize("staged_backlog", [False, True])
def test_later_completion_book_preserves_proven_tape_watermark(measurement_lane, staged_backlog):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements, deadline_s=10)
    clock[0] = NOW + timedelta(seconds=30 if staged_backlog else 20)
    if staged_backlog:
        full = [_agg(i, seconds=i / 50, qty=0.001)
                for i in range(1, AGG_TRADES_MAX_LIMIT + 1)]
        _measurement_collector(
            measurement_lane, _FakeSource([full]), book_source=_DepthSource(_depth(30)),
            max_pages_per_order=1,
        ).collect_once(clock[0])
    else:
        _measurement_collector(measurement_lane, _FakeSource([[]])).collect_once(clock[0])
    before = measurements.read(spec.observation_id)
    assert before.status == "pending" and before.coverage_complete is not staged_backlog
    assert before.state.coverage_as_of == NOW + timedelta(seconds=20)

    clock[0] = NOW + timedelta(seconds=30)
    source = _FakeSource([AssertionError("tape horizon is already complete")])
    report = _measurement_collector(
        measurement_lane, source, book_source=_DepthSource(_depth(30)),
    ).collect_once(clock[0])

    row = measurements.read(spec.observation_id)
    assert report.measurement_completed == 1 and report.measurement_errors == ()
    assert row.status == "completed" and source.calls == []
    assert row.state.spec.deadline == NOW + timedelta(seconds=10)
    assert row.state.coverage_as_of == before.state.coverage_as_of
    assert row.as_of == NOW + timedelta(seconds=20)
    assert row.state.completion_book.as_of == NOW + timedelta(seconds=30)
    assert row.evaluation_at >= row.state.completion_book.as_of
    assert row.available_at >= row.state.completion_book.as_of


def test_full_page_crossing_original_cutoff_closes_without_fetching_posthorizon_tail(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=40)
    full = [_agg(i, seconds=1 + i / 25, qty=0.001) for i in range(1, AGG_TRADES_MAX_LIMIT + 1)]
    source = _FakeSource([full, AssertionError("irrelevant posthorizon page")])
    report = _measurement_collector(
        measurement_lane, source, book_source=_DepthSource(_depth(40)),
    ).collect_once(clock[0])
    assert report.measurement_completed == 1 and report.measurement_errors == ()
    assert report.measurement_pages_fetched == 1 and len(source.calls) == 1
    assert measurements.read(spec.observation_id).status == "completed"


def test_measurement_page_two_transport_failure_preserves_first_page_and_freezes_record(measurement_lane):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=10)
    full = [_agg(i, seconds=1 + i / 1000, qty=0.0001) for i in range(1, AGG_TRADES_MAX_LIMIT + 1)]
    report = _measurement_collector(
        measurement_lane, _FakeSource([full, OSError("page two transport failed")]),
    ).collect_once(clock[0])
    row = measurements.read(spec.observation_id)
    assert report.measurement_pages_fetched == report.measurement_advanced == 1
    assert report.measurement_unmeasured == 1 and "page two" in report.measurement_errors[0][1]
    assert row.status == "failed" and row.state.tape_state.last_aggregate_id == 1000
    assert row.state.coverage_as_of == full[-1].event_time and row.sample is None
    assert effects.passive_tape_conflict_symbols() == frozenset()


def test_full_measurement_fill_does_not_bypass_later_cursor_integrity(measurement_lane):
    effects, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=10)
    source = _FakeSource([[_agg(1, seconds=2, qty=3)], [_agg(3, seconds=20, price=90)]])
    collector = _measurement_collector(measurement_lane, source)
    collector.collect_once(clock[0])
    clock[0] = NOW + timedelta(seconds=25)
    report = collector.collect_once(clock[0])
    assert report.measurement_unmeasured == 1
    row = measurements.read(spec.observation_id)
    assert row.status == "unmeasured" and row.sample is None and "gap" in row.reason
    assert effects.passive_tape_conflict_symbols() == frozenset()


def test_measurement_error_cas_miss_cannot_overwrite_concurrent_completion(measurement_lane):
    _, measurements, clock = measurement_lane
    spec = _open_measurement(measurements)
    clock[0] = NOW + timedelta(seconds=31)

    class ConcurrentWinner(_FakeSource):
        def agg_trades(self, symbol, **kwargs):
            assert measurements.advance(
                spec.observation_id, 0, (_agg(1, seconds=2, qty=3),), clock[0], available_at=clock[0],
            )
            raise ValueError("stale fetch integrity failure")

    report = _measurement_collector(measurement_lane, ConcurrentWinner([])).collect_once(clock[0])
    assert report.measurement_cas_misses == 1 and report.measurement_unmeasured == 0
    row = measurements.read(spec.observation_id)
    assert row.status == "completed" and row.version == 1 and row.sample.filled_quantity == 2
