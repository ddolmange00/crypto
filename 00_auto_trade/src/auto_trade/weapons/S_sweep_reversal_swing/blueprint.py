"""Range-edge liquidity sweep and reclaim blueprint."""

from __future__ import annotations

from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_opinion_anchor
from auto_trade.scenario.geometry_primitives.single_leg import build_single_leg_candidate
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import Side


_TRIGGER_PATIENCE_SECONDS = 4500


#: ``anchor_contract`` 가 선언한 계보 — 목표 후보도 진입과 같은 kind 에서 고른다 (grok S1).
_LEVEL_KIND = LevelKind.SWING


class SweepReversalSwingBlueprint(ScenarioBlueprint):
    declared_trigger_keys = frozenset(
        {("liquidity_sweep_reclaim", "close_reenters_range_after_sweep")}
    )
    declared_invalidation_rules = frozenset({"closed_bar_beyond_boundary"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MEAN_REVERSION
    runner_fraction = 0.35

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
            version=1,
            owner_strategy_id="S_sweep_reversal_swing",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(all_of=frozenset({"swing"})),
        )

    def materialize(
        self,
        opinion,
        level_book,
        snapshot,
        *,
        target_policy=DEFAULT_STRUCTURAL_TARGET_POLICY,
    ):
        if snapshot.market_conditions.primary_regime is not MarketRegime.RANGE:
            raise BlueprintCannotMaterialize("sweep_reversal_requires_range", defer=True)
        mark_field = snapshot.fields.get("mark")
        if mark_field is None or not isinstance(mark_field.value, (int, float)):
            raise BlueprintCannotMaterialize("mark_unavailable", defer=True)
        mark = float(mark_field.value)
        source_boundary = max(item.observed_at for item in opinion.detections)

        if opinion.side is Side.LONG:
            entry = require_opinion_anchor(opinion, level_book, LevelRole.SUPPORT)
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                [
                    lv
                    for lv in level_book.resistances
                    if lv.kind is _LEVEL_KIND and lv.lo > mark
                ],
                reference=mark, side=Side.LONG, policy=target_policy,
            )
            boundary = entry.lo - max(2 * entry.uncertainty, 1e-12) if entry else 0.0
            claim = "sell-side liquidity sweep reclaims the range support edge"
            path = "failed breakdown rotates through the range toward resistance"
        else:
            entry = require_opinion_anchor(opinion, level_book, LevelRole.RESISTANCE)
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                [
                    lv
                    for lv in level_book.supports
                    if lv.kind is _LEVEL_KIND and lv.hi < mark
                ],
                reference=mark, side=Side.SHORT, policy=target_policy,
            )
            boundary = entry.hi + max(2 * entry.uncertainty, 1e-12) if entry else 0.0
            claim = "buy-side liquidity sweep rejects the range resistance edge"
            path = "failed breakout rotates through the range toward support"

        return build_single_leg_candidate(
            blueprint=self,
            opinion=opinion,
            snapshot=snapshot,
            entry=entry,
            invalidation_anchor=entry,
            target=target,
            boundary=boundary,
            trigger_event="liquidity_sweep_reclaim",
            confirmation="close_reenters_range_after_sweep",
            trigger_max_wait_seconds=_TRIGGER_PATIENCE_SECONDS,
            trigger_timeframe=Timeframe.M15.value,
            trigger_not_before=source_boundary,
            claim=claim,
            expected_path=path,
            eligibility=("data_healthy", "range_regime", "sweep_observed"),
            max_holding_seconds=14400,
        )


__all__ = ["SweepReversalSwingBlueprint"]
