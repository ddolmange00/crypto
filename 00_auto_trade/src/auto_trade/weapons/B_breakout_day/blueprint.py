"""Retest blueprint for B_breakout_day; no generic pullback fallback."""

from __future__ import annotations

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.single_leg import build_single_leg_candidate
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_opinion_anchor
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import Side


_TRIGGER_PATIENCE_SECONDS = 4500


#: ``anchor_contract`` 가 선언한 계보 — 목표 후보도 진입과 같은 kind 에서 고른다 (grok S1).
_LEVEL_KIND = LevelKind.SWING


class BreakoutDayBlueprint(ScenarioBlueprint):
    declared_trigger_keys = frozenset(
        {("breakout_retest", "close_accepts_beyond_broken_level")}
    )
    declared_invalidation_rules = frozenset({"closed_bar_beyond_boundary"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MOMENTUM
    runner_fraction = 0.5

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="B_BREAKOUT_DAY_V1",
            version=1,
            owner_strategy_id="B_breakout_day",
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
        if snapshot.market_conditions.primary_regime not in {
            MarketRegime.TREND,
            MarketRegime.TRANSITION,
        }:
            raise BlueprintCannotMaterialize("breakout_requires_trend_or_transition", defer=True)
        mark_field = snapshot.fields.get("mark")
        if mark_field is None or not isinstance(mark_field.value, (int, float)):
            raise BlueprintCannotMaterialize("mark_unavailable", defer=True)
        mark = float(mark_field.value)
        source_boundary = max(item.observed_at for item in opinion.detections)

        if opinion.side is Side.LONG:
            targets = [
                level
                for level in level_book.resistances
                if level.kind is _LEVEL_KIND and level.mid > mark
            ]
            # The broken level is BELOW the mark now, so the book files it under SUPPORT — which is
            # exactly what the claim below says ("former resistance as support"). Asking for the
            # RESISTANCE partition contradicted that claim and, because role is assigned by the mark,
            # could only return a level at or above it — which this very guard then rejected. Both
            # sides were unsatisfiable and the weapon materialised nothing live (2026-08-10).
            # "Former resistance, not an ordinary pullback support" is still enforced — by the opinion's
            # anchor id, which only the break detector emits.
            entry = require_opinion_anchor(opinion, level_book, LevelRole.SUPPORT)
            if entry.hi >= mark:
                raise BlueprintCannotMaterialize("opinion_anchor_not_broken")
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets, reference=mark, side=Side.LONG, policy=target_policy
            )
            boundary = entry.lo - max(entry.uncertainty, 1e-12) if entry else 0.0
            claim = "accepted breakout retests former resistance as support"
            path = "retest holds then price expands toward next overhead structure"
        else:
            targets = [
                level
                for level in level_book.supports
                if level.kind is _LEVEL_KIND and level.mid < mark
            ]
            # Mirror of the LONG side: a broken-down level sits ABOVE the mark, so the book files it
            # under RESISTANCE — which is what "former support as resistance" means.
            entry = require_opinion_anchor(opinion, level_book, LevelRole.RESISTANCE)
            if entry.lo <= mark:
                raise BlueprintCannotMaterialize("opinion_anchor_not_broken")
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets, reference=mark, side=Side.SHORT, policy=target_policy
            )
            boundary = entry.hi + max(entry.uncertainty, 1e-12) if entry else 0.0
            claim = "accepted breakdown retests former support as resistance"
            path = "retest rejects then price expands toward next underlying structure"

        return build_single_leg_candidate(
            blueprint=self,
            opinion=opinion,
            snapshot=snapshot,
            entry=entry,
            invalidation_anchor=entry,
            target=target,
            boundary=boundary,
            trigger_event="breakout_retest",
            confirmation="close_accepts_beyond_broken_level",
            trigger_max_wait_seconds=_TRIGGER_PATIENCE_SECONDS,
            trigger_timeframe=Timeframe.M15.value,
            trigger_not_before=source_boundary,
            claim=claim,
            expected_path=path,
            eligibility=("data_healthy", "breakout_regime"),
            max_holding_seconds=7200,
        )


__all__ = ["BreakoutDayBlueprint"]
