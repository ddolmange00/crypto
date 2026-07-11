"""Legacy import wrapper — re-export trade.strategy.scenario.queue (구경로 유지)."""

from __future__ import annotations

import sys as _sys
from importlib import import_module as _import_module

_legacy_name = __name__
_module = _import_module("trade.strategy.scenario.queue")
_sys.modules[_legacy_name] = _module
globals().update(_module.__dict__)
