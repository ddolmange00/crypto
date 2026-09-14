"""ONE TIMELINE 시계 seam 회귀 잠금 (2렌즈 합의 S2, 2026-08-01).

잠그는 계약 두 가지 — 되돌리면 리플레이(가상 시계)에서 전 트리거가 조용히 defer 되는
결함(F7)이 무증상으로 재현되므로, 여기서 loud 하게 깨져야 한다:

1. ``exchange_clock`` 이 제공되면 결정 벽시계(``_clock``)는 반드시 그 객체에서 유도된다 —
   ``clock=``/``exchange_clock=`` 를 서로 다른 시계로 주는 분리 조립은 구조적으로 불가.
2. ``watch_tick`` 의 (wall, monotonic) 은 주입 시계의 **페어 읽기 1회**에서 나온다 —
   host ``time.monotonic()`` 직호출로 되돌리면 페어 카운트 단언이 잡는다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import MappingProxyType
from unittest.mock import MagicMock

import pytest

from auto_trade.app.passive_tape import PassiveTapeReport
from auto_trade.app.ticks import RuntimeTicks
from auto_trade.app.types import TickContext


class _PairClock:
    """가상 좌표(host 와 절대 겹치지 않는 monotonic 원점 0 근방)의 페어 시계 스파이."""

    def __init__(self) -> None:
        self.pair_calls = 0
        self._wall = datetime(2026, 8, 1, tzinfo=timezone.utc)
        self._monotonic = 123.0   # host time.monotonic()(부팅 후 수십만 초)과 자릿수로 구분

    def now(self) -> datetime:
        return self.now_with_monotonic()[0]

    def now_with_monotonic(self):
        self.pair_calls += 1
        return self._wall, self._monotonic

    def refresh(self) -> None:  # clock_tick 표면 호환
        return None


def _build_ticks(**overrides) -> RuntimeTicks:
    registry = MagicMock()
    registry.latest.return_value = MappingProxyType({})
    kwargs = dict(
        scan_pipeline=MagicMock(),
        scenario_store=MagicMock(),
        trigger_evaluators=MagicMock(),
        invalidation_evaluators=MagicMock(),
        snapshot_registry=registry,
        mark_freshness_policy=MagicMock(),
        entry_pipeline=MagicMock(),
        exit_pipeline=MagicMock(),
        manage_pipeline=MagicMock(),
        effect_store=MagicMock(),
        portfolio_store=MagicMock(),
        authority_store=MagicMock(),
        limits=MagicMock(),
        kill_tuning=MagicMock(),
        calibration_store=MagicMock(),
        shadow_fill_reader=MagicMock(),
        opportunity_gate=MagicMock(),
    )
    kwargs.update(overrides)
    return RuntimeTicks(**kwargs)


def test_exchange_clock_owns_the_decision_wall_clock() -> None:
    """분리 조립 차단: clock= 에 다른 시계를 줘도 exchange_clock 이 이긴다."""
    pair = _PairClock()
    rogue_wall = datetime(2000, 1, 1, tzinfo=timezone.utc)
    ticks = _build_ticks(clock=lambda: rogue_wall, exchange_clock=pair)
    assert ticks._wall_now() == pair.now()
    assert ticks._wall_now() != rogue_wall


def test_watch_threads_range_source_and_injected_completion_clock(monkeypatch) -> None:
    pair = _PairClock()
    source = object()
    ticks = _build_ticks(exchange_clock=pair, closed_candle_source=source)
    captured = {}
    def watch(*args, **kwargs):
        captured.update(kwargs)
        return MagicMock(leg_errors=(), defer_codes={})
    monkeypatch.setattr("auto_trade.app.ticks.run_scenario_watch_tick", watch)
    ticks._run_watch_sync({}, pair._wall, pair._monotonic)
    assert captured["closed_candle_source"] is source
    assert captured["decision_clock"]() == (pair._wall, pair._monotonic)


def test_exit_review_forwards_cash_reader_with_unchanged_cutoff() -> None:
    pair = _PairClock()
    review = MagicMock()
    effect = object()
    ticks = _build_ticks(exchange_clock=pair, effect_store=effect, exit_review_store=review)
    now = pair._wall
    ticks._run_exit_review_sync(now)
    review.review_matured_positions.assert_called_once_with(
        fill_reader=ticks._shadow_fill_reader,
        cash_path_reader=effect,
        decision_reader=ticks._exit_review_decision_reader,
        mark_reader=ticks._exit_review_mark_reader,
        now=now,
        kill_reader=ticks._exit_review_kill_reader,
    )
    assert review.review_matured_positions.call_args.kwargs["now"] is now
    assert pair.pair_calls == 0


def test_watch_tick_reads_the_injected_pair_not_host_monotonic() -> None:
    """watch 의 (now, monotonic) = 주입 시계 페어 1회 — host 좌표 미사용."""
    pair = _PairClock()
    ticks = _build_ticks(exchange_clock=pair)

    captured = {}

    def _spy_run_watch_sync(snapshots, now, monotonic_now):
        captured["now"] = now
        captured["monotonic"] = monotonic_now

    ticks._run_watch_sync = _spy_run_watch_sync  # type: ignore[method-assign]
    before = pair.pair_calls
    asyncio.run(ticks.watch_tick(MagicMock()))
    assert pair.pair_calls == before + 1, "watch_tick must take exactly one pair reading"
    # 123.0 정확 일치가 host 좌표 사용을 배제한다(host time.monotonic() 이 마이크로초
    # 정밀도로 정확히 123.0 인 우연은 없다 — 실측: 이 머신 host monotonic 122.4s 로
    # '자릿수 차이' 가정이 깨졌던 flaky 단언은 제거).
    assert captured["monotonic"] == 123.0, "monotonic must be the injected coordinate"
    assert captured["now"] == pair.now()


def test_passive_tape_overlap_is_a_failed_tick_not_a_false_success() -> None:
    """A stuck executor predecessor must keep the critical loop failure streak alive."""
    collector = MagicMock()
    collector.collect_once.return_value = PassiveTapeReport(overlap_skipped=1)
    ticks = _build_ticks(passive_tape_collector=collector)
    tick = TickContext(
        tick_id="passive-overlap",
        started_monotonic=1.0,
        deadline_monotonic=1e9,
    )

    with pytest.raises(RuntimeError, match="still running"):
        asyncio.run(ticks.passive_tape_tick(tick))


def test_watch_tick_drops_future_watermark_snapshots() -> None:
    """LOOKAHEAD GUARD (codex T3 S0, 2026-08-04): coherent_watermark 가 결정 시계보다 미래인
    스냅샷은 watcher 에 전달되지 않는다 — 미래 확정봉이 트리거 evidence 로 선택되는 경로 차단.
    경계(워터마크 == now)는 통과한다(current() 계약 (a)절과 동일한 at-or-before)."""
    from datetime import timedelta

    pair = _PairClock()
    now = pair.now()

    past = MagicMock()
    past.coherent_watermark = now - timedelta(seconds=1)
    boundary = MagicMock()
    boundary.coherent_watermark = now
    future = MagicMock()
    future.coherent_watermark = now + timedelta(seconds=1)

    registry = MagicMock()
    registry.latest.return_value = MappingProxyType(
        {"BTCUSDT": past, "ETHUSDT": boundary, "SOLUSDT": future}
    )
    ticks = _build_ticks(exchange_clock=pair, snapshot_registry=registry)

    captured = {}

    def _spy_run_watch_sync(snapshots, now_arg, monotonic_now):
        captured["snapshots"] = dict(snapshots)

    ticks._run_watch_sync = _spy_run_watch_sync  # type: ignore[method-assign]
    asyncio.run(ticks.watch_tick(MagicMock()))

    assert set(captured["snapshots"]) == {"BTCUSDT", "ETHUSDT"}  # 미래 프레임만 배제


# ── live decision frame (2026-09-05): the watch tick judges the stream quote when fresher ─────────


def _real_snapshot(at):
    from tests.auto_trade.entry.test_watcher import _snapshot

    return _snapshot(at=at)


class _QuoteSource:
    """A duck-typed stream source: ``live_quote_mid(symbol)`` returns the canned reading."""

    def __init__(self, reading) -> None:
        self._reading = reading
        self.asked: list[str] = []

    def live_quote_mid(self, symbol):
        self.asked.append(symbol)
        return self._reading


def _quote(mid, event_at):
    from auto_trade.market_data.sources.binance_streams import QUOTE_MID_BASIS, LiveQuoteMid

    return LiveQuoteMid(
        symbol="BTCUSDT",
        mid=mid,
        basis=QUOTE_MID_BASIS,
        event_time=event_at,
        received_time=event_at,
        age_seconds=0.3,
    )


def _watch_with(snapshot, source):
    from auto_trade.market_data.quality import FreshnessPolicy

    pair = _PairClock()
    registry = MagicMock()
    registry.latest.return_value = MappingProxyType({"BTCUSDT": snapshot})
    ticks = _build_ticks(
        exchange_clock=pair,
        snapshot_registry=registry,
        live_quote_source=source,
        # a REAL freshness bound: the overlay refuses to judge freshness on a non-numeric bound
        mark_freshness_policy=FreshnessPolicy(90.0, 90.0),
    )
    captured = {}

    def _spy_run_watch_sync(snapshots, now_arg, monotonic_now):
        captured["snapshot"] = snapshots["BTCUSDT"]
        captured["monotonic_now"] = monotonic_now

    ticks._run_watch_sync = _spy_run_watch_sync  # type: ignore[method-assign]
    asyncio.run(ticks.watch_tick(MagicMock()))
    return pair, captured


def test_watch_tick_judges_the_fresher_stream_quote_as_the_mark() -> None:
    from datetime import timedelta

    from auto_trade.market_data.live_frame import is_live_frame

    now = _PairClock().now()
    snapshot = _real_snapshot(now - timedelta(seconds=30))  # a 30s-old scan frame, mark 100.5
    source = _QuoteSource(_quote(100.9, now - timedelta(seconds=1)))

    _pair, captured = _watch_with(snapshot, source)

    judged = captured["snapshot"]
    assert source.asked == ["BTCUSDT"]
    assert judged.fields["mark"].value == 100.9
    assert is_live_frame(judged.frame_id)
    assert judged.coherent_watermark == now - timedelta(seconds=1)  # the frame clock moved WITH the price
    assert judged.candles == snapshot.candles  # closed bars untouched
    # the derived mark's cache-age coordinate is on the injected pair's monotonic timeline (F7 discipline)
    assert judged.fields["mark"].meta.received_monotonic == pytest.approx(
        captured["monotonic_now"] - 0.3
    )


def test_watch_tick_keeps_the_scan_frame_when_the_quote_is_not_usable() -> None:
    from datetime import timedelta

    now = _PairClock().now()
    snapshot = _real_snapshot(now - timedelta(seconds=30))

    # (a) a quote that leads the decision clock (lookahead) — not used
    _pair, captured = _watch_with(snapshot, _QuoteSource(_quote(100.9, now + timedelta(seconds=1))))
    assert captured["snapshot"] is snapshot
    # (b) a quote no fresher than the scan mark — not used
    _pair, captured = _watch_with(snapshot, _QuoteSource(_quote(100.9, now - timedelta(seconds=30))))
    assert captured["snapshot"] is snapshot
    # (c) no reading — not used
    _pair, captured = _watch_with(snapshot, _QuoteSource(None))
    assert captured["snapshot"] is snapshot
    # (d) a source without the seam (REST-only / replay) — byte-identical path, never asked
    _pair, captured = _watch_with(snapshot, object())
    assert captured["snapshot"] is snapshot


def test_watch_tick_never_re_anchors_a_stale_scan_frame() -> None:
    """A fresh quote cannot rescue a dead REST feed (quant REFUTE S1-1): the watch lane's only
    downstream staleness gate re-grades the ``mark`` field, and the overlay replaces exactly that
    field — so a scan frame older than the mark-freshness bound is left on its own stale mark
    (which then defers in ``watch_leg`` as before) instead of arming a leg on minutes-old bars."""
    from datetime import timedelta

    now = _PairClock().now()
    stale = _real_snapshot(now - timedelta(seconds=200))  # past the 90s bound
    _pair, captured = _watch_with(stale, _QuoteSource(_quote(100.9, now - timedelta(seconds=1))))
    assert captured["snapshot"] is stale
    # the same quote on a fresh scan frame IS used — the gate is about the base frame, not the quote
    fresh = _real_snapshot(now - timedelta(seconds=30))
    _pair, captured = _watch_with(fresh, _QuoteSource(_quote(100.9, now - timedelta(seconds=1))))
    assert captured["snapshot"] is not fresh and captured["snapshot"].fields["mark"].value == 100.9


def test_watch_tick_refuses_to_overlay_when_the_freshness_bound_is_unreadable() -> None:
    """Fail-closed: no numeric bound = cannot judge the base frame's freshness = no re-anchoring."""
    from datetime import timedelta

    pair = _PairClock()
    now = pair.now()
    snapshot = _real_snapshot(now - timedelta(seconds=30))
    registry = MagicMock()
    registry.latest.return_value = MappingProxyType({"BTCUSDT": snapshot})
    ticks = _build_ticks(
        exchange_clock=pair,
        snapshot_registry=registry,
        live_quote_source=_QuoteSource(_quote(100.9, now - timedelta(seconds=1))),
        mark_freshness_policy=MagicMock(),  # a bound that is not a number
    )
    captured = {}

    def _spy_run_watch_sync(snapshots, now_arg, monotonic_now):
        captured["snapshot"] = snapshots["BTCUSDT"]

    ticks._run_watch_sync = _spy_run_watch_sync  # type: ignore[method-assign]
    asyncio.run(ticks.watch_tick(MagicMock()))
    assert captured["snapshot"] is snapshot


