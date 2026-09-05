"""Cross-symbol market view — the BTC anchor bias + relative-strength universe rule (V-2).

WHY THIS ORGAN EXISTS (2026-09-05 대표님 채택 설계, 09-04 실측 부검):
On 2026-09-04 the bot held FIVE simultaneous altcoin LONGs. Every one of them was, in
economic substance, one BTC long levered five times — three of them stopped out at -1R in
the SAME minute. The arsenal cannot see that: all 19 weapons judge a SINGLE
:class:`~auto_trade.observe.models.SymbolSnapshot` (``strategy/detector.DetectionContext``
carries exactly one symbol), and the portfolio layer's only cross-symbol instrument is a
correlation cluster that is a single constant string for every symbol
(``app/bootstrap.py`` — one all-in-one ``crypto-majors`` cluster). So nothing in the system
ever asked "is this alt actually different from BTC right now?".

This module answers exactly that, as OBSERVATION ONLY:

  * ``btc_bias`` — the anchor's own structural state (H1 + H4 EMA order and slope sign,
    read from the DC-4 ``TrendFacts`` the snapshot already carries), gated by the O5 regime
    and cross-checked against the DC-2 taker IMBALANCE sign (``delta / volume``; corrected
    2026-09-05 from the taker-delta z, which is a relative reading — see
    :func:`resolve_bias`). It is a STATE, not a vote count.
  * ``relative_strength`` — each symbol's excess return over the anchor, divided by that
    symbol's own Garman-Klass range volatility (S1a ``RangeVolFacts.gk_vol``), so a
    high-beta alt does not out-rank a quiet one purely by being loud. Measured on CLOSED
    bars at the IDENTICAL ``close_time`` across symbols (a symbol whose newest closed H1
    bar does not align with the anchor's is excluded, never silently compared).
  * ``selection`` — the binary universe rule the 04 admission gate consumes: BTC in the
    bias direction, the strongest alt for LONG, the weakest alt for SHORT. Three symbols,
    both directions ("위아래로 전부 발라먹기").

DISCIPLINE:

  * NOTHING here is a score gate (구조확정 5). The output is a MEMBERSHIP set — a
    ``(symbol, side)`` pair is either in this tick's universe or it is not. No candidate is
    ever ranked, discounted or size-scaled by a market-view number.
  * NO NEW MAGIC NUMBERS. The EMA pair (20/50) is the arsenal's own HTF structure pair
    (``weapons/A6_breakdown_short_swing/manifest.py:48-49``); every other input is a sign,
    an ordering, or a ratio of two organs the snapshot already computed. The only declared
    thresholds in this module are the exposure-budget R caps 대표님 fixed at 2R.
  * NO LOOKAHEAD. Every reading comes from the truncated CLOSED-bar window
    (``observe/builder.py`` derives ``trend_facts`` / ``range_vol_facts`` / ``bar_flow_facts``
    from exactly the bars the snapshot exposes) — never a forming bar, never a tick clock.
  * ABSENCE IS REASONED, NEVER SILENT (§3-O②). A view that could not be built is still a
    :class:`MarketView` object with ``selection_active=False`` and the reason strings that
    explain why; the consumer then applies NO selection (supply must never regress to zero
    because an observation lane was blind) and that fact is recorded durably.

LAYERING: this module imports ``observe`` only. Sides are the plain strings ``"long"`` /
``"short"`` rather than ``strategy.models.Side`` because 01 must not import 03
(``tests/auto_trade/observe/test_architecture.py``). The consumer passes ``side.value``.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Sequence, Tuple

from auto_trade.observe.indicators import DEFAULT_EMA_STACK_PERIODS, ema_lookback
from auto_trade.observe.models import (
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
    TrendFacts,
)

#: The anchor every relative-strength reading is measured against. Not a dial: the whole
#: design is "BTC 고정 + 나머지는 BTC 대비 상대강도" (대표님 2026-09-05), so an anchor that
#: could be swapped by configuration would be a different design, not a tuned one.
ANCHOR_SYMBOL = "BTCUSDT"

#: Structural EMA pair. NOT a new constant: this is the arsenal's own HTF structure pair
#: (``weapons/A6_breakdown_short_swing/manifest.py:48-49`` ``_EMA_FAST_4H=20`` /
#: ``_EMA_SLOW_4H=50``), and both periods are in ``indicators.DEFAULT_EMA_STACK_PERIODS``
#: (9, 20, 21, 50), which ``observe/builder.py`` always seeds — so the pair is present on
#: every timeframe the snapshot carries trend facts for, with no weapon declaration needed.
STRUCTURE_EMA_FAST = 20
STRUCTURE_EMA_SLOW = 50

#: The two relative-strength horizons, in CLOSED H1 BARS. 1h = the newest closed bar, 4h =
#: the newest four. Both are read off the H1 series rather than the H1+H4 series so the two
#: horizons share ONE close_time coordinate — the alignment check below (``h1_close_time``
#: equality) then covers both, which a second series with its own boundary could not.
RS_HORIZON_BARS: Tuple[int, ...] = (1, 4)

#: THIS MODULE'S OWN H4 DATA DEMAND, declared by its consumer so the producer can floor it.
#:
#: ``resolve_bias`` requires ``h4_structure``, i.e. ``trend_facts[H4]`` carrying the
#: :data:`STRUCTURE_EMA_SLOW` (50) EMA — which needs ``ema_lookback(50)`` closed H4 bars.
#: Until 2026-09-05 the H4 window existed only because ONE weapon (``A6_breakdown_short_swing``)
#: declared an H4 requirement, and ``app/scan._derive_fetch_limits`` derives per-timeframe
#: limits from the ACTIVE arsenal: retiring or deactivating that single weapon would have
#: dropped the H4 window, and the anchor bias would have gone permanently
#: ``BIAS_NEUTRAL("anchor_h4_structure_absent")`` — a roster edit silently killing an
#: observation lane (quant audit P13, latent coupling). The floor is applied unconditionally
#: beside the H1/M1/M3/M15 floors, so this module's demand no longer depends on the roster.
#:
#: Bars only — the still-forming-bar margin (``capture.CLOSED_BAR_FETCH_MARGIN``) is added by
#: ``_derive_fetch_limits`` to every timeframe, exactly as it is for the H1 floor.
#: ``max(DEFAULT_EMA_STACK_PERIODS)`` rather than a literal 50 because ``observe/builder.py``
#: seeds that whole stack on every timeframe, so the deepest seeded EMA is what the window
#: must warm up.
MARKET_VIEW_H4_MIN_HISTORY_BARS = ema_lookback(max(DEFAULT_EMA_STACK_PERIODS))

BIAS_UP = "up"
BIAS_DOWN = "down"
BIAS_NEUTRAL = "neutral"

SIDE_LONG = "long"
SIDE_SHORT = "short"

#: Per-side and gross R ceilings for the three-symbol book (대표님 2026-09-05 "노출 예산 상한
#: 승인"): the long book may risk at most 2R, the short book at most 2R, and the whole book at
#: most 3R. "R" here is a COUNT OF UNIT TRADES — one R is the book's base per-trade risk
#: fraction (``max(RiskLimits.style_base_r)`` = 1% of equity today), so 2R = two full-size day
#: trades' worth of risk on one side. The first cut compared a bare equity FRACTION against
#: 2.0 (safety + quant REFUTE S1, same day): with ``max_portfolio_heat_fraction`` = 6% the
#: fraction could never exceed 0.06, so the approved guard was inert; the unit is now explicit
#: (``side_exposure(..., unit_risk_fraction=...)``) and the ceilings are reachable.
#:
#: The third ceiling is GROSS (``long_r + short_r``), not the net imbalance the first cut wrote:
#: with both sides already capped at 2R, ``|long_r - short_r| <= 2R`` was a tautology (quant
#: REFUTE S2-2) while a 2R-long + 2R-short book — four correlated majors that can all lose on
#: one whipsaw — passed as "0R net". 3R gross means a full 2R lean plus at most 1R the other
#: way, or 1.5R/1.5R balanced. These are the module's ONLY declared magnitudes; both are
#: registered as numeric dials (``infra/config`` ``market_view.max_side_r`` /
#: ``market_view.max_gross_r``) so an operator can tighten them without a code change.
DEFAULT_MAX_SIDE_R = 2.0
DEFAULT_MAX_GROSS_R = 3.0


def _finite(value: object) -> Optional[float]:
    """``value`` as a finite float, or ``None`` — the single numeric admission gate here."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


