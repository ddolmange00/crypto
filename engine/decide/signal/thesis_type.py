"""Legacy import wrapper for thesis type contracts."""

from __future__ import annotations

from engine.decide.thesis.thesis_type import (
    ENGINE_THESIS,
    THESIS_DEFAULT_STYLE,
    ThesisType,
    resolve_thesis_type,
    thesis_default_style,
)

__all__ = [
    "ThesisType",
    "ENGINE_THESIS",
    "THESIS_DEFAULT_STYLE",
    "resolve_thesis_type",
    "thesis_default_style",
]
