"""Dealer gamma-exposure (GEX) profile from a Deribit option chain — pure math, record-only (PLAN I38-e C90-22;
STRATEGY D-19 "R_gex는 연구로 강등 — 옵션은 여기서 컨텍스트 증거로만 들어온다"; OBS-03 — a context axis, never a size,
gate or rank).

Independent v3 re-derivation of the same physics Arm A's ``00_auto_trade/src/auto_trade/market_data/option_gamma.py``
documents (read-only reference per AGENTS.md — not imported: v3 does not depend on the legacy tree). The formulae,
sign convention and citations below are restated here so this module has no v2 dependency.

**What this computes** (all expiries unless noted):
  * ``gex_total``            — signed dealer gamma exposure, USD of dealer dollar-delta re-hedged per 1% move,
  * ``gamma_notional_total`` — the same quantity UNSIGNED (convention-free size of gamma in the market),
  * ``gamma_flip_level``     — the spot price where ``gex_total`` crosses zero,
  * ``max_pain``             — the NEAREST-EXPIRY strike minimising total intrinsic payout (pinning is expiry-local),
  * ``call_wall`` / ``put_wall`` — the highest-OI strike at/above spot (call) or at/below spot (put).

**Sign convention** (SqueezeMetrics "Gamma Exposure" white paper, squeezemetrics.com/monitor/docs/GEX.pdf): dealers
net LONG calls and net SHORT puts, ``gex = sum(calls) - sum(puts)``. This was measured on US equity index options;
crypto dealer positioning is an open empirical question (STRATEGY D-19). The convention is recorded on every
profile (:data:`SIGN_CONVENTION`) so a later slice can flip it without re-deriving the arithmetic.
``gamma_flip_level`` is invariant under a GLOBAL sign inversion (negating a function preserves its zeros); it is
NOT invariant under a partial per-strike reassignment.

**Known limitation**: Deribit options are coin-margined (inverse) — premium and PnL settle in the base coin, so the
true USD gamma is not Black-76's Γ but carries an extra ``1/S`` family term. This module applies the standard
USD-quoted Black-76 form (as the published crypto-GEX literature does), so absolute figures carry a systematic
inverse-settlement bias; cross-sectional reads (which strike carries gamma, where the crossing sits) are far less
affected. Record-only, never sized off this number.

**Formula** (Black-76 gamma of an option on the expiry's own forward ``F``, calls and puts share it):
    d1 = [ln(F/K) + sigma^2 T / 2] / (sigma sqrt(T))
    Gamma = exp(-rT) * phi(d1) / (F * sigma * sqrt(T))          phi = standard normal pdf
    GEX_i = Gamma_i * (0.01 * F_i) * S * OI_i * contract_size_i
The move size ``0.01 * F_i`` is measured against the FORWARD (what Gamma is differentiated against), not spot —
Deribit forwards diverge from spot by measurable basis across tenors. ``S`` (spot) converts the resulting coin-delta
change to USD at the price the dealer actually hedges at.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SIGN_CONVENTION = "dealer_long_call_short_put"
_ONE_PERCENT = 0.01
_SQRT_2PI = math.sqrt(2.0 * math.pi)
_YEAR_SECONDS = 365.0 * 24.0 * 3600.0
#: Gamma-flip search window: +/-30% around spot, 1% grid step. # unverified initial
_FLIP_SPAN = 0.30
_FLIP_STEP = 0.01

CALL = "call"
PUT = "put"


@dataclass(frozen=True)
class OptionQuote:
    """One open option instrument (strike/expiry/type/OI/mark vol), already unit-normalized:
    ``implied_vol`` decimal (0.40 = 40%, NOT percent), ``tenor_years`` = (expiry - snapshot) / 365d."""

    instrument_name: str
    option_type: str  # "call" | "put"
    strike: float
    tenor_years: float
    open_interest: float  # contracts (coins on Deribit; contract_size handled separately)
    contract_size: float
    forward_price: float
    implied_vol: float
    interest_rate: float = 0.0

    @property
    def is_call(self) -> bool:
        return self.option_type == CALL


@dataclass(frozen=True)
class GammaWall:
    strike: float
    call_open_interest: float
    put_open_interest: float
    gamma_notional: float  # unsigned USD dollar-delta per 1% move at this strike


@dataclass(frozen=True)
class GammaProfile:
    currency: str
    spot: float
    gex_total: float  # signed under SIGN_CONVENTION
    gamma_notional_total: float  # unsigned magnitude
    sign_convention: str
    gamma_flip_level: float | None
    max_pain: float | None
    max_pain_expiry_tenor_years: float | None
    call_wall: float | None
    put_wall: float | None
    walls: tuple[GammaWall, ...]
    instrument_count: int
    expiry_count: int


def black76_gamma(*, forward: float, strike: float, tenor_years: float, implied_vol: float, rate: float = 0.0) -> float:
    """Black-76 gamma (d^2V/dF^2); ``0.0`` (never raises) for a degenerate input so one bad row costs nothing."""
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


def _notional(quote: OptionQuote, *, spot: float, scale: float) -> float:
    forward = quote.forward_price * scale
    gamma = black76_gamma(
        forward=forward, strike=quote.strike, tenor_years=quote.tenor_years,
        implied_vol=quote.implied_vol, rate=quote.interest_rate,
    )
    return gamma * (_ONE_PERCENT * forward) * spot * quote.open_interest * quote.contract_size


def _signed_and_magnitude(quotes: list[OptionQuote], *, spot: float, reference_spot: float) -> tuple[float, float]:
    scale = spot / reference_spot
    signed = 0.0
    magnitude = 0.0
    for quote in quotes:
        value = _notional(quote, spot=spot, scale=scale)
        magnitude += value
        signed += value if quote.is_call else -value
    return signed, magnitude


def _gamma_flip_level(quotes: list[OptionQuote], *, spot: float) -> float | None:
    steps = int(round(_FLIP_SPAN / _FLIP_STEP))
    grid = [spot * (1.0 + _FLIP_STEP * offset) for offset in range(-steps, steps + 1)]
    values = [_signed_and_magnitude(quotes, spot=candidate, reference_spot=spot)[0] for candidate in grid]
    crossings: list[float] = []
    for index in range(1, len(grid)):
        left, right = values[index - 1], values[index]
        if left == 0.0:
            crossings.append(grid[index - 1])
            continue
        if (left < 0.0) != (right < 0.0):
            span = right - left
            crossings.append(grid[index - 1] if span == 0.0 else grid[index - 1] + (grid[index] - grid[index - 1]) * (-left) / span)
    if values and values[-1] == 0.0:
        crossings.append(grid[-1])
    if not crossings:
        return None
    return min(crossings, key=lambda level: abs(level - spot))


def _max_pain(quotes: list[OptionQuote]) -> tuple[float | None, float | None]:
    if not quotes:
        return None, None
    nearest = min(q.tenor_years for q in quotes)
    cohort = [q for q in quotes if q.tenor_years == nearest]
    strikes = sorted({q.strike for q in cohort})
    best_strike: float | None = None
    best_pain: float | None = None
    for candidate in strikes:
        pain = 0.0
        for quote in cohort:
            size = quote.open_interest * quote.contract_size
            pain += size * (max(0.0, candidate - quote.strike) if quote.is_call else max(0.0, quote.strike - candidate))
        if best_pain is None or pain < best_pain:
            best_pain, best_strike = pain, candidate
    return best_strike, nearest


def _walls(quotes: list[OptionQuote], *, spot: float, wall_count: int) -> tuple[tuple[GammaWall, ...], float | None, float | None]:
    call_oi: dict[float, float] = {}
    put_oi: dict[float, float] = {}
    gamma_by_strike: dict[float, float] = {}
    for quote in quotes:
        bucket = call_oi if quote.is_call else put_oi
        bucket[quote.strike] = bucket.get(quote.strike, 0.0) + quote.open_interest
        gamma_by_strike[quote.strike] = gamma_by_strike.get(quote.strike, 0.0) + _notional(quote, spot=spot, scale=1.0)
    strikes = sorted(set(call_oi) | set(put_oi))
    walls = sorted(
        (
            GammaWall(strike=s, call_open_interest=call_oi.get(s, 0.0), put_open_interest=put_oi.get(s, 0.0),
                      gamma_notional=gamma_by_strike.get(s, 0.0))
            for s in strikes
        ),
        key=lambda w: (-(w.call_open_interest + w.put_open_interest), w.strike),
    )[:wall_count]
    calls_above = {s: oi for s, oi in call_oi.items() if s >= spot and oi > 0}
    puts_below = {s: oi for s, oi in put_oi.items() if s <= spot and oi > 0}
    call_wall = max(calls_above, key=lambda s: (calls_above[s], -s)) if calls_above else None
    put_wall = max(puts_below, key=lambda s: (puts_below[s], s)) if puts_below else None
    return tuple(walls), call_wall, put_wall


def build_gamma_profile(currency: str, spot: float, quotes: list[OptionQuote], *, wall_count: int = 5) -> GammaProfile | None:
    """One :class:`GammaProfile`, or ``None`` when no quote has positive OI and positive tenor (no reading — never
    a fabricated zero-gamma profile, opposite facts)."""
    usable = [q for q in quotes if q.open_interest > 0 and q.tenor_years > 0]
    if not usable:
        return None
    if wall_count <= 0:
        raise ValueError("wall_count must be positive")
    signed, magnitude = _signed_and_magnitude(usable, spot=spot, reference_spot=spot)
    walls, call_wall, put_wall = _walls(usable, spot=spot, wall_count=wall_count)
    max_pain, max_pain_tenor = _max_pain(usable)
    return GammaProfile(
        currency=currency, spot=spot, gex_total=signed, gamma_notional_total=magnitude,
        sign_convention=SIGN_CONVENTION, gamma_flip_level=_gamma_flip_level(usable, spot=spot),
        max_pain=max_pain, max_pain_expiry_tenor_years=max_pain_tenor, call_wall=call_wall, put_wall=put_wall,
        walls=walls, instrument_count=len(usable), expiry_count=len({q.tenor_years for q in usable}),
    )


__all__ = [
    "CALL", "PUT", "SIGN_CONVENTION", "GammaProfile", "GammaWall", "OptionQuote",
    "black76_gamma", "build_gamma_profile",
]
