"""Typed, fail-closed invalidation evaluator registry."""

from __future__ import annotations

from types import MappingProxyType
from typing import Callable, Mapping

from auto_trade.observe.models import SymbolSnapshot, Timeframe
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


def closed_boundary_invalidation_evaluator(
    scenario: ScenarioCandidate,
    leg: LegSpec,
    snapshot: SymbolSnapshot,
) -> bool:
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
    close = closed[-1].close
    if scenario.side is Side.LONG:
        return close < scenario.invalidation.boundary
    return close > scenario.invalidation.boundary


__all__ = [
    "InvalidationEvaluator",
    "InvalidationEvaluatorRegistry",
    "closed_boundary_invalidation_evaluator",
]
