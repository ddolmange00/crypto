"""Holdout windows for lake readers (PLAN I21 C20-03 · C20-06 · T124), read-only and fail-closed.

The ledger ``config/v3/holdout_ledger.jsonl`` is verified in full with :func:`crypto_etl.holdout.verify_ledger_bytes`
before any window is used; a ledger that does not verify raises :class:`crypto_etl.holdout.HoldoutError` and the
caller stops (no report, no catalog, no cross-validation is produced from an unverified ledger).

- ``FINAL_LOCK`` windows are never read for price-derived values (catalog VIEWs, Kraken cross-validation).
- A row with ``venue`` ``*`` covers every venue; ``end_open`` BURNED rows read as ``[t0, +∞)``.
- :class:`LockMask` answers "is this open_time inside a window" for µs arrays (half-open ``[t0, t1)``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

from crypto_etl import holdout

FINAL_LOCK = holdout.KIND_FINAL_LOCK
BURNED = holdout.KIND_BURNED
VENUE_ANY = holdout.VENUE_ANY


@dataclass(frozen=True)
class LockWindow:
    """One ledger row as a window: ``t1_us`` None = open end (+∞)."""

    row_id: str
    kind: str
    venue: str
    symbols: tuple[str, ...]
    t0_us: int
    t1_us: int | None

    def is_for(self, symbol: str, venue: str) -> bool:
        return symbol in self.symbols and self.venue in (VENUE_ANY, venue)


def load_lock_windows(root: Path, ledger_path: Path | None = None) -> tuple[LockWindow, ...]:
    """Every ledger row as a :class:`LockWindow`, after the full chain/schema verification of the file."""
    path = root / holdout.LEDGER_PATH if ledger_path is None else ledger_path
    try:
        data = path.read_bytes()
    except OSError as error:
        raise holdout.HoldoutError(f"{path}: {error}") from error
    holdout.verify_ledger_bytes(data)
    windows = []
    for line in data[:-1].split(b"\n"):
        row = json.loads(line.decode("utf-8"))
        window = row["window"]
        windows.append(
            LockWindow(row["id"], row["kind"], row["venue"], tuple(row["symbols"]), window["t0_us"], None if window["end_open"] else window["t1_us"])
        )
    return tuple(windows)


def merge_windows(windows: Iterable[tuple[int, int | None]]) -> list[tuple[int, int | None]]:
    """Union of half-open windows, sorted and non-overlapping (touching windows are joined)."""
    merged: list[tuple[int, int | None]] = []
    for t0, t1 in sorted(windows, key=lambda item: item[0]):
        if merged and (merged[-1][1] is None or t0 <= merged[-1][1]):
            last_t0, last_t1 = merged[-1]
            merged[-1] = (last_t0, None if last_t1 is None or t1 is None else max(last_t1, t1))
        else:
            merged.append((t0, t1))
    return merged


def select_windows(windows: Sequence[LockWindow], symbol: str, venue: str, kind: str = FINAL_LOCK) -> list[tuple[int, int | None]]:
    """Merged windows of ``kind`` that cover ``symbol`` on ``venue``."""
    return merge_windows((window.t0_us, window.t1_us) for window in windows if window.kind == kind and window.is_for(symbol, venue))


def subtract_windows(t0_us: int, t1_us: int, merged: Sequence[tuple[int, int | None]]) -> list[tuple[int, int]]:
    """Parts of ``[t0_us, t1_us)`` outside the merged windows."""
    parts: list[tuple[int, int]] = []
    cursor = t0_us
    for lock_t0, lock_t1 in merged:
        if lock_t1 is not None and lock_t1 <= cursor:
            continue
        if lock_t0 >= t1_us:
            break
        if lock_t0 > cursor:
            parts.append((cursor, lock_t0))
        if lock_t1 is None:
            return parts
        cursor = max(cursor, lock_t1)
    if cursor < t1_us:
        parts.append((cursor, t1_us))
    return parts


def is_span_inside(t0_us: int, t1_us: int, merged: Sequence[tuple[int, int | None]]) -> bool:
    """True when every instant of ``[t0_us, t1_us)`` lies inside the merged windows."""
    return not subtract_windows(t0_us, t1_us, merged)


class LockMask:
    """Vectorised membership test of µs instants in merged half-open windows."""

    def __init__(self, merged: Sequence[tuple[int, int | None]]) -> None:
        self._starts = np.array([t0 for t0, _ in merged], dtype=np.int64)
        self._ends = np.array([np.iinfo(np.int64).max if t1 is None else t1 for _, t1 in merged], dtype=np.int64)

    def compute_locked(self, instants_us: np.ndarray) -> np.ndarray:
        """Boolean array: instant inside some window."""
        if self._starts.size == 0:
            return np.zeros(instants_us.shape, dtype=bool)
        index = np.searchsorted(self._starts, instants_us, side="right") - 1
        inside = index >= 0
        inside[inside] = instants_us[inside] < self._ends[index[inside]]
        return inside

    def is_locked(self, instant_us: int) -> bool:
        return bool(self.compute_locked(np.array([instant_us], dtype=np.int64))[0])
