"""Point-in-time evidence and validation contracts."""

from auto_trade.learn.events import EventEnvelope, build_event
from auto_trade.learn.acceptance import (
    AcceptanceDisposition,
    AcceptanceMetrics,
    AcceptanceResult,
    AcceptanceSpec,
    evaluate_acceptance,
)

__all__ = [
    "AcceptanceDisposition",
    "AcceptanceMetrics",
    "AcceptanceResult",
    "AcceptanceSpec",
    "EventEnvelope",
    "build_event",
    "evaluate_acceptance",
]
