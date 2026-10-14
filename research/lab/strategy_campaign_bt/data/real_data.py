"""Frozen real-data loader — the DEFAULT research input.

Dataset: data/frozen/{BTC,ETH,SOL,XRP}USDT_15m.csv, 3311 bars each, common
contiguous window (manifest.json). Hashes verified on EVERY load; mismatch is
a hard failure, never a warning. No imputation, no live-store coupling.
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .models import Bar

FROZEN_DIR = Path(__file__).resolve().parent / "frozen"
MANIFEST_FILE = FROZEN_DIR / "manifest.json"
ASSETS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")


@dataclass(frozen=True)
class FrozenDataset:
    asset: str
    bars: list[Bar]
    file_sha256: str


def manifest() -> dict:
    return json.loads(MANIFEST_FILE.read_text())


def dataset_id() -> str:
    m = manifest()
    canon = json.dumps(m["assets"], sort_keys=True).encode()
    return hashlib.sha256(canon).hexdigest()


def load_asset(asset: str) -> FrozenDataset:
    m = manifest()
    if asset not in m["assets"]:
        raise KeyError(f"asset {asset} not in frozen manifest")
    entry = m["assets"][asset]
    path = FROZEN_DIR / entry["file"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != entry["sha256"]:
        raise ValueError(f"frozen dataset hash mismatch for {asset}: "
                         f"expected {entry['sha256'][:16]}, got {digest[:16]}")
    bars: list[Bar] = []
    with open(path, newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            bars.append(Bar(idx=i, ts=int(row["open_time_ms"]),
                            open=float(row["open"]), high=float(row["high"]),
                            low=float(row["low"]), close=float(row["close"]),
                            volume=float(row["volume"])))
    if len(bars) != entry["rows"]:
        raise ValueError(f"row count changed for {asset}")
    return FrozenDataset(asset, bars, digest)


def load_all() -> dict[str, FrozenDataset]:
    out = {a: load_asset(a) for a in ASSETS}
    ts0 = [d.bars[0].ts for d in out.values()]
    ts1 = [d.bars[-1].ts for d in out.values()]
    if not all(len(d.bars) == len(out["BTCUSDT"].bars) for d in out.values()):
        raise ValueError("frozen assets have unequal length")
    if len(set(ts0)) != 1 or len(set(ts1)) != 1:
        raise ValueError("frozen assets are not calendar-aligned")
    return out
