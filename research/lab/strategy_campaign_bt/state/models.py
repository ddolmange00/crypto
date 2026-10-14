"""STRATEGY.md MGMT-01 vocab — copied verbatim, not invented."""
from __future__ import annotations

from enum import Enum


class CampaignLifecycle(str, Enum):
    PLANNED = "PLANNED"
    WORKING = "WORKING"
    OPEN = "OPEN"
    REDUCING = "REDUCING"
    CLOSED = "CLOSED"
    INVALIDATED = "INVALIDATED"


class MarketStage(str, Enum):
    ADVANCE = "ADVANCE"
    PULLBACK = "PULLBACK"
    RESUME = "RESUME"
    WEAKENING = "WEAKENING"
    REVERSAL = "REVERSAL"
    SHOCK = "SHOCK"
    UNKNOWN = "UNKNOWN"


class Protection(str, Enum):
    PROTECTED = "PROTECTED"
    PENDING = "PENDING"
    DEGRADED = "DEGRADED"


class ManagementAction(str, Enum):
    HOLD = "HOLD"
    ENTER = "ENTER"
    BUILD = "BUILD"
    PYRAMID = "PYRAMID"
    REDUCE = "REDUCE"
    EXIT = "EXIT"
    ADJUST_PROTECTION = "ADJUST_PROTECTION"
    CANCEL_PENDING = "CANCEL_PENDING"
    REPLAN = "REPLAN"
    WAIT = "WAIT"
