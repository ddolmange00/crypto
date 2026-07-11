"""Scenario layer ownership + legacy execution import parity (Wave 2 S1).

scenario_queue (zone 진입 상태머신) + scenario_fire (발화 시 TradeSignal 어댑터) 의 정본은
trade/strategy/scenario/{queue,fire}.py 로 이주(engine/decide/scenario → trade/strategy/scenario,
그 전 engine/execute/execution → engine/decide/scenario 승계). 구 execute/execution 위치는
re-export wrapper. 프로덕션 호출부는 trade.strategy.scenario.* 경로, 테스트는 wrapper 경유(구경로 계약 유지).
"""

from __future__ import annotations

import importlib
from pathlib import Path


# 구 wrapper 모듈명(engine/execute/execution) → 정본 모듈명(trade/strategy/scenario)
_WRAPPER_TO_CANONICAL = {"scenario_queue": "queue", "scenario_fire": "fire"}
P5_SCENARIO_MODULES = tuple(_WRAPPER_TO_CANONICAL)


def test_scenario_modules_are_legacy_execution_modules():
    representative_exports = {
        "scenario_queue": (
            "enqueue_scenario",
            "evaluate_scenario_pass",
            "is_scenario_entry_enabled",
            "is_scenario_execute_enabled",
            "journal_event",
        ),
        "scenario_fire": ("build_scenario_signal",),
    }
    for wrapper_name, canonical in _WRAPPER_TO_CANONICAL.items():
        scenario_mod = importlib.import_module(f"trade.strategy.scenario.{canonical}")
        legacy_mod = importlib.import_module(f"engine.execute.execution.{wrapper_name}")
        assert legacy_mod is scenario_mod
        assert Path(legacy_mod.__file__) == Path(scenario_mod.__file__)
        for export_name in representative_exports[wrapper_name]:
            assert getattr(legacy_mod, export_name) is getattr(scenario_mod, export_name)


def test_scenario_queue_state_path_unchanged_after_move():
    """이주해도 상태/저널 파일 경로가 config.settings.PROJECT_ROOT 앵커로 보존됨을 못박는다.

    _ROOT=PROJECT_ROOT(절대 앵커)라 파일 물리 위치(engine→trade/strategy/scenario, 깊이 변화)와
    무관하게 큐 레코드가 같은 경로에서 read/write — 재시작 후 라이브 큐 유실 함정 차단.
    """
    q = importlib.import_module("trade.strategy.scenario.queue")
    root = Path(__file__).resolve().parents[1]
    assert q._ROOT == root
    assert q._STATE_PATH == root / "data" / "state" / "scenario_queue.json"
    assert q._COOLDOWN_PATH == root / "data" / "state" / "scenario_cooldown.json"
    # D-2(2026-06-28): scenario_transitions 저널 → data/observe/ (settings SSOT). state/cooldown=제자리.
    assert q._JOURNAL_PATH == root / "data" / "observe" / "scenario_transitions.jsonl"


def test_production_callers_use_scenario_paths_for_p5_modules():
    root = Path(__file__).resolve().parents[1]
    banned = tuple(f"engine.execute.execution.{name}" for name in P5_SCENARIO_MODULES)
    banned_from_package = tuple(
        f"from engine.execute.execution import {name}" for name in P5_SCENARIO_MODULES
    )
    skipped_parts = {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "tests",
    }
    legacy_wrapper_paths = {
        root / "engine" / "execute" / "execution" / f"{name}.py" for name in P5_SCENARIO_MODULES
    }
    offenders: list[str] = []

    for path in root.rglob("*.py"):
        if any(part in skipped_parts for part in path.parts):
            continue
        if path in legacy_wrapper_paths:
            continue
        source = path.read_text()
        for banned_import in banned + banned_from_package:
            if banned_import in source:
                offenders.append(f"{path.relative_to(root)} imports {banned_import}")

    assert offenders == []


def test_scenario_modules_do_not_depend_on_legacy_execution_wrappers():
    root = Path(__file__).resolve().parents[1]
    banned = tuple(f"engine.execute.execution.{name}" for name in P5_SCENARIO_MODULES)
    banned_from_package = tuple(
        f"from engine.execute.execution import {name}" for name in P5_SCENARIO_MODULES
    )
    offenders: list[str] = []

    for canonical in _WRAPPER_TO_CANONICAL.values():
        path = root / "trade" / "strategy" / "scenario" / f"{canonical}.py"
        source = path.read_text()
        for banned_import in banned + banned_from_package:
            if banned_import in source:
                offenders.append(f"{path.relative_to(root)} imports {banned_import}")

    assert offenders == []
