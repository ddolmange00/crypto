from __future__ import annotations

from collections.abc import Sequence

from trade.strategy.entry_system.signal_registry import evaluate_signal_results
from trade.strategy.entry_system.types import EntryScenario, MarketContext, SignalFunction, SignalResult


class ScenarioGenerator:
    """Generate entry scenarios from signal-function opinions."""

    def __init__(self, signal_functions: Sequence[SignalFunction]) -> None:
        self._signal_functions = tuple(signal_functions)

    def generate(self, context: MarketContext) -> list[EntryScenario]:
        signals = evaluate_signal_results(context, self._signal_functions)
        scenarios = [self._scenario_from_signal(signal) for signal in signals]
        return sorted(scenarios, key=lambda scenario: scenario.score, reverse=True)

    def _scenario_from_signal(self, signal: SignalResult) -> EntryScenario:
        return EntryScenario(
            symbol=signal.symbol,
            side=signal.side,
            primary_signal=signal.name,
            score=signal.score,
            confidence=signal.confidence,
            trigger_price=signal.trigger_price,
            stop_loss=signal.stop_loss,
            take_profit_1=signal.take_profit_1,
            take_profit_2=signal.take_profit_2,
            source_signals=(signal.name,),
            source_signal=signal.source_signal,
            metadata={
                "reasons": signal.reasons,
                "signal_metadata": signal.metadata,
            },
        )
