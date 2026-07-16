"""Strategy evidence, specifications, and evaluation contracts."""

from auto_trade.strategy.confluence import combine_detections
from auto_trade.strategy.detector import DetectionContext, Detector
from auto_trade.strategy.evaluator import StrategyEvaluator
from auto_trade.strategy.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    OpinionDisposition,
    OpinionGrade,
    Side,
    SignalDetection,
    StrategyOpinion,
    TrendlineGeometry,
)
from auto_trade.strategy.registry import StrategyRegistry
from auto_trade.strategy.spec import (
    CandleRequirement,
    FieldValueKind,
    GapPolicy,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)
from auto_trade.strategy.defaults import build_default_strategy_registry

__all__ = [
    "AnchorBand",
    "AnchorKind",
    "CandleRequirement",
    "EvidenceGroup",
    "FieldValueKind",
    "GapPolicy",
    "MicroAnchor",
    "OpinionDisposition",
    "OpinionGrade",
    "Side",
    "SignalDetection",
    "StrategyEvaluator",
    "StrategyOpinion",
    "TrendlineGeometry",
    "StrategyRegistry",
    "StrategySpec",
    "StrategyFieldRequirement",
    "StrategyState",
    "combine_detections",
    "DetectionContext",
    "Detector",
    "build_default_strategy_registry",
]