def test_watch_tick_live_overlay_is_fail_soft() -> None:
    from datetime import timedelta

    class _Boom:
        def live_quote_mid(self, symbol):
            raise RuntimeError("stream plane fault")

    now = _PairClock().now()
    snapshot = _real_snapshot(now - timedelta(seconds=30))
    _pair, captured = _watch_with(snapshot, _Boom())
    assert captured["snapshot"] is snapshot  # the watch tick ran on the scan frame, not aborted


# ── 05 watch-lane DEFER census (2026-09-06) ─────────────────────────────────────────────


def _report_with(*defers):
    from auto_trade.app.loops.watch_loop import WatchTickReport

    return WatchTickReport(
        scenarios_watched=1, active_scenarios=1, legs_evaluated=1, events_applied=0,
        events_conflicted=0, deferred=len(defers), noop=0, reaped=0, missing_snapshot=0,
        intents=(), leg_errors=(), defer_codes={d.code: 1 for d in defers}, leg_dispositions=tuple(defers),
    )


def _held(code="market_view:not_selected", stage="gate"):
    from auto_trade.research.learn.watch_disposition import LegDisposition

    return LegDisposition(
        scenario_id="scn-xrp", leg_id="leg1", symbol="XRPUSDT",
        strategy_id="A6_breakdown_short_swing", side="long", stage=stage, code=code,
    )


