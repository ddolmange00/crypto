"""Pure robust distribution statistics — the ONE z-score / percentile SSOT.

Extracted verbatim from ``observe/sources/binance_rest.py`` (which itself ports the legacy
``trade/observe/analysis/positioning.py`` robust z) so the divergence-field producer AND the
42i-h flow-observation reader standardize against ONE robust-z definition — never two drifting
copies (§3 SSOT). ``binance_rest`` re-exports :func:`robust_zscore` under its historical private
name to keep its byte-parity test green; new callers import from here.

Robust (median + MAD, MAD scaled to sigma by 1.4826) rather than mean/stdev so a single OI spike
or funding outlier cannot blow the scale and mis-fire a winner-killing detector.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence


# MAD -> sigma consistency constant for a normal distribution (statistical standard, not a tuned
# dial) — robust z standardization (trade/observe/analysis/positioning.py:30 _MAD_TO_SIGMA).
MAD_TO_SIGMA = 1.4826


def median_sorted(values: Sequence[float]) -> float:
    """Median of an already-sorted sequence (port of positioning.py:138-144)."""
    count = len(values)
    mid = count // 2
    if count % 2 == 1:
        return values[mid]
    return (values[mid - 1] + values[mid]) / 2.0


def robust_zscore(
    current: Optional[float], baseline: Sequence[float], *, min_samples: int
) -> Optional[float]:
    """Robust z of ``current`` against the ``baseline`` sample =
    (current - median) / (MAD * 1.4826).

    Verbatim port of the legacy pure function (trade/observe/analysis/positioning.py:111-135
    divergence_zscore): median + median-absolute-deviation, MAD scaled to sigma by 1.4826
    (outlier-robust vs mean/stdev). Returns ``None`` when ``current`` is non-finite, the finite
    baseline is shorter than ``min_samples``, or the MAD is zero (no dispersion -> z undefined) —
    the caller then abstains fail-closed (min-n gate: no z without a real distribution).
    """
    if current is None or not math.isfinite(current):
        return None
    values = [value for value in baseline if value is not None and math.isfinite(value)]
    if not values or len(values) < max(1, min_samples):
        return None
    ordered = sorted(values)
    median = median_sorted(ordered)
    absolute_deviations = sorted(abs(value - median) for value in values)
    mad = median_sorted(absolute_deviations)
    if mad <= 0.0:
        return None
    return (current - median) / (mad * MAD_TO_SIGMA)


def percentile_rank(values: Sequence[float], current: Optional[float]) -> Optional[float]:
    """Percentile RANK of ``current`` within ``values`` = fraction of finite values <= current.

    In [0, 1] (0 = current is the strict minimum's tie-floor, 1 = current is at/above every
    sample). ``current`` should itself be a member of ``values`` (its own 30d distribution), so a
    lone sample ranks 1.0. Returns ``None`` when ``current`` is non-finite or no finite value
    exists; the caller owns the min-samples gate (no percentile without a real distribution).
    """
    if current is None or not math.isfinite(current):
        return None
    finite = [value for value in values if value is not None and math.isfinite(value)]
    if not finite:
        return None
    at_or_below = sum(1 for value in finite if value <= current)
    return at_or_below / len(finite)


__all__ = ["MAD_TO_SIGMA", "median_sorted", "percentile_rank", "robust_zscore"]
