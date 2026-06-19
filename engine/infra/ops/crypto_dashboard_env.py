"""Read-only environment helpers for crypto dashboard state builders."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Set

from engine.infra.ops.crypto_env_governance import crypto_env_flag, load_crypto_env


def is_paper_broker(env_path: Path) -> bool:
    """Return whether the dashboard should treat the active venue as paper."""
    env = load_crypto_env(env_path)
    if (env.get("CRYPTO_BROKER") or "").strip().lower() == "paper":
        return True
    return (env.get("BOT_MODE") or "").strip().lower() == "paper"


def active_modes(env_path: Path) -> Set[str]:
    """Return active order-log modes for the current dashboard venue."""
    override = os.environ.get("CRYPTO_ACTIVE_MODES", "").strip()
    if override:
        return {mode.strip() for mode in override.split(",") if mode.strip()}
    if is_paper_broker(env_path):
        return {"paper"}
    return {"virtual"}