def _census_rows(path):
    import sqlite3

    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return connection.execute(
            "SELECT stage, code, count FROM watch_dispositions ORDER BY stage, code"
        ).fetchall()
    finally:
        connection.close()


def test_watch_tick_persists_every_held_verdict_through_the_production_call_site(
    tmp_path, monkeypatch
) -> None:
    """실사고(2026-09-06): the gate held the book's only armed leg every 5s tick for 3.5h and no
    surface recorded it. The watch tick must write each held verdict to the durable census."""
    from auto_trade.research.learn.watch_disposition import SqliteWatchDispositionStore

    store = SqliteWatchDispositionStore(tmp_path / "watch.sqlite3")
    ticks = _build_ticks(watch_disposition_store=store)
    report = _report_with(_held(), _held("quarter_boundary_cooloff", stage="watch"))
    monkeypatch.setattr("auto_trade.app.ticks.run_scenario_watch_tick", lambda *a, **k: report)

    now = _PairClock().now()
    ticks._run_watch_sync(MappingProxyType({}), now, 500.0)
    ticks._run_watch_sync(MappingProxyType({}), now, 505.0)

    assert _census_rows(tmp_path / "watch.sqlite3") == [
        ("gate", "market_view:not_selected", 2),
        ("watch", "quarter_boundary_cooloff", 2),
    ]


