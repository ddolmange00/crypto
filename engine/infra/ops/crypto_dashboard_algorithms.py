"""Read-only entry algorithm inventory helpers for crypto dashboard data."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from typing import Dict, List, Tuple

from engine.infra.ops.crypto_dashboard_env import crypto_env_flag
from engine.infra.ops.crypto_engine_taxonomy import (
    _CRYPTO_ENGINE_DESCRIPTIONS,
    _CRYPTO_IMPLEMENTED_ENGINE_CLASSES,
    _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS,
    _CRYPTO_ENTRY_PLUGIN_FLAGS,
    _CRYPTO_RUNTIME_ENGINE_CLASSES,
    _CRYPTO_SCOPE_LABELS,
    _crypto_engine_class_name,
    _crypto_engine_label,
    _crypto_engine_scope,
)


def load_crypto_engine_presets(engine_presets_path: Path) -> Tuple[dict, set]:
    if not engine_presets_path.exists():
        return {}, set()
    try:
        spec = importlib.util.spec_from_file_location("_crypto_engine_presets", str(engine_presets_path))
        if spec is None or spec.loader is None:
            return {}, set()
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        presets = getattr(mod, "PRESETS", {})
        always_on = getattr(mod, "ALWAYS_ON_META", set())
        return dict(presets) if isinstance(presets, dict) else {}, set(always_on or set())
    except Exception:
        return {}, set()


def parse_preset_per_symbol(env: dict) -> Dict[str, str]:
    raw = os.environ.get("PRESET_PER_SYMBOL", env.get("PRESET_PER_SYMBOL", ""))
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {
        str(symbol).upper(): str(preset).upper()
        for symbol, preset in parsed.items()
        if symbol and preset
    }


def preset_engines(preset: str, presets: dict, always_on: set) -> Tuple[set, str]:
    key = str(preset or "TRIPLE_CROWN").upper()
    if key not in presets:
        return set(always_on), "unknown_preset"
    raw = presets.get(key)
    if raw is None:
        engines: set = set()
        for item in presets.values():
            if isinstance(item, (set, list, tuple)):
                engines.update(str(x) for x in item)
        engines.update(always_on)
        return engines, "all"
    engines = {str(x) for x in raw}
    engines.update(always_on)
    return engines, "preset"


def entry_algorithm_inventory(env: dict, engine_presets_path: Path) -> Tuple[List[dict], dict]:
    presets, always_on = load_crypto_engine_presets(engine_presets_path)
    active_preset = str(
        os.environ.get("ACTIVE_PRESET", env.get("ACTIVE_PRESET", "TRIPLE_CROWN")) or "TRIPLE_CROWN"
    ).upper()
    preset_per_symbol = parse_preset_per_symbol(env)
    buckets: Dict[str, dict] = {}
    preset_sources: List[dict] = []
    runtime_classes = set(_CRYPTO_RUNTIME_ENGINE_CLASSES)
    runtime_classes.update(
        class_name
        for flag, class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS
        if crypto_env_flag(env, flag, default=False)
    )

    def _bucket(class_name: str) -> dict:
        class_name = _crypto_engine_class_name(class_name)
        label = _crypto_engine_label(class_name)
        if label not in buckets:
            scope = _crypto_engine_scope(class_name)
            buckets[label] = {
                "engine": label,
                "class_name": class_name,
                "description": _CRYPTO_ENGINE_DESCRIPTIONS.get(label, ""),
                "implemented": class_name in _CRYPTO_IMPLEMENTED_ENGINE_CLASSES,
                "runtime_wired": class_name in runtime_classes,
                "active": False,
                "configured": False,
                "configured_not_runtime": False,
                "symbols": set(),
                "observed_symbols": set(),
                "presets": set(),
                "source": "implemented",
                "scope": scope,
                "scope_label": _CRYPTO_SCOPE_LABELS.get(scope, scope),
                "env_flag": _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS.get(class_name),
                "env_enabled": (
                    crypto_env_flag(env, _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS[class_name], default=False)
                    if class_name in _CRYPTO_ENTRY_PLUGIN_FLAG_BY_CLASS
                    else None
                ),
            }
        return buckets[label]

    for class_name in _CRYPTO_IMPLEMENTED_ENGINE_CLASSES:
        _bucket(class_name)

    def _mark_configured(class_name: str, symbol: str, preset: str, source: str) -> None:
        bucket = _bucket(class_name)
        bucket["configured"] = True
        bucket["symbols"].add(symbol)
        bucket["presets"].add(preset)
        if bucket["class_name"] in runtime_classes:
            bucket["active"] = True
            bucket["source"] = "preset"
        else:
            bucket["configured_not_runtime"] = True
            bucket["source"] = source

    if preset_per_symbol:
        for symbol, preset in sorted(preset_per_symbol.items()):
            engines, source = preset_engines(preset, presets, always_on)
            preset_sources.append({"symbol": symbol, "preset": preset, "source": source})
            for class_name in engines:
                _mark_configured(class_name, symbol, preset, source)
    else:
        engines, source = preset_engines(active_preset, presets, always_on)
        preset_sources.append({"symbol": "전체", "preset": active_preset, "source": source})
        for class_name in engines:
            _mark_configured(class_name, "전체", active_preset, source)

    for flag, class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS:
        if not crypto_env_flag(env, flag, default=False):
            continue
        bucket = _bucket(class_name)
        bucket["symbols"].add("전체")
        bucket["presets"].add(flag)
        bucket["configured"] = True
        bucket["active"] = True
        bucket["runtime_wired"] = True
        bucket["source"] = "entry_plugin"

    algorithms = []
    for item in buckets.values():
        algorithms.append({
            **item,
            "symbols": sorted(item["symbols"]),
            "observed_symbols": sorted(item["observed_symbols"]),
            "presets": sorted(item["presets"]),
        })
    algorithms.sort(key=lambda x: (
        not x["active"],
        x.get("scope") != "runtime_core",
        x["engine"].lower(),
        x["class_name"],
    ))
    active_count = sum(1 for item in algorithms if item.get("active"))
    implemented_count = sum(1 for item in algorithms if item.get("implemented"))
    return algorithms, {
        "active_preset": active_preset,
        "preset_per_symbol": preset_sources,
        "basis": "CRYPTO_PROJECT .env + engine_presets.py",
        "performance_basis": "data/trade_log.json opener signal + paired close rows",
        "implemented_count": implemented_count,
        "active_count": active_count,
    }


__all__ = (
    "entry_algorithm_inventory",
    "load_crypto_engine_presets",
    "parse_preset_per_symbol",
    "preset_engines",
)
