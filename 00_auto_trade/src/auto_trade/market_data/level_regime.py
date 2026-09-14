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

COLD START IS HONEST, NOT GUESSED — AND COUNTED IN DAYS, NOT ROWS
=================================================================
A percentile over three samples is noise dressed as a statistic. Below ``min_samples`` this returns
``None`` — the caller treats it as "no reading" and nothing moves.

The unit of that count is a **DAY, not an observation row**, and that distinction is load-bearing.
The collector polls on a fast cadence, so twenty ROWS can accumulate in a few hours — all of them
the same quote. That happened live on 2026-07-22: twenty rows arrived within one session while VIX
sat at 17.05, the row count passed the gate, and the current level ranked at the 100th percentile of
a distribution that contained only itself. The bot then halved every entry on the claim that a calm
17 was the most extreme volatility ever recorded.

An intraday re-poll is not an independent observation of a daily variable — it is the SAME
observation counted twice. So samples are folded to one value per UTC day (the day's last reading,
i.e. its close) before ranking. Twenty samples therefore means twenty distinct days, which is what
"enough distribution to rank against" actually requires. UTC days align with the US session by
construction: 09:30–16:00 ET is 13:30–20:00 UTC, so a session never straddles the day boundary.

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
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

# A percentile is a statement about a distribution, so it needs enough of one to mean anything.
# 20 DISTINCT DAYS ~= a month of sessions: enough for a stable rank, short enough that the window
# still tracks the prevailing regime rather than ancient history. Counted in days (not rows) because
# intraday re-polls of a daily variable are the same observation, not new evidence — see the module
# docstring for the live incident this rule exists to prevent.
DEFAULT_MIN_SAMPLES = 20


@dataclass(frozen=True)
class LevelRegime:
    """Where a level sits within its own history, and how much history said so."""

    symbol: str
    level: float
    percentile: float  # [0, 1] — fraction of history at or below ``level``
    score: float  # [-1, +1] — the percentile recentred; sign is the CONSUMER's to interpret
    sample_count: int

    def __post_init__(self) -> None:
        """Enforce the ``percentile in [0, 1]`` range this type's whole meaning rests on (HF-3).

        A fraction of history cannot be negative or exceed one, and the sizing consumer maps it
        LINEARLY (``1 - 2*max(0, p-0.5)*0.5``): a percentile of 1.5 would yield a multiplier of 0.5 -
        1.0*0.5 = 0.0, and one above 1.5 a NEGATIVE size factor. Rejecting it at construction keeps
        that impossible reading from ever reaching a risk lane — the producer
        (:func:`classify_level_regime`) can only emit ``[0, 1]`` (0.0 when NO day of history sits
        at or below ``level`` — :func:`level_percentile` counts ``at_or_below / len(samples)``), so
        this only ever fires on a hand-built or corrupt value. (Doc corrected 2026-09-05: it read
        ``(0, 1]``, which excluded the reachable 0.0 the validator has always accepted.)
        """
        percentile = _finite(self.percentile)
        if percentile is None or not 0.0 <= percentile <= 1.0:
            raise ValueError("percentile must be finite and within [0, 1]")


def _finite(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def daily_levels(observations: Sequence[Tuple[float, float]]) -> List[float]:
    """Fold ``(epoch_seconds, value)`` observations to ONE value per UTC day — that day's last.

    A daily variable re-polled every few minutes yields many rows describing the SAME datum; ranking
    against those rows measures polling cadence, not market history. The day's LAST reading is used
    because that is the close, matching how the daily series (FRED) reports the same number.

    Non-finite values and unusable timestamps are dropped, never coerced — a missing observation must
    not masquerade as a real one. Returns days in ascending order.
    """
    by_day: dict = {}
    for item in observations:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            continue
        stamp, value = item
        moment = _finite(stamp)
        level = _finite(value)
        if moment is None or level is None:
            continue
        try:
            day = datetime.fromtimestamp(moment, tz=timezone.utc).date()
        except (ValueError, OverflowError, OSError):
            continue
        previous = by_day.get(day)
        if previous is None or moment >= previous[0]:
            by_day[day] = (moment, level)
    return [by_day[day][1] for day in sorted(by_day)]


def level_percentile(
    level: float,
    observations: Sequence[Tuple[float, float]],
    *,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> Optional[float]:
    """Fraction of the DAILY history at or below ``level``, or ``None`` when history is too thin.

    ``observations`` are ``(epoch_seconds, value)`` pairs; they are folded to one value per UTC day
    before ranking (see :func:`daily_levels`), so ``min_samples`` counts DAYS.
    """
    if min_samples < 1:
        raise ValueError("min_samples must be at least one")
    current = _finite(level)
    if current is None:
        return None
    samples = daily_levels(observations)
    if len(samples) < min_samples:
        return None
    at_or_below = sum(1 for value in samples if value <= current)
    return at_or_below / len(samples)


def classify_level_regime(
    symbol: str,
    level: float,
    observations: Sequence[Tuple[float, float]],
    *,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> Optional[LevelRegime]:
    """Score ``level`` against its own DAILY history. ``None`` when unusable or history is too thin.

    ``observations`` are ``(epoch_seconds, value)`` pairs, folded to one value per UTC day before
    ranking, so ``sample_count`` is a count of DAYS.

    ``score`` is the percentile stretched to ``[-1, +1]`` (median = 0). It is deliberately UNSIGNED
    with respect to trading meaning: "high for this series" is all it claims. Whether high is good or
    bad belongs to the consumer, which knows what the series is.
    """
    percentile = level_percentile(level, observations, min_samples=min_samples)
    if percentile is None:
        return None
    samples = daily_levels(observations)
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
    "daily_levels",
    "level_percentile",
]
