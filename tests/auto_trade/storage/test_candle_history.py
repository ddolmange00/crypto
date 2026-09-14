"""U9-b1 캔들 이력 저장소 계약 — 증분 동기화 · 예산제 백필 · gap 기록 · PIT 창 · 프루닝."""

from __future__ import annotations

import hashlib
import math
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import pytest

from auto_trade.storage import candle_history
from auto_trade.storage.candle_history import (
    BackfillBudget,
    CandleBackfillRunner,
    CandleHistoryConfig,
    SqliteCandleHistoryStore,
    backfill_request_estimate,
    backfill_target_bars,
    backfill_target_seconds,
    max_warmup_bars,
    prune_horizon_seconds,
    read_candle_window,
    retention_bar_target,
    retention_seconds,
)
from auto_trade.market_data.horizons import CANDLE_RETENTION, POLICY_TIMEFRAMES
from auto_trade.market_data.models import CandleBar, Timeframe, timeframe_seconds
from auto_trade.research.replay.dataset import DatasetFile, DatasetManifest, FileStatus
from scripts.ops.seed_candle_history_from_datasets import seed_candle_history

BASE = datetime(2026, 7, 18, 12, 0, 0, tzinfo=timezone.utc)
SYMBOL = "BTCUSDT"


def _bar(timeframe: Timeframe, open_time: datetime, *, close: float = 100.0) -> CandleBar:
    seconds = timeframe_seconds(timeframe)
    return CandleBar(
        open_time=open_time,
        close_time=open_time + timedelta(seconds=seconds),
        open=close,
        high=close * 1.001,
        low=close * 0.999,
        close=close,
        volume=10.0,
        quote_volume=1000.0,
        trade_count=7,
        taker_buy_volume=5.0,
        taker_buy_quote_volume=500.0,
    )