def test_gate_holds_are_logged_as_a_60s_census_not_per_tick(caplog) -> None:
    import logging

    ticks = _build_ticks()
    now = _PairClock().now()
    report = _report_with(_held(), _held("market_view:exposure_budget"))
    with caplog.at_level(logging.INFO, logger="auto_trade.app.ticks"):
        for i in range(12):  # 60s of 5s ticks — arms the window, no line yet
            ticks._record_watch_dispositions(report, now, 500.0 + 5.0 * i)
        lines = [r.message for r in caplog.records if "held by the opportunity gate" in r.message]
        assert lines == []
        ticks._record_watch_dispositions(report, now, 560.0)  # >= 60s after the first tick
        lines = [r.message for r in caplog.records if "held by the opportunity gate" in r.message]
    assert len(lines) == 1
    assert "market_view:not_selected=13" in lines[0]
    assert "market_view:exposure_budget=13" in lines[0]
    assert ticks._gate_hold_census == {}  # window reset after the line


def test_watch_stage_defers_do_not_enter_the_gate_census() -> None:
    ticks = _build_ticks()
    ticks._record_watch_dispositions(
        _report_with(_held("mark_stale", stage="watch")), _PairClock().now(), 500.0
    )
    assert ticks._gate_hold_census == {}


def test_a_census_store_fault_is_one_latched_warning_and_never_breaks_the_tick(caplog) -> None:
    import logging

    class _Boom:
        def __init__(self):
            self.calls = 0

        def record_tick(self, now, defers):
            self.calls += 1
            raise RuntimeError("disk full")

    store = _Boom()
    ticks = _build_ticks(watch_disposition_store=store)
    now = _PairClock().now()
    with caplog.at_level(logging.WARNING, logger="auto_trade.app.ticks"):
        for i in range(3):
            ticks._record_watch_dispositions(_report_with(_held()), now, 500.0 + 5.0 * i)
    warnings = [r for r in caplog.records if "census write failed" in r.message]
    assert store.calls == 3  # retried every tick
    assert len(warnings) == 1  # latched — not a line per 5s tick


def test_no_store_and_no_defers_are_quiet_no_ops() -> None:
    ticks = _build_ticks()
    now = _PairClock().now()
    ticks._record_watch_dispositions(_report_with(), now, 500.0)
    ticks._record_watch_dispositions(_report_with(_held()), now, 505.0)  # store None → no write
    assert ticks._gate_hold_census == {"market_view:not_selected": 1}
