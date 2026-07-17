"""Exact pattern-retest blueprint for C1 topping reversals."""

from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.pattern_retest import build_short_pattern_retest_candidate
from auto_trade.strategy.models import AnchorKind, Side


class ToppingReversalSwingBlueprint(ScenarioBlueprint):
    declared_trigger_keys = frozenset(
        {("c1_topping_neckline_retest", "new_closed_15m_rejects_neckline_after_break")}
    )
    declared_invalidation_rules = frozenset(
        {"closed_15m_above_topping_pattern_boundary"}
    )

    def __init__(self, *, invalidation_buffer_atr: float = 0.25) -> None:
        if not 0 < invalidation_buffer_atr <= 2:
            raise ValueError("pattern invalidation buffer must be in (0, 2]")
        super().__init__(
            blueprint_id="C1_TOPPING_REVERSAL_SWING_V1",
            version=1,
            owner_strategy_id="C1_topping_reversal_swing",
            supported_sides=frozenset({Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {AnchorKind.PATTERN_NECKLINE.value, "pattern_invalidity"}
                )
            ),
        )
        object.__setattr__(self, "invalidation_buffer_atr", invalidation_buffer_atr)

    def materialize(self, opinion, level_book, snapshot):
        return build_short_pattern_retest_candidate(
            blueprint=self,
            opinion=opinion,
            level_book=level_book,
            snapshot=snapshot,
            allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            allowed_pattern_types=frozenset(
                {"double_top", "head_shoulders", "rising_wedge"}
            ),
            trigger_event="c1_topping_neckline_retest",
            trigger_confirmation="new_closed_15m_rejects_neckline_after_break",
            invalidation_rule="closed_15m_above_topping_pattern_boundary",
            invalidation_buffer_atr=self.invalidation_buffer_atr,
            trigger_patience_seconds=4500,
            claim="a completed topping structure breaks support and rejects its first retest",
            expected_path="the broken neckline acts as resistance before rotation to the nearest eligible LevelBook structure",
        )


__all__ = ["ToppingReversalSwingBlueprint"]
