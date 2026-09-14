"""Typed LLM management proposal with deterministic clamp precedence."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple

from auto_trade.position.models import (
    ACTION_RISK_ORDER,
    ManageAction,
    ManageDecision,
    Priority,
)
from auto_trade.position.stops import enforce_no_retreat
from auto_trade.strategies.models import Side


class ProposalSource(str, Enum):
    LLM_CLAMPED = "llm_clamped"
    DETERMINISTIC_HARD = "deterministic_hard"
    DETERMINISTIC_FALLBACK = "deterministic_fallback"


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class LLMManagementProposal:
    proposal_id: str
    position_id: str
    frame_id: str
    position_version: int
    action: ManageAction
    confidence: float
    proposed_stop: Optional[float]
    partial_exit_fraction: Optional[float]
    issued_at: datetime
    expires_at: datetime
    model_version: str
    rationale: str

    def __post_init__(self) -> None:
        for name in (
            "proposal_id",
            "position_id",
            "frame_id",
            "model_version",
            "rationale",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        if self.position_version < 0:
            raise ValueError("position version must be non-negative")
        if not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be in [0, 1]")
        if self.proposed_stop is not None and (
            not math.isfinite(self.proposed_stop) or self.proposed_stop <= 0
        ):
            raise ValueError("proposed stop must be finite and positive")
        if self.action is ManageAction.TIGHTEN_STOP and self.proposed_stop is None:
            raise ValueError("tighten-stop proposal requires proposed_stop")
        if self.action is ManageAction.PARTIAL_EXIT:
            if (
                self.partial_exit_fraction is None
                or not math.isfinite(self.partial_exit_fraction)
                or not 0 < self.partial_exit_fraction < 1
            ):
                raise ValueError("partial exit fraction must be in (0, 1)")
        elif self.partial_exit_fraction is not None:
            raise ValueError("partial exit fraction belongs only to PARTIAL_EXIT")
        _aware(self.issued_at, "issued_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.issued_at:
            raise ValueError("proposal expiry must follow issuance")


@dataclass(frozen=True)
class ClampedManagementProposal:
    action: ManageAction
    stop_price: Optional[float]
    partial_exit_fraction: Optional[float]
    source: ProposalSource
    reasons: Tuple[str, ...]
    proposal_id: Optional[str]


@dataclass(frozen=True)
class LLMClampReplayV1:
    """Exact, versioned inputs and output for deterministic clamp replay.

    The LLM text/model call is intentionally outside semantic replay.  Only its typed proposal and
    every deterministic clamp input are durable; replay recomputes ``expected`` and refuses a packet
    whose stored result does not match.  This keeps model nondeterminism out of the decision proof.
    """

    proposal: LLMManagementProposal
    side: Side
    current_stop: float
    mark_price: float
    now: datetime
    confidence_floor: float
    max_stop_distance_fraction: float
    expected: ClampedManagementProposal
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.proposal, LLMManagementProposal):
            raise ValueError("proposal must be LLMManagementProposal")
        if not isinstance(self.side, Side):
            raise ValueError("side must be Side")
        if not isinstance(self.expected, ClampedManagementProposal):
            raise ValueError("expected must be ClampedManagementProposal")
        _aware(self.now, "now")
        if not math.isfinite(self.current_stop) or self.current_stop <= 0:
            raise ValueError("current_stop must be finite and positive")
        if not math.isfinite(self.mark_price) or self.mark_price <= 0:
            raise ValueError("mark_price must be finite and positive")
        if self.schema_version != 1:
            raise ValueError("unsupported LLM clamp replay schema")


def _fallback(
    decision: ManageDecision,
    source: ProposalSource,
    reason: str,
) -> ClampedManagementProposal:
    return ClampedManagementProposal(
        action=decision.action,
        stop_price=None,
        partial_exit_fraction=None,
        source=source,
        reasons=(reason,),
        proposal_id=None,
    )


def clamp_management_proposal(
    decision: ManageDecision,
    proposal: LLMManagementProposal,
    *,
    side: Side,
    current_stop: float,
    mark_price: float,
    now: datetime,
    confidence_floor: float,
    max_stop_distance_fraction: float,
) -> ClampedManagementProposal:
    _aware(now, "now")
    if not math.isfinite(confidence_floor) or not 0 <= confidence_floor <= 1:
        raise ValueError("confidence floor must be in [0, 1]")
    if (
        not math.isfinite(max_stop_distance_fraction)
        or not 0 < max_stop_distance_fraction < 1
    ):
        raise ValueError("max stop distance fraction must be in (0, 1)")
    if not math.isfinite(mark_price) or mark_price <= 0:
        raise ValueError("mark price must be finite and positive")

    if decision.priority <= Priority.P1_HARD_INVALIDATION:
        return _fallback(decision, ProposalSource.DETERMINISTIC_HARD, "hard_priority")
    if (
        proposal.position_id != decision.position_id
        or proposal.frame_id != decision.frame_id
        or proposal.position_version != decision.position_version
    ):
        return _fallback(decision, ProposalSource.DETERMINISTIC_FALLBACK, "identity_mismatch")
    if not proposal.issued_at <= now <= proposal.expires_at:
        return _fallback(decision, ProposalSource.DETERMINISTIC_FALLBACK, "proposal_stale")
    if proposal.confidence < confidence_floor:
        return _fallback(decision, ProposalSource.DETERMINISTIC_FALLBACK, "low_confidence")
    if (
        proposal.action is ManageAction.ADD_PARTIAL
        and decision.action is not ManageAction.ADD_PARTIAL
    ):
        return _fallback(decision, ProposalSource.DETERMINISTIC_FALLBACK, "unplanned_add")

    deterministic_rank = ACTION_RISK_ORDER[decision.action]
    proposal_rank = ACTION_RISK_ORDER[proposal.action]
    if proposal_rank > deterministic_rank:
        return _fallback(
            decision,
            ProposalSource.DETERMINISTIC_FALLBACK,
            "proposal_relaxes_deterministic_action",
        )

    stop_price = None
    if proposal.action is ManageAction.TIGHTEN_STOP:
        stop_price = enforce_no_retreat(side, current_stop, proposal.proposed_stop)
        if side is Side.LONG:
            stop_price = max(stop_price, mark_price * (1 - max_stop_distance_fraction))
            if stop_price >= mark_price:
                return _fallback(
                    decision, ProposalSource.DETERMINISTIC_FALLBACK, "long_stop_not_protective"
                )
        else:
            stop_price = min(stop_price, mark_price * (1 + max_stop_distance_fraction))
            if stop_price <= mark_price:
                return _fallback(
                    decision, ProposalSource.DETERMINISTIC_FALLBACK, "short_stop_not_protective"
                )

    return ClampedManagementProposal(
        action=proposal.action,
        stop_price=stop_price,
        partial_exit_fraction=proposal.partial_exit_fraction,
        source=ProposalSource.LLM_CLAMPED,
        reasons=("schema_identity_ttl_confidence_and_risk_clamps_passed",),
        proposal_id=proposal.proposal_id,
    )


__all__ = [
    "ClampedManagementProposal",
    "LLMClampReplayV1",
    "LLMManagementProposal",
    "ProposalSource",
    "clamp_management_proposal",
]
