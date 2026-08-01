"""VirtualClock 계약 잠금 — 결정론 전진 · 단조 · 한 좌표계 · 실시계 의존 0."""
from __future__ import annotations

import ast
import inspect
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.quality import (
    FieldMeta,
    FieldQuality,
    FreshnessPolicy,
    Observed,
    assess_quality,
)
from auto_trade.observe.sources.base import TransportResponse
from auto_trade.replay import clock as clock_module
from auto_trade.replay.clock import VirtualClock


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
