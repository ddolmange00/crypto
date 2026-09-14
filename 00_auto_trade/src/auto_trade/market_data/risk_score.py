"""Continuous US-macro risk-score synthesizer (soft prior — NOT a direction veto).

``synthesize_risk_score`` folds the US-index ETF-proxy change-rates in a
:class:`~auto_trade.market_data.market_context.UsMarketContext` into ONE continuous
``risk_score ∈ [-1, +1]`` where

    negative  ->  risk-off  (equity fear / dollar strength — a crypto-WEAK prior)
    positive  ->  risk-on   (equity strength — a crypto-STRONG prior)

It is a SOFT, continuous prior. Nothing here vetoes a direction (2026-06-15 the three
pipeline direction-vetoes were abolished for manufacturing ~100% shorts); the score only
nudges the manage-tick trail-and-hold seam (B4). Coin setup is primary; macro is a
tie-breaker.

WHY CHANGE-RATE, NOT LEVEL (VIXY contango, design §2.4)
=======================================================
The inputs are Finnhub ETF proxies (SPY/QQQ/UUP/TLT/VIXY). VIXY is a VIX-*futures* ETF
whose price decays structurally under contango roll drag — an absolute level threshold on
it (e.g. "VIX>=25") is meaningless over time. So EVERY field enters as its own
``change_pct`` (the day's % move vs prev close), squashed through ``tanh`` — a smooth,
bounded, threshold-FREE transform. No level threshold, no discrete regime label, no step
breaker (the exact VOL_SHOCK failure mode this project bans).

WEIGHT PRIORS (research consensus, 2026-07-21 multi-source — NOT intuited, 0-A)
==============================================================================
Relative importance for crypto direction, from the cross-checked literature (equity-premium
+ TVP-VAR + wavelet studies; see the session research note):

  * S&P/Nasdaq change — STRONGEST, most contemporaneous linkage since 2020 (ρ~0.3-0.5,
    Nasdaq/QQQ > SPY as it is more tech-heavy/high-beta). Sign POSITIVE.  -> highest weight.
  * DXY (UUP) change — reliable INVERSE via the global-liquidity channel (ρ~-0.4..-0.8),
    but it has flipped positive in some 2026 windows, so it stays SOFT.   -> high weight.
  * VIX (VIXY) change — significant risk-off signal, growing, but partly COLLINEAR with
    equity (VIX mirrors S&P stress), so kept BELOW the equity sum to avoid double-counting
    the single latent risk-on/off factor.                                 -> moderate weight.
  * 10Y (TLT) change — WEAKEST and sign-AMBIGUOUS in the literature; TLT up = yields down =
    a mild risk-on tilt is the theoretically-defensible sign, held at the smallest weight
    and flagged as the most uncertain forward-reweight target.            -> lowest weight.

The magnitudes below are a MODEST prior (the literature is emphatic that BTC's own dynamics
dominate its variance — a macro composite is a nudge, not a driver). The DEFAULT |weights| sum
to ~0.94, so at the default weights even an all-aligned extreme day stays under a full ±1. The
[-1, +1] bound itself is NOT guaranteed by that sum, though — an operator reweight via the
config dials (each weight bound [-1, 1], no sum constraint) could push |sum| > 1, so the final
``max(-1, min(1, …))`` clamp is the sole unconditional bound guarantor. Every weight and per-
field scale is a **forward-reweight/recalibration target** once Stage-1 accumulates the ETF
change / percentile distribution (design §5.E) — they are documented priors, not final.

MISSING = NEUTRAL (fail-open forbidden)
=======================================
A field that is DEGRADED/DEAD or carries a non-finite ``change_pct`` is DROPPED from the sum
(contributes 0 — absent = neutral). It is never fabricated and never fails open to a
direction. With fewer live fields the score naturally shrinks toward 0 (less evidence = a
weaker prior), which is the correct behavior. ``None`` is returned only when NOT ONE ETF
field is usable (no macro read at all — the manage seam then behaves exactly as before).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Optional

from auto_trade.market_data.market_context import UsMarketContext

# NUMERIC_TUNING dial keys (registered in infra/config.py — typed config, NOT env toggles).
RISK_WEIGHT_SPY_KEY = "macro.risk_weight_spy"
RISK_WEIGHT_QQQ_KEY = "macro.risk_weight_qqq"
RISK_WEIGHT_UUP_KEY = "macro.risk_weight_uup"
RISK_WEIGHT_TLT_KEY = "macro.risk_weight_tlt"
RISK_WEIGHT_VIXY_KEY = "macro.risk_weight_vixy"
RISK_NEUTRAL_BAND_KEY = "macro.risk_neutral_band"
MACRO_HOLD_FLOOR_R_KEY = "macro.hold_floor_r"


def _finite(value: Optional[float]) -> Optional[float]:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


@dataclass(frozen=True)
class RiskScoreConfig:
    """Signed weights + per-field change scales for the risk-score synthesizer.

    Signed ``weight_*`` (crypto-direction sign baked in) and ``scale_*`` (the field's typical
    1-day % move, the ``tanh`` denominator so a ~1σ day maps to ~0.76 of that field's cap).
    Both are documented research priors (module docstring), validated at build, and forward-
    reweight targets — NOT final tuned constants.

    ``neutral_band`` — the |risk_score| deadband below which the read is NEUTRAL (no
    favorable/adverse side bias): a small band so a tiny macro read never nudges the hold seam
    and never whipsaws near 0.

    ``hold_floor_r`` — the B4 magnitude bound the trail-and-hold seam consumer OWNS (service.py
    ManageHoldContext reserved-placeholder contract): a macro-FAVORABLE position may hold past
    its time-stop only down to this R floor (bounded at/below breakeven, NEVER an unbounded
    negative — a deep loser is still flattened). ``0.0`` == no extension below the profit line.
    """

    weight_spy: float = 0.20
    weight_qqq: float = 0.28
    weight_uup: float = -0.22
    weight_tlt: float = 0.08
    weight_vixy: float = -0.16
    scale_spy: float = 1.0
    scale_qqq: float = 1.3
    scale_uup: float = 0.4
    scale_tlt: float = 0.8
    scale_vixy: float = 5.0
    neutral_band: float = 0.15
    hold_floor_r: float = -0.25

    def __post_init__(self) -> None:
        for name in ("weight_spy", "weight_qqq", "weight_uup", "weight_tlt", "weight_vixy"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            if not -1.0 <= float(value) <= 1.0:
                raise ValueError(f"{name} must be in [-1, 1]")
        for name in ("scale_spy", "scale_qqq", "scale_uup", "scale_tlt", "scale_vixy"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if (
            isinstance(self.neutral_band, bool)
            or not isinstance(self.neutral_band, (int, float))
            or not math.isfinite(self.neutral_band)
            or not 0.0 <= float(self.neutral_band) <= 1.0
        ):
            raise ValueError("neutral_band must be finite in [0, 1]")
        if (
            isinstance(self.hold_floor_r, bool)
            or not isinstance(self.hold_floor_r, (int, float))
            or not math.isfinite(self.hold_floor_r)
            or not -1.0 <= float(self.hold_floor_r) <= 0.0
        ):
            raise ValueError("hold_floor_r must be finite in [-1, 0]")

    @classmethod
    def from_tuning(cls, tuning: Optional[Mapping[str, float]]) -> "RiskScoreConfig":
        """Build from the runtime ``numeric_tuning`` dials, defaulting each to the doc'd prior.

        Only the load-bearing tunables (the five signed weights, the neutral band, the hold
        floor) are dials; the per-field ``scale_*`` denominators stay dataclass defaults (a
        Stage-2 recalibration concern, not a live knob) to avoid dial sprawl (§7-6).
        """
        if not tuning:
            return cls()
        d = dict(tuning)
        base = cls()
        return cls(
            weight_spy=float(d.get(RISK_WEIGHT_SPY_KEY, base.weight_spy)),
            weight_qqq=float(d.get(RISK_WEIGHT_QQQ_KEY, base.weight_qqq)),
            weight_uup=float(d.get(RISK_WEIGHT_UUP_KEY, base.weight_uup)),
            weight_tlt=float(d.get(RISK_WEIGHT_TLT_KEY, base.weight_tlt)),
            weight_vixy=float(d.get(RISK_WEIGHT_VIXY_KEY, base.weight_vixy)),
            neutral_band=float(d.get(RISK_NEUTRAL_BAND_KEY, base.neutral_band)),
            hold_floor_r=float(d.get(MACRO_HOLD_FLOOR_R_KEY, base.hold_floor_r)),
        )

    def _weight_scale(self, name: str) -> Optional[tuple[float, float]]:
        table = {
            "SPY": (self.weight_spy, self.scale_spy),
            "QQQ": (self.weight_qqq, self.scale_qqq),
            "UUP": (self.weight_uup, self.scale_uup),
            "TLT": (self.weight_tlt, self.scale_tlt),
            "VIXY": (self.weight_vixy, self.scale_vixy),
        }
        return table.get(name)


def synthesize_risk_score(
    us_market: Optional[UsMarketContext],
    config: Optional[RiskScoreConfig] = None,
) -> Optional[float]:
    """Fold the healthy ETF change-rates into a continuous ``risk_score ∈ [-1, +1]``.

    Returns ``None`` when ``us_market`` is absent OR no weighted ETF field is usable (healthy
    freshness AND a finite ``change_pct``) — a total macro absence the caller treats as
    neutral (no nudge). A DEGRADED/DEAD field or a non-finite change is dropped (absent =
    neutral), never fabricated. Pure; no I/O, no clock.
    """
    if us_market is None:
        return None
    cfg = config or RiskScoreConfig()
    total = 0.0
    used = 0
    for name, field in us_market.fields.items():
        weight_scale = cfg._weight_scale(name)
        if weight_scale is None:
            continue  # FRED level series (DGS10/VIXCLS) carry no change_pct — not weighted here.
        if not field.is_healthy:
            continue  # DEGRADED/DEAD -> dropped (absent = neutral, never fail-open).
        change = _finite(field.change_pct)
        if change is None:
            continue
        weight, scale = weight_scale
        total += weight * math.tanh(change / scale)
        used += 1
    if used == 0:
        return None
    return max(-1.0, min(1.0, total))


def macro_side_bias(
    risk_score: Optional[float],
    long: bool,
    config: Optional[RiskScoreConfig] = None,
) -> int:
    """Map ``risk_score`` + position direction to a soft favorable/adverse/neutral bias.

    ``long`` is True for a LONG position, False for a SHORT (a plain bool so observe/ stays free
    of the strategy-layer ``Side`` enum — the architecture forbids observe->strategy imports).
    Returns ``+1`` favorable (macro tailwind aligned to the side), ``-1`` adverse (macro
    headwind), ``0`` neutral/absent (inside the deadband or no macro read). A LONG is favorable
    when the read is risk-ON past the band (``>= +band``), a SHORT when risk-OFF past the band
    (``<= -band``); the exact opposite is adverse.
    """
    rs = _finite(risk_score)
    if rs is None:
        return 0
    cfg = config or RiskScoreConfig()
    band = cfg.neutral_band
    if -band < rs < band:
        return 0
    risk_on = rs >= band  # rs is outside the band here, so this is a clean risk-on/off split.
    if long:
        return 1 if risk_on else -1
    return -1 if risk_on else 1


__all__ = [
    "MACRO_HOLD_FLOOR_R_KEY",
    "RISK_NEUTRAL_BAND_KEY",
    "RISK_WEIGHT_QQQ_KEY",
    "RISK_WEIGHT_SPY_KEY",
    "RISK_WEIGHT_TLT_KEY",
    "RISK_WEIGHT_UUP_KEY",
    "RISK_WEIGHT_VIXY_KEY",
    "RiskScoreConfig",
    "macro_side_bias",
    "synthesize_risk_score",
]
