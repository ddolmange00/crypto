"""BUILD vs PYRAMID vs REENTRY (MGMT-03).

BUILD: fills another pre-registered real structure B/C with separate recovery
confirmation; never an arithmetic midpoint; never loss-recovery sizing.
PYRAMID: only on structurally resumed favorable trend (memory gate).
REENTRY: needs a NEW unconsumed trigger after prior close; same consumed key reuse banned.
"""
from __future__ import annotations

from ..playbooks.pb01 import PB01Memory, pb01_pyramid_ok


def build_ok(zone_exists: bool, separate_confirmation: bool, thesis_valid: bool,
             is_midpoint_fabrication: bool, layers_used: int, max_layers: int) -> bool:
    return (zone_exists and separate_confirmation and thesis_valid
            and not is_midpoint_fabrication and layers_used < max_layers)


def pyramid_ok(memory: PB01Memory, thesis_valid: bool, r_reached_only: bool) -> bool:
    if r_reached_only:
        return False  # price/R alone never pyramids
    return thesis_valid and pb01_pyramid_ok(memory)


def reentry_ok(new_trigger_key: str, consumed: set[str], prior_closed: bool) -> bool:
    return prior_closed and new_trigger_key not in consumed
