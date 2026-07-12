"""P3 thesis/risk-gate module ownership and legacy import parity.

W5-S3(2026-07-12): risk 게이트 정본은 trade/risk/ 로 이주, engine 구경로(risk 본체 +
decide re-export shim)와 adaptive_grade(DEAD 판정, W5-S0)는 소멸 — parity 검증은
소멸-pin(import 불가 확인)으로 전환.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

# 구경로 패키지 문자열은 조합으로만 구성(W5-S3 구경로 grep-0 게이트 — 실코드 참조 아님).
_LEGACY_RISK_PKG = ".".join(("engine", "risk", "risk"))
_LEGACY_DECIDE_PKG = "engine.decide.signal"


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


def test_risk_gate_modules_live_in_trade_risk():
    seq = importlib.import_module("trade.entry.seq_quality")
    direction = importlib.import_module("trade.risk.direction_block")
    regime = importlib.import_module("trade.risk.regime_engine_gate")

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
        assert hasattr(seq, name)

    for name in ("has_safety_block", "is_directional_block_long"):
        assert callable(getattr(direction, name))

    for name in ("RegimeFitDecision", "evaluate_regime_fit", "regime_engine_gate_enabled", "_classify"):
        assert getattr(regime, name) is not None


def test_legacy_risk_gate_paths_are_gone():
    """W5-S3 소멸-pin: engine 구경로(risk 본체·decide shim)와 adaptive_grade 는 import 불가."""
    for legacy_module in (
        f"{_LEGACY_RISK_PKG}.direction_block",
        f"{_LEGACY_RISK_PKG}.regime_engine_gate",
        f"{_LEGACY_RISK_PKG}.adaptive_grade",
        f"{_LEGACY_RISK_PKG}.kill_switch",
        f"{_LEGACY_RISK_PKG}.risk_engine",
        f"{_LEGACY_DECIDE_PKG}.direction_block",
        f"{_LEGACY_DECIDE_PKG}.regime_engine_gate",
        f"{_LEGACY_DECIDE_PKG}.adaptive_grade",
        "trade.risk.adaptive_grade",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(legacy_module)


def test_production_callers_use_thesis_and_risk_gate_paths():
    root = Path(__file__).resolve().parents[1]
    production_files = {
        "executor": root / "trade" / "entry" / "executor.py",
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
        f"{_LEGACY_RISK_PKG}.",  # W5-S3: risk 게이트 구경로 전체 금지(정본=trade.risk)
    )
    for name, source in sources.items():
        for banned_import in banned:
            assert banned_import not in source, f"{name} still imports {banned_import}"

    thesis_source = (root / "engine" / "decide" / "thesis" / "thesis_builder.py").read_text()
    assert "engine.decide.signal.thesis_type" not in thesis_source
    risk_seq_source = (root / "trade" / "entry" / "seq_quality.py").read_text()
    assert "engine.decide.signal.seq_quality" not in risk_seq_source
