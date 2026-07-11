"""P3 thesis/risk-gate module ownership and legacy import parity."""

from __future__ import annotations

import importlib
from pathlib import Path


def test_thesis_modules_export_legacy_objects():
    thesis_builder = importlib.import_module("engine.decide.thesis.thesis_builder")
    legacy_builder = importlib.import_module("engine.decide.signal.thesis_builder")
    thesis_type = importlib.import_module("engine.decide.thesis.thesis_type")
    legacy_type = importlib.import_module("engine.decide.signal.thesis_type")

    assert legacy_builder.Thesis is thesis_builder.Thesis
    assert legacy_builder.build_thesis is thesis_builder.build_thesis
    assert legacy_builder._recompute_momentum_verdict is thesis_builder._recompute_momentum_verdict
    assert legacy_builder._is_trend_following is thesis_builder._is_trend_following

    assert legacy_type.ThesisType is thesis_type.ThesisType
    assert legacy_type.ENGINE_THESIS is thesis_type.ENGINE_THESIS
    assert legacy_type.THESIS_DEFAULT_STYLE is thesis_type.THESIS_DEFAULT_STYLE
    assert legacy_type.resolve_thesis_type is thesis_type.resolve_thesis_type
    assert legacy_type.thesis_default_style is thesis_type.thesis_default_style


def test_risk_gate_modules_export_legacy_objects():
    seq = importlib.import_module("engine.risk.risk.seq_quality")
    legacy_seq = importlib.import_module("engine.decide.signal.seq_quality")
    direction = importlib.import_module("engine.risk.risk.direction_block")
    legacy_direction = importlib.import_module("engine.decide.signal.direction_block")
    regime = importlib.import_module("engine.risk.risk.regime_engine_gate")
    legacy_regime = importlib.import_module("engine.decide.signal.regime_engine_gate")
    adaptive = importlib.import_module("engine.risk.risk.adaptive_grade")
    legacy_adaptive = importlib.import_module("engine.decide.signal.adaptive_grade")

    for name in (
        "SignalHealth",
        "EntryModeDecision",
        "compute_signal_health",
        "decide_entry_mode",
        "is_seq_enabled",
        "_derive_candle_inputs",
        "_momentum_state",
        "_drift_quality",
    ):
        assert getattr(legacy_seq, name) is getattr(seq, name)

    assert legacy_direction.has_safety_block is direction.has_safety_block
    assert legacy_direction.is_directional_block_long is direction.is_directional_block_long

    for name in ("RegimeFitDecision", "evaluate_regime_fit", "regime_engine_gate_enabled", "_classify"):
        assert getattr(legacy_regime, name) is getattr(regime, name)

    assert legacy_adaptive.GRADE_ORDER == adaptive.GRADE_ORDER
    assert legacy_adaptive.compute_grade_cutoff is adaptive.compute_grade_cutoff
    assert legacy_adaptive.is_grade_allowed is adaptive.is_grade_allowed


def test_production_callers_use_thesis_and_risk_gate_paths():
    root = Path(__file__).resolve().parents[1]
    production_files = {
        "executor": root / "engine" / "execute" / "execution" / "executor.py",
        "scenario_pipeline": root / "trade" / "strategy" / "scenario" / "pipeline.py",
        "support_dip": root / "trade" / "strategy" / "engines" / "support_dip_long_signal.py",
        "wyckoff_spring": root / "trade" / "strategy" / "engines" / "wyckoff_spring_signal.py",
        "liquidation_recover": root / "trade" / "strategy" / "engines" / "liquidation_recover.py",
    }
    sources = {name: path.read_text() for name, path in production_files.items()}

    banned = (
        "engine.decide.signal.thesis_builder",
        "engine.decide.signal.thesis_type",
        "engine.decide.signal.seq_quality",
        "engine.decide.signal.direction_block",
        "engine.decide.signal.regime_engine_gate",
        "engine.decide.signal.adaptive_grade",
    )
    for name, source in sources.items():
        for banned_import in banned:
            assert banned_import not in source, f"{name} still imports {banned_import}"

    thesis_source = (root / "engine" / "decide" / "thesis" / "thesis_builder.py").read_text()
    assert "engine.decide.signal.thesis_type" not in thesis_source
    risk_seq_source = (root / "engine" / "risk" / "risk" / "seq_quality.py").read_text()
    assert "engine.decide.signal.seq_quality" not in risk_seq_source
