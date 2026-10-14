"""Reentry lineage (new trigger + new approval + genealogy to origin)."""
from __future__ import annotations

from .build import reentry_ok as _ok


def reentry_allowed(new_trigger_key: str, consumed: set[str],
                    prior_closed: bool) -> bool:
    return _ok(new_trigger_key, consumed, prior_closed)
