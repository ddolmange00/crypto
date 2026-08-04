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
    # ADVISORY-ONLY (grok T4 S2, 2026-08-04): claim 게이트의 kill 진실은 durable authority
    # 재독(effect_store)이 소유한다 — 이 필드는 claim 경로에서 읽히지 않으며(ADD 레인은
    # False 하드코드) 미래 소비자가 이것을 판정 입력으로 오인하면 이중 경로가 된다.
    # 판정에 쓰지 말 것; 제거는 호출부 전수 동반이라 이 잠금 주석으로 1차 봉인.
    kill_entries: bool

    def __post_init__(self) -> None:
        if self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")


__all__ = [
    "ApprovalConflict",
    "ApprovalContext",
]