# ── per-symbol extraction (pure, from the snapshot the scan lane already built) ──────────


@dataclass(frozen=True)
class MarketViewInput:
    """One symbol's contribution to this tick's market view — extracted, never re-derived.

    Every member is a value ``observe/builder.py`` already computed over the truncated
    closed-bar window. ``h1_close_time`` is the coordinate that makes the cross-symbol
    comparison legitimate: two symbols are only compared when their newest CLOSED H1 bar
    ends at the same instant, which no per-symbol capture clock can guarantee (the scan lane
    reads its clock once per symbol, so ``captured_at`` drifts seconds-to-tens-of-seconds
    across a tick — see ``app/scan.ScanPipeline.run_scan``).

    A member is ``None`` when its organ ABSTAINED on this frame (short window, no taker
    aggregate, no prior distribution). Absence is carried, never coerced to zero.
    """

    symbol: str
    observed_at: datetime
    regime: MarketRegime
    h1_close_time: Optional[datetime]
    #: Fractional close-to-close return over N closed H1 bars, keyed by N.
    h1_returns: Mapping[int, float]
    #: S1a Garman-Klass per-bar volatility of the H1 window (dimensionless, > 0).
    gk_vol: Optional[float]
    #: DC-4 structural direction of the H1 / H4 EMA stack + slope: BIAS_UP / BIAS_DOWN / None.
    h1_structure: Optional[str]
    h4_structure: Optional[str]
    #: DC-2 taker-delta robust z of the newest closed H1 bar — a RELATIVE reading: the bar's
    #: taker delta standardized against the recent distribution of that same symbol's deltas
    #: (``robust_stats.robust_zscore`` = ``(current - median(baseline)) / (MAD*1.4826)``). It says
    #: "unusual FOR THIS TAPE", NOT a net-buying sign: inside a trend whose baseline median delta
    #: is positive, a genuinely net-BUYING bar reads z < 0 whenever it buys less than the recent
    #: median. Carried for the census/journal only — the flow SIGN organ is ``h1_delta_ratio``.
    h1_delta_z: Optional[float]
    #: DC-2 taker imbalance of the newest closed H1 bar, ``delta / volume`` in ``[-1, +1]``
    #: (``indicators.bar_delta_ratio``): > 0 IS net taker buying, 0 is balanced, and the reading
    #: needs no baseline at all. This is the absolute-sign organ ``resolve_bias`` reads.
    h1_delta_ratio: Optional[float]

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if not self.symbol:
            raise ValueError("market view input symbol must be non-empty")
        object.__setattr__(
            self, "h1_returns", MappingProxyType(dict(self.h1_returns))
        )


