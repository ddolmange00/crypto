"""Dealer gamma-exposure (GEX) profile from an options chain — PURE math, record-only.

WHAT THIS IS. Given one currency's open option chain (strike / expiry / type / open interest /
implied vol / forward), this module computes the small set of numbers the options market is
actually informative about for a spot-futures trader:

  * ``gex_total``            — signed dealer gamma exposure, USD of dealer dollar-delta that must
                               be re-hedged per **1% move** (ALL expiries),
  * ``gamma_notional_total`` — the same quantity UNSIGNED (the raw size of gamma in the market,
                               independent of who is assumed to be long it) (ALL expiries),
  * ``gamma_flip_level``     — the spot price at which ``gex_total`` crosses zero (ALL expiries),
  * ``max_pain``             — the strike minimising total intrinsic payout of the NEAREST EXPIRY
                               ONLY (pinning is an expiry-local effect),
  * walls                    — the highest-open-interest strikes, split call/put (ALL expiries).

TENOR SCOPE IS NOT UNIFORM, ON PURPOSE. Everything above aggregates the whole chain EXCEPT
``max_pain``/``max_pain_expiry``/``max_pain_open_interest``, which are nearest-expiry only. A
consumer must not compare a wall (all-expiry open interest) against max pain (one expiry) as if
they were measured on the same horizon.

SIGN CONVENTION IS DECLARED, NEVER ASSUMED SILENTLY. Gamma has no sign until you decide which
side of each contract the dealer holds, and that assumption is exactly what makes published GEX
numbers disagree. This module applies the ORIGINAL SqueezeMetrics "Gamma Exposure" convention —
dealers net LONG calls and net SHORT puts, i.e. ``gex = Σ_calls − Σ_puts`` (SqueezeMetrics,
*"GEX" white paper*, squeezemetrics.com/monitor/docs/GEX.pdf) — and RECORDS that choice in
:data:`SIGN_CONVENTION` on every row. That convention was measured on US equity index options;
crypto flow is widely claimed to be the opposite (retail buys calls, so dealers are short call
gamma). Which one holds on Deribit is an EMPIRICAL question that must be answered from taker
flow before any weapon reads the sign — until then ``gamma_notional_total`` (sign-free) and
``gamma_flip_level`` are the honest readings, and the recorded convention string is what lets a
later slice flip the sign without re-deriving the arithmetic.

Precisely why ``gamma_flip_level`` survives that open question: inverting the convention GLOBALLY
(every call ↔ every put) negates ``gex_total`` at every candidate price, and negating a function
does not move its zeros. So the flip LEVEL is invariant under a global sign inversion — only the
labels of which side is "positive gamma" swap. That invariance does NOT extend to a partial or
per-strike re-assignment of dealer side (e.g. dealers short calls at some strikes, long at others),
which would move the crossing; it is exactly the global-flip case that is safe.

KNOWN MODEL LIMITATION — INVERSE SETTLEMENT IS NOT MODELLED. Deribit coin-margined options are
inverse: premium and PnL settle in the base coin, so the true USD gamma of one contract is not
Black-76's ``Γ`` but a coin-quoted second derivative with an extra ``1/S``-family term. This module
applies the standard USD-quoted Black-76 form (which is also what the published crypto-GEX
literature uses), so the absolute figures carry a systematic inverse-settlement bias while
CROSS-SECTIONAL comparisons (which strike carries gamma, where the crossing sits) are far less
affected. Sizing anything off the absolute number would inherit that bias — another reason this
slice stays record-only.

FORMULAE (one screen, so a reviewer can re-derive every number):

  Black-76 gamma of an option on the expiry's forward ``F`` (calls and puts share it):
      d1 = [ln(F/K) + σ²T/2] / (σ√T)
      Γ  = e^(−rT) · φ(d1) / (F · σ · √T)                       φ = standard normal pdf
  Gamma exposure of one instrument, in USD dollar-delta per 1% move:
      GEX_i = Γ_i · (0.01 · F_i) · S · OI_i · contract_size_i
  Read the two price factors separately — they are NOT interchangeable:
    * ``0.01 · F_i`` is the move size, and it must be measured in the SAME variable Γ is
      differentiated with respect to (the forward). The classic equity form writes ``S²·0.01``
      because index forwards sit within a few basis points of spot; Deribit's do NOT. Measured
      live 2026-07-26, ``underlying_price / index_price − 1`` ran +0.003% (front expiry) to
      +3.865% (11-month) — monotone in tenor, so an ``S²`` form silently under-weights the long
      end and, worse, distorts the RELATIVE weighting the gamma-flip grid is built on.
    * ``S`` converts the resulting coin-delta change into USD at the price the dealer actually
      hedges at (spot/perp), which is why it stays spot and does not become a second ``F``.
      A pure forward-space variant (``Γ·F²·0.01``) differs by ``F/S`` and is equally
      self-consistent; the spot valuation is chosen because the hedge is executed in spot.
  Otherwise this is the standard SqueezeMetrics GEX construction, with the equity ``×100`` share
  multiplier replaced by the ``contract_size`` the venue itself publishes rather than a constant.
  Max pain at candidate settlement ``K`` (contract-size weighted, same as GEX):
      pain(K) = Σ_calls OI·cs·max(0, K − K_c) + Σ_puts OI·cs·max(0, K_p − K)
      → argmin over the listed strikes of the nearest expiry

NO CONSUMER ON ANY JUDGMENT PATH. This module is pure arithmetic over an injected chain; it
opens no socket, reads no clock, and imports nothing from ``strategy``/``risk``/``execute``. The
anchor-kind labels below are plain strings ON PURPOSE: ``observe`` may not import
``auto_trade.strategies`` (tests/auto_trade/market_data/test_architecture.py), so the values are pinned
to ``AnchorKind.GEX`` / ``AnchorKind.MAX_PAIN`` by a contract test instead of by an import.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple

from auto_trade.market_data.us_session import MacroFreshness


# Anchor-kind labels, byte-identical to ``AnchorKind.GEX.value`` / ``AnchorKind.MAX_PAIN.value``
# (both already declared in strategy/models.py with zero producers). A later weapon slice can lift
# these levels into its own MicroAnchor without a translation table; a contract test locks the
# equality so the two can never drift apart.
GEX_ANCHOR_KIND = "gex"
MAX_PAIN_ANCHOR_KIND = "max_pain"

# The dealer-positioning assumption this module applies, recorded on every observation so a later
# slice can re-interpret history rather than re-collect it. See the module docstring.
SIGN_CONVENTION = "dealer_long_call_short_put"

# The move size GEX is quoted against (1% of the forward — see the docstring on why this factor is
# NOT 1% of spot). A named constant so the unit ("USD dollar-delta per 1% move") stays auditable.
_ONE_PERCENT = 0.01
_SQRT_2PI = math.sqrt(2.0 * math.pi)
# Tenor is measured in 365-day years to match the ACT/365 convention Deribit quotes ``mark_iv``
# against.
_YEAR_SECONDS = 365.0 * 24.0 * 3600.0

# Gamma-flip search window. The flip is found by re-pricing the WHOLE chain on a spot grid and
# interpolating the zero crossing nearest to spot, so span/step are the resolution dials:
# ±30% covers any level a crypto spot move could plausibly reach before the next collection, and
# a 1% step keeps one currency's scan at ~60 chain re-pricings (measured ~0.75s for a live
# 721-instrument BTC chain) — comfortably inside the macro worker's per-tick budget.
_FLIP_SPAN = 0.30
_FLIP_STEP = 0.01

# Freshness budgets for the chain SNAPSHOT stamp on a 24/7 venue. There is no session, so
# ``SESSION_CLOSED`` is structurally impossible here — only FRESH / DEGRADED / DEAD can be graded
# (the enum is reused rather than duplicated).
#
# WHAT THIS GRADE DOES AND DOES NOT MEAN (verified 2026-07-26). Deribit's ``creation_timestamp`` is
# the RESPONSE SNAPSHOT instant, not a per-instrument last-quote time: across 870 live BTC rows it
# held 9 distinct values spanning ELEVEN MILLISECONDS. So a successful fetch is always ~seconds old
# and would always grade FRESH — this grade therefore cannot detect "the venue stopped quoting".
# It is load-bearing for the two things it CAN see:
#   * a REPUBLISHED CACHED profile ageing out, because the collector reuses the last chain between
#     its slow refreshes and may skip a refresh entirely under its wall-clock budget, and
#   * a venue/clock anomaly (a stamp in the future, or a stamp implausibly far in the past).
# The FRESH ceiling is therefore sized against the REUSE cadence (three missed 300s refreshes), not
# against any claim about quote liveness.
_FRESH_BUDGET_SECONDS = 900.0
_DEAD_BUDGET_SECONDS = 3.0 * 3600.0
# A chain stamped in the future is a venue/clock anomaly, not a fresh reading.
_FUTURE_SKEW_SECONDS = 60.0

CALL = "call"
PUT = "put"


def _finite_positive(value: float, name: str) -> float:
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return numeric


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class OptionQuote:
    """One open option instrument: its geometry, its open interest, and its mark vol.

    Fail-closed on construction — a producer that cannot supply a usable strike/forward/vol must
    SKIP the row rather than pass a placeholder, so a fabricated zero can never enter the profile.
    """

    instrument_name: str
    option_type: str  # "call" | "put"
    strike: float
    expiry: datetime
    open_interest: float  # contracts (= coins on Deribit, where contract_size is 1.0)
    contract_size: float
    forward_price: float  # the expiry's own forward/underlying index — what mark_iv is quoted on
    implied_vol: float  # decimal (0.40 = 40%), NOT percent
    interest_rate: float = 0.0

    def __post_init__(self) -> None:
        name = self.instrument_name.strip()
        if not name:
            raise ValueError("instrument_name must be non-empty")
        object.__setattr__(self, "instrument_name", name)
        option_type = self.option_type.strip().lower()
        if option_type not in (CALL, PUT):
            raise ValueError("option_type must be 'call' or 'put'")
        object.__setattr__(self, "option_type", option_type)
        object.__setattr__(self, "strike", _finite_positive(self.strike, "strike"))
        object.__setattr__(
            self, "contract_size", _finite_positive(self.contract_size, "contract_size")
        )
        object.__setattr__(
            self, "forward_price", _finite_positive(self.forward_price, "forward_price")
        )
        object.__setattr__(
            self, "implied_vol", _finite_positive(self.implied_vol, "implied_vol")
        )
        open_interest = float(self.open_interest)
        if not math.isfinite(open_interest) or open_interest < 0:
            raise ValueError("open_interest must be finite and non-negative")
        object.__setattr__(self, "open_interest", open_interest)
        rate = float(self.interest_rate)
        if not math.isfinite(rate):
            raise ValueError("interest_rate must be finite")
        object.__setattr__(self, "interest_rate", rate)
        _aware(self.expiry, "expiry")

    @property
    def is_call(self) -> bool:
        return self.option_type == CALL


@dataclass(frozen=True)
class OptionChain:
    """One currency's open option chain at one instant, with its spot index and source stamp."""

    currency: str
    spot: float
    quotes: Tuple[OptionQuote, ...]
    #: The venue's RESPONSE SNAPSHOT instant (Deribit ``creation_timestamp``, newest row). It plays
    #: the same point-in-time-provenance role as ``macro_observations.event_time`` but is
    #: deliberately named for what it is: verified 2026-07-26, all 870 live BTC rows carried the same
    #: stamp to within 11 ms, so this is "when the venue rendered this chain", NOT "when each
    #: instrument last traded". Nothing may read it as evidence of quote liveness.
    snapshot_at: datetime

    def __post_init__(self) -> None:
        currency = self.currency.strip().upper()
        if not currency:
            raise ValueError("currency must be non-empty")
        object.__setattr__(self, "currency", currency)
        object.__setattr__(self, "spot", _finite_positive(self.spot, "spot"))
        object.__setattr__(self, "quotes", tuple(self.quotes))
        _aware(self.snapshot_at, "snapshot_at")


