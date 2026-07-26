"""Pure queries over a precomputed LevelBook."""

from __future__ import annotations

from typing import FrozenSet, Optional, Tuple

from auto_trade.levels.models import Level, LevelBook, LevelKind
from auto_trade.observe.models import Timeframe, timeframe_seconds

#: Slowest-wins floor for reads that mean "*structural* level", not "any level".
#:
#: ``build_level_book`` profiles EVERY timeframe the arsenal fetches (levels/book.py:114), so a
#: 3m HVN and a 4h HVN land in the same book with the same ``VPVR_HVN`` kind. Filtering on kind
#: alone therefore let a 3m node win "nearest major level".
#:
#: WHY H1 — the basis is GRID RESOLUTION, not "slower is better" (this replaces a first-cut
#: rationale that two review lenses refuted; the honest derivation is below). A profile is a
#: fixed 240-bin histogram over its window's price range, and ``_nodes`` separates HVN peaks by
#: ``peak_separation_fraction`` = 5% of the bins = 5% of that range (levels/profile.py,
#: levels/config.py). So a timeframe's FINEST resolvable feature = 5% × (window price range),
#: and the window is ``_derive_fetch_limits`` bars (app/scan.py:174) — weapon-declared, NOT
#: chosen for structural significance. Measured 2026-07-26 with the live limits and BTCUSDT:
#:
#:     TF   bars  window range   min HVN spacing
#:     3m     31        0.370%           0.019%
#:     5m     45        0.371%           0.019%
#:     15m   105        0.849%           0.042%
#:     1h    269        6.885%           0.344%
#:     4h     55        6.889%           0.344%
#:
#: The fee-derived floor is the round trip carried through the same 1/0.33 cost-to-reward
#: invariant: ~0.303% (0.0010 × 1/0.33 at the 2026-07-26 taker rate 0.05%; it read 0.242% while
#: the code assumed 0.04%). **H1/H4 are exactly the timeframes whose grid can resolve a feature
#: wider than that floor (0.344% > 0.303%); 3m/5m/15m grids resolve 0.019–0.042%, an order of
#: magnitude INSIDE it.** That is the whole justification: below this floor a "level" cannot carry
#: information the fee floor does not already erase.
#:
#: TWO CAVEATS ON THAT MARGIN (FEE-1, stated rather than smoothed over): (a) H1 now clears by only
#: 1.14x (0.344% / 0.303%), where the pre-2026-07-26 numbers implied 1.42x — a further fee rise
#: would put H1 inside the floor and this cut would need re-deriving, not re-rounding. (b) The
#: PROTECTIVE-STOP floor (``noise_floor_distance``) is a strictly larger quantity: it prices the
#: full round-trip COST (fees + latency slippage on both legs, ~0.364% at the injected default),
#: so an H1-resolution feature is NOT guaranteed to clear the stop floor. The two are deliberately
#: different questions — "is this structure information?" (fee) vs "can this stop afford to be
#: hit?" (cost) — and the stop lane clamps distance itself (see the first caveat below).
#:
#: UPDATE (C5', 2026-07-26) — the grid above is unchanged (240 bins, so every "window range" and
#: "bin" figure still holds), but the "min HVN spacing" column is now a MAX of the 5%-of-range term
#: and an absolute round-trip-fee distance (``min_structure_separation_fraction``, levels/profile.py
#: ``_nodes``). The low-TF rows therefore read 0.100% rather than 0.019–0.042%; H1/H4 are unmoved
#: (5% of range = 0.344% already dominates 0.100%). The conclusion below is unaffected: 0.100% is
#: still well inside the 0.303% floor, so low-TF nodes remain non-structural.
#:
#: INDEPENDENT CORROBORATION (2026-07-26 문헌 조사) — the same H1 cut falls out of sampling theory,
#: on an axis that has nothing to do with fees. A volume profile IS a histogram, and the minimum bin
#: width a sample of n observations can support is standard statistics: Scott (1979) ``h = 3.49·σ·
#: n^(-1/3)``, Freedman–Diaconis ``h = 2·IQR·n^(-1/3)``. Applied to the live windows above
#: (σ approximated from the window range) the statistically supportable bin width is 3m 0.074%,
#: 5m 0.066%, 15m 0.114%, 1h 0.674%, 4h 1.144% — **only H1/H4 clear the 0.303% floor, exactly the
#: same split.** Two facts follow: (a) the fixed 240-bin grid is 24–48× over-partitioned versus any
#: standard rule (31 bars supports ~5 bins, not 240), and (b) a 3m profile cannot produce a
#: structural level even with a corrected grid, because its statistically honest bin width (0.074%)
#: is still inside the fee floor. Fixing the bin count at the source is the deeper repair and is
#: deliberately NOT done here — it would move every level in the system and needs its own campaign.
#:
#: CAVEATS this filter does NOT cover (do not re-derive them as new claims):
#:   * NOT a distance guarantee. Grid resolution bounds the level's *width*, not its distance
#:     from the mark — measured the same day, H1 nodes still sat at 0.085%/0.190%/0.222%, inside
#:     the floor. Distance remains ``noise_floored_stop``'s job (manage/service.py:1423 clamps
#:     every tighten candidate class-wide); this filter deliberately does not duplicate it. A
#:     distance predicate in noise-floor units is the more direct instrument and is deferred.
#:   * NOT an emptiness guarantee. H1 klines are always fetched (app/scan.py:201) so an H1
#:     profile always builds, but that does not put a node on the side you asked for: in the same
#:     probe 1 of 11 faces had NO structural level. A filtered ``None`` is ROUTINE — every
#:     consumer must be safe on it (the trail falls back to its swing anchor and otherwise
#:     abstains; stops never loosen — ``_structure_evidence`` abstains).
#:   * NOT for reads where a MICRO BAR JUDGES THE LEVEL. ``manage/barrier_facts.py`` decides
#:     break/rejection/room with M3 bars and an M3 ATR; raising only the level's horizon there
#:     would leave the ruler at M3. It is deliberately unfiltered — see the note in that file.
#:   * TF order is not window order. H1 (269 bars ≈ 11.2 days) spans MORE calendar time than H4
#:     (55 bars ≈ 9.2 days), so ranking by cadence is a proxy, not the mechanism. It holds at the
#:     H1 floor because both clear the noise floor; do not extend it to "H4 is more structural".
STRUCTURAL_MIN_TIMEFRAME = Timeframe.H1

