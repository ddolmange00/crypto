"""Shared console setup for Replay Lab command-line entry points."""

from __future__ import annotations

import sys
from typing import TextIO


def configure_utf8_console(*streams: TextIO) -> None:
    """Make Korean diagnostics reliable when Windows inherited a CP949 console.

    ``python -X utf8`` remains the preferred launcher contract, but module entry
    points must also be usable directly.  Pytest capture streams do not expose
    ``reconfigure``; those are intentionally left untouched.
    """

    selected = streams or (sys.stdout, sys.stderr)
    for stream in selected:
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


__all__ = ["configure_utf8_console"]