@dataclass(frozen=True)
class GammaWall:
    """One strike's open-interest concentration (a "wall"), with its gamma weight."""

    strike: float
    call_open_interest: float
    put_open_interest: float
    gamma_notional: float  # UNSIGNED USD dollar-delta per 1% move contributed by this strike

    @property
    def total_open_interest(self) -> float:
        return self.call_open_interest + self.put_open_interest


@dataclass(frozen=True)
class GammaProfile:
    """One currency's dealer-gamma reading at one instant (observation only)."""

    currency: str
    as_of: datetime  # collector resolve instant
    snapshot_at: datetime  # venue response-snapshot stamp (see OptionChain.snapshot_at)
    spot: float
    gex_total: float  # SIGNED under ``sign_convention``
    gamma_notional_total: float  # UNSIGNED magnitude — convention-free
    sign_convention: str
    gamma_flip_level: Optional[float]
    max_pain: Optional[float]
    max_pain_expiry: Optional[datetime]
    max_pain_open_interest: Optional[float]  # OI backing max_pain — the noise gauge
    call_wall: Optional[float]
    put_wall: Optional[float]
    walls: Tuple[GammaWall, ...]
    instrument_count: int  # instruments that actually entered the arithmetic
    expiry_count: int

    @property
    def anchor_kind(self) -> str:
        """The ``AnchorKind`` label a later weapon slice would file these levels under."""
        return GEX_ANCHOR_KIND


