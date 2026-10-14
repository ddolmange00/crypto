"""Deterministic UTC resampling: base TF -> research TF.

Rule: open=first, high=max, low=min, close=last, volume=sum, trades=sum.
Buckets are floored to UTC multiples of the target step. Input order is NOT
trusted: members are ordered by timestamp inside each bucket. Empty buckets
are skipped (never interpolated) and reported via find_empty_buckets.
Same input bytes -> same output bytes.
"""
from __future__ import annotations

from dataclasses import dataclass

from .kraken_archive import NATIVE_TF_MINUTES, RESAMPLED_TF_MINUTES

TRANSFORM_VERSION = "kraken-resample-v2"


@dataclass(frozen=True)
class BaseBar:
    ts: int  # open timestamp, UTC seconds
    open: float
    high: float
    low: float
    close: float
    volume: float
    trades: int


@dataclass(frozen=True)
class ResampledBar:
    open_ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    trades: int


def bucket_open_ts(ts: int, target_minutes: int) -> int:
    """Floor a timestamp to its UTC candle boundary for the target TF."""
    step = target_minutes * 60
    return (ts // step) * step


def is_aligned(ts: int, tf_minutes: int) -> bool:
    return ts % (tf_minutes * 60) == 0


def provenance_kind(target_minutes: int) -> str:
    if target_minutes in NATIVE_TF_MINUTES:
        return "native"
    return "resampled"


def evaluate_base_for_target(base_minutes: int, target_minutes: int) -> str:
    """Return which base TF a resampled target is built from (or 'native')."""
    if target_minutes in NATIVE_TF_MINUTES:
        return "native"
    if target_minutes % base_minutes != 0:
        raise ValueError(
            f"base {base_minutes}m does not divide target {target_minutes}m")
    return f"resampled_from_{base_minutes}m"


def resample_bars(bars: list[BaseBar], target_minutes: int) -> list[ResampledBar]:
    """Aggregate base bars into UTC target buckets (deterministic).

    Members are ordered by timestamp inside each bucket, so open=first and
    close=last hold even when the input arrives unsorted. Empty buckets are
    skipped — call find_empty_buckets to list them (no interpolation).
    """
    if target_minutes <= 0:
        raise ValueError("target_minutes must be positive")
    buckets: dict[int, list[BaseBar]] = {}
    order: list[int] = []
    for b in bars:
        key = bucket_open_ts(b.ts, target_minutes)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(b)
    out: list[ResampledBar] = []
    for key in sorted(order):
        members = sorted(buckets[key], key=lambda b: b.ts)
        out.append(ResampledBar(
            open_ts=key,
            open=members[0].open,
            high=max(m.high for m in members),
            low=min(m.low for m in members),
            close=members[-1].close,
            volume=sum(m.volume for m in members),
            trades=sum(m.trades for m in members),
        ))
    return out


def find_empty_buckets(bars: list[BaseBar], target_minutes: int) -> list[int]:
    """List expected bucket opens that hold no base bars (reported, not filled).

    Expected range runs from floor(min ts) to floor(max ts) in target steps.
    """
    if target_minutes <= 0:
        raise ValueError("target_minutes must be positive")
    if not bars:
        return []
    step = target_minutes * 60
    first = bucket_open_ts(min(b.ts for b in bars), target_minutes)
    last = bucket_open_ts(max(b.ts for b in bars), target_minutes)
    present = {bucket_open_ts(b.ts, target_minutes) for b in bars}
    return [t for t in range(first, last + step, step) if t not in present]


def hash_canonical_bars(bars: list[ResampledBar] | list[BaseBar]) -> str:
    """Deterministic content hash over canonical row representation."""
    import hashlib
    h = hashlib.sha256()
    for b in bars:
        ts = b.open_ts if isinstance(b, ResampledBar) else b.ts
        h.update(f"{ts}|{b.open!r}|{b.high!r}|{b.low!r}|{b.close!r}|"
                 f"{b.volume!r}|{b.trades}\n".encode())
    return h.hexdigest()
