"""Exact pattern-retest blueprint for C2 direction-symmetric continuations."""

from dataclasses import replace

from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY, LadderConfig
from auto_trade.scenario.geometry_primitives.pattern_retest import build_pattern_retest_candidate
from auto_trade.scenario.geometry_primitives.structural_target import DEFAULT_STRUCTURAL_TARGET_POLICY
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import AnchorKind, Side


class BearContinuationSwingBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 진입은 깃발·삼각형의 **적합된 추세선** 이탈 리테스트다(pattern_primitives 의 counter_line).
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {
            ("c2_bear_cont_retest", "new_closed_15m_rejects_broken_support_after_break"),
            ("c2_bull_cont_retest", "new_closed_15m_holds_broken_resistance_after_break"),
            LADDER_ADD_TRIGGER_KEY,
        }
    )
    declared_invalidation_rules = frozenset(
        {
            "closed_15m_above_bear_continuation_boundary",
            "closed_15m_below_bull_continuation_boundary",
        }
    )
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6
    # The flag/triangle retest keeps its existing ladder while the continuation boundary holds.
    second_entry = "BOTH"

    def __init__(self, *, invalidation_buffer_atr: float = 0.25) -> None:
        if not 0 < invalidation_buffer_atr <= 2:
            raise ValueError("pattern invalidation buffer must be in (0, 2]")
        super().__init__(
            blueprint_id="C2_BEAR_CONTINUATION_SWING_V1",
            version=1,
            owner_strategy_id="C2_bear_continuation_swing",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {AnchorKind.PATTERN_NECKLINE.value, "pattern_invalidity"}
                )
            ),
        )
        object.__setattr__(self, "invalidation_buffer_atr", invalidation_buffer_atr)

    def materialize(
        self,
        opinion,
        level_book,
        snapshot,
        *,
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
    ):
        is_short = opinion.side is Side.SHORT
        return replace(build_pattern_retest_candidate(
            blueprint=self,
            opinion=opinion,
            level_book=level_book,
            snapshot=snapshot,
            allowed_regimes=frozenset({MarketRegime.TREND}),
            allowed_pattern_types=(
                frozenset({"bear_flag", "descending_triangle"})
                if is_short
                else frozenset({"bull_flag", "ascending_triangle"})
            ),
            trigger_event=("c2_bear_cont_retest" if is_short else "c2_bull_cont_retest"),
            trigger_confirmation=(
                "new_closed_15m_rejects_broken_support_after_break"
                if is_short
                else "new_closed_15m_holds_broken_resistance_after_break"
            ),
            invalidation_rule=(
                "closed_15m_above_bear_continuation_boundary"
                if is_short
                else "closed_15m_below_bull_continuation_boundary"
            ),
            invalidation_buffer_atr=self.invalidation_buffer_atr,
            trigger_patience_seconds=4500,
            claim=(
                "a completed bearish continuation structure breaks support and rejects its first retest"
                if is_short
                else "a completed bullish continuation structure breaks resistance and holds its first retest"
            ),
            expected_path=(
                "the broken flag or triangle support acts as resistance before continuation to the nearest eligible LevelBook structure"
                if is_short
                else "the broken flag or triangle resistance acts as support before continuation to the nearest eligible LevelBook structure"
            ),
            enable_ladder=True,
            ladder_config=LadderConfig(),
            target_policy=target_policy,
        ), second_entry=self.second_entry)


__all__ = ["BearContinuationSwingBlueprint"]