def black76_gamma(
    *,
    forward: float,
    strike: float,
    tenor_years: float,
    implied_vol: float,
    rate: float = 0.0,
) -> float:
    """Black-76 gamma (∂²V/∂F²) of an option on ``forward``; identical for calls and puts.

    Returns ``0.0`` — never raises — for a degenerate input (expired, zero vol, non-positive
    price) so one bad instrument contributes nothing instead of sinking a whole chain.
    """
    if forward <= 0 or strike <= 0 or tenor_years <= 0 or implied_vol <= 0:
        return 0.0
    vol_time = implied_vol * math.sqrt(tenor_years)
    if vol_time <= 0:
        return 0.0
    d1 = (math.log(forward / strike) + 0.5 * implied_vol * implied_vol * tenor_years) / vol_time
    if not math.isfinite(d1):
        return 0.0
    pdf = math.exp(-0.5 * d1 * d1) / _SQRT_2PI
    gamma = math.exp(-rate * tenor_years) * pdf / (forward * vol_time)
    return gamma if math.isfinite(gamma) else 0.0


def grade_chain_freshness(
    *, snapshot_at: Optional[datetime], now: datetime
) -> MacroFreshness:
    """Grade the AGE OF A CHAIN SNAPSHOT against ``now`` (no session ⇒ no SESSION_CLOSED).

    This grades how old the snapshot the caller is about to publish is — which for a chain fetched
    this instant is always a few seconds (FRESH), and which becomes informative only for a CACHED
    profile that is being republished across refreshes. See the budget constants for why the
    venue stamp cannot speak to quote liveness.

    ``None`` (the feed produced nothing this cycle) is DEAD, not a quiet neutral — the same
    anti-silent-death rule the macro fields follow.
    """
    _aware(now, "now")
    if snapshot_at is None:
        return MacroFreshness.DEAD
    _aware(snapshot_at, "snapshot_at")
    age = (now - snapshot_at).total_seconds()
    if age < -_FUTURE_SKEW_SECONDS:
        return MacroFreshness.DEAD
    if age <= _FRESH_BUDGET_SECONDS:
        return MacroFreshness.FRESH
    if age <= _DEAD_BUDGET_SECONDS:
        return MacroFreshness.DEGRADED
    return MacroFreshness.DEAD


