"""Exact pattern-retest blueprint for C1 topping reversals."""

from dataclasses import replace

from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.ladder import LADDER_ADD_TRIGGER_KEY, LadderConfig
from auto_trade.scenario.geometry_primitives.pattern_retest import build_pattern_retest_candidate
from auto_trade.scenario.geometry_primitives.structural_target import DEFAULT_STRUCTURAL_TARGET_POLICY
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import AnchorKind, Side


class ToppingReversalSwingBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 진입은 **패턴 넥라인** 리테스트다(pattern_retest.py:222-227) — 넥라인은 패턴 기하이지
    #: 레벨북 레벨이 아니다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {
            ("c1_topping_neckline_retest", "new_closed_15m_rejects_neckline_after_break"),
            ("c1_bottoming_neckline_retest", "new_closed_15m_holds_neckline_after_break"),
            LADDER_ADD_TRIGGER_KEY,
        }
    )
    declared_invalidation_rules = frozenset(
        {
            "closed_15m_above_topping_pattern_boundary",
            "closed_15m_below_bottoming_pattern_boundary",
        }
    )
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6
    # The neckline retest keeps its existing ladder until the closed-bar pattern boundary fails.
    second_entry = "BOTH"

    def __init__(self, *, invalidation_buffer_atr: float = 0.25) -> None:
        if not 0 < invalidation_buffer_atr <= 2:
            raise ValueError("pattern invalidation buffer must be in (0, 2]")
        super().__init__(
            blueprint_id="C1_TOPPING_REVERSAL_SWING_V1",
            version=1,
            owner_strategy_id="C1_topping_reversal_swing",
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
            allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            allowed_pattern_types=(
                frozenset({"double_top", "head_shoulders", "rising_wedge"})
                if is_short
                else frozenset(
                    {"double_bottom", "inverse_head_shoulders", "falling_wedge"}
                )
            ),
            trigger_event=(
                "c1_topping_neckline_retest"
                if is_short
                else "c1_bottoming_neckline_retest"
            ),
            trigger_confirmation=(
                "new_closed_15m_rejects_neckline_after_break"
                if is_short
                else "new_closed_15m_holds_neckline_after_break"
            ),
            invalidation_rule=(
                "closed_15m_above_topping_pattern_boundary"
                if is_short
                else "closed_15m_below_bottoming_pattern_boundary"
            ),
            invalidation_buffer_atr=self.invalidation_buffer_atr,
            trigger_patience_seconds=4500,
            claim=(
                "a completed topping structure breaks support and rejects its first retest"
                if is_short
                else "a completed bottoming structure breaks resistance and holds its first retest"
            ),
            expected_path=(
                "the broken neckline acts as resistance before rotation to the nearest eligible LevelBook structure"
                if is_short
                else "the broken neckline acts as support before rotation to the nearest eligible LevelBook structure"
            ),
            # 조건부 2차 진입 사다리 opt-in (2026-07-22, 대표님 "자본배분이랑 rung 기하 둘 다 고쳐").
            # C1 은 primitive 가 이미 지원하는 사다리를 **의도적으로 opt-out** 하고 있었고, 그 결과
            # 자본 100% 를 leg1 에 몰아 2차를 살 돈이 남지 않았다. C1 은 라이브 시나리오 119건 /
            # 진입 5건으로 최다 생산 전략이라 이 opt-out 이 "1차만 사고 끝"의 큰 축이었다.
            # rung 은 진입~무효화 갭 안에만 놓이고(무효화 너머 물타기 불가) 08 관리 레인이
            # 셋업 유효성을 재판정한 뒤에야 발화한다 — 마틴게일이 아니라 조건부 분할이다.
            enable_ladder=True,
            ladder_config=LadderConfig(),
            target_policy=target_policy,
        ), second_entry=self.second_entry)


__all__ = ["ToppingReversalSwingBlueprint"]
