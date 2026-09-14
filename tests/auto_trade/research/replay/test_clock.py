"""VirtualClock 계약 잠금 — 결정론 전진 · 단조 · 한 좌표계 · 실시계 의존 0."""
from __future__ import annotations

import ast
import asyncio
import inspect
import threading
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.app.ticks import RuntimeTicks
from auto_trade.market_data.quality import (
    FieldMeta,
    FieldQuality,
    FreshnessPolicy,
    Observed,
    assess_quality,
)
from auto_trade.market_data.sources.base import TransportResponse
from auto_trade.research.replay import clock as clock_module
from auto_trade.research.replay import driver as driver_module
from auto_trade.research.replay.clock import VirtualClock
from auto_trade.research.replay.driver import _LANE_ADVANCE_SECONDS, _LIVE_LANE_ORDER


START = datetime(2026, 3, 1, 0, 0, 0, tzinfo=timezone.utc)


def test_advance_is_deterministic_and_never_touches_the_host_clock() -> None:
    first = VirtualClock(START)
    second = VirtualClock(START)
    for step in (0.0, 0.25, 60.0, 3600.0):
        first.advance(step)
        second.advance(step)

    assert first.now() == second.now() == START + timedelta(seconds=3660.25)
    assert first.monotonic() == second.monotonic() == pytest.approx(3660.25)
    # 재현성 축: 모듈이 실시간 시계를 부르면 같은 입력이 같은 출력을 낼 수 없다.
    tree = ast.parse(inspect.getsource(clock_module))
    imported = set()
    calls = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.add((getattr(node.func.value, "id", None), node.func.attr))
    assert "time" not in imported  # time.monotonic 을 부를 수단 자체가 없다
    assert ("datetime", "now") not in calls
    assert ("datetime", "utcnow") not in calls


def test_wall_and_monotonic_advance_by_the_same_delta() -> None:
    """cache_age(quality.py:102) 가 같은 좌표계에서 계산되어야 전 필드 STALE 을 피한다."""
    clock = VirtualClock(START)
    before_wall, before_mono = clock.now_with_monotonic()
    clock.advance(12.5)
    after_wall, after_mono = clock.now_with_monotonic()

    assert (after_wall - before_wall).total_seconds() == pytest.approx(
        after_mono - before_mono
    )


def test_transport_stamp_and_clock_read_share_one_cache_age() -> None:
    clock = VirtualClock(START)
    stamped_time, stamped_monotonic = clock.now_with_monotonic()
    response = TransportResponse(
        status_code=200,
        body="{}",
        headers=(),
        received_time=stamped_time,
        received_monotonic=stamped_monotonic,
    )
    clock.advance(3.0)
    observed = Observed(
        value=100.0,
        meta=FieldMeta(
            source="test",
            event_time=stamped_time,
            received_time=response.received_time,
            received_monotonic=response.received_monotonic,
            sequence=None,
            quality=FieldQuality.VALID,
            errors=(),
        ),
    )
    now, monotonic_now = clock.now_with_monotonic()

    # 3초 캐시 나이 = 실제 경과와 동일 → 정책 안이면 VALID (좌표계 어긋나면 STALE/INVALID).
    assert monotonic_now - observed.meta.received_monotonic == pytest.approx(3.0)
    policy = FreshnessPolicy(
        max_transport_age_seconds=60.0,
        max_cache_age_seconds=60.0,
        max_future_skew_seconds=1.0,
    )
    assert (
        assess_quality(observed, policy, now=now, monotonic_now=monotonic_now)
        is FieldQuality.VALID
    )


def test_advance_to_jumps_forward_and_refuses_to_rewind() -> None:
    clock = VirtualClock(START)
    clock.advance_to(START + timedelta(minutes=5))

    assert clock.now() == START + timedelta(minutes=5)
    assert clock.monotonic() == pytest.approx(300.0)

    with pytest.raises(ValueError, match="backwards"):
        clock.advance_to(START)
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(-1.0)
    # 거부된 전진은 시계를 건드리지 않는다.
    assert clock.now() == START + timedelta(minutes=5)


def test_clock_rejects_naive_inputs_and_exposes_the_injected_surface() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        VirtualClock(datetime(2026, 3, 1))
    clock = VirtualClock(START)
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.advance_to(datetime(2026, 3, 2))

    # build_runtime(clock=) 이 소비하는 표면 (bootstrap.py:449-450).
    assert clock.refresh() is None
    assert clock.offset_seconds == 0.0
    assert clock.has_measured is True
    assert clock.is_stale() is False
    assert clock.now().tzinfo is not None


# ── U9-c: 레인마다 시계가 전진해 틱-시계 타이브레이크가 replay 에서 **도달 불가**가 된다 ──
#
# 결함(U0-b/U0-c 잔여 위험 1): 한 좌표의 전 레인을 정지한 시계 위에서 돌리면
# ``app/ticks.RuntimeTicks._monotonic_now`` 가 스스로 ``+1µs`` 를 **합성**한다 — 결정 좌표가 어떤
# 시계에도 없는 값이 되고, 물리 시계를 읽는 저장소는 그 좌표를 관측할 수 없다(그 간극을 덮는 것이
# ``infra/visibility_clock.CLOCK_TIEBREAK_TOLERANCE_SECONDS``). 고침은 관용오차가 아니라 시계를
# 실제로 미는 것이다. 아래 셋은 ①왜 합성이 생기는지(대조군) ②1µs 가 그것을 없애는지 ③드라이버가
# 정말 레인마다 미는지를 각각 잠근다 — ③이 뮤테이션 프로브다.


