"""P5 Scenario layer ownership and legacy execution import parity.

scenario_queue (zone 진입 상태머신) + scenario_fire (발화 시 TradeSignal 어댑터) 를
engine/execute/execution/ 에서 engine/decide/scenario/ 로 이동. 구 위치는 re-export wrapper.
P4(manage) 와 동일 컨벤션: 프로덕션 호출부는 engine.decide.scenario.* 경로, 테스트는 wrapper 경유.
"""

from __future__ import annotations

import importlib
from pathlib import Path


P5_SCENARIO_MODULES = ("scenario_queue", "scenario_fire")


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
    for name in P5_SCENARIO_MODULES:
        scenario_mod = importlib.import_module(f"engine.decide.scenario.{name}")
        legacy_mod = importlib.import_module(f"engine.execute.execution.{name}")
        assert legacy_mod is scenario_mod
        assert Path(legacy_mod.__file__) == Path(scenario_mod.__file__)
        for export_name in representative_exports[name]:
            assert getattr(legacy_mod, export_name) is getattr(scenario_mod, export_name)


def test_scenario_queue_state_path_unchanged_after_move():
    """이동해도 상태/저널 파일 경로가 프로젝트 루트 기준으로 보존(깊이 2 동일) 됨을 못박는다.

    engine/execute/execution/ 와 engine/decide/scenario/ 둘 다 루트에서 깊이 2 → Path(__file__).parents[2]
    가 양쪽 다 프로젝트 루트. 깊이가 다른 곳으로 옮겼다면 상태파일이 유실됐을 함정.
    """
    sq = importlib.import_module("engine.decide.scenario.scenario_queue")
    root = Path(__file__).resolve().parents[1]
    assert sq._ROOT == root
    assert sq._STATE_PATH == root / "data" / "state" / "scenario_queue.json"
    assert sq._COOLDOWN_PATH == root / "data" / "state" / "scenario_cooldown.json"
    # D-2(2026-06-28): scenario_transitions 저널 → data/observe/ (settings SSOT). state/cooldown=제자리.
    assert sq._JOURNAL_PATH == root / "data" / "observe" / "scenario_transitions.jsonl"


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

    for name in P5_SCENARIO_MODULES:
        path = root / "engine" / "decide" / "scenario" / f"{name}.py"
        source = path.read_text()
        for banned_import in banned + banned_from_package:
            if banned_import in source:
                offenders.append(f"{path.relative_to(root)} imports {banned_import}")

    assert offenders == []
