"""Small coordination primitives for entry gate execution.

This module is intentionally pure: it does not know about brokers, risk engines,
orders, or environment flags. It only preserves gate ordering and short-circuit
semantics before larger executor code is moved behind a stable facade.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Optional, TypeVar


ContextT = TypeVar("ContextT")
ResultT = TypeVar("ResultT")
EntryGateStage = Callable[[ContextT], Optional[ResultT]]


@dataclass(frozen=True)
class InitialEntryGateResult:
    block: Optional[Any]
    gate_score: float
    q_cutoff: int
    grade_decision: Optional[Any] = None


@dataclass
class InitialEntryGateState:
    gate_score: Optional[float] = None
    q_cutoff: Optional[int] = None
    grade_decision: Optional[Any] = None
    # S4d: score-ensemble 내부 게이트 감점 누적(regime_engine 등 binary suppress → score 강등).
    # _run_initial_entry_gates 가 gate_score 에서 차감(외부 score_penalty 와 합산). pure float(엔진 의존 0).
    gate_penalty: float = 0.0


def run_entry_gate_stages(
    context: ContextT,
    *,
    stages: Iterable[EntryGateStage[ContextT, ResultT]],
) -> Optional[ResultT]:
    """Run ordered entry gate stages until one returns a blocking result."""
    for stage in stages:
        result = stage(context)
        if result is not None:
            return result
    return None