def structure_direction(facts: Optional[TrendFacts]) -> Optional[str]:
    """The timeframe's structural direction, or ``None`` when it cannot be stated.

    Two agreeing readings are required — the EMA ORDER (fast vs slow) and the SIGN of the
    ATR-normalized least-squares slope. Both are facts the DC-4 organ already produced; this
    function only reads their order and sign, exactly as ``TrendFacts`` documents ("the
    *ordering* of the stack and the sign of the slope are facts; whether either supports a
    side is a judgment"). A disagreement is NOT resolved by preferring one of them — it is a
    genuinely ambiguous structure and resolves to ``None``.

    ``None`` when: no facts, either EMA absent (window shorter than the period), the EMAs are
    exactly equal, or the slope's sign contradicts the EMA order. A slope that ABSTAINED
    (``None``) leaves the EMA order to speak alone — an absent reading cannot contradict.
    """
    if facts is None:
        return None
    periods = facts.ema_periods
    if STRUCTURE_EMA_FAST not in periods or STRUCTURE_EMA_SLOW not in periods:
        return None
    fast = _finite(facts.ema(STRUCTURE_EMA_FAST))
    slow = _finite(facts.ema(STRUCTURE_EMA_SLOW))
    if fast is None or slow is None or fast == slow:
        return None
    direction = BIAS_UP if fast > slow else BIAS_DOWN
    slope = _finite(facts.slope_atr_per_bar)
    if slope is None or slope == 0.0:
        return direction
    slope_direction = BIAS_UP if slope > 0 else BIAS_DOWN
    return direction if slope_direction == direction else None


def held_structure_direction(facts: Optional[TrendFacts]) -> Optional[str]:
    """:func:`structure_direction` that ALSO held on the PRIOR closed bar, else ``None``.

    The persistence confirmation the P1 thesis disqualifiers need (2026-09-05, both REFUTE lenses):
    a structural flip is a slow event, but the FIRST closed bar carrying a flipped EMA order is
    still a single-bar reading — the same class the manage lane already refuses to full-exit on
    (``invalidation_held``: "a fresh single-bar break is provisional, HOLD one bar"). The prior-bar
    EMA stack is the organ's own ``prior_ema_values`` (computed over ``closes[:-1]`` — no
    re-derivation, no new constant). ``None`` when the current direction is ambiguous, when the
    prior stack is absent (an older producer / a window too short to seed it), or when the prior
    bar's EMA order disagrees — an unconfirmed flip cannot state a direction.
    """
    direction = structure_direction(facts)
    if direction is None or facts is None:
        return None
    try:
        prior_fast = _finite(facts.ema(STRUCTURE_EMA_FAST, cutoff_policy="prior_prefix"))
        prior_slow = _finite(facts.ema(STRUCTURE_EMA_SLOW, cutoff_policy="prior_prefix"))
    except ValueError:
        return None
    if prior_fast is None or prior_slow is None or prior_fast == prior_slow:
        return None
    prior_direction = BIAS_UP if prior_fast > prior_slow else BIAS_DOWN
    return direction if prior_direction == direction else None


def _closed_return(closes: Sequence[float], bars: int) -> Optional[float]:
    """Fractional return across ``bars`` closed bars, or ``None`` when the window is short."""
    if bars < 1 or len(closes) < bars + 1:
        return None
    current = _finite(closes[-1])
    prior = _finite(closes[-1 - bars])
    if current is None or prior is None or prior <= 0:
        return None
    return _finite((current - prior) / prior)


