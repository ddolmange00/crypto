"""Multi-timeframe confluence aggregator.

Combines lower-TF signal engine outputs (1m / 3m / 5m / 15m) into a single
graded "confluence" verdict. The intent is **boost** — when several
independent TFs agree on the same side, that's a higher-conviction entry
than any single TF in isolation.

Grade ladder (count of TFs agreeing on same side):

    * 1 TF agree  → grade "D" — single-TF baseline (no boost beyond own score)
    * 2 TF agree  → grade "B" — moderate confluence (+12 score boost)
    * 3 TF agree  → grade "A" — strong confluence  (+20 score boost)
    * 4 TF agree  → grade "S" — full alignment     (+30 score boost)

Conflict handling:
    When at least one engine fires LONG and another fires SHORT on the same
    symbol, the confluence is **rejected** (returns None) — internal
    disagreement is a no-trade signal by design.

Single-TF baseline (count == 1) returns a result with grade "D" and a
``score_boost`` of ``+5`` so callers can still pass-through the single
engine signal with a small "single source" tag. This matches the task
spec: `confluence score 가산: 단일 +5 / 2-TF +12 / 3-TF +20 / 4-TF +30`.

Public surface
--------------
``combine_multi_tf_signals(signals)``
    Sequence of ``TradeSignal`` (one per engine — filter Nones beforehand).
    Returns ``MultiTFConfluence`` or ``None`` when conflicting / empty.

``MultiTFConfluence``
    Immutable dataclass with: symbol, side, grade, agreeing_engines,
    score_boost, combined_score, contributing_signals.

The combined_score = max(s.analysis_score for s in agreeing) + score_boost,
clipped to 0..100 (same range used by ``CryptoAnalysisReport.score``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from engine.signal.trend_pullback import TradeSignal


# Score boost ladder by count of agreeing TFs.
_SCORE_BOOST_BY_COUNT = {
    1: 5,
    2: 12,
    3: 20,
    4: 30,
}

_GRADE_BY_COUNT = {
    1: "D",
    2: "B",
    3: "A",
    4: "S",
}


@dataclass(frozen=True)
class MultiTFConfluence:
    symbol: str
    side: str                           # "long" or "short"
    grade: str                          # "D" | "B" | "A" | "S"
    agreeing_engines: Tuple[str, ...]   # engine_name of every agreeing signal
    score_boost: int                    # added to base analysis_score
    combined_score: int                 # clipped 0..100
    contributing_signals: Tuple[TradeSignal, ...]

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "grade": self.grade,
            "agreeing_engines": list(self.agreeing_engines),
            "score_boost": self.score_boost,
            "combined_score": self.combined_score,
            "engine_count": len(self.agreeing_engines),
        }


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def combine_multi_tf_signals(
    signals: Sequence[Optional[TradeSignal]],
    *,
    min_confluence: Optional[int] = None,
) -> Optional[MultiTFConfluence]:
    """Aggregate per-engine signals into a graded confluence verdict.

    Parameters
    ----------
    signals
        Iterable of ``TradeSignal | None``. ``None`` entries are skipped.
        All non-None signals must share the same ``symbol`` — mixed
        symbols are a programming error and return ``None`` defensively.
    min_confluence
        Minimum agreeing-TF count required to *return a result*. Defaults
        to env ``CRYPTO_MTF_MIN_CONFLUENCE`` (default 2). Set to 1 to
        allow single-TF baseline passthrough.

    Returns
    -------
    ``MultiTFConfluence`` or ``None``.

    ``None`` is returned when:
        * No live signals.
        * Engines disagree on side (long vs short on same symbol).
        * Agreeing count < ``min_confluence``.
        * Feature disabled via ``CRYPTO_MULTI_TF_ENABLED=0``.
    """
    if not _env_flag("CRYPTO_MULTI_TF_ENABLED", default=True):
        return None

    if min_confluence is None:
        min_confluence = _env_int("CRYPTO_MTF_MIN_CONFLUENCE", 2)
    if min_confluence < 1:
        min_confluence = 1

    live = [s for s in signals if s is not None]
    if not live:
        return None

    # All signals must share a symbol — guard against caller error.
    symbols = {s.symbol for s in live}
    if len(symbols) != 1:
        return None
    symbol = next(iter(symbols))

    longs = [s for s in live if s.side == "long"]
    shorts = [s for s in live if s.side == "short"]

    # Disagreement → no trade.
    if longs and shorts:
        return None

    agreeing = longs if longs else shorts
    if not agreeing:
        return None
    side = agreeing[0].side

    count = len(agreeing)
    if count < min_confluence:
        return None

    # Ladder caps at 4 (project policy: 4 TFs in this package).
    capped_count = min(count, 4)
    score_boost = _SCORE_BOOST_BY_COUNT[capped_count]
    grade = _GRADE_BY_COUNT[capped_count]

    base_score = max(s.analysis_score for s in agreeing)
    combined_score = max(0, min(100, base_score + score_boost))

    return MultiTFConfluence(
        symbol=symbol,
        side=side,
        grade=grade,
        agreeing_engines=tuple(s.engine_name for s in agreeing),
        score_boost=score_boost,
        combined_score=combined_score,
        contributing_signals=tuple(agreeing),
    )
