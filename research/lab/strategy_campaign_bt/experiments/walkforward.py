"""Walkforward over time splits (TRAIN/VAL/TEST/HOLDOUT, order preserved)."""
from __future__ import annotations

from ..config import LabConfig
from ..data.loader import time_splits
from ..data.models import Bar, EntrySignal
from .ablation import run_ablation


def run_splits(bars: list[Bar], signals: list[EntrySignal],
               cfg: LabConfig) -> dict[str, dict]:
    s = cfg.splits
    parts = time_splits(bars, s.train, s.val, s.test, s.holdout)
    out: dict[str, dict] = {}
    for name, chunk in parts.items():
        idx = {b.idx for b in chunk}
        sigs = [x for x in signals if x.bar_idx in idx]
        out[name] = run_ablation(chunk, sigs, cfg)
    return out
