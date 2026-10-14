"""Evidence grading. Synthetic bars are unit/integration-test ONLY and can
never back an alpha claim. The pipeline stamps every result; alpha ledger
writes require REAL_RESEARCH (see alpha/pipeline.py)."""
from __future__ import annotations

from enum import Enum


class EvidenceGrade(str, Enum):
    SYNTHETIC_TEST_ONLY = "SYNTHETIC_TEST_ONLY"
    REAL_RESEARCH = "REAL_RESEARCH"


class EvidenceError(RuntimeError):
    pass


def require_real(grade: EvidenceGrade, what: str) -> None:
    if grade != EvidenceGrade.REAL_RESEARCH:
        raise EvidenceError(
            f"{what} requires REAL_RESEARCH evidence; got {grade.value}. "
            f"Synthetic results are not alpha evidence.")
