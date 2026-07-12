from __future__ import annotations

from typing import Optional

from trade.strategy.entry_system.types import EntryDecision, EntryPlan


class EntryPlanBuilder:
    """Convert an approved entry decision into a data-only execution plan."""

    def build(self, decision: EntryDecision) -> Optional[EntryPlan]:
        if not decision.approved or decision.scenario is None:
            return None
        scenario = decision.scenario
        return EntryPlan(
            symbol=scenario.symbol,
            side=scenario.side,
            entry_price=scenario.trigger_price,
            stop_loss=scenario.stop_loss,
            take_profit_1=scenario.take_profit_1,
            take_profit_2=scenario.take_profit_2,
            risk_pct=decision.risk_pct,
            signal=scenario.source_signal,
            scenario=scenario,
        )
