"""P4 Manage layer ownership and legacy execution import parity."""

from __future__ import annotations

import importlib
from pathlib import Path


P4_MANAGE_MODULES = (
    "position_monitor",
    "style_manager",
    "persona_classifier",
    "pyramiding_engine",
    "position_adopter",
    "triple_barrier",
    "chandelier_stop",
    "breakeven_r",
    "dynamic_tp_reanchor",
    "pre_tp_giveback",
    "pre_tp_profit_trail",
    "pre_tp_trail_defer",
    "partial_exit",
    "tp_downward",
    "adaptive_time_stop",
    "stop_tighten_guard",
    "reverse_exit",
)


def test_manage_modules_are_legacy_execution_modules():
    representative_exports = {
        "position_monitor": ("PositionMonitor", "PositionUpdate"),
        "style_manager": ("StyleManager",),
        "persona_classifier": ("apply_persona_to_signal", "classify_persona"),
        "pyramiding_engine": ("AddonDecision", "evaluate_addon"),
        "position_adopter": ("adopt_orphan_positions", "compute_dynamic_levels"),
        "triple_barrier": ("ExitDecision", "evaluate_triple_barrier"),
        "chandelier_stop": ("compute_chandelier_sl", "apply_chandelier_trailing"),
        "breakeven_r": ("compute_r_multiple", "apply_breakeven_r"),
        "dynamic_tp_reanchor": ("ReanchorResult", "apply_dynamic_tp2_reanchor"),
        "pre_tp_giveback": ("GivebackDecision", "evaluate_giveback"),
        "pre_tp_profit_trail": ("apply_pre_tp_profit_trail",),
        "pre_tp_trail_defer": ("TrailDeferDecision", "evaluate_trail_defer"),
        "partial_exit": ("ExitAction", "apply_partial_tp1"),
        "tp_downward": ("TPDownDecision", "evaluate_tp_downward"),
        "adaptive_time_stop": ("TimeStopDecision", "evaluate_time_stop_extension"),
        "stop_tighten_guard": ("allow_sl_tighten",),
        "reverse_exit": ("ReverseExitDecision", "evaluate"),
    }
    for name in P4_MANAGE_MODULES:
        manage_mod = importlib.import_module(f"engine.manage.manage.{name}")
        legacy_mod = importlib.import_module(f"engine.execute.execution.{name}")
        assert legacy_mod is manage_mod
        assert Path(legacy_mod.__file__) == Path(manage_mod.__file__)
        for export_name in representative_exports[name]:
            assert getattr(legacy_mod, export_name) is getattr(manage_mod, export_name)


def test_core_manage_contract_objects_remain_available():
    position_monitor = importlib.import_module("engine.manage.manage.position_monitor")
    style_manager = importlib.import_module("engine.manage.manage.style_manager")
    persona = importlib.import_module("engine.manage.manage.persona_classifier")
    pyramiding = importlib.import_module("engine.manage.manage.pyramiding_engine")
    adopter = importlib.import_module("engine.manage.manage.position_adopter")
    triple_barrier = importlib.import_module("engine.manage.manage.triple_barrier")
    chandelier = importlib.import_module("engine.manage.manage.chandelier_stop")
    breakeven = importlib.import_module("engine.manage.manage.breakeven_r")
    partial_exit = importlib.import_module("engine.manage.manage.partial_exit")
    reverse_exit = importlib.import_module("engine.manage.manage.reverse_exit")

    assert hasattr(position_monitor, "PositionMonitor")
    assert hasattr(position_monitor, "PositionUpdate")
    assert hasattr(style_manager, "StyleManager")
    assert hasattr(persona, "apply_persona_to_signal")
    assert hasattr(pyramiding, "evaluate_addon")
    assert hasattr(adopter, "adopt_orphan_positions")
    assert hasattr(triple_barrier, "evaluate_triple_barrier")
    assert hasattr(chandelier, "apply_chandelier_trailing")
    assert hasattr(breakeven, "apply_breakeven_r")
    assert hasattr(partial_exit, "apply_partial_tp1")
    assert hasattr(reverse_exit, "evaluate")


def test_production_callers_use_manage_paths_for_p4_modules():
    root = Path(__file__).resolve().parents[1]
    banned = tuple(f"engine.execute.execution.{name}" for name in P4_MANAGE_MODULES)
    banned_from_package = tuple(f"from engine.execute.execution import {name}" for name in P4_MANAGE_MODULES)
    skipped_parts = {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "tests",
    }
    legacy_wrapper_paths = {
        root / "engine" / "execute" / "execution" / f"{name}.py" for name in P4_MANAGE_MODULES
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


def test_manage_modules_do_not_depend_on_legacy_execution_wrappers():
    root = Path(__file__).resolve().parents[1]
    banned = tuple(f"engine.execute.execution.{name}" for name in P4_MANAGE_MODULES)
    banned_from_package = tuple(f"from engine.execute.execution import {name}" for name in P4_MANAGE_MODULES)
    offenders: list[str] = []

    for name in P4_MANAGE_MODULES:
        path = root / "engine" / "manage" / "manage" / f"{name}.py"
        source = path.read_text()
        for banned_import in banned + banned_from_package:
            if banned_import in source:
                offenders.append(f"{path.relative_to(root)} imports {banned_import}")

    assert offenders == []