#: MO1 has no fixed cadence so ``timeframe_seconds`` refuses it; ranking still needs it to sort
#: as the slowest bucket. Ordering-only approximation, never used as a duration.
_MONTH_RANK_SECONDS = 2_592_000


def _rank_seconds(timeframe: Timeframe) -> int:
    if timeframe is Timeframe.MO1:
        return _MONTH_RANK_SECONDS
    return timeframe_seconds(timeframe)


def level_horizon_seconds(level: Level) -> Optional[int]:
    """Slowest provenance timeframe of ``level``, in seconds — its structural weight.

    Slowest-wins because provenance is the set of profiles that produced the level: a node
    confirmed on both 3m and 4h is a 4h node that 3m also sees, not a 3m node. Returns ``None``
    when no provenance timeframe parses to a known cadence (an unrankable level).

    NOTE ``build_level_book`` currently emits exactly one provenance per level (levels/book.py:70),
    so slowest-wins is contract-only today — it fixes the semantics ahead of any future cross-
    timeframe merge rather than describing present behaviour.
    """
    best: Optional[int] = None
    for provenance in level.provenance:
        try:
            seconds = _rank_seconds(Timeframe(provenance.timeframe))
        except ValueError:
            continue
        if best is None or seconds > best:
            best = seconds
    return best


def _timeframe_ok(level: Level, min_timeframe: Optional[Timeframe]) -> bool:
    if min_timeframe is None:
        return True
    horizon = level_horizon_seconds(level)
    if horizon is None:
        return False  # unrankable -> excluded from structural reads (fail-closed)
    return horizon >= _rank_seconds(min_timeframe)


def nearest_support(
    book: LevelBook,
    price: float,
    *,
    kinds: Optional[FrozenSet[LevelKind]] = None,
    min_timeframe: Optional[Timeframe] = None,
) -> Optional[Level]:
    candidates = [
        level
        for level in book.supports
        if level.mid < price
        and (kinds is None or level.kind in kinds)
        and _timeframe_ok(level, min_timeframe)
    ]
    return max(candidates, key=lambda level: level.mid) if candidates else None


def nearest_resistance(
    book: LevelBook,
    price: float,
    *,
    kinds: Optional[FrozenSet[LevelKind]] = None,
    min_timeframe: Optional[Timeframe] = None,
) -> Optional[Level]:
    candidates = [
        level
        for level in book.resistances
        if level.mid > price
        and (kinds is None or level.kind in kinds)
        and _timeframe_ok(level, min_timeframe)
    ]
    return min(candidates, key=lambda level: level.mid) if candidates else None


def levels_between(
    book: LevelBook, price_a: float, price_b: float, *, include_nodes: bool = False
) -> Tuple[Level, ...]:
    low, high = sorted((price_a, price_b))
    levels = book.supports + book.resistances
    if include_nodes:
        levels += book.nodes
    return tuple(sorted((level for level in levels if low <= level.mid <= high), key=lambda x: (x.mid, x.id)))


def invalidation_candidates(
    book: LevelBook, side: str, entry_band: Tuple[float, float]
) -> Tuple[Level, ...]:
    normalized_side = side.strip().lower()
    entry_low, entry_high = entry_band
    if entry_low <= 0 or entry_high < entry_low:
        raise ValueError("entry_band must satisfy 0 < low <= high")
    if normalized_side == "long":
        return tuple(
            sorted(
                (level for level in book.supports if level.hi < entry_low),
                key=lambda level: (-level.mid, level.id),
            )
        )
    if normalized_side == "short":
        return tuple(
            sorted(
                (level for level in book.resistances if level.lo > entry_high),
                key=lambda level: (level.mid, level.id),
            )
        )
    raise ValueError("side must be 'long' or 'short'")


__all__ = [
    "STRUCTURAL_MIN_TIMEFRAME",
    "invalidation_candidates",
    "level_horizon_seconds",
    "levels_between",
    "nearest_resistance",
    "nearest_support",
]
