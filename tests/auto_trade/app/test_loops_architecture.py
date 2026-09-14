from __future__ import annotations

import asyncio
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auto_trade.app.loops import CadencedLoop, LoopEscalation, LoopPolicy
from auto_trade.app.types import (
    DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS, DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS,
)
from auto_trade.app.worker_group import AppWorkerGroup
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.market_data.sources.urllib_transport import DEFAULT_TIMEOUT_SECONDS


def test_cadenced_loop_never_overlaps_ticks_and_records_failures() -> None:
    async def exercise() -> CadencedLoop:
        stop = asyncio.Event()
        active = 0
        max_active = 0
        calls = 0

        async def tick(_: object) -> None:
            nonlocal active, max_active, calls
            active += 1
            max_active = max(max_active, active)
            calls += 1
            await asyncio.sleep(0.004)
            active -= 1
            if calls == 2:
                raise RuntimeError("injected")
            if calls >= 4:
                stop.set()

        loop = CadencedLoop(
            policy=LoopPolicy(
                name="scan",
                interval_seconds=0.001,
                timeout_seconds=0.05,
            ),
            tick=tick,
        )
        await asyncio.wait_for(loop.run(stop), timeout=0.5)
        assert max_active == 1
        return loop

    loop = asyncio.run(exercise())

    assert loop.health().completed_ticks == 3
    assert loop.health().failed_ticks == 1
    assert loop.health().consecutive_failures == 0


def test_critical_loop_escalates_after_consecutive_failure_budget() -> None:
    """codex R8 봉합: critical 루프의 지속 실패는 삼켜진 문자열이 아니라 worker 사망으로 승격된다."""

    async def exercise() -> tuple[CadencedLoop, BaseException]:
        stop = asyncio.Event()

        async def always_fails(_: object) -> None:
            raise RuntimeError("persistent")

        loop = CadencedLoop(
            policy=LoopPolicy(
                name="scan",
                interval_seconds=0.001,
                timeout_seconds=0.05,
                critical=True,
                consecutive_failure_budget=3,
            ),
            tick=always_fails,
        )
        with pytest.raises(LoopEscalation) as excinfo:
            await asyncio.wait_for(loop.run(stop), timeout=0.5)
        return loop, excinfo.value

    loop, escalation = asyncio.run(exercise())
    assert "3 consecutive ticks" in str(escalation)
    assert loop.health().failed_ticks == 3
    # The streak resets on escalation so the supervisor-restarted worker gets a fresh budget
    # window — the restart policy's rolling window, not this counter, decides GIVEN_UP.
    assert loop.health().consecutive_failures == 0


def test_noncritical_loop_never_escalates_on_persistent_failure() -> None:
    async def exercise() -> CadencedLoop:
        stop = asyncio.Event()
        calls = 0

        async def always_fails(_: object) -> None:
            nonlocal calls
            calls += 1
            if calls >= 8:
                stop.set()
            raise RuntimeError("persistent")

        loop = CadencedLoop(
            policy=LoopPolicy(
                name="calibration",
                interval_seconds=0.001,
                timeout_seconds=0.05,
                critical=False,
                consecutive_failure_budget=3,
            ),
            tick=always_fails,
        )
        await asyncio.wait_for(loop.run(stop), timeout=0.5)
        return loop

    loop = asyncio.run(exercise())
    assert loop.health().failed_ticks >= 8
    assert loop.health().consecutive_failures >= 8


def _configured_passive_tape_policy() -> LoopPolicy:
    # Construct only the central loop wiring; no worker, executor, store or source
    # is started. Production _build_loops resolves the same defaults here.
    group = AppWorkerGroup(
        ticks=Mock(), config=RuntimeConfig(mode=RuntimeMode.SHADOW, symbols=("BTCUSDT",)),
        authority_store=Mock(),
    )
    return group._loops["passive_tape"]._policy


def test_passive_tape_configured_budget_fits_order_and_measurement_plus_db_headroom() -> None:
    policy = _configured_passive_tape_policy()
    assert policy.timeout_seconds == DEFAULT_PASSIVE_TAPE_TIMEOUT_SECONDS
    assert policy.timeout_seconds >= 2 * DEFAULT_TIMEOUT_SECONDS + 1.0
    assert policy.interval_seconds == DEFAULT_PASSIVE_TAPE_INTERVAL_SECONDS == 10.0
    assert policy.critical is True
    assert policy.consecutive_failure_budget == 5


def test_passive_tape_default_long_ticks_coalesce_without_overlap_or_lateness_failure(monkeypatch) -> None:
    policy = _configured_passive_tape_policy()
    elapsed = [0.0]
    starts = []
    duration = 2 * DEFAULT_TIMEOUT_SECONDS + 0.4
    assert policy.interval_seconds < duration < policy.timeout_seconds
    # Replace only loops/cadence.py's clock binding; asyncio's own real timeout clock is
    # untouched. The bounded async body advances virtual work without sleeping.
    monkeypatch.setattr("auto_trade.app.loops.cadence.time", SimpleNamespace(monotonic=lambda: elapsed[0]))

    async def exercise():
        stop = asyncio.Event()
        active = 0

        async def tick(context):
            nonlocal active
            assert active == 0
            active += 1
            starts.append(context.started_monotonic)
            assert context.deadline_monotonic - context.started_monotonic == pytest.approx(policy.timeout_seconds)
            elapsed[0] += duration
            await asyncio.sleep(0)
            active -= 1
            if len(starts) == 3:
                stop.set()

        loop = CadencedLoop(policy=policy, tick=tick)
        await asyncio.wait_for(loop.run(stop), timeout=1.0)
        return loop.health()

    health = asyncio.run(exercise())
    assert starts == pytest.approx([0.0, duration, 2 * duration])
    assert health.completed_ticks == 3 and health.failed_ticks == 0
    assert health.consecutive_failures == 0


def _imports(path: Path) -> tuple[str, ...]:
    names: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return tuple(names)


def test_app_core_does_not_import_legacy_runtime_or_execution_modules() -> None:
    root = Path("00_auto_trade/src/auto_trade/app")
    forbidden = ("trade", "bot_app", "auto_trade.execution")
    violations: list[str] = []
    for filename in ("runtime.py", "loops/cadence.py", "supervisor.py", "types.py", "ports.py"):
        path = root / filename
        for name in _imports(path):
            if any(name == item or name.startswith(item + ".") for item in forbidden):
                violations.append(f"{path}:{name}")
    assert violations == []


def test_application_services_never_import_legacy_or_effect_adapters() -> None:
    path = Path("00_auto_trade/src/auto_trade/app/entry_service.py")
    forbidden = (
        "trade",
        "bot_app",
        "auto_trade.execution.shadow",
        "auto_trade.execution.binance_virtual",
    )
    violations = [
        name
        for name in _imports(path)
        if any(name == item or name.startswith(item + ".") for item in forbidden)
    ]
    assert violations == []
