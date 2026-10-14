"""Lookahead audit: fail if any decision used future bars/pivots."""
from __future__ import annotations

from ..data.causal import detect_pivots, visible_pivots
from ..data.models import Bar


def audit(bars: list[Bar], left_k: int = 2, right_k: int = 2) -> dict:
    pivots = detect_pivots(bars, left_k, right_k)
    violations: list[str] = []
    for p in pivots:
        if p.confirmed_at != p.idx + right_k:
            violations.append(f"pivot@{p.idx} bad confirmed_at")
    # every bar's visible set must be subset of previous + newly confirmed
    prev: set[int] = set()
    for as_of in range(len(bars)):
        cur = {p.idx for p in visible_pivots(pivots, as_of)}
        if not cur >= prev - set():
            violations.append(f"non-monotonic visibility @{as_of}")
        future = [p for p in pivots if p.idx <= as_of < p.available_at]
        if any(p.idx in cur for p in future):
            violations.append(f"future pivot visible @{as_of}")
        prev = cur
    return {"pivots": len(pivots), "violations": violations,
            "pass": not violations}
