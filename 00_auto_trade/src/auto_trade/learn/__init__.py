"""Point-in-time evidence and validation contracts."""

from auto_trade.learn.events import EventEnvelope, build_event
from auto_trade.learn.calibration import (
    CalibrationConfig,
    CalibrationStore,
    GraduationState,
    SqliteCalibrationStore,
    resolve_edge_estimate,
)
from auto_trade.learn.effective_n import EffectiveObservation, effective_sample_size
from auto_trade.learn.acceptance import (
    AcceptanceDisposition,
    AcceptanceMetrics,
    AcceptanceResult,
    AcceptanceSpec,
    evaluate_acceptance,
)
from auto_trade.learn.risk_decisions import (
    RiskDecisionRecord,
    RiskLane,
    RiskVerdict,
    SqliteRiskDecisionStore,
)
from auto_trade.learn.scan_disposition import (
    ScanDisposition,
    ScanDispositionAsOf,
    ScanDispositionRecord,
    ScanDispositionRun,
    SqliteScanDispositionStore,
    classify_reasons,
)

__all__ = [
    "AcceptanceDisposition",
    "AcceptanceMetrics",
    "AcceptanceResult",
    "AcceptanceSpec",
    "CalibrationConfig",
    "CalibrationStore",
    "EffectiveObservation",
    "EventEnvelope",
    "GraduationState",
    "RiskDecisionRecord",
    "RiskLane",
    "RiskVerdict",
    "ScanDisposition",
    "ScanDispositionAsOf",
    "ScanDispositionRecord",
    "ScanDispositionRun",
    "SqliteCalibrationStore",
    "SqliteRiskDecisionStore",
    "SqliteScanDispositionStore",
    "build_event",
    "classify_reasons",
    "evaluate_acceptance",
    "effective_sample_size",
    "resolve_edge_estimate",
]
