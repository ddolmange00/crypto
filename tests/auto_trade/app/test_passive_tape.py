"""maker E — tape collector 잠금 (설계 SSOT §② RED '입력' 목록의 collector 절반).

잠금 대상: cursor pagination(첫 batch=start_time·이후 from_id=cursor+1·restart N→N+1) ·
full-page backlog 의 coverage 보수 전진(as_of 과잉 전진 금지) · 페이지 예산 · 빈 tape 의
coverage 전진과 deadline 만료 · full fill terminal · reducer fail-closed(gap)의 durable
동결 + 같은 심볼 claim 차단 축 · page-2 실패의 partial-success 금지(1페이지 진행은 durable,
coverage 는 그 지점에 정지) · CAS 경합 후퇴.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Optional, Tuple

import pytest

from auto_trade.app.passive_tape import PassiveTapeCollector
from auto_trade.execute.queue_model import PassiveTapeState
from auto_trade.infra.effect_store import SqliteEffectStore
from auto_trade.observe.models import PublicAggregateTrade
from auto_trade.observe.sources.binance_rest import AGG_TRADES_MAX_LIMIT
from auto_trade.strategy.models import Side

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
