"""Manage layer ownership contract (Wave 3 M-A + M-B).

위성 관리 모듈(M-A)에 더해 상태기계 ``position_monitor``·``preset_safety`` 도 ``trade.manage.*``
로 이주 완료(M-B). 레거시 execute-path re-export 래퍼·position_monitor shim 은 전부 제거됐다
(이중 거주 0)."""

from __future__ import annotations

import importlib
from pathlib import Path


# 위성 = trade.manage.* 로 이주 (M-A). early_loss_cut·exit_route_prior 는 전용 테스트 소유.
TRADE_MANAGE_SATELLITES = (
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

# position_monitor = 상태기계, trade.manage 이주 완료 (M-B).
REPRESENTATIVE_EXPORTS = {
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
    "partial_exit": ("apply_vol_state_to_partial_pct", "get_partial_pct"),
    "tp_downward": ("TPDownDecision", "evaluate_tp_downward"),
    "adaptive_time_stop": ("TimeStopDecision", "evaluate_time_stop_extension"),
    "stop_tighten_guard": ("allow_sl_tighten",),
    "reverse_exit": ("ReverseExitDecision", "evaluate"),
}


def test_satellites_live_in_trade_manage_with_exports():
    for name in TRADE_MANAGE_SATELLITES:
        module = importlib.import_module(f"trade.manage.{name}")
        assert Path(module.__file__).parent.name == "manage"
        assert Path(module.__file__).parents[1].name == "trade"
        for export_name in REPRESENTATIVE_EXPORTS[name]:
            assert hasattr(module, export_name), f"{name}.{export_name} missing"


def test_position_monitor_lives_in_trade_manage():
    """상태기계 position_monitor·preset_safety 는 trade.manage 로 이주됨(M-B)."""
    module = importlib.import_module("trade.manage.position_monitor")
    assert Path(module.__file__).parent.name == "manage"
    assert Path(module.__file__).parents[1].name == "trade"
    assert hasattr(module, "PositionMonitor")
    assert hasattr(module, "PositionUpdate")
    ps = importlib.import_module("trade.manage.preset_safety")
    assert Path(ps.__file__).parent.name == "manage"
    assert hasattr(ps, "evaluate_preset_safety")


def test_legacy_position_monitor_paths_removed():
    """position_monitor 구경로(engine.manage.manage / engine.execute.execution shim)는 삭제됨(M-B)."""
    for legacy in ("engine.manage.manage.position_monitor",
                   "engine.execute.execution.position_monitor",
                   "engine.manage.monitor.preset_safety"):
        try:
            importlib.import_module(legacy)
        except ModuleNotFoundError:
            continue
        raise AssertionError(f"legacy path {legacy} still importable")


def test_legacy_execute_wrappers_removed_for_satellites():
    """위성에 대한 engine.execute.execution.* re-export 래퍼는 삭제됐다(이중 거주 0)."""
    for name in TRADE_MANAGE_SATELLITES:
        try:
            importlib.import_module(f"engine.execute.execution.{name}")
        except ModuleNotFoundError:
            continue
        raise AssertionError(
            f"legacy execute-path wrapper engine.execute.execution.{name} still importable"
        )


def test_no_production_caller_uses_legacy_satellite_paths():
    """프로덕션 소비처는 위성을 trade.manage.* 로만 import — 구경로 잔존 0."""
    root = Path(__file__).resolve().parents[1]
    banned = tuple(
        f"engine.execute.execution.{name}" for name in TRADE_MANAGE_SATELLITES
    ) + tuple(
        f"engine.manage.manage.{name}" for name in TRADE_MANAGE_SATELLITES
    )
    skipped_parts = {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "tests",
    }
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        if any(part in skipped_parts for part in path.parts):
            continue
        source = path.read_text()
        for banned_import in banned:
            if banned_import in source:
                offenders.append(f"{path.relative_to(root)} references {banned_import}")

    assert offenders == []
