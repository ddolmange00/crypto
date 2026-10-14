"""Pyramid gate detail — structural resume evidence required."""
from __future__ import annotations

from .build import pyramid_ok as _ok
from ..playbooks.pb01 import PB01Memory


def pyramid_allowed(memory: PB01Memory, thesis_valid: bool,
                    r_reached_only: bool) -> bool:
    return _ok(memory, thesis_valid, r_reached_only)
