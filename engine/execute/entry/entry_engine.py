from __future__ import annotations

from collections.abc import Sequence

from engine.execute.entry.types import EntryDecision, EntryScenario, MarketContext


class EntryEngine:
    """Pure entry approval engine for generated scenarios."""

    def __init__(
        self,
        *,
        min_score: float = 70.0,
        min_confidence: float = 0.65,
        max_news_risk: float = 0.85,
        require_trigger: bool = True,
    ) -> None:
        self._min_score = float(min_score)
        self._min_confidence = float(min_confidence)
        self._max_news_risk = float(max_news_risk)
        self._require_trigger = bool(require_trigger)

    @classmethod
    def for_executor_handoff(cls) -> "EntryEngine":
        """Keep source-engine candidates flowing to executor-owned entry gates."""
        return cls(
            min_score=0.0,
            min_confidence=0.0,
            max_news_risk=1.01,
            require_trigger=False,
        )

    def evaluate(
        self,
        context: MarketContext,
        scenarios: Sequence[EntryScenario],
    ) -> EntryDecision:
        if not scenarios:
            return EntryDecision(False, "no_scenario")
        first_block: EntryDecision | None = None
        for scenario in scenarios:
            block_reason = self._block_reason(context, scenario)
            if block_reason is None:
                return EntryDecision(
                    True,
                    "approved",
                    scenario=scenario,
                    risk_pct=self._risk_pct(scenario.score),
                )
            if first_block is None:
                first_block = EntryDecision(False, block_reason, scenario=scenario)
        return first_block or EntryDecision(False, "no_scenario")

    def _block_reason(self, context: MarketContext, scenario: EntryScenario) -> str | None:
        if scenario.score < self._min_score:
            return "score_below_min"
        if scenario.confidence < self._min_confidence:
            return "confidence_below_min"
        if context.news_risk > self._max_news_risk:
            return "news_risk_high"
        if self._require_trigger and not self._trigger_reached(context.price, scenario):
            return "trigger_not_reached"
        return None

    @staticmethod
    def _trigger_reached(current_price: float, scenario: EntryScenario) -> bool:
        side = scenario.side.lower()
        if side == "long":
            return current_price <= scenario.trigger_price
        if side == "short":
            return current_price >= scenario.trigger_price
        return False

    @staticmethod
    def _risk_pct(score: float) -> float:
        if score >= 90:
            return 0.01
        if score >= 80:
            return 0.0075
        return 0.005
