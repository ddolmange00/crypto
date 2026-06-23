"""Legacy import wrapper for regime engine risk-gate contracts."""

from __future__ import annotations

from engine.risk.risk.regime_engine_gate import (
    RegimeFitDecision,
    _adx_thresholds,
    _adx_value,
    _classify,
    evaluate_regime_fit,
    regime_engine_gate_enabled,
)

__all__ = [
    "RegimeFitDecision",
    "regime_engine_gate_enabled",
    "evaluate_regime_fit",
    "_classify",
    "_adx_thresholds",
    "_adx_value",
]
