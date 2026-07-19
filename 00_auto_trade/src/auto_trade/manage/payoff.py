"""Pure payoff calculators for winner/loser asymmetry (Goal.md §6, plan.md MF3).

Three side-effect-free candidate producers that shape "winner를 크게 / loser를 빨리":

* :func:`runner_trail_stop` — a **structure-anchored** volatility trail. The anchor is
  always a confirmed swing pivot (02 SWING math) or a VPVR *major* level (HVN/POC);
  ATR only sizes a noise buffer around that anchor, scaled continuously by soft
  conviction. The isolated ``k×ATR`` trail path is deliberately **unreachable** — in V2
  a lone ATR trail plus a bar-0 breakeven move stopped winners out on noise (registered
  anti-idea). If no structural anchor exists the function abstains (``None``); there is
  no ATR-only fallback.
* :func:`breakeven_stop` — move the stop to entry only after the position has survived
  ``min_bars_before_breakeven`` bars and is in unrealized profit (Goal.md §6 "bar-0 BE
  이동을 피하고" — the premature BE that gave back MFE in V2).
* :func:`tp1_scaleout_fraction` — the fraction taken at TP1; higher conviction keeps a
  bigger runner (smaller scale-out), lower conviction banks more.

Conviction is a *soft* input only (``delta ∈ [-1, +1]``): it modulates distance and
fraction, never overrides a hard fact. No I/O, no env, no order submission — this layer
only computes candidate numbers for the downstream resolver (42f-42h) to consume.

Wiring contract for 42f: every ``candles``/``series`` argument must be sliced to
confirmed (closed) bars only — ATR reads the last bar and swing pivots repaint on an
unclosed bar, so feeding a partial candle is a lookahead-class error. Every stop
candidate these functions return must be applied through
:func:`~auto_trade.manage.stops.apply_stop_update` (version CAS) — the CAS is the single
funnel that enforces no-retreat + stale-write rejection and must not be bypassed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from auto_trade.levels.models import LevelBook, LevelBookQuality, LevelKind
from auto_trade.levels.query import nearest_resistance, nearest_support
from auto_trade.manage.conviction import Conviction
from auto_trade.manage.ports import ManageFrame
from auto_trade.observe.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    wilder_atr,
)
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

# Only VPVR high-volume nodes / point-of-control are "major" enough to anchor a trail;
# thinner structural kinds are ignored so the trail rests on real acceptance zones.
_MAJOR_ANCHOR_KINDS = frozenset({LevelKind.VPVR_HVN, LevelKind.VPVR_POC})


@dataclass(frozen=True)
class PayoffConfig:
    """Validated, replayable payoff tuning (LevelConfig pattern). All bounds are checked
    at construction so a malformed config fails closed rather than distorting a stop."""

    atr_period: int = 14
    swing_pivot_k: int = 2
    trail_atr_buffer_mult: float = 0.5
    conviction_buffer_min: float = 0.6
    conviction_buffer_max: float = 1.4
    min_bars_before_breakeven: int = 3
    tp1_scaleout_base: float = 0.5
    tp1_scaleout_min: float = 0.3
    tp1_scaleout_max: float = 0.7

    def __post_init__(self) -> None:
        # atr_period must satisfy the wilder_atr organ contract (>= 2) so the config can
        # never accept a value the organ rejects at runtime.
        if isinstance(self.atr_period, bool) or not isinstance(self.atr_period, int) or self.atr_period < 2:
            raise ValueError("atr_period must be an integer of at least two")
        for name in ("swing_pivot_k", "min_bars_before_breakeven"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")
        # bool is an int subclass -> reject it explicitly on every float field so True
        # cannot leak through the isfinite/positivity checks as 1.0.
        for name in (
            "trail_atr_buffer_mult",
            "conviction_buffer_min",
            "conviction_buffer_max",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if self.conviction_buffer_min >= self.conviction_buffer_max:
            raise ValueError("conviction_buffer_min must be below conviction_buffer_max")
        for name in ("tp1_scaleout_base", "tp1_scaleout_min", "tp1_scaleout_max"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not (
            0 < self.tp1_scaleout_min
            <= self.tp1_scaleout_base
            <= self.tp1_scaleout_max
            < 1
        ):
            raise ValueError("tp1 scaleout must satisfy 0 < min <= base <= max < 1")


def _clamp_unit(delta: float) -> float:
    return -1.0 if delta < -1.0 else 1.0 if delta > 1.0 else delta


def _conviction_scale(delta: float, config: PayoffConfig) -> float:
    """Map ``delta ∈ [-1, +1]`` linearly onto ``[buffer_min, buffer_max]``: ``delta=+1``
    (strong support) -> widest buffer so a winner runs; ``delta=-1`` -> tightest."""
    unit = _clamp_unit(delta)
    span = config.conviction_buffer_max - config.conviction_buffer_min
    return config.conviction_buffer_min + (unit + 1.0) / 2.0 * span


def _latest_swing_anchor(
    pivots: Sequence[tuple[int, float]], *, below: Optional[float], above: Optional[float]
) -> Optional[float]:
    """Most recent confirmed pivot on the protective side of ``mark`` (scan newest first)."""
    for _index, price in reversed(pivots):
        if below is not None and price < below:
            return price
        if above is not None and price > above:
            return price
    return None


def runner_trail_stop(
    frame: ManageFrame,
    book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
) -> Optional[float]:
    """Structure-anchored volatility trail candidate, or ``None`` to abstain.

    Anchor rule (deliberate, not a heuristic): the anchor is the **tightest protective
    structure** among two evidence sources — the latest confirmed swing pivot on the
    protective side (freshest structure) and the nearest VPVR *major* level (strongest
    volume acceptance, HVN/POC only). For a LONG the anchor is the ``max`` of the two
    (highest support below mark); for a SHORT the ``min`` (lowest resistance above mark).
    ATR then sizes a noise buffer *inside* that anchor, scaled continuously by soft
    conviction. There is no ATR-only path.

    The nearest support/resistance is filtered to major kinds via the ``kinds`` query
    argument, so a nearer *minor* structure never hides a valid major behind it (the
    trail looks past the minor to the nearest major). A deep, stale swing (e.g. a
    lower-low from a broken structure) cannot loosen the stop: the ``max``/``min``
    selection keeps the tighter major, and no-retreat blocks any backward move. Deciding
    that the *thesis* is broken is the classifier's job (STRUCTURAL_INVALIDATION), not
    the trail's.

    Closed-bar contract: ``candles`` must be sliced to confirmed bars (coherent
    watermark) — ATR reads the last bar and swing pivots repaint on unclosed bars.

    Abstains when the position is flat, the level book is unusable, ATR is uncomputable,
    or no structural anchor exists on the protective side. Only proposes a stop that
    improves on ``current_stop`` in the no-retreat direction.
    """
    position = frame.position
    if position.open_quantity <= 0:
        return None
    if book.quality is LevelBookQuality.UNUSABLE:
        return None
    atr = wilder_atr(candles, config.atr_period)
    if atr is None:
        return None

    mark = frame.mark_price
    side = position.side
    current_stop = position.current_stop
    buffer = atr * config.trail_atr_buffer_mult * _conviction_scale(conviction.delta, config)

    if side is Side.LONG:
        anchors = []
        swing = _latest_swing_anchor(
            confirmed_swing_lows(candles, config.swing_pivot_k), below=mark, above=None
        )
        if swing is not None:
            anchors.append(swing)
        support = nearest_support(book, mark, kinds=_MAJOR_ANCHOR_KINDS)
        if support is not None:
            anchors.append(support.lo)  # band lower bound = conservative anchor
        if not anchors:
            return None  # no ATR-only fallback (anti-idea)
        candidate = max(anchors) - buffer
        if not (math.isfinite(candidate) and 0 < candidate < mark):
            return None
        if current_stop is not None and candidate <= current_stop:
            return None
        return candidate

    if side is Side.SHORT:
        anchors = []
        swing = _latest_swing_anchor(
            confirmed_swing_highs(candles, config.swing_pivot_k), below=None, above=mark
        )
        if swing is not None:
            anchors.append(swing)
        resistance = nearest_resistance(book, mark, kinds=_MAJOR_ANCHOR_KINDS)
        if resistance is not None:
            anchors.append(resistance.hi)  # band upper bound = conservative anchor
        if not anchors:
            return None
        candidate = min(anchors) + buffer
        if not (math.isfinite(candidate) and candidate > mark):
            return None
        if current_stop is not None and candidate >= current_stop:
            return None
        return candidate

    return None


def breakeven_stop(
    frame: ManageFrame, bars_held: int, config: PayoffConfig
) -> Optional[float]:
    """Entry-price stop once the position has survived enough bars and is in profit.

    Returns ``None`` (no move) before ``min_bars_before_breakeven`` bars, when the
    position is not yet in unrealized profit, or when the stop is already at/beyond
    breakeven. Negative ``bars_held`` is invalid.
    """
    if bars_held < 0:
        raise ValueError("bars_held must be non-negative")
    if bars_held < config.min_bars_before_breakeven:
        return None
    position = frame.position
    if position.open_quantity <= 0:
        return None  # nothing left to protect (parity with runner_trail_stop)
    entry = position.entry_price
    mark = frame.mark_price
    current_stop = position.current_stop
    if position.side is Side.LONG:
        if mark > entry and (current_stop is None or entry > current_stop):
            return entry
        return None
    if position.side is Side.SHORT:
        if mark < entry and (current_stop is None or entry < current_stop):
            return entry
        return None
    return None


def tp1_scaleout_fraction(conviction: Conviction, config: PayoffConfig) -> float:
    """Fraction taken at TP1. Higher conviction -> smaller scale-out (bigger runner);
    lower conviction -> larger scale-out (bank more). ``delta=0`` -> ``base``."""
    unit = _clamp_unit(conviction.delta)
    base = config.tp1_scaleout_base
    if unit >= 0:
        fraction = base + unit * (config.tp1_scaleout_min - base)
    else:
        fraction = base + (-unit) * (config.tp1_scaleout_max - base)
    return max(config.tp1_scaleout_min, min(config.tp1_scaleout_max, fraction))


__all__ = [
    "PayoffConfig",
    "breakeven_stop",
    "runner_trail_stop",
    "tp1_scaleout_fraction",
]
