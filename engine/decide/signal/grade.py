"""Legacy import wrapper for neutral grade contracts."""

from __future__ import annotations

from engine.decide.grade.grade import (
    GRADE_A,
    GRADE_A_PLUS,
    GRADE_B,
    GRADE_C,
    GradeDecision,
    classify_grade,
)

__all__ = (
    "GRADE_A_PLUS",
    "GRADE_A",
    "GRADE_B",
    "GRADE_C",
    "GradeDecision",
    "classify_grade",
)