def _tenor_years(quote: OptionQuote, now: datetime) -> float:
    return (quote.expiry - now).total_seconds() / _YEAR_SECONDS


def _instrument_gamma_notional(quote: OptionQuote, *, spot: float, tenor: float, scale: float) -> float:
    """UNSIGNED USD dollar-delta per 1% move contributed by ``quote`` at hypothetical ``spot``.

    ``scale`` moves each expiry's forward with spot (the basis is held constant in relative
    terms), which is what lets the same chain be re-priced on a candidate-spot grid for the
    gamma-flip search — and it is applied to the forward in BOTH the gamma and the move-size
    factor, so the grid never mixes a scaled and an unscaled price.
    """
    forward = quote.forward_price * scale
    gamma = black76_gamma(
        forward=forward,
        strike=quote.strike,
        tenor_years=tenor,
        implied_vol=quote.implied_vol,
        rate=quote.interest_rate,
    )
    # Γ is ∂²V/∂F², so the 1% move is 1% OF THE FORWARD; the resulting coin-delta change is then
    # valued in USD at spot (where the hedge is executed). Using spot for both factors would
    # mis-scale each instrument by F/S — a ratio measured live at +0.003%…+3.865% ACROSS EXPIRIES,
    # i.e. a tenor-dependent distortion of the very weighting the flip grid rests on.
    return gamma * (_ONE_PERCENT * forward) * spot * quote.open_interest * quote.contract_size


