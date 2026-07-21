"""Index LEVEL → regime, scored against the level's OWN history (대표님 2026-07-22).

WHY A PERCENTILE AND NOT A THRESHOLD
====================================
The ETF proxies already carry the macro CHANGE (VIXY -2.68%, TLT -0.27%), but a change cannot say
whether VIX sits at 15 or at 45 — and that level is what names the regime. Feeding the level in
needs a notion of "high", and the obvious move is a constant: "VIX above 20 is risk-off".

That constant is exactly what we refuse to invent. 대표님's standing objection — *"왜 자꾸 뭘
정해두는거냐"* — applies with force here, and this codebase already has the scar: a past build had
the dashboard drawing VIX bands at 15/20/28 while the bot judged on 20/30, so the screen and the
trades disagreed about what "dangerous" meant. Any hand-picked number recreates that risk and is
also just wrong across regimes (VIX 20 was calm in 2022 and alarming in 2017).

So the level is scored against ITS OWN observed history: the output is the percentile of the current
level within the trailing window, mapped linearly onto ``[-1, +1]``. There is NO cut-point anywhere
in this module — the distribution decides, and it keeps deciding as the regime drifts.

    percentile 1.0 (highest ever seen)  -> +1.0
    percentile 0.5 (median)             ->  0.0
    percentile 0.0 (lowest ever seen)   -> -1.0

COLD START IS HONEST, NOT GUESSED
=================================
A percentile over three samples is noise dressed as a statistic. Below ``min_samples`` this returns
``None`` — the caller treats it as "no reading" and nothing moves. That means this feature is
deliberately INERT until the history fills (weeks, not minutes), and that is the correct behaviour:
a made-up early signal would be worse than silence.

DIRECTION IS PER-SERIES, NOT ASSUMED
====================================
A high percentile is not universally "risk-off": for VIX a high level is stress, while for the
10-year yield the sign of the effect is contested. So the module reports the SIGNED PERCENTILE only
and each series' meaning is declared explicitly by its consumer — this module never guesses which
direction a level "should" push a trade.

Pure: no I/O, no clock, no config lookups. The caller supplies the samples.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

# A percentile is a statement about a distribution, so it needs enough of one to mean anything.
# 20 daily observations ~= a month of sessions: enough for a stable rank, short enough that the
# window still tracks the prevailing regime rather than ancient history.
DEFAULT_MIN_SAMPLES = 20


@dataclass(frozen=True)
class LevelRegime:
    """Where a level sits within its own history, and how much history said so."""

    symbol: str
    level: float
    percentile: float  # [0, 1] — fraction of history at or below ``level``
    score: float  # [-1, +1] — the percentile recentred; sign is the CONSUMER's to interpret
    sample_count: int


def _finite(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def level_percentile(
    level: float,
    history: Sequence[float],
    *,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> Optional[float]:
    """Fraction of ``history`` at or below ``level``, or ``None`` when history is too thin.

    Non-finite samples are dropped rather than treated as zeros — a missing observation must never
    masquerade as an extreme low and drag the percentile.
    """
    if min_samples < 1:
        raise ValueError("min_samples must be at least one")
    current = _finite(level)
    if current is None:
        return None
    samples = [value for value in (_finite(item) for item in history) if value is not None]
    if len(samples) < min_samples:
        return None
    at_or_below = sum(1 for value in samples if value <= current)
    return at_or_below / len(samples)


def classify_level_regime(
    symbol: str,
    level: float,
    history: Sequence[float],
    *,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> Optional[LevelRegime]:
    """Score ``level`` against its own history. ``None`` when unusable or history is too thin.

    ``score`` is the percentile stretched to ``[-1, +1]`` (median = 0). It is deliberately UNSIGNED
    with respect to trading meaning: "high for this series" is all it claims. Whether high is good or
    bad belongs to the consumer, which knows what the series is.
    """
    percentile = level_percentile(level, history, min_samples=min_samples)
    if percentile is None:
        return None
    samples = [value for value in (_finite(item) for item in history) if value is not None]
    return LevelRegime(
        symbol=symbol.strip().upper(),
        level=float(level),
        percentile=percentile,
        score=percentile * 2.0 - 1.0,
        sample_count=len(samples),
    )


__all__ = [
    "DEFAULT_MIN_SAMPLES",
    "LevelRegime",
    "classify_level_regime",
    "level_percentile",
]
