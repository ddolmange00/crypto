"""Entry signal plugin construction helpers.

Plugins are signal-function producers inside the single entry pipeline. Their
env flags are inclusion or maintenance knobs, not alternate trading methods.
"""
from __future__ import annotations

import importlib
import logging
import os
from typing import Any, List

from engine.execute.entry.plugins import EntrySignalPlugin, engine_class_name
from engine.infra.ops.crypto_engine_taxonomy import _CRYPTO_ENTRY_PLUGIN_SPECS

logger = logging.getLogger(__name__)


def _plugin_enabled(env_name: str, default_enabled: bool = True) -> bool:
    # C-5: default_enabled=False(folklore) → env 미설정 시 OFF. env 명시값이 항상 우선(가역).
    return os.getenv(env_name, "1" if default_enabled else "0").strip().lower() not in (
        "0", "false", "no", "off", "")


def build_entry_signal_plugins_from_registry() -> List[Any]:
    """Build enabled entry signal plugins from the taxonomy registry."""
    plugins: List[Any] = []
    for spec in _CRYPTO_ENTRY_PLUGIN_SPECS:
        try:
            module = importlib.import_module(spec.module_path)
            if spec.enabled_func is None:
                enabled = _plugin_enabled(spec.flag, spec.default_enabled)
            else:
                enabled = bool(getattr(module, spec.enabled_func)())
            if enabled:
                plugins.append(EntrySignalPlugin(
                    plugin_id=spec.class_name,
                    env_key=spec.flag,
                    engine=getattr(module, spec.class_name)(),
                ))
        except Exception as exc:  # noqa: BLE001
            if spec.fail_soft:
                logger.warning("[entry_plugin] %s load fail: %s", spec.class_name, exc)
                continue
            raise
    return plugins


def append_entry_signal_plugins(engines: List[Any], plugins: List[Any]) -> List[Any]:
    """Append entry signal plugins without duplicating an engine class."""
    if not plugins:
        return engines
    existing = {engine_class_name(engine) for engine in engines}
    return engines + [
        plugin for plugin in plugins
        if engine_class_name(plugin) not in existing
    ]


__all__ = (
    "append_entry_signal_plugins",
    "build_entry_signal_plugins_from_registry",
)
