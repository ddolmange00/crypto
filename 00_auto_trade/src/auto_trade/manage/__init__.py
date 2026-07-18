"""Deterministic position-management decision core."""

from auto_trade.manage.classifier import classify_hard_situations
from auto_trade.manage.conviction import (
    Conviction,
    ConvictionGroup,
    GroupEvidence,
    synthesize_conviction,
)
from auto_trade.manage.lifecycle import LifecycleState, classify_lifecycle
from auto_trade.manage.models import (
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.manage.llm import (
    ClampedManagementProposal,
    LLMManagementProposal,
    ProposalSource,
    clamp_management_proposal,
)
from auto_trade.manage.ports import ManageFrame, PositionSnapshot
from auto_trade.manage.priority import resolve_manage_action
from auto_trade.manage.stops import enforce_no_retreat

__all__ = [
    "ClampedManagementProposal",
    "Conviction",
    "ConvictionGroup",
    "GroupEvidence",
    "LLMManagementProposal",
    "LifecycleState",
    "ManageAction",
    "ManageDecision",
    "ManageFrame",
    "PositionSnapshot",
    "Priority",
    "ProposalSource",
    "Situation",
    "SituationFact",
    "classify_hard_situations",
    "classify_lifecycle",
    "clamp_management_proposal",
    "enforce_no_retreat",
    "resolve_manage_action",
    "synthesize_conviction",
]
