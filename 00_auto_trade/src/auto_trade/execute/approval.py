"""Approval conflict and claim-time context contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


class ApprovalConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class ApprovalContext:
    now: datetime
    portfolio_version: int
    reservation_version: int
    bracket_version: str
    health_version: str
    kill_epoch: int
    kill_entries: bool

    def __post_init__(self) -> None:
        if self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")


__all__ = [
    "ApprovalConflict",
    "ApprovalContext",
]
