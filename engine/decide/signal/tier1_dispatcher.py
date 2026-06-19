"""Legacy import wrapper for execution.tier1_dispatcher."""

from __future__ import annotations

import sys as _sys
from importlib import import_module as _import_module

_legacy_name = __name__
_module = _import_module("engine.execute.execution.tier1_dispatcher")
_sys.modules[_legacy_name] = _module
globals().update(_module.__dict__)
