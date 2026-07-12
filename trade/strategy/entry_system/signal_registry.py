from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from trade.strategy.entry_system.adapters import signal_engine_to_function
from trade.strategy.entry_system.types import MarketContext, SignalFunction, SignalResult


def build_signal_functions(engines: Iterable[Any]) -> tuple[SignalFunction, ...]:
    """Convert existing signal engine instances into entry facade functions."""
    return tuple(signal_engine_to_function(engine) for engine in engines)


def evaluate_signal_results(
    context: MarketContext,
    signal_functions: Sequence[SignalFunction],
) -> list[SignalResult]:
    results: list[SignalResult] = []
    for fn in signal_functions:
        result = fn(context)
        if result is not None:
            results.append(result)
    return results


def evaluate_trade_signals(
    context: MarketContext,
    signal_functions: Sequence[SignalFunction],
) -> list[Any]:
    """Evaluate facade functions and return source TradeSignal objects for legacy consumers."""
    signals: list[Any] = []
    for result in evaluate_signal_results(context, signal_functions):
        if result.source_signal is not None:
            signals.append(result.source_signal)
    return signals
