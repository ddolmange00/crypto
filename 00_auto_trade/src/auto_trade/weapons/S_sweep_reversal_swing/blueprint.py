"""Range-edge liquidity sweep and reclaim blueprint."""

from __future__ import annotations

import math

from dataclasses import replace

from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_opinion_anchor
from auto_trade.scenario.geometry_primitives.single_leg import build_single_leg_candidate
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import Side


_TRIGGER_PATIENCE_SECONDS = 4500

#: 스윕 극단을 실어 오는 검출기 — 도면이 facts 를 읽는 유일한 키(문자열 이원화 금지).
_SWEEP_DETECTOR_ID = "range_edge_sweep"
_SWEEP_EXTREME_FACT = "sweep_extreme"


def _sweep_extreme(opinion):
    """이 의견을 만든 스윕 봉의 극단, 없으면 ``None``.

    ``None`` 은 정상 경로다(그 검출기가 사실을 싣지 않은 조립·구버전 픽스처) — 그때는 스톱이
    종전 그대로 레벨 밴드에서만 나온다. 값이 있으면 아래 ``min``/``max`` 가 **더 먼 쪽**을
    고르므로 이 변경은 스톱을 좁히는 방향으로는 절대 움직이지 않는다.
    """
    for item in opinion.detections:
        if item.detector_id != _SWEEP_DETECTOR_ID:
            continue
        value = item.facts.get(_SWEEP_EXTREME_FACT)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        value = float(value)
        if math.isfinite(value) and value > 0:
            # ``value == value`` 만으로는 ``+inf`` 가 통과한다(quant REFUTE F10). LONG 은
            # ``min`` 이라 무해하지만 SHORT 은 ``max`` 라 무한대 boundary 가 만들어지고,
            # ``InvalidationSpec`` 의 유한성 검사가 ``ValueError`` 로 터진다 — 그 예외는
            # 04 경계의 ``BlueprintCannotMaterialize`` 핸들러가 잡지 않는다.
            return value
    return None


#: ``anchor_contract`` 가 선언한 계보 — 목표 후보도 진입과 같은 kind 에서 고른다 (grok S1).
_LEVEL_KIND = LevelKind.SWING

#: 레짐 계약의 SSOT 는 SPEC 이다 — ``manifest.SPEC.allowed_regimes`` 와 detector 의
#: ``usable(regimes=...)`` 는 둘 다 {RANGE, TRANSITION} 인데 이 도면만 RANGE 단독이었다
#: (2026-09-05 무기 감사 accepted). 3표 중 2표가 TRANSITION 허용이고, 무엇보다 detector 가
#: TRANSITION 에서 의견을 **내는데** 도면이 그것을 전량 ``defer`` 로 버리는 구조라 그 레짐의
#: 후보는 전부 사표였다. 남는 한 표를 SPEC 쪽으로 정합화한다. (이 집합과 SPEC 의 일치는
#: ``tests/auto_trade/strategy/test_revived_swing_weapons.py`` 가 잠근다.)
_ALLOWED_REGIMES = frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})


class SweepReversalSwingBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). detectors.py 가 ``level_book.supports/resistances`` 의 SWING 레벨을 스윕·리클레임으로
    #: 판정하고(:61-72) 스톱이 그 레벨 밴드 폭에서 나온다(blueprint:81·:96).
    location_rule = LocationRule.AT_STRUCTURE
    declared_trigger_keys = frozenset(
        {("liquidity_sweep_reclaim", "close_reenters_range_after_sweep")}
    )
    declared_invalidation_rules = frozenset({"closed_bar_beyond_boundary"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MEAN_REVERSION
    runner_fraction = 0.35
    # Second-entry policy approved by the scenario owner (2026-09-14).
    second_entry = "NONE"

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
        if snapshot.market_conditions.primary_regime not in _ALLOWED_REGIMES:
            raise BlueprintCannotMaterialize(
                "sweep_reversal_regime_unsupported", defer=True
            )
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
                style=opinion.style,
            )
            # U12: 스톱은 레벨 밴드 **와** 스윕 극단 **둘 다**의 바깥이다. 종전엔 밴드만 봤는데
            # 이 무기의 무효화 선언은 처음부터 "closes beyond the sweep extreme"였다(detectors.py
            # ``invalidation_hint``) — 선언과 구현이 갈려 있었고, 근거리(얇은 밴드) 레벨이 후보가
            # 된 지금은 그 갈림이 스윕 안쪽에 스톱을 놓는 실제 결함이 된다. ``min`` 이라 기존
            # H1/H4 후보의 스톱은 **같거나 더 멀어질 뿐** 좁아지지 않는다.
            floor_anchor = entry.lo if entry else 0.0
            extreme = _sweep_extreme(opinion)
            if entry and extreme is not None:
                floor_anchor = min(floor_anchor, extreme)
            boundary = floor_anchor - max(2 * entry.uncertainty, 1e-12) if entry else 0.0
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
                style=opinion.style,
            )
            # U12: LONG 가지와 같은 규칙(대칭) — 위 주석 참조.
            ceiling_anchor = entry.hi if entry else 0.0
            extreme = _sweep_extreme(opinion)
            if entry and extreme is not None:
                ceiling_anchor = max(ceiling_anchor, extreme)
            boundary = ceiling_anchor + max(2 * entry.uncertainty, 1e-12) if entry else 0.0
            claim = "buy-side liquidity sweep rejects the range resistance edge"
            path = "failed breakout rotates through the range toward support"

        return replace(build_single_leg_candidate(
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
            eligibility=("data_healthy", "range_or_transition_regime", "sweep_observed"),
            max_holding_seconds=14400,
        ), second_entry=self.second_entry)


__all__ = ["SweepReversalSwingBlueprint"]
