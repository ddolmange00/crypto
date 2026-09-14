"""Deterministic position-management decision core."""

from auto_trade.position.adds import (
    AddConfig,
    PlannedAddLeg,
    classify_add_situations,
    pyramid_add_band,
    pyramid_permission,
)
from auto_trade.position.classifier import classify_hard_situations
from auto_trade.position.conviction import (
    Conviction,
    ConvictionGroup,
    GroupEvidence,
    synthesize_conviction,
)
from auto_trade.position.lifecycle import (
    LifecyclePendingFacts,
    LifecycleState,
    LifecycleTransition,
    classify_lifecycle,
    classify_lifecycle_transition,
)
from auto_trade.position.models import (
    ManageAction,
    ManageDecision,
    Priority,
    Situation,
    SituationFact,
)
from auto_trade.position.llm import (
    ClampedManagementProposal,
    LLMManagementProposal,
    ProposalSource,
    clamp_management_proposal,
)
from auto_trade.position.payoff import (
    PayoffConfig,
    breakeven_stop,
    runner_trail_stop,
    tp1_scaleout_fraction,
)
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.position.priority import resolve_manage_action
from auto_trade.position.stops import (
    StopUpdateOutcome,
    apply_stop_update,
    enforce_no_retreat,
)

__all__ = [
    "AddConfig",
    "ClampedManagementProposal",
    "Conviction",
    "ConvictionGroup",
    "GroupEvidence",
    "LLMManagementProposal",
    "LifecyclePendingFacts",
    "LifecycleState",
    "LifecycleTransition",
    "ManageAction",
    "ManageDecision",
    "ManageFrame",
    "PayoffConfig",
    "PlannedAddLeg",
    "PositionSnapshot",
    "Priority",
    "ProposalSource",
    "Situation",
    "SituationFact",
    "StopUpdateOutcome",
    "apply_stop_update",
    "breakeven_stop",
    "classify_add_situations",
    "classify_hard_situations",
    "pyramid_add_band",
    "pyramid_permission",
    "classify_lifecycle",
    "classify_lifecycle_transition",
    "clamp_management_proposal",
    "enforce_no_retreat",
    "resolve_manage_action",
    "runner_trail_stop",
    "synthesize_conviction",
    "tp1_scaleout_fraction",
]
