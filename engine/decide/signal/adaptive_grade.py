"""Legacy import wrapper for adaptive grade risk contracts."""

from __future__ import annotations

from engine.risk.risk.adaptive_grade import (
    GRADE_ORDER,
    compute_grade_cutoff,
    is_grade_allowed,
)

__all__ = ["GRADE_ORDER", "compute_grade_cutoff", "is_grade_allowed"]
