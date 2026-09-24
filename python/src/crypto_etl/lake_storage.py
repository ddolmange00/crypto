"""Storage checks of the lake staging area (ARCHITECTURE.md §3-2 row g · §3-7, PLAN C20-12 StorageBudget).

Before a staging job or a download writes, two numbers must hold: the zone cap of row g
(``config/v3/storage_policy.toml`` ``[[zone]] id = "Z7"``) ≥ current bytes under ``data/lake/_staging`` +
planned bytes, and the StorageBudget preflight (free ≥ max(10GB, 1.5 × planned),
:func:`crypto_etl.legacy_export.validate_storage_budget` with the policy ``[preflight]``).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Callable

from crypto_etl import legacy_export

POLICY_PATH = Path("config/v3/storage_policy.toml")
STAGING_ZONE = "Z7"


class StagingStorageError(Exception):
    """The zone cap or the StorageBudget preflight refuses the planned write; nothing was written."""


def load_zone_cap_bytes(root: Path, zone_id: str) -> int:
    """``cap`` of ``[[zone]] id = zone_id`` in the storage policy (crypto-store unit grammar, 1GB = 1024^3 B)."""
    path = root / POLICY_PATH
    try:
        with open(path, "rb") as policy:
            zones = tomllib.load(policy)["zone"]
        cap = next(zone["cap"] for zone in zones if zone["id"] == zone_id)
        return legacy_export._parse_byte_size(cap)
    except (OSError, tomllib.TOMLDecodeError, KeyError, StopIteration, TypeError, legacy_export.LegacyExportError) as error:
        raise StagingStorageError(f"{path}: no usable cap for zone {zone_id}: {error!r}") from error


def measure_tree_bytes(directory: Path) -> int:
    """Bytes of the regular files under ``directory`` (0 when it does not exist); links are not followed."""
    total = 0
    for current, _, names in os.walk(directory):
        total += sum(os.lstat(os.path.join(current, name)).st_size for name in names)
    return total


def validate_staging_storage(root: Path, staging_root: Path, planned_bytes: int, free_space: Callable[[Path], int]) -> dict[str, int | str]:
    """Zone cap (current staging bytes + planned ≤ cap) and the StorageBudget preflight; returns the numbers."""
    cap = load_zone_cap_bytes(root, STAGING_ZONE)
    staged = measure_tree_bytes(staging_root)
    if staged + planned_bytes > cap:
        raise StagingStorageError(f"zone {STAGING_ZONE}: {staged} B staged + {planned_bytes} B planned > cap {cap} B (row g: new job refused)")
    try:
        budget = legacy_export.validate_storage_budget(staging_root, legacy_export.load_preflight(root / POLICY_PATH), planned_bytes, free_space)
    except legacy_export.LegacyExportError as error:
        raise StagingStorageError(str(error)) from error
    return {"zone": STAGING_ZONE, "zone_cap_bytes": cap, "staged_bytes": staged, **budget}
