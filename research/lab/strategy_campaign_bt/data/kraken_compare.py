"""Overlap comparison: Kraken (spot) vs existing LAB/store series.

Different exchange/instrument series are NEVER stitched into one continuous
series. This module only reports overlap coverage and divergence statistics
so readers keep provenance separated.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BarPoint:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class OverlapWindow:
    start_ts: int
    end_ts: int

    @property
    def empty(self) -> bool:
        return self.end_ts < self.start_ts


def calculate_overlap(a_from: int, a_to: int, b_from: int, b_to: int) -> OverlapWindow:
    return OverlapWindow(start_ts=max(a_from, b_from), end_ts=min(a_to, b_to))


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


@dataclass(frozen=True)
class DivergenceSummary:
    both: int
    kraken_only: int
    store_only: int
    close_abs_median: float | None
    close_abs_p90: float | None
    close_abs_max: float | None
    volume_abs_median: float | None
    volume_abs_max: float | None


def compare_bar_sets(kraken: dict[int, BarPoint],
                     store: dict[int, BarPoint]) -> DivergenceSummary:
    """Compare two ts-keyed bar dicts over their union. No alignment forcing."""
    kts = set(kraken)
    sts = set(store)
    both_ts = sorted(kts & sts)
    close_diffs = sorted(abs(kraken[t].close - store[t].close) for t in both_ts)
    vol_diffs = sorted(abs(kraken[t].volume - store[t].volume) for t in both_ts)
    return DivergenceSummary(
        both=len(both_ts),
        kraken_only=len(kts - sts),
        store_only=len(sts - kts),
        close_abs_median=_quantile(close_diffs, 0.5),
        close_abs_p90=_quantile(close_diffs, 0.9),
        close_abs_max=close_diffs[-1] if close_diffs else None,
        volume_abs_median=_quantile(vol_diffs, 0.5),
        volume_abs_max=vol_diffs[-1] if vol_diffs else None,
    )


def assert_no_stitch(exchange_a: str, instrument_a: str,
                     exchange_b: str, instrument_b: str) -> None:
    """Refuse to merge series across exchange/instrument boundaries."""
    if (exchange_a, instrument_a) != (exchange_b, instrument_b):
        raise ValueError(
            f"stitching refused: ({exchange_a}/{instrument_a}) vs "
            f"({exchange_b}/{instrument_b}) — keep provenance separated")