def build_market_view_input(snapshot: SymbolSnapshot) -> MarketViewInput:
    """Extract one symbol's market-view contribution from its coherent frame (pure).

    Reads ONLY blocks the snapshot carries — no fetch, no re-derivation, no clock. Total by
    construction: an absent organ yields an absent member, never a raise, so a degraded
    symbol reduces the view's coverage instead of failing the tick.
    """
    candles = tuple(snapshot.candles.get(Timeframe.H1, ()))
    closes = [candle.close for candle in candles]
    returns = {}
    for bars in RS_HORIZON_BARS:
        value = _closed_return(closes, bars)
        if value is not None:
            returns[bars] = value
    range_vol = snapshot.range_vol_facts.get(Timeframe.H1)
    gk_vol = None if range_vol is None else _finite(range_vol.gk_vol)
    if gk_vol is not None and gk_vol <= 0.0:
        # A zero-width window is a REAL reading (a perfectly flat hour) but it cannot be a
        # denominator; drop it to an abstain rather than divide by it.
        gk_vol = None
    bar_flow = snapshot.bar_flow_facts.get(Timeframe.H1)
    return MarketViewInput(
        symbol=snapshot.symbol,
        observed_at=snapshot.coherent_watermark,
        regime=snapshot.market_conditions.primary_regime,
        h1_close_time=candles[-1].close_time if candles else None,
        h1_returns=returns,
        gk_vol=gk_vol,
        h1_structure=structure_direction(snapshot.trend_facts.get(Timeframe.H1)),
        h4_structure=structure_direction(snapshot.trend_facts.get(Timeframe.H4)),
        h1_delta_z=None if bar_flow is None else _finite(bar_flow.delta_z),
        h1_delta_ratio=None if bar_flow is None else _finite(bar_flow.delta_ratio),
    )