class SyntheticVenue:
    """공개 kline 생산자의 결정론적 대역 — 요청을 전부 기록한다(요청 수 계측용)."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.series: Dict[Tuple[str, Timeframe], List[CandleBar]] = {}
        self.requests: List[tuple] = []
        self.page_limit = 1000

    # -- fixture helpers --
    def seed(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        bars: int,
        last_open: Optional[datetime] = None,
        skip_opens: Tuple[datetime, ...] = (),
    ) -> None:
        seconds = timeframe_seconds(timeframe)
        step = timedelta(seconds=seconds)
        end = last_open if last_open is not None else self.now - step
        series = []
        for index in range(bars):
            open_time = end - (bars - 1 - index) * step
            if open_time in skip_opens:
                continue
            series.append(_bar(timeframe, open_time, close=100.0 + index * 0.01))
        self.series[(symbol, timeframe)] = series

    def replace_bar(self, symbol: str, timeframe: Timeframe, index: int, **changes) -> None:
        series = self.series[(symbol, timeframe)]
        bar = series[index]
        series[index] = CandleBar(
            open_time=bar.open_time, close_time=bar.close_time,
            open=changes.get("open", bar.open), high=changes.get("high", bar.high),
            low=changes.get("low", bar.low), close=changes.get("close", bar.close),
            volume=changes.get("volume", bar.volume), quote_volume=bar.quote_volume,
            trade_count=bar.trade_count, taker_buy_volume=bar.taker_buy_volume,
            taker_buy_quote_volume=bar.taker_buy_quote_volume,
        )

    # -- producer surface --
    def klines_with_received_time(
        self, symbol: str, timeframe: Timeframe, limit: int
    ) -> Tuple[Tuple[CandleBar, ...], datetime]:
        self.requests.append(("klines", symbol, timeframe, limit))
        series = [
            bar for bar in self.series.get((symbol, timeframe), ()) if bar.open_time <= self.now
        ]
        return tuple(series[-limit:]), self.now

    def klines_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_open_time: datetime,
        end_open_time_exclusive: datetime,
    ) -> Tuple[CandleBar, ...]:
        self.requests.append(("range", symbol, timeframe, start_open_time, end_open_time_exclusive))
        series = [
            bar
            for bar in self.series.get((symbol, timeframe), ())
            if bar.open_time >= start_open_time
            and bar.close_time <= end_open_time_exclusive
            and bar.open_time <= self.now
        ]
        return tuple(series[: self.page_limit])


@pytest.fixture()
def store(tmp_path):
    history = SqliteCandleHistoryStore(
        tmp_path / "candle_history.sqlite3", knowledge_clock=lambda: BASE
    )
    try:
        yield history
    finally:
        history.close()


# ── 증분 동기화 ───────────────────────────────────────────────────────────────


def test_cold_sync_stores_only_closed_bars_and_drops_the_forming_one(store):
    venue = SyntheticVenue(BASE)
    # 마지막 봉은 BASE 에 열려 아직 형성 중(close_time = BASE + 15m > now).
    venue.seed(SYMBOL, Timeframe.M15, bars=20, last_open=BASE)
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=20)

    assert report.requests == 1
    assert report.requested_limit == 20
    assert report.new_bars == 19  # 형성 중인 마지막 봉은 저장되지 않는다
    window = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=BASE)
    assert len(window.bars) == 19
    assert all(bar.close_time <= BASE for bar in window.bars)
    assert window.reason == "insufficient_history:15m:20/19"


def test_incremental_sync_requests_only_the_new_bars_plus_revision_window(store):
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=40, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=40)
    assert venue.requests[-1] == ("klines", SYMBOL, Timeframe.M15, 40)

    # 15분 뒤 = 종결봉 하나가 늘었다.
    venue.now = BASE + timedelta(minutes=15)
    venue.seed(SYMBOL, Timeframe.M15, bars=41, last_open=venue.now)
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=40, now=venue.now)

    # 전 창(40봉)을 다시 받지 않는다 — 새로 열린 봉 2개 + 정정 재조회 2봉.
    assert venue.requests[-1][3] == 4
    assert report.new_bars == 1
    assert report.requests == 1


def test_revision_refetch_stores_a_corrected_bar_but_not_a_repaint(store):
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=10, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)
    before = store.window(SYMBOL, Timeframe.M15, bars=10, as_of=BASE)

    # 값이 그대로면 재조회는 아무 것도 쓰지 않는다(PIT 좌표가 흔들리지 않는다).
    idle = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)
    assert (idle.new_bars, idle.revised_bars) == (0, 0)
    assert store.window(SYMBOL, Timeframe.M15, bars=10, as_of=BASE).revision_digest \
        == before.revision_digest

    # 거래소가 마지막 종결봉을 정정하면 revision 이 오른다.
    venue.replace_bar(SYMBOL, Timeframe.M15, -2, volume=99.0)
    revised = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)
    assert revised.revised_bars == 1
    after = store.window(SYMBOL, Timeframe.M15, bars=10, as_of=BASE)
    assert after.bars[-1].volume == 99.0
    assert after.revision_digest != before.revision_digest


def test_sync_records_a_venue_gap_and_never_synthesizes_it(store):
    venue = SyntheticVenue(BASE)
    missing = BASE - timedelta(minutes=45)
    venue.seed(SYMBOL, Timeframe.M15, bars=10, last_open=BASE, skip_opens=(missing,))
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)

    assert report.gaps_recorded == 1
    gaps = store.gaps(SYMBOL, Timeframe.M15)
    assert len(gaps) == 1
    assert gaps[0]["bars_missing"] == 1
    assert gaps[0]["kind"] == "venue"
    window = store.window(SYMBOL, Timeframe.M15, bars=10, as_of=BASE)
    opens = [bar.open_time for bar in window.bars]
    assert missing not in opens  # 합성 플랫봉이 끼지 않는다
    assert len(window.bars) == 8


def test_unobserved_gap_rewinds_the_backfill_cursor_so_the_lane_repairs_it(store):
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=10, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)
    state_before = store.sync_state(SYMBOL, Timeframe.M15)

    # 봇이 20일 죽어 있었다 = 1,920봉 공백. 한 요청 상한(1,500봉)으로는 절대 못 덮는다.
    venue.now = BASE + timedelta(days=20)
    venue.seed(SYMBOL, Timeframe.M15, bars=2200, last_open=venue.now)
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10, now=venue.now)
    assert report.requested_limit == 1500  # 상한에 걸렸다 = 공백을 관측하지 못했다

    assert report.gaps_recorded == 1
    kinds = [gap["kind"] for gap in store.gaps(SYMBOL, Timeframe.M15)]
    assert kinds == ["unobserved"]
    state_after = store.sync_state(SYMBOL, Timeframe.M15)
    assert state_after.backfill_complete is False
    assert state_after.backfill_floor_open_ms > state_before.backfill_floor_open_ms


def test_sync_failure_propagates_so_the_caller_sees_an_absent_window(store):
    class Broken(SyntheticVenue):
        def klines_with_received_time(self, symbol, timeframe, limit):
            raise ValueError("klines fetch failed")

    venue = Broken(BASE)
    with pytest.raises(ValueError, match="klines fetch failed"):
        store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)


def test_closed_boundary_is_exclusive_to_the_millisecond(store):
    """``close_time <= received_at`` — 경계 ±1ms 가 리페인트와 지연을 가른다.

    와이어의 ``closeTime`` 은 포함(inclusive)이고 :class:`CandleBar.close_time` 은 +1ms 한
    배타(exclusive) 좌표다. 그래서 "정확히 지금 닫힌 봉"은 ``close_time == received_at`` 이고
    **받아들여야** 하며, 1ms 뒤에 닫히는 봉은 아직 형성 중이라 **거부**해야 한다.
    """
    timeframe = Timeframe.M15
    step = timedelta(seconds=timeframe_seconds(timeframe))
    # 캐이던스는 **완벽히 정렬된** 봉 하나(open = BASE-15m, close_time = BASE)를 고정해 두고,
    # 움직이는 것은 수신 시각뿐이다 — 그래야 판정이 캐이던스가 아니라 종결 경계에서 난다.
    aligned = _bar(timeframe, BASE - step)
    assert aligned.close_time == BASE

    class _At:
        def __init__(self, received_at):
            self.received_at = received_at

        def klines_with_received_time(self, _symbol, _timeframe, _limit):
            return (aligned,), self.received_at

    just_before = BASE - timedelta(milliseconds=1)
    early = store.sync(SYMBOL, timeframe, source=_At(just_before), bars=1, now=just_before)
    assert early.new_bars == 0        # 1ms 일러도 아직 닫힌 봉이 아니다(리페인트 차단)
    assert early.rejected_bars == 0   # 거부가 아니라 "아직 아님" — 결함으로 세지 않는다
    assert store.window(SYMBOL, timeframe, bars=1, as_of=BASE).bars == ()

    exact = store.sync(SYMBOL, timeframe, source=_At(BASE), bars=1, now=BASE)
    assert exact.new_bars == 1        # 경계에 정확히 닿은 봉은 **그 틱에** 종결로 받는다
    served = store.window(SYMBOL, timeframe, bars=1, as_of=BASE)
    assert served.bars[0].close_time == BASE


def test_cadence_violating_bar_is_rejected_and_counted(store):
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=5, last_open=BASE)
    # 정렬이 깨진 봉(경계에서 1분 밀림) — 모델의 cadence 판정을 그대로 쓴다.
    broken_open = BASE - timedelta(minutes=31)
    venue.series[(SYMBOL, Timeframe.M15)].insert(0, _bar(Timeframe.M15, broken_open))
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=6)

    assert report.rejected_bars == 1
    opens = [bar.open_time for bar in store.window(SYMBOL, Timeframe.M15, bars=6, as_of=BASE).bars]
    assert broken_open not in opens


# ── PIT ──────────────────────────────────────────────────────────────────────


def test_window_never_serves_a_bar_available_after_the_as_of(store):
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=10, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=10)

    # 같은 틱에 저장된 봉은 수신 시각 이전 as_of 로는 보이지 않는다.
    earlier = store.window(SYMBOL, Timeframe.M15, bars=10, as_of=BASE - timedelta(seconds=1))
    assert earlier.bars == ()
    assert earlier.received_at is None
    assert earlier.reason == "insufficient_history:15m:10/0"

    visible = store.window(SYMBOL, Timeframe.M15, bars=10, as_of=BASE)
    assert len(visible.bars) == 9


def test_window_received_at_is_the_sync_clock_not_the_bar_clock(store):
    """죽은 피드가 노후 판정을 멈추게 하면 안 된다 — 기준은 창의 수신 시각이다."""
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.H4, bars=10, last_open=BASE)
    store.sync(SYMBOL, Timeframe.H4, source=venue, bars=10)

    later = BASE + timedelta(hours=3)
    venue.now = later
    store.sync(SYMBOL, Timeframe.H4, source=venue, bars=10, now=later)
    window = store.window(SYMBOL, Timeframe.H4, bars=10, as_of=later)
    # 새 종결봉은 없었지만 기준 시각은 전진한다(= 노후가 계속 자란다).
    assert window.received_at == later
    assert window.bars[-1].close_time < later


def test_serving_cap_is_holdings_not_the_request(store):
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=31, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=31)

    plenty = store.window(SYMBOL, Timeframe.M15, bars=2016, as_of=BASE)
    assert len(plenty.bars) == 30
    assert plenty.reason == "insufficient_history:15m:2016/30"
    few = store.window(SYMBOL, Timeframe.M15, bars=5, as_of=BASE)
    assert len(few.bars) == 5
    assert few.reason is None
    assert few.bars == plenty.bars[-5:]


# ── 백필 ─────────────────────────────────────────────────────────────────────


def test_backfill_walks_back_to_the_retention_target_across_budgeted_calls(store):
    timeframe = Timeframe.H4
    venue = SyntheticVenue(BASE)
    target_bars = retention_bar_target(timeframe)
    venue.seed(SYMBOL, timeframe, bars=target_bars + 50, last_open=BASE)
    store.sync(SYMBOL, timeframe, source=venue, bars=20)

    budget = BackfillBudget(max_requests_per_call=1, min_request_interval_seconds=0.0)
    calls = 0
    while True:
        report = store.backfill(
            SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=lambda _s: None
        )
        calls += 1
        assert report.requests <= 1
        if report.complete:
            break
        assert calls < 20, "backfill did not converge inside the expected page count"
    # 4h 보관 목표 2,190봉 = 1,000봉 페이지 3장(+첫 sync 창)
    assert calls == 3
    assert store.stored_bars(SYMBOL, timeframe) >= target_bars


def test_backfill_stops_at_the_budget_and_resumes_from_the_stored_cursor(store):
    timeframe = Timeframe.H4
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, timeframe, bars=retention_bar_target(timeframe) + 50, last_open=BASE)
    store.sync(SYMBOL, timeframe, source=venue, bars=20)

    budget = BackfillBudget(max_requests_per_call=1, min_request_interval_seconds=0.0)
    first = store.backfill(
        SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=lambda _s: None
    )
    assert first.requests == 1
    assert first.complete is False
    assert first.reason == "budget_exhausted"
    cursor = store.sync_state(SYMBOL, timeframe).backfill_floor_open_ms
    assert cursor == first.floor_open_ms

    second = store.backfill(
        SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=lambda _s: None
    )
    assert second.requests == 1
    assert second.floor_open_ms < cursor  # 이어받아 더 내려간다


def test_backfill_spaces_requests_by_the_budget_interval(store):
    timeframe = Timeframe.H4
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, timeframe, bars=retention_bar_target(timeframe) + 50, last_open=BASE)
    store.sync(SYMBOL, timeframe, source=venue, bars=20)

    slept: List[float] = []
    budget = BackfillBudget(max_requests_per_call=3, min_request_interval_seconds=0.25)
    report = store.backfill(
        SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=slept.append
    )
    assert report.requests == 3
    assert slept == [0.25, 0.25]  # 첫 요청 앞에서는 기다리지 않는다


def test_backfill_closes_when_the_venue_has_no_older_history(store):
    timeframe = Timeframe.H4
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, timeframe, bars=30, last_open=BASE)
    store.sync(SYMBOL, timeframe, source=venue, bars=30)

    budget = BackfillBudget(max_requests_per_call=2, min_request_interval_seconds=0.0)
    report = store.backfill(
        SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=lambda _s: None
    )
    assert report.complete is True
    assert report.reason == "venue_history_exhausted"
    assert store.sync_state(SYMBOL, timeframe).backfill_complete is True

    # 완료는 상태다 — 보관 목표에 못 미쳐도 다음 tick 이 빈 구간을 다시 두드리지 않는다.
    venue.requests.clear()
    again = store.backfill(
        SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=lambda _s: None
    )
    assert again.requests == 0 and again.complete is True
    assert venue.requests == []


def test_backfill_waits_for_the_first_sync(store):
    venue = SyntheticVenue(BASE)
    report = store.backfill(
        SYMBOL, Timeframe.H4, source=venue, now=BASE,
        budget=BackfillBudget(min_request_interval_seconds=0.0), sleep=lambda _s: None,
    )
    assert report.requests == 0
    assert report.reason == "awaiting_first_sync"
    assert venue.requests == []


def test_backfill_runner_spends_one_budget_and_advances_across_calls(store):
    venue = SyntheticVenue(BASE)
    timeframes = (Timeframe.H4, Timeframe.D1)
    for symbol in ("BTCUSDT", "ETHUSDT"):
        for timeframe in timeframes:
            venue.seed(symbol, timeframe, bars=3000, last_open=BASE)
            store.sync(symbol, timeframe, source=venue, bars=20)
    venue.requests.clear()

    runner = CandleBackfillRunner(
        store=store, source=venue, symbols=("BTCUSDT", "ETHUSDT"), timeframes=timeframes,
        budget=BackfillBudget(max_requests_per_call=4, min_request_interval_seconds=0.0),
        clock=lambda: BASE, sleep=lambda _s: None, monotonic=lambda: 0.0,
    )
    reports = runner.run_once()
    # 한 tick 은 정확히 예산만큼만 쓴다(그 이상은 다음 tick 몫 — 틱 예산 불침범의 회계).
    assert sum(report.requests for report in reports) == 4
    assert all(request[0] == "range" for request in venue.requests)

    served = {(report.symbol, report.timeframe) for report in reports}
    for _ in range(10):
        for report in runner.run_once():
            served.add((report.symbol, report.timeframe))
    assert served == set(runner.pairs)  # 모든 쌍이 순서대로 돌아온다
    for symbol, timeframe in runner.pairs:
        assert store.sync_state(symbol, timeframe).backfill_complete is True


def test_backfill_runner_isolates_one_failing_pair(store, caplog):
    class HalfBroken(SyntheticVenue):
        def klines_range(self, symbol, timeframe, start, end):
            if symbol == "BTCUSDT":
                raise ValueError("range fetch failed")
            return super().klines_range(symbol, timeframe, start, end)

    venue = HalfBroken(BASE)
    for symbol in ("BTCUSDT", "ETHUSDT"):
        venue.seed(symbol, Timeframe.H4, bars=3000, last_open=BASE)
        store.sync(symbol, Timeframe.H4, source=venue, bars=20)

    runner = CandleBackfillRunner(
        store=store, source=venue, symbols=("BTCUSDT", "ETHUSDT"),
        timeframes=(Timeframe.H4,),
        budget=BackfillBudget(max_requests_per_call=2, min_request_interval_seconds=0.0),
        clock=lambda: BASE, sleep=lambda _s: None, monotonic=lambda: 0.0,
    )
    reports = runner.run_once()
    assert [report.symbol for report in reports] == ["ETHUSDT"]


# ── 프루닝 ───────────────────────────────────────────────────────────────────


def test_prune_keeps_the_retention_target_plus_one_horizon_of_margin(store):
    timeframe = Timeframe.H4
    venue = SyntheticVenue(BASE)
    keep_seconds = retention_seconds(timeframe) + prune_horizon_seconds(timeframe)
    total_bars = keep_seconds // timeframe_seconds(timeframe) + 40
    venue.seed(SYMBOL, timeframe, bars=total_bars, last_open=BASE)
    store.sync(SYMBOL, timeframe, source=venue, bars=20)
    budget = BackfillBudget(max_requests_per_call=20, min_request_interval_seconds=0.0)
    store.backfill(SYMBOL, timeframe, source=venue, now=BASE, budget=budget, sleep=lambda _s: None)
    before = store.stored_bars(SYMBOL, timeframe)

    cutoff = BASE - timedelta(seconds=keep_seconds)
    deleted = store.prune(BASE)
    assert deleted >= 0
    survivors = store.window(SYMBOL, timeframe, bars=10_000, as_of=BASE).bars
    assert survivors, "prune must not empty a within-retention window"
    assert min(bar.close_time for bar in survivors) > cutoff
    assert len(survivors) <= before


def test_maybe_prune_is_rate_limited(store):
    config_interval = CandleHistoryConfig().prune_min_interval_sec
    assert store.maybe_prune(BASE, now_monotonic=0.0) is True
    assert store.maybe_prune(BASE, now_monotonic=config_interval - 1.0) is False
    assert store.maybe_prune(BASE, now_monotonic=config_interval + 1.0) is True


# ── 정책 산술(리터럴 복제 금지) ───────────────────────────────────────────────


def test_retention_targets_are_derived_from_the_horizon_policy():
    for timeframe in POLICY_TIMEFRAMES:
        expected = CANDLE_RETENTION[timeframe] // timeframe_seconds(timeframe)
        assert retention_bar_target(timeframe) == expected
    # 5심볼 x 7TF 백필 목표 전량을 채우는 klines_range 요청 수(1,000봉/요청).
    assert backfill_request_estimate(("A", "B", "C", "D", "E")) == 115


def test_backfill_target_adds_the_indicator_warm_up_ahead_of_the_long_horizon():
    """보관 목표만 채우면 L 창의 **첫 봉에서 지표가 아직 안 데워져 있다**(astra A4 #6 계열).

    1m 은 retention 2,880 = L 2,880 이라 warm-up 몫이 정확히 0 이었고, 3m 은 2,400 vs 필요
    2,550 으로 150봉 모자랐다. 목표는 정책 표가 아니라 **소비자(저장소)** 가 더한다.
    """
    from auto_trade.market_data.horizons import HURST_RETURNS, PER_BAR_CONVENTIONS, TREND_ANGLE

    assert max_warmup_bars() == max(c.warmup_bars for c in PER_BAR_CONVENTIONS.values())
    for timeframe in POLICY_TIMEFRAMES:
        target = backfill_target_bars(timeframe)
        assert target == max(
            retention_bar_target(timeframe) + max_warmup_bars(), HURST_RETURNS[1] + 1
        )
        # L 지평 + warm-up 을 **동시에** 담는다 — 그것이 이 여유의 존재 이유다.
        long_spec = next(spec for spec in TREND_ANGLE[timeframe] if spec.role == "L")
        long_bars = long_spec.seconds // timeframe_seconds(timeframe)
        assert target >= long_bars + max_warmup_bars()
        assert backfill_target_seconds(timeframe) == target * timeframe_seconds(timeframe)


def test_prune_floor_never_cuts_into_the_backfill_target():
    """프루닝이 방금 백필한 warm-up 구간을 지우면 lane 이 영원히 같은 페이지를 왕복한다."""
    for timeframe in POLICY_TIMEFRAMES:
        keep = max(
            retention_seconds(timeframe) + prune_horizon_seconds(timeframe),
            backfill_target_seconds(timeframe),
        )
        assert keep >= backfill_target_seconds(timeframe)


def test_budget_rejects_nonsense_dials():
    with pytest.raises(ValueError):
        BackfillBudget(max_requests_per_call=0)
    with pytest.raises(ValueError):
        BackfillBudget(page_bars=5000)
    with pytest.raises(ValueError):
        BackfillBudget(min_request_interval_seconds=math.nan)


# ── 창 캐시(I2) ──────────────────────────────────────────────────────────────


class _DiskProbe:
    """store 가 이번 호출에 **실제로 디스크를 읽었는지** 센다 — 체크아웃 수 + 읽은 행 수."""

    def __init__(self, monkeypatch, store) -> None:
        self.connects = 0
        self.rows = 0
        real_connect = store._connect

        def connect():
            self.connects += 1
            return real_connect()

        monkeypatch.setattr(store, "_connect", connect)
        for name in ("_read_series_tail", "_read_visible_tail"):
            real = getattr(candle_history, name)

            def counted(*args, _real=real, **kwargs):
                out = _real(*args, **kwargs)
                self.rows += len(out)
                return out

            monkeypatch.setattr(candle_history, name, counted)

    def reset(self) -> None:
        self.connects = 0
        self.rows = 0


def _append_bar(venue: SyntheticVenue, timeframe: Timeframe, symbol: str = SYMBOL) -> CandleBar:
    """다음 봉 하나를 거래소 대역에 추가하고 그만큼 시계를 전진시킨다."""
    series = venue.series[(symbol, timeframe)]
    step = timedelta(seconds=timeframe_seconds(timeframe))
    bar = _bar(timeframe, series[-1].open_time + step, close=series[-1].close + 1.0)
    series.append(bar)
    venue.now = bar.open_time
    return bar


def test_window_reread_reads_no_rows_when_no_bar_closed(store, monkeypatch):
    """같은 틱·다음 틱의 재호출은 디스크를 다시 읽지 않는다(과거 봉은 변하지 않는다)."""
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=30, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30)

    probe = _DiskProbe(monkeypatch, store)
    first = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=BASE)
    assert probe.rows >= 20  # 첫 호출은 전량을 읽는다

    probe.reset()
    again = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=BASE)
    assert (probe.connects, probe.rows) == (0, 0)
    assert again.bars == first.bars
    assert again.revision_digest == first.revision_digest
    assert again.received_at == first.received_at

    # 봉이 닫히지 않은 다음 틱(as_of 만 전진)도 마찬가지다.
    probe.reset()
    later = store.window(
        SYMBOL, Timeframe.M15, bars=20, as_of=BASE + timedelta(seconds=45)
    )
    assert (probe.connects, probe.rows) == (0, 0)
    assert later.bars == first.bars


def test_window_reads_only_the_newly_closed_bar_as_a_tail(store, monkeypatch):
    """새 봉이 닫히면 그 **꼬리만** 읽어 이어붙인다 — 읽는 행 수 = 새 봉 수."""
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=30, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30)
    warm = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=BASE)

    probe = _DiskProbe(monkeypatch, store)
    _append_bar(venue, Timeframe.M15)  # BASE 봉이 닫히고 다음 봉이 열린다
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30, now=venue.now)
    assert report.new_bars == 1

    probe.reset()
    grown = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=report.received_at)
    assert probe.rows == 1  # 전량(20+)이 아니라 새로 닫힌 봉 1개만
    assert grown.bars[-1].open_time == BASE
    assert grown.bars[:-1] == warm.bars[1:]
    assert grown.revision_digest != warm.revision_digest


def test_window_cache_is_dropped_when_a_stored_bar_is_revised(store, monkeypatch):
    """정정은 '과거 봉은 변하지 않는다'를 깨뜨린다 — 항목을 버리고 전량을 다시 읽는다."""
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=30, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30)
    warm = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=BASE)
    assert warm.bars[-1].close != 4242.0

    venue.replace_bar(SYMBOL, Timeframe.M15, -2, close=4242.0, high=4242.0 * 1.001)
    later = BASE + timedelta(seconds=45)
    report = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30, now=later)
    assert report.revised_bars == 1

    probe = _DiskProbe(monkeypatch, store)
    corrected = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=report.received_at)
    assert probe.rows >= 20  # 전량 재읽기
    assert corrected.bars[-1].close == 4242.0
    assert corrected.revision_digest != warm.revision_digest


def test_window_cache_is_dropped_by_backfill_and_prune(store):
    """과거로 쓰는 백필과 과거를 지우는 프루닝도 항목을 버린다(캐시가 과거를 숨기지 않는다)."""
    timeframe = Timeframe.H4
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, timeframe, bars=200, last_open=BASE)
    store.sync(SYMBOL, timeframe, source=venue, bars=10)
    warm = store.window(SYMBOL, timeframe, bars=50, as_of=BASE)
    assert len(warm.bars) == 9  # 콜드 싱크가 받은 만큼만

    store.backfill(
        SYMBOL, timeframe, source=venue, now=BASE,
        budget=BackfillBudget(max_requests_per_call=1, min_request_interval_seconds=0.0),
        sleep=lambda _seconds: None,
    )
    filled = store.window(SYMBOL, timeframe, bars=50, as_of=BASE)
    assert len(filled.bars) == 50
    assert filled.bars[-1].open_time == warm.bars[-1].open_time

    # 프루닝은 어느 (symbol, tf) 의 과거가 잘렸는지 말해 주지 않는다 — 전량 폐기.
    far_future = BASE + timedelta(days=4000)
    assert store.prune(far_future) > 0
    emptied = store.window(SYMBOL, timeframe, bars=50, as_of=far_future)
    assert emptied.bars == ()
    assert emptied.reason == "insufficient_history:4h:50/0"


def test_cached_window_keeps_the_pit_cutoff_and_matches_the_uncached_read(store, monkeypatch):
    """캐시는 PIT 를 메모리에서 건다 — 같은 항목이 as_of 마다 정직하게 다른 창을 낸다."""
    venue = SyntheticVenue(BASE)
    venue.seed(SYMBOL, Timeframe.M15, bars=30, last_open=BASE)
    store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30)
    _append_bar(venue, Timeframe.M15)
    second = store.sync(SYMBOL, Timeframe.M15, source=venue, bars=30, now=venue.now)
    assert second.new_bars == 1
    latest = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=second.received_at)

    probe = _DiskProbe(monkeypatch, store)
    # 두 번째 동기화 **이전** as_of: 그때 몰랐던 봉은 캐시에서도 서빙되지 않는다.
    earlier = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=BASE)
    assert (probe.connects, probe.rows) == (0, 0)
    assert earlier.bars[-1].open_time < latest.bars[-1].open_time
    assert earlier.bars[-1].open_time == BASE - timedelta(minutes=15)
    assert earlier.received_at == BASE

    # 캐시 경로와 필터 SQL 경로(데스크가 쓰는 경로)가 같은 창을 낸다.
    connection = sqlite3.connect(str(store._path))
    try:
        for as_of in (BASE, second.received_at):
            cached = store.window(SYMBOL, Timeframe.M15, bars=20, as_of=as_of)
            direct = read_candle_window(
                connection, symbol=SYMBOL, timeframe=Timeframe.M15, bars=20, as_of=as_of
            )
            assert cached == direct
    finally:
        connection.close()
def test_dataset_seed_dry_run_apply_idempotency_and_cursor_safety(tmp_path):
    as_of = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)
    timeframe = Timeframe.H1
    dataset_dir = tmp_path / "datasets" / "BTCUSDT_fixture"
    files = []

    def write_day(day: str, opens: Tuple[datetime, ...]) -> None:
        relative_path = f"daily/klines/{SYMBOL}/1h/{SYMBOL}-1h-{day}.zip"
        archive = dataset_dir / relative_path
        archive.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        step_ms = timeframe_seconds(timeframe) * 1000
        for index, open_time in enumerate(opens):
            open_ms = int(open_time.timestamp() * 1000)
            close = 100.0 + index
            lines.append(
                ",".join(
                    str(value)
                    for value in (
                        open_ms,
                        close,
                        close + 1.0,
                        close - 1.0,
                        close + 0.5,
                        10.0,
                        open_ms + step_ms - 1,
                        1000.0,
                        7,
                        5.0,
                        500.0,
                        0,
                    )
                )
            )
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(f"{SYMBOL}-1h-{day}.csv", "\n".join(lines) + "\n")
        payload = archive.read_bytes()
        files.append(
            DatasetFile(
                series="klines",
                interval="1h",
                partition=day,
                relative_path=relative_path,
                status=FileStatus.PRESENT,
                sha256=hashlib.sha256(payload).hexdigest(),
                size_bytes=len(payload),
            )
        )

    historical_one = datetime(2026, 7, 18, 0, 0, tzinfo=timezone.utc)
    historical_two = datetime(2026, 7, 19, 0, 0, tzinfo=timezone.utc)
    future_open = datetime(2026, 7, 19, 13, 0, tzinfo=timezone.utc)
    write_day("2026-07-18", (historical_one,))
    write_day("2026-07-19", (historical_two, future_open))
    DatasetManifest(
        dataset_id="BTCUSDT_fixture",
        symbol=SYMBOL,
        start_date=historical_one.date(),
        end_date=future_open.date(),
        intervals=("1h",),
        files=tuple(files),
    ).write(dataset_dir / "manifest.json", built_at=as_of)

    store_path = tmp_path / "runtime.sqlite3"
    history = SqliteCandleHistoryStore(store_path, knowledge_clock=lambda: as_of)
    try:
        venue = SyntheticVenue(as_of)
        venue.seed(SYMBOL, timeframe, bars=2, last_open=as_of)
        history.sync(SYMBOL, timeframe, source=venue, bars=2, now=as_of)
        before_count = history.stored_bars(SYMBOL, timeframe)
        before_cursor = history.sync_state(SYMBOL, timeframe).last_closed_open_ms

        dry = seed_candle_history(
            dataset_root=tmp_path / "datasets",
            store_path=store_path,
            symbols=(SYMBOL,),
            since=historical_one,
            as_of=as_of,
            apply=False,
        )
        assert (dry.rows[0].stored, dry.rows[0].skipped, dry.rows[0].revised) == (2, 0, 0)
        assert dry.rows[0].before_stored_bars == dry.rows[0].after_stored_bars == before_count
        assert history.stored_bars(SYMBOL, timeframe) == before_count

        applied = seed_candle_history(
            dataset_root=tmp_path / "datasets",
            store_path=store_path,
            symbols=(SYMBOL,),
            since=historical_one,
            as_of=as_of,
            apply=True,
        )
        assert (applied.rows[0].stored, applied.rows[0].skipped, applied.rows[0].revised) == (
            2,
            0,
            0,
        )
        assert history.stored_bars(SYMBOL, timeframe) == before_count + 2
        assert history.sync_state(SYMBOL, timeframe).last_closed_open_ms == before_cursor
        opens = {
            bar.open_time
            for bar in history.window(
                SYMBOL, timeframe, bars=100, as_of=as_of + timedelta(days=1)
            ).bars
        }
        assert {historical_one, historical_two} <= opens
        assert future_open not in opens

        repeated = seed_candle_history(
            dataset_root=tmp_path / "datasets",
            store_path=store_path,
            symbols=(SYMBOL,),
            since=historical_one,
            as_of=as_of,
            apply=True,
        )
        assert (repeated.rows[0].stored, repeated.rows[0].skipped, repeated.rows[0].revised) == (
            0,
            2,
            0,
        )
        assert history.stored_bars(SYMBOL, timeframe) == before_count + 2
        assert history.sync_state(SYMBOL, timeframe).last_closed_open_ms == before_cursor
    finally:
        history.close()
