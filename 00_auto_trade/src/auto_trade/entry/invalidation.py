"""Typed, fail-closed invalidation evaluator registry."""

from __future__ import annotations

from types import MappingProxyType
from typing import Callable, Mapping, Optional

from auto_trade.observe.indicators import wilder_atr
from auto_trade.observe.models import CandleBar, SymbolSnapshot, Timeframe
from auto_trade.scenario.models import LegSpec, ScenarioCandidate
from auto_trade.strategy.models import Side


InvalidationEvaluator = Callable[[ScenarioCandidate, LegSpec, SymbolSnapshot], bool]


class InvalidationEvaluatorRegistry:
    def __init__(self, evaluators: Mapping[str, InvalidationEvaluator]) -> None:
        copied = {}
        for key, evaluator in evaluators.items():
            if not isinstance(key, str) or not key.strip() or key != key.strip():
                raise ValueError("invalidation evaluator key must be normalized")
            if not callable(evaluator):
                raise ValueError("invalidation evaluator must be callable")
            if key in copied:
                raise ValueError("duplicate invalidation evaluator key")
            copied[key] = evaluator
        if not copied:
            raise ValueError("invalidation evaluator registry must be non-empty")
        self._evaluators = MappingProxyType(copied)

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self._evaluators)

    def evaluate(
        self,
        scenario: ScenarioCandidate,
        leg: LegSpec,
        snapshot: SymbolSnapshot,
    ) -> bool:
        rule = scenario.invalidation.observation_rule
        try:
            evaluator = self._evaluators[rule]
        except KeyError:
            raise KeyError(f"unknown invalidation evaluator: {rule}") from None
        result = evaluator(scenario, leg, snapshot)
        if not isinstance(result, bool):
            raise TypeError("invalidation evaluator must return bool")
        return result


def _closed_invalidation_series(
    leg: LegSpec, snapshot: SymbolSnapshot
) -> tuple[CandleBar, ...]:
    """Closed candles of the invalidation TF up to the coherent watermark (shared extraction).

    Raises ``ValueError`` when the TF is unsupported or no closed bar is available — the same
    fail-safe contract the boundary evaluator has always had (caller falls back to the mark).
    """
    try:
        timeframe = Timeframe(leg.trigger.timeframe)
    except ValueError:
        raise ValueError("unsupported invalidation timeframe") from None
    closed = tuple(
        candle
        for candle in snapshot.candles.get(timeframe, ())
        if candle.close_time <= snapshot.coherent_watermark
    )
    if not closed:
        raise ValueError("closed invalidation bar unavailable")
    return closed


def closed_boundary_invalidation_evaluator(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> bool:
    close = _closed_invalidation_series(leg, snapshot)[-1].close
    if scenario.side is Side.LONG:
        return close < scenario.invalidation.boundary
    return close > scenario.invalidation.boundary


def closed_boundary_invalidation_decisive(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
    *,
    atr_mult: float,
    atr_period: int = 14,
) -> Optional[bool]:
    """Is a CLOSED-bar boundary breach DECISIVE — beyond the boundary by >= ``atr_mult`` * ATR?

    S1 chop-shakeout fix (2026-07-24). The 2026-07-23 fix already requires a CLOSED bar (not an
    intra-bar wick) to breach the invalidation boundary, but a *marginal* close 0.01% beyond the
    line in a chop / end-of-trend TRANSITION is still noise, not thesis death — live exit_reviews
    showed 3/3 recent premature-stops were ``structural_invalidation -> full_exit`` that then
    reverted ~+0.6R. This adds a volatility-adaptive noise band on top of the closed-bar check:

      * ``True``  — the last closed bar breached the boundary by at least ``atr_mult`` * ATR: a
        real structural break — the classifier fires STRUCTURAL_INVALIDATION (unchanged behaviour).
      * ``False`` — the bar closed beyond the boundary but only MARGINALLY (inside the ATR noise
        band): chop/false-break — HOLD and let the resting protective stop (unchanged, still on the
        intra-bar mark) back-stop it. If the break is real it either closes decisively next bar or
        the stop catches it, so no unprotected hold is introduced.
      * ``None``  — decisiveness cannot be judged (no closed bar, no breach, or ATR unavailable on a
        zero-volatility / too-short window). The caller MUST fail safe by keeping the pre-existing
        behaviour (fire on any closed breach); this never weakens protection when noise is unknown.

    ATR reuses the single :func:`wilder_atr` SSOT over the invalidation TF's closed candles, so the
    band is volatility-adaptive (not a fixed price constant) and replay-deterministic.
    """
    try:
        series = _closed_invalidation_series(leg, snapshot)
    except ValueError:
        return None
    boundary = scenario.invalidation.boundary
    close = series[-1].close
    breach = (boundary - close) if scenario.side is Side.LONG else (close - boundary)
    if breach <= 0.0:
        return None  # the closed bar did not breach the boundary — decisiveness is N/A
    atr = wilder_atr(series, atr_period)
    if atr is None or atr <= 0.0:
        return None  # no usable noise scale — fail safe (caller keeps existing behaviour)
    return breach >= atr_mult * atr


__all__ = [
    "InvalidationEvaluator",
    "InvalidationEvaluatorRegistry",
    "closed_boundary_invalidation_evaluator",
    "closed_boundary_invalidation_decisive",
]