def _signed_and_magnitude(
    usable: Sequence[Tuple[OptionQuote, float]], *, spot: float, reference_spot: float
) -> Tuple[float, float]:
    scale = spot / reference_spot
    signed = 0.0
    magnitude = 0.0
    for quote, tenor in usable:
        value = _instrument_gamma_notional(quote, spot=spot, tenor=tenor, scale=scale)
        magnitude += value
        signed += value if quote.is_call else -value
    return signed, magnitude


def _gamma_flip_level(
    usable: Sequence[Tuple[OptionQuote, float]], *, spot: float
) -> Optional[float]:
    """Spot level where signed GEX crosses zero, or ``None`` when the window holds no crossing.

    Re-prices the whole chain (ALL expiries) on a ±``_FLIP_SPAN`` grid and linearly interpolates the
    crossing NEAREST to spot (a chain can hold several; the nearest one is the level price actually
    has to traverse). ``None`` means "no crossing in the searched window" = no reading, never 0.0.

    Unchanged by a GLOBAL inversion of the dealer sign convention (negating a function preserves its
    zeros) — see the module docstring for the limits of that invariance.
    """
    steps = int(round(_FLIP_SPAN / _FLIP_STEP))
    grid = [spot * (1.0 + _FLIP_STEP * offset) for offset in range(-steps, steps + 1)]
    values = [
        _signed_and_magnitude(usable, spot=candidate, reference_spot=spot)[0]
        for candidate in grid
    ]
    crossings: List[float] = []
    for index in range(1, len(grid)):
        left, right = values[index - 1], values[index]
        if left == 0.0:
            crossings.append(grid[index - 1])
            continue
        if (left < 0.0) != (right < 0.0):
            span = right - left
            if span == 0.0:
                crossings.append(grid[index - 1])
            else:
                crossings.append(grid[index - 1] + (grid[index] - grid[index - 1]) * (-left) / span)
    if values and values[-1] == 0.0:
        crossings.append(grid[-1])
    if not crossings:
        return None
    return min(crossings, key=lambda level: abs(level - spot))


def _max_pain(
    usable: Sequence[Tuple[OptionQuote, float]]
) -> Tuple[Optional[float], Optional[datetime], Optional[float]]:
    """Nearest-expiry max pain: the listed strike minimising total intrinsic payout.

    Scoped to the NEAREST expiry because pinning is an expiry-local effect — an all-expiry
    aggregate blends a same-day pin with a 6-month LEAP. The backing open interest is returned
    alongside so a thin expiry's reading is auditable rather than silently trusted.
    """
    if not usable:
        return None, None, None
    # Group by the EXPIRY INSTANT, not by the derived tenor float — the instant is the venue's own
    # identity for a cohort, so no float-equality assumption is needed to keep an expiry intact.
    nearest = min(quote.expiry for quote, _tenor in usable)
    cohort = [quote for quote, _tenor in usable if quote.expiry == nearest]
    if not cohort:
        return None, None, None
    strikes = sorted({quote.strike for quote in cohort})
    best_strike: Optional[float] = None
    best_pain: Optional[float] = None
    for candidate in strikes:
        pain = 0.0
        for quote in cohort:
            # Contract-size weighted, exactly like GEX: with a mixed-``contract_size`` chain a raw
            # open-interest sum would silently rank a 0.1-coin contract equal to a 1-coin one.
            # Deribit options are 1.0 today, so this is a latent-defect guard, not a value change.
            size = quote.open_interest * quote.contract_size
            if quote.is_call:
                pain += size * max(0.0, candidate - quote.strike)
            else:
                pain += size * max(0.0, quote.strike - candidate)
        if best_pain is None or pain < best_pain:
            best_pain = pain
            best_strike = candidate
    # Raw contract count, matching the field name — the noise gauge answers "how many contracts
    # back this pin", while the pain arithmetic above is size-weighted.
    backing = sum(quote.open_interest for quote in cohort)
    return best_strike, nearest, backing


