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
