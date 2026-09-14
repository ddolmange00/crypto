"""Closed-candle prefix builders for recursive-indicator strategy fixtures."""

from __future__ import annotations

from dataclasses import replace
from typing import Mapping

from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.strategies.spec import StrategySpec


def prepend_flat_history(
    bars: tuple[CandleBar, ...], minimum_bars: int
) -> tuple[CandleBar, ...]:
    """Prepend causal flat candles without changing the fixture's analysis suffix."""
    if len(bars) >= minimum_bars or not bars:
        return bars
    first = bars[0]
    duration = first.close_time - first.open_time
    missing = minimum_bars - len(bars)
    price = first.open
    prefix = tuple(
        replace(
            first,
            open_time=first.open_time - duration * (missing - index),
            close_time=first.close_time - duration * (missing - index),
            open=price,
            high=price,
            low=price,
            close=price,
        )
        for index in range(missing)
    )
    return prefix + bars


def warm_for_spec(
    candles: Mapping[Timeframe, tuple[CandleBar, ...]], spec: StrategySpec
) -> dict[Timeframe, tuple[CandleBar, ...]]:
    """Meet a spec's default candle contract while preserving each supplied suffix."""
    result = dict(candles)
    for requirement in spec.candle_requirements:
        bars = result.get(requirement.timeframe)
        if bars is not None:
            result[requirement.timeframe] = prepend_flat_history(
                bars, requirement.minimum_bars
            )
    return result


__all__ = ["prepend_flat_history", "warm_for_spec"]