class _TickClockState:
    """``RuntimeTicks._monotonic_now`` 가 만지는 상태 전부 — 프로덕션 함수를 그대로 부른다."""

    def __init__(self, read_clock) -> None:
        self._state_lock = threading.Lock()
        self._clock = read_clock
        self._last_now = None


def _lane_coordinates(advance_seconds: float):
    """레인마다 ``advance_seconds`` 를 밀 때의 (결정 좌표, 그 순간의 시계) 쌍."""
    clock = VirtualClock(START)
    state = _TickClockState(clock.now)
    pairs = []
    for _ in _LIVE_LANE_ORDER:
        pairs.append((RuntimeTicks._monotonic_now(state), clock.now()))
        clock.advance(advance_seconds)
    return pairs


def test_a_frozen_clock_makes_the_tick_lane_synthesise_unobservable_coordinates() -> None:
    """대조군: 시계가 멈춰 있으면 첫 레인을 뺀 전 레인이 **합성 좌표**로 결정한다."""
    pairs = _lane_coordinates(0.0)
    synthesized = [decided for decided, observed in pairs if decided != observed]
    assert len(synthesized) == len(_LIVE_LANE_ORDER) - 1
    assert synthesized[0] - START == timedelta(microseconds=1)


def test_one_microsecond_per_lane_removes_every_synthesised_coordinate() -> None:
    """1µs 씩 밀면 결정 좌표 = 그 순간의 시계 — 합성 분기가 도달 불가가 된다."""
    pairs = _lane_coordinates(_LANE_ADVANCE_SECONDS)
    assert all(decided == observed for decided, observed in pairs)
    assert len({decided for decided, _ in pairs}) == len(_LIVE_LANE_ORDER)


class _FakeLease:
    async def release(self) -> None:
        return None


class _FakeBootReport:
    ready_for_new_entries = True


class _FakeBoot:
    async def acquire_singleton(self):
        return _FakeLease()

    async def open_store(self) -> None:
        return None

    async def set_weapon_ids(self, weapon_ids) -> None:
        return None

    async def reconcile(self):
        return _FakeBootReport()

    async def close_store(self) -> None:
        return None


class _RecordingTicks:
    """레인마다 '그 순간 시계가 무엇이었나'를 적는 가짜 틱 — 드라이버의 전진만 관측한다."""

    def __init__(self, clock: VirtualClock) -> None:
        self._clock = clock
        self.seen = []

    def __getattr__(self, name: str):
        if not name.endswith("_tick"):
            raise AttributeError(name)
        lane = name[: -len("_tick")]

        async def _lane(tick) -> None:
            self.seen.append((lane, self._clock.now()))

        return _lane

    def set_boot_ready(self, ready: bool) -> None:
        return None

    def close(self) -> None:
        return None


class _FakeWeapons:
    weapon_ids = ()


class _FakeRuntime:
    def __init__(self, clock: VirtualClock) -> None:
        self.boot = _FakeBoot()
        self.weapons = _FakeWeapons()
        self.ticks = _RecordingTicks(clock)


def test_the_driver_advances_the_virtual_clock_once_per_lane(monkeypatch) -> None:
    """뮤테이션 프로브: 드라이버의 레인당 ``clock.advance`` 를 지우면 이 테스트가 실패한다.

    한 좌표 안에서 레인마다 정확히 1µs 씩 전진하고, 다음 좌표에서 ``advance_to`` 가 그 누적을
    흡수한다(좌표 자체는 여전히 봉 마감 순간 그대로 = PIT 좌표 불변).
    """
    monkeypatch.setattr(driver_module, "_refuse_dataset_gap", lambda *a, **k: None)
    monkeypatch.setattr(driver_module, "_deadline_coordinates", lambda *a, **k: ())
    first_ms = int(START.timestamp() * 1000)
    boundaries = [first_ms, first_ms + 900_000]
    clock = VirtualClock(START - timedelta(hours=1))
    runtime = _FakeRuntime(clock)

    asyncio.run(
        driver_module._drive(
            runtime,
            clock=clock,
            transport=object(),
            boundaries=boundaries,
            cooloff_seconds=0.0,
        )
    )

    assert [lane for lane, _ in runtime.ticks.seen] == list(_LIVE_LANE_ORDER) * 2
    first = runtime.ticks.seen[: len(_LIVE_LANE_ORDER)]
    assert first[0][1] == driver_module._instant(boundaries[0]), (
        "첫 레인은 좌표 그 자체(봉 확정 순간)에서 돈다 — PIT 좌표 불변"
    )
    steps = [
        (later - earlier).total_seconds()
        for (_, earlier), (_, later) in zip(first, first[1:])
    ]
    assert steps == [_LANE_ADVANCE_SECONDS] * (len(_LIVE_LANE_ORDER) - 1)
    second = runtime.ticks.seen[len(_LIVE_LANE_ORDER):]
    assert second[0][1] == driver_module._instant(boundaries[1]), (
        "다음 좌표는 누적 마이크로초를 흡수하고 봉 확정 순간 그대로여야 한다"
    )