def _walls(
    usable: Sequence[Tuple[OptionQuote, float]], *, spot: float, wall_count: int
) -> Tuple[Tuple[GammaWall, ...], Optional[float], Optional[float]]:
    call_oi: Dict[float, float] = {}
    put_oi: Dict[float, float] = {}
    gamma_by_strike: Dict[float, float] = {}
    for quote, tenor in usable:
        bucket = call_oi if quote.is_call else put_oi
        bucket[quote.strike] = bucket.get(quote.strike, 0.0) + quote.open_interest
        gamma_by_strike[quote.strike] = gamma_by_strike.get(quote.strike, 0.0) + (
            _instrument_gamma_notional(quote, spot=spot, tenor=tenor, scale=1.0)
        )
    walls = tuple(
        sorted(
            (
                GammaWall(
                    strike=strike,
                    call_open_interest=call_oi.get(strike, 0.0),
                    put_open_interest=put_oi.get(strike, 0.0),
                    gamma_notional=gamma_by_strike.get(strike, 0.0),
                )
                for strike in set(call_oi) | set(put_oi)
            ),
            key=lambda wall: (-wall.total_open_interest, wall.strike),
        )[:wall_count]
    )
    # A "call wall" is only a ceiling if it sits at or above spot, and a "put wall" only a floor
    # if it sits at or below — a same-side maximum on the wrong side of spot is not that level.
    calls_above = {strike: oi for strike, oi in call_oi.items() if strike >= spot and oi > 0}
    puts_below = {strike: oi for strike, oi in put_oi.items() if strike <= spot and oi > 0}
    call_wall = max(calls_above, key=lambda s: (calls_above[s], -s)) if calls_above else None
    put_wall = max(puts_below, key=lambda s: (puts_below[s], s)) if puts_below else None
    return walls, call_wall, put_wall


def build_gamma_profile(
    chain: OptionChain, *, now: datetime, wall_count: int = 5
) -> Optional[GammaProfile]:
    """Assemble one :class:`GammaProfile`, or ``None`` when the chain holds no usable option.

    ``None`` is the "no reading" signal (empty chain, everything expired, or zero open interest
    everywhere). The caller grades that as a DEAD feed and journals the outage — it never
    fabricates a zero-gamma profile, because "no data" and "the market is gamma-flat" are
    opposite facts.
    """
    _aware(now, "now")
    usable: List[Tuple[OptionQuote, float]] = []
    for quote in chain.quotes:
        if quote.open_interest <= 0:
            continue
        tenor = _tenor_years(quote, now)
        if tenor <= 0:
            continue
        usable.append((quote, tenor))
    if not usable:
        return None
    if wall_count <= 0:
        raise ValueError("wall_count must be positive")

    signed, magnitude = _signed_and_magnitude(
        usable, spot=chain.spot, reference_spot=chain.spot
    )
    walls, call_wall, put_wall = _walls(usable, spot=chain.spot, wall_count=wall_count)
    max_pain, max_pain_expiry, max_pain_oi = _max_pain(usable)
    return GammaProfile(
        currency=chain.currency,
        as_of=now,
        snapshot_at=chain.snapshot_at,
        spot=chain.spot,
        gex_total=signed,
        gamma_notional_total=magnitude,
        sign_convention=SIGN_CONVENTION,
        gamma_flip_level=_gamma_flip_level(usable, spot=chain.spot),
        max_pain=max_pain,
        max_pain_expiry=max_pain_expiry,
        max_pain_open_interest=max_pain_oi,
        call_wall=call_wall,
        put_wall=put_wall,
        walls=walls,
        instrument_count=len(usable),
        expiry_count=len({quote.expiry for quote, _tenor in usable}),
    )


__all__ = [
    "CALL",
    "GEX_ANCHOR_KIND",
    "MAX_PAIN_ANCHOR_KIND",
    "PUT",
    "SIGN_CONVENTION",
    "GammaProfile",
    "GammaWall",
    "OptionChain",
    "OptionQuote",
    "black76_gamma",
    "build_gamma_profile",
    "grade_chain_freshness",
]