# ── the view ────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MarketView:
    """One tick's cross-symbol state + the binary universe it admits.

    ``selection_active`` is the honesty switch. False means the view could not be built well
    enough to select on (no anchor frame, no rankable peer, misaligned bars) — the consumer
    then applies NO selection and records ``reasons`` beside the fact, rather than starving
    the entry lane because an observation organ was blind (§3-O⑤: 숨김은 해결이 아니다, and
    the supply-regression red line 대표님 set: "핑계 금지").
    """

    tick_as_of: datetime
    anchor_symbol: str
    btc_bias: str
    #: 1 = strongest excess return per unit of own volatility. Anchor excluded (it IS the
    #: benchmark — its excess return is identically zero and ranking it would be circular).
    rs_rank: Mapping[str, int]
    long_symbols: Tuple[str, ...]
    short_symbols: Tuple[str, ...]
    selection_active: bool
    reasons: Tuple[str, ...]
    revision: int
    #: The per-symbol readings the ranking was computed FROM (2026-09-06, quant S2-1 "measurement
    #: first"): ``{"anchor": {"returns": {"<bars>": r}}, "symbols": {sym: {"returns": {...},
    #: "gk_vol": v | None, "h1_close_time": iso | None}}}``. Extracted from ``MarketViewInput`` —
    #: never re-derived — so the durable ``market_view_json`` rows let an offline study compute the
    #: alternative ordering (excess-return volatility denominator) against the stored ``rs_rank``
    #: before the selection rule is touched. Empty when the view was built without inputs.
    rs_inputs: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.btc_bias not in (BIAS_UP, BIAS_DOWN, BIAS_NEUTRAL):
            raise ValueError(f"unknown market bias: {self.btc_bias}")
        if self.revision < 0:
            raise ValueError("market view revision must be non-negative")
        if self.tick_as_of.tzinfo is None or self.tick_as_of.utcoffset() is None:
            raise ValueError("tick_as_of must be timezone-aware")
        object.__setattr__(self, "anchor_symbol", self.anchor_symbol.strip().upper())
        object.__setattr__(self, "rs_rank", MappingProxyType(dict(self.rs_rank)))
        object.__setattr__(
            self, "long_symbols", tuple(sorted(set(self.long_symbols)))
        )
        object.__setattr__(
            self, "short_symbols", tuple(sorted(set(self.short_symbols)))
        )
        object.__setattr__(self, "reasons", tuple(self.reasons))
        object.__setattr__(self, "rs_inputs", MappingProxyType(dict(self.rs_inputs)))

    def allows(self, symbol: str, side: str) -> bool:
        """Is ``(symbol, side)`` inside this tick's universe? Binary — never a score.

        Raises on an unrecognised side string: an unknown side is a WIRING error, and
        answering it with a permissive default would silently disable the whole rule.
        """
        normalized_side = side.strip().lower()
        if normalized_side not in (SIDE_LONG, SIDE_SHORT):
            raise ValueError(f"unknown side for market view admission: {side}")
        if not self.selection_active:
            return True
        target = symbol.strip().upper()
        if normalized_side == SIDE_LONG:
            return target in self.long_symbols
        return target in self.short_symbols

    def payload(self) -> dict:
        """Canonical JSON-ready mirror (durable observation row + digest input)."""
        return {
            "tick_as_of": self.tick_as_of.isoformat(),
            "anchor_symbol": self.anchor_symbol,
            "btc_bias": self.btc_bias,
            "rs_rank": {symbol: int(rank) for symbol, rank in sorted(self.rs_rank.items())},
            "long_symbols": list(self.long_symbols),
            "short_symbols": list(self.short_symbols),
            "selection_active": self.selection_active,
            "reasons": list(self.reasons),
            "revision": int(self.revision),
            # The readings behind ``rs_rank`` (quant S2-1 measurement-first): lets the ledger answer
            # "would the excess-return-volatility denominator have ordered these symbols differently?"
            # without re-deriving anything from candles.
            "rs_inputs": json.loads(json.dumps(dict(self.rs_inputs), sort_keys=True)),
        }

    @property
    def digest(self) -> str:
        """Content hash of :meth:`payload` — one identity per distinct view."""
        encoded = json.dumps(self.payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def resolve_bias(
    anchor: Optional[MarketViewInput],
) -> Tuple[str, Tuple[str, ...]]:
    """The anchor's structural bias + the reasons behind it (pure).

    NOT A VOTE COUNT — a structural STATE. The direction is admitted only when every
    available reading is consistent with it:

      1. H1 and H4 must BOTH state a direction (``structure_direction``) and they must be
         the same direction. One horizon alone is a timeframe opinion, not a market state.
      2. The O5 primary regime must not be RANGE. A range regime is the classifier's own
         statement that the tape has no direction to inherit — leaning on an EMA order
         inside it is exactly the chop the 09-04 book bled into.
      3. The DC-2 taker IMBALANCE of the newest closed H1 bar (``delta / volume``), WHEN
         PRESENT, must not point the other way. Only its SIGN is read (no threshold —
         inventing one here would be a 直觀 hardcode, 0-A). An abstaining ratio cannot
         contradict anything, and a perfectly balanced bar (0.0) states no direction.

         CORRECTED 2026-09-05 (quant audit P6): this check used to read ``h1_delta_z``, a
         robust z against the symbol's OWN recent delta distribution. That is a relative
         reading, not a net-buying sign — in an uptrend whose baseline median delta is
         positive, a net-BUYING bar that merely buys less than the median reads z < 0, so
         genuine agreement was recorded as ``anchor_flow_contradicts_structure`` and the
         bias collapsed to NEUTRAL for no market reason. ``bar_delta_ratio`` is the organ
         whose sign IS the direction (0 = balanced), so the check now reads what it claims.

    Any failure resolves to ``BIAS_NEUTRAL``, which admits BOTH sides — neutral is the
    permissive state, so a blind anchor never starves the entry lane.
    """
    if anchor is None:
        return BIAS_NEUTRAL, ("anchor_frame_missing",)
    reasons = []
    h1 = anchor.h1_structure
    h4 = anchor.h4_structure
    if h1 is None:
        reasons.append("anchor_h1_structure_absent")
    if h4 is None:
        reasons.append("anchor_h4_structure_absent")
    if h1 is None or h4 is None:
        return BIAS_NEUTRAL, tuple(reasons)
    if h1 != h4:
        return BIAS_NEUTRAL, ("anchor_structure_disagrees",)
    if anchor.regime is MarketRegime.RANGE:
        return BIAS_NEUTRAL, ("anchor_regime_range",)
    delta_ratio = anchor.h1_delta_ratio
    if delta_ratio is not None and delta_ratio != 0.0:
        flow_direction = BIAS_UP if delta_ratio > 0 else BIAS_DOWN
        if flow_direction != h1:
            return BIAS_NEUTRAL, ("anchor_flow_contradicts_structure",)
    return h1, (f"anchor_structure_{h1}",)


def relative_strength(
    inputs: Mapping[str, MarketViewInput],
    *,
    anchor_symbol: str = ANCHOR_SYMBOL,
) -> Tuple[Mapping[str, int], Tuple[str, ...]]:
    """Rank the non-anchor symbols by volatility-normalized excess return (pure).

    For each horizon in :data:`RS_HORIZON_BARS` a symbol's reading is

        ``(return_symbol - return_anchor) / gk_vol_symbol``

    i.e. how far it out- or under-ran BTC over the same closed bars, expressed in units of
    its OWN Garman-Klass bar volatility. The division is what stops a 3%-per-hour alt from
    out-ranking a 0.5%-per-hour one purely by amplitude — the question is "is this symbol
    unusually strong FOR ITSELF versus BTC", not "did it move more".

    Each horizon is ranked independently and the ranks are averaged as FRACTIONAL positions
    in ``[0, 1]`` (0 = strongest) so two horizons with different participant counts stay
    comparable; the returned ranks are the ordering of that average, 1 = strongest. Ties
    break on symbol name so the ranking is deterministic across ticks and processes. A symbol
    that could be ranked on only SOME of the horizons that produced a ranking is dropped from
    the final ordering (``rank_partial_horizons:<symbol>``) — a one-horizon average is not
    comparable to a two-horizon one.

    KNOWN LIMIT (quant REFUTE S2-1, 2026-09-05 — not yet changed, measurement first): the
    denominator is the symbol's OWN total volatility, not the volatility of its excess return
    over the anchor. When every alt merely tracks BTC, the reading collapses to
    ``-r_btc / gk_vol`` and the ordering degenerates to a volatility sort. Replacing the
    denominator with the excess-return volatility needs the two orderings compared on the
    observation ledger (``market_view_json`` rows) before the selection rule is moved.

    A symbol is EXCLUDED from a horizon (never guessed) when it lacks that return, lacks a
    usable ``gk_vol``, or its newest closed H1 bar does not end at the anchor's
    ``h1_close_time`` — a bar-alignment mismatch means the two "returns" cover different
    market time, so comparing them would be a fabricated relationship. Every exclusion is
    reported.
    """
    anchor = inputs.get(anchor_symbol.strip().upper())
    if anchor is None:
        return MappingProxyType({}), ("anchor_frame_missing",)
    reasons: list[str] = []
    if anchor.h1_close_time is None:
        return MappingProxyType({}), ("anchor_bar_missing",)

    # symbol -> list of fractional ranks (one per horizon it participated in)
    fractional: dict[str, list[float]] = {}
    for bars in RS_HORIZON_BARS:
        anchor_return = anchor.h1_returns.get(bars)
        if anchor_return is None:
            reasons.append(f"anchor_return_absent:{bars}h")
            continue
        readings: list[Tuple[float, str]] = []
        for symbol, item in inputs.items():
            if symbol == anchor.symbol:
                continue
            if item.h1_close_time != anchor.h1_close_time:
                reasons.append(f"bar_misaligned:{symbol}")
                continue
            own_return = item.h1_returns.get(bars)
            if own_return is None or item.gk_vol is None:
                reasons.append(f"reading_absent:{symbol}:{bars}h")
                continue
            readings.append(((own_return - anchor_return) / item.gk_vol, symbol))
        if len(readings) < 1:
            continue
        # Strongest first; symbol name breaks ties so the order is reproducible.
        readings.sort(key=lambda pair: (-pair[0], pair[1]))
        denominator = max(1, len(readings) - 1)
        for position, (_, symbol) in enumerate(readings):
            fractional.setdefault(symbol, []).append(position / denominator)

    # FULL PARTICIPATION ONLY (quant REFUTE S2-7). A symbol ranked on one horizon while its peers
    # were ranked on two would average a single position against two-position averages — a
    # missing 4h return could hand it the top slot on a 1h reading alone. Every symbol in the
    # final ordering must have been rankable on every horizon that produced a ranking; the
    # others are excluded with a reason, exactly like a misaligned bar.
    horizons_ranked = max((len(values) for values in fractional.values()), default=0)
    partial = sorted(
        symbol for symbol, values in fractional.items() if len(values) < horizons_ranked
    )
    for symbol in partial:
        del fractional[symbol]
        reasons.append(f"rank_partial_horizons:{symbol}")
    if not fractional:
        return MappingProxyType({}), tuple(dict.fromkeys(reasons)) or ("no_rankable_peer",)
    averaged = sorted(
        ((sum(values) / len(values), symbol) for symbol, values in fractional.items()),
        key=lambda pair: (pair[0], pair[1]),
    )
    ranks = {symbol: index + 1 for index, (_, symbol) in enumerate(averaged)}
    return MappingProxyType(ranks), tuple(dict.fromkeys(reasons))


def _rs_inputs_payload(
    inputs: Mapping[str, MarketViewInput], anchor_symbol: str
) -> dict:
    """The per-symbol readings :func:`relative_strength` ranks FROM, as a JSON-ready mapping.

    Pure extraction of ``MarketViewInput`` members (returns per horizon, ``gk_vol``, the H1 close
    coordinate) — nothing is re-derived and nothing is dropped: EXCLUDED symbols are recorded too
    (their misalignment / absence is exactly what an offline study must be able to see). Keys are
    strings so the payload survives ``json.dumps``/``loads`` byte-for-byte.
    """
    symbols: dict = {}
    anchor_returns: dict = {}
    for symbol in sorted(inputs):
        item = inputs[symbol]
        returns = {
            str(bars): float(value)
            for bars, value in sorted(item.h1_returns.items())
            if value is not None and math.isfinite(float(value))
        }
        if symbol == anchor_symbol:
            anchor_returns = returns
            continue
        symbols[symbol] = {
            "returns": returns,
            "gk_vol": None if item.gk_vol is None else float(item.gk_vol),
            "h1_close_time": None if item.h1_close_time is None else item.h1_close_time.isoformat(),
        }
    if not symbols and not anchor_returns:
        return {}
    return {"anchor": {"returns": anchor_returns}, "symbols": symbols}


def build_market_view(
    inputs: Mapping[str, MarketViewInput],
    *,
    tick_as_of: datetime,
    revision: int,
    anchor_symbol: str = ANCHOR_SYMBOL,
) -> MarketView:
    """Assemble one tick's :class:`MarketView` from the per-symbol extracts (pure, total).

    The selection table (대표님 채택 설계 — "비트코인 고정 + 롱/숏 각각 비트코인과 상대강도에
    따라 선별", 세 심볼):

        ================  =========================  ==========================
        ``btc_bias``      LONG universe              SHORT universe
        ================  =========================  ==========================
        ``up``            anchor + strongest peer    (empty)
        ``down``          (empty)                    anchor + weakest peer
        ``neutral``       anchor + strongest peer    anchor + weakest peer
        ================  =========================  ==========================

    The anchor is always in its permitted direction(s): it is the market, so "BTC itself is
    not selected" is never a sensible outcome. With a single rankable peer that peer is both
    the strongest and the weakest and can appear on both sides under a neutral bias — the 04
    arbiter's existing ``side_conflict`` rule still forbids taking both at once, so this
    admits an opportunity without ever admitting a hedge against itself.
    """
    normalized_anchor = anchor_symbol.strip().upper()
    bias, bias_reasons = resolve_bias(inputs.get(normalized_anchor))
    ranks, rank_reasons = relative_strength(inputs, anchor_symbol=normalized_anchor)
    reasons = list(bias_reasons) + list(rank_reasons)

    long_symbols: list[str] = []
    short_symbols: list[str] = []
    selection_active = bool(ranks) and normalized_anchor in inputs
    if not selection_active:
        reasons.append("selection_inactive")
    else:
        ordered = [symbol for symbol, _ in sorted(ranks.items(), key=lambda kv: kv[1])]
        if bias in (BIAS_UP, BIAS_NEUTRAL):
            long_symbols.append(normalized_anchor)
            long_symbols.append(ordered[0])
        if bias in (BIAS_DOWN, BIAS_NEUTRAL):
            short_symbols.append(normalized_anchor)
            short_symbols.append(ordered[-1])
    return MarketView(
        tick_as_of=tick_as_of,
        anchor_symbol=normalized_anchor,
        btc_bias=bias,
        rs_rank=ranks,
        long_symbols=tuple(long_symbols),
        short_symbols=tuple(short_symbols),
        selection_active=selection_active,
        reasons=tuple(dict.fromkeys(reasons)),
        revision=revision,
        rs_inputs=_rs_inputs_payload(inputs, normalized_anchor),
    )


# ── directional exposure budget (pure; the caller owns the portfolio types) ──────────────


@dataclass(frozen=True)
class SideExposure:
    """Live risk already committed per direction, in R = multiples of one unit trade's risk.

    ``long_r = long risk cash / (equity x unit_risk_fraction)``: a book carrying two full-size
    day trades long reads ``long_r = 2.0``. See :func:`side_exposure` for the unit.
    """

    long_r: float
    short_r: float

    @property
    def gross_r(self) -> float:
        return self.long_r + self.short_r


def side_exposure(
    claims: Iterable[Tuple[str, float]],
    equity: float,
    *,
    unit_risk_fraction: float,
) -> SideExposure:
    """Fold ``(side, risk_cash)`` claims into per-direction R (pure).

    ``unit_risk_fraction`` is what ONE R means as a fraction of equity — the caller passes the
    book's base per-trade risk (``max(RiskLimits.style_base_r.values())``; 06 owns that number,
    this module only consumes it). Dividing by ``equity`` alone (the first cut) yields an equity
    fraction that a 6% heat cap bounds at 0.06, so a 2.0 ceiling could never fire — the unit is
    REQUIRED, not defaulted, so no caller can silently fall back to the inert reading.

    Deliberately takes PRIMITIVES, not ``risk.models`` objects: 01 must not import 06
    (``tests/auto_trade/observe/test_architecture.py``), and the caller — which already holds
    the portfolio truth — is the right place to decide WHICH claims are live (open positions
    plus active reservations, mirroring ``risk/heat._ACTIVE_RESERVATIONS``).
    """
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("equity must be finite and positive")
    unit = _finite(unit_risk_fraction)
    if unit is None or unit <= 0:
        raise ValueError("unit_risk_fraction must be finite and positive")
    long_cash = 0.0
    short_cash = 0.0
    for side, risk_cash in claims:
        amount = _finite(risk_cash)
        if amount is None or amount <= 0:
            continue
        normalized = side.strip().lower()
        if normalized == SIDE_LONG:
            long_cash += amount
        elif normalized == SIDE_SHORT:
            short_cash += amount
        else:
            raise ValueError(f"unknown side in exposure claim: {side}")
    unit_cash = equity * unit
    return SideExposure(long_r=long_cash / unit_cash, short_r=short_cash / unit_cash)


def exposure_budget_breach(
    exposure: SideExposure,
    side: str,
    candidate_r: float,
    *,
    max_side_r: float = DEFAULT_MAX_SIDE_R,
    max_gross_r: float = DEFAULT_MAX_GROSS_R,
) -> Optional[str]:
    """``None`` when the candidate fits the directional budget, else the breached limit.

    Checks the three ceilings for the three-symbol book: ``long_r <= max_side_r``,
    ``short_r <= max_side_r`` and ``long_r + short_r <= max_gross_r``, evaluated with the
    candidate's own R ALREADY ADDED to its side (``candidate_r`` in the SAME unit as
    ``exposure`` — the caller divides by the same ``unit_risk_fraction``). This is a
    PRE-SELECTION membership rule (the candidate is either inside the budget or it waits),
    never a size reduction — 06's heat/reducer keep sole ownership of shrinking anything.

    The gross ceiling is what bounds a hedged-looking book: two correlated majors long and two
    short is not "flat", it is four legs that all lose on the same whipsaw, so the budget counts
    every leg. Reducing the imbalance is still never what this blocks — a short against a
    lopsided long book fits as long as the book as a whole stays under ``max_gross_r``.

    A non-finite or negative candidate R is treated as a breach: an unreadable claim must
    not buy admission.
    """
    amount = _finite(candidate_r)
    if amount is None or amount < 0:
        return "candidate_r_unreadable"
    normalized = side.strip().lower()
    if normalized == SIDE_LONG:
        long_r = exposure.long_r + amount
        short_r = exposure.short_r
    elif normalized == SIDE_SHORT:
        long_r = exposure.long_r
        short_r = exposure.short_r + amount
    else:
        raise ValueError(f"unknown side for exposure budget: {side}")
    if long_r > max_side_r:
        return f"long_r:{long_r:.3f}>{max_side_r:.3f}"
    if short_r > max_side_r:
        return f"short_r:{short_r:.3f}>{max_side_r:.3f}"
    gross_r = long_r + short_r
    if gross_r > max_gross_r:
        return f"gross_r:{gross_r:.3f}>{max_gross_r:.3f}"
    return None


# ── publication seam ────────────────────────────────────────────────────────────────────


class MarketViewHolder:
    """Thread-safe latest-view holder: the scan lane publishes, the 04 gate reads.

    Same shape as ``observe/latest_context.LatestMarketContextHolder`` (one producer, one
    latest revision, read from other threads). ``next_revision`` hands out the monotonic
    revision the producer stamps onto the view it is about to build, so a reader can tell a
    re-published identical view from a genuinely new one.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: Optional[MarketView] = None
        self._revision = 0

    def next_revision(self) -> int:
        with self._lock:
            self._revision += 1
            return self._revision

    def publish(self, view: MarketView) -> None:
        if not isinstance(view, MarketView):
            raise TypeError("market view holder accepts a MarketView")
        with self._lock:
            self._latest = view

    def latest(self) -> Optional[MarketView]:
        with self._lock:
            return self._latest


#: The process-wide seam between the scan lane (producer) and the 04 admission gate
#: (consumer).
#:
#: WHY A MODULE-LEVEL DEFAULT rather than a constructor injection from
#: ``app/bootstrap.build_runtime``: this slice's boundary excludes ``app/bootstrap.py`` (a
#: parallel coder owns it this session), and a producer wired to nothing is exactly the
#: "생산자만 만들고 멈춤" failure §3-O names. Defaulting BOTH sides to this one object keeps
#: the lane live end-to-end in the real runtime with no bootstrap edit, while every test and
#: any future explicit wiring simply passes its own holder. When bootstrap is next touched,
#: constructing one holder there and injecting it into ``ScanPipeline`` and
#: ``ArbiterOpportunityGate`` makes the seam explicit and this default unused.
SHARED_MARKET_VIEW_HOLDER = MarketViewHolder()


__all__ = [
    "ANCHOR_SYMBOL",
    "BIAS_DOWN",
    "BIAS_NEUTRAL",
    "BIAS_UP",
    "DEFAULT_MAX_GROSS_R",
    "DEFAULT_MAX_SIDE_R",
    "MARKET_VIEW_H4_MIN_HISTORY_BARS",
    "MarketView",
    "MarketViewHolder",
    "MarketViewInput",
    "RS_HORIZON_BARS",
    "SHARED_MARKET_VIEW_HOLDER",
    "SIDE_LONG",
    "SIDE_SHORT",
    "STRUCTURE_EMA_FAST",
    "STRUCTURE_EMA_SLOW",
    "SideExposure",
    "build_market_view",
    "build_market_view_input",
    "exposure_budget_breach",
    "held_structure_direction",
    "relative_strength",
    "resolve_bias",
    "side_exposure",
    "structure_direction",
]
