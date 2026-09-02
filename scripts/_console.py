"""Shared console setup for repository command-line tools."""

from __future__ import annotations

import sys
from typing import TextIO


def configure_utf8_console(*streams: TextIO) -> None:
    """Emit stable UTF-8 even when Windows inherited a CP949 console."""

    selected = streams or (sys.stdout, sys.stderr)
    for stream in selected:
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


__all__ = ["configure_utf8_console"]
