"""IMP-020 — Cross-engine confirmation filter.

For *target* signal engines (default: ``BreakdownSignalEngine``), the
selected signal must be backed by at least N *other* signal engines
firing the same direction on the same snapshot. Reduces single-engine
false positives on hard-to-detect patterns.

Defaults — pragmatic baseline
-----------------------------
- targets    : ``BreakdownSignalEngine``
- min_confirms: 1   (any single other engine agreeing is enough)

Default OFF. Activate via ``CRYPTO_CROSS_ENGINE_FILTER_ENABLED``.
Customise:
- ``CRYPTO_CROSS_ENGINE_FILTER_TARGETS`` — comma-separated engine names
- ``CRYPTO_CROSS_ENGINE_FILTER_MIN_CONFIRMS`` — int

Usage in caller (bot.py)::

    if not cross_engine_filter.passes(signal, candidates):
        continue  # block this entry
"""
from __future__ import annotations

import os
from typing import Any, Iterable, Set


DEFAULT_TARGETS = {"BreakdownSignalEngine"}
DEFAULT_MIN_CONFIRMS = 1


def is_enabled() -> bool:
    return os.getenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )


def get_targets() -> Set[str]:
    raw = os.getenv("CRYPTO_CROSS_ENGINE_FILTER_TARGETS", "")
    if not raw.strip():
        return set(DEFAULT_TARGETS)
    return {tok.strip() for tok in raw.split(",") if tok.strip()}


def get_min_confirms() -> int:
    raw = os.getenv("CRYPTO_CROSS_ENGINE_FILTER_MIN_CONFIRMS")
    if raw is None or raw == "":
        return DEFAULT_MIN_CONFIRMS
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return DEFAULT_MIN_CONFIRMS
    return max(0, v)


def passes(signal: Any, candidates: Iterable[Any]) -> bool:
    """Return True when entry should proceed, False to block.

    Permissive defaults: returns True when the filter is disabled, when
    the signal's engine is not a target, or when candidates is empty.
    """
    if not is_enabled():
        return True
    if signal is None:
        return True
    engine = str(getattr(signal, "engine_name", "")) or ""
    targets = get_targets()
    if engine not in targets:
        return True  # signal not subject to filter

    target_side = str(getattr(signal, "side", "")).lower()
    if target_side not in ("long", "short"):
        return True  # malformed signal — don't block

    confirms = 0
    for cand in candidates or ():
        if cand is None or cand is signal:
            continue
        cand_engine = str(getattr(cand, "engine_name", "")) or ""
        if cand_engine == engine:
            continue  # exclude same engine
        cand_side = str(getattr(cand, "side", "")).lower()
        if cand_side == target_side:
            confirms += 1
    return confirms >= get_min_confirms()


__all__ = (
    "DEFAULT_TARGETS",
    "DEFAULT_MIN_CONFIRMS",
    "is_enabled",
    "get_targets",
    "get_min_confirms",
    "passes",
)
