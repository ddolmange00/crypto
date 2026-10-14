"""Experiment registry (EVID-03 pre-registration; no post-hoc hypothesis swaps)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ExperimentSpec:
    exp_id: str
    hypothesis: str
    baseline: str
    changed: tuple[str, ...]
    fixed: tuple[str, ...]
    seed: int
    code_version: str = "lab-v1"


REGISTRY: list[ExperimentSpec] = [
    ExperimentSpec("E0", "frozen C-E1 entry edge alone", "none", ("entry",),
                   ("data", "costs", "signals"), 7),
    ExperimentSpec("E1", "+ structural protection", "E0", ("protection",),
                   ("entry", "data", "costs"), 7),
    ExperimentSpec("E2", "+ build", "E1", ("build",), ("entry+protection",), 7),
    ExperimentSpec("E3", "+ pyramid", "E2", ("pyramid",), ("entry+protection+build",), 7),
    ExperimentSpec("E4", "+ partial reduce", "E3", ("partial",), ("E3",), 7),
    ExperimentSpec("E5", "+ trail", "E4", ("trail",), ("E4",), 7),
    ExperimentSpec("E6", "+ reentry", "E5", ("reentry",), ("E5",), 7),
    ExperimentSpec("E7", "full PM", "E6", ("full",), ("E6",), 7),
]


def get(exp_id: str) -> ExperimentSpec:
    for s in REGISTRY:
        if s.exp_id == exp_id:
            return s
    raise KeyError(exp_id)
