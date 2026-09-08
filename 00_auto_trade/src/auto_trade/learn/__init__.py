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
    evaluate_partial_acceptance,
)
from auto_trade.learn.paired_block import (
    PairedBlockRefused,
    PairedBlockResult,
    paired_block_bootstrap,
)
from auto_trade.learn.point_in_time import FeatureValue, latest_available
from auto_trade.learn.trials import (
    Campaign,
    HoldoutAccess,
    InMemoryTrialLedger,
    SqliteTrialLedger,
    TrialRecord,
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
    "Campaign",
    "EffectiveObservation",
    "EventEnvelope",
    "FeatureValue",
    "GraduationState",
    "HoldoutAccess",
    "InMemoryTrialLedger",
    "PairedBlockRefused",
    "PairedBlockResult",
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
    "SqliteTrialLedger",
    "TrialRecord",
    "build_event",
    "latest_available",
    "paired_block_bootstrap",
    "classify_reasons",
    "evaluate_acceptance",
    "evaluate_partial_acceptance",
    "effective_sample_size",
    "resolve_edge_estimate",
]
