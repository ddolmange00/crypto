"""Legacy import wrapper for risk direction-block contracts."""

from __future__ import annotations

from engine.risk.risk.direction_block import (
    has_safety_block,
    is_directional_block_long,
)

__all__ = ["has_safety_block", "is_directional_block_long"]
