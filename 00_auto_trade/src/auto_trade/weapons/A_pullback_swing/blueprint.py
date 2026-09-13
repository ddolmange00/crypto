"""Structural trend-pullback blueprint for A_pullback_swing."""

from __future__ import annotations

import hashlib
import json

from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.ladder import (
    LADDER_ADD_TRIGGER_KEY,
    LadderConfig,
    ladder_add_trigger,
    ladder_legs_and_allocation,
)
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_opinion_anchor
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.scenario.models import (
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import Side


#: LEG1 트리거 인내시간 = 확인 타임프레임의 **5 배**(F8, 2026-07-26 퀀트 렌즈).
#:
#: 초판은 900초였는데 확인 캐덴스는 1h 종가다 — 900초 창 안에 1h 종가가 들어올 확률은 900/3600 =
#: **25%** 이고, 들어와도 최대 한 개다. 즉 진입 트리거의 3/4 가 "확인할 봉이 아직 없다"로 조용히
#: 만료됐다(가격이 실제로 앵커를 되찾았는지와 무관하게).
#:
#: 5 배는 새 값이 아니라 형제 무기의 관계식을 그대로 가져온 것이다: B/S 는 15m 확인에 4500초
#: (= 15m × 5)를 준다(``B_breakout_day``/``S_sweep_reversal_swing`` ``_TRIGGER_PATIENCE_SECONDS``).
#: 같은 관계를 1h 에 적용하면 3600 × 5 = 18000. 인내시간을 늘리는 것이 위험을 늘리지 않는 이유:
#: 무효화는 시계가 아니라 가격이 소유하고(``expires_at=None``, 아래), 트리거는 "앵커 터치 후 종가
#: 되찾음"이라 조건이 성립하지 않으면 아무 일도 일어나지 않는다.
_TRIGGER_PATIENCE_SECONDS = 3600 * 5

#: ``anchor_contract`` 가 선언한 계보 — 진입/무효화/목표 기하를 모두 이 kind 에서 고른다
#: (grok S1, 2026-07-26: 계약이 "책에 SWING 존재"만 검사해 VPVR 기하가 새어 들어갈 수 있었다).
_LEVEL_KIND = LevelKind.SWING


class PullbackSwingBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). detectors.py 가 ``level_book.supports/resistances`` 의 SWING 레벨을 방향에 맞춰 순회하며
    #: 터치·리클레임을 판정하고(:73·:89), 도면의 스톱도 그 레벨 밴드 모서리에서 나온다(:107).
    location_rule = LocationRule.AT_STRUCTURE
    declared_trigger_keys = frozenset(
        {("touch_anchor", "close_reclaims_anchor"), LADDER_ADD_TRIGGER_KEY}
    )
    declared_invalidation_rules = frozenset({"closed_bar_beyond_boundary"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="A_PULLBACK_SWING_V1",
            version=1,
            owner_strategy_id="A_pullback_swing",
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
        if snapshot.market_conditions.primary_regime is not MarketRegime.TREND:
            raise BlueprintCannotMaterialize("pullback_requires_trend", defer=True)
        mark_observed = snapshot.fields.get("mark")
        if mark_observed is None or not isinstance(mark_observed.value, (int, float)):
            raise BlueprintCannotMaterialize("mark_unavailable", defer=True)
        mark = float(mark_observed.value)
        source_boundary = max(item.observed_at for item in opinion.detections)

        # U12: 무효화 앵커(= "직전 저점")도 근거리 파티션을 본다. 검출기가 근거리 수평선에서
        # 진입을 잡았는데 도면이 그 아래 구조를 S/R 파티션에서만 찾으면, 더 깊은 다중-터치
        # 바닥이 바로 아래 있어도 ``deeper`` 가 비어 스톱이 **진입 밴드 자신**으로 접힌다 —
        # 얇은 근거리 밴드에서 그것은 사실상 스톱 없음이다(§3-J 잠재 결합, 착수 시점 제거).
        near_supports = tuple(
            level for level in level_book.near_levels if level.role is LevelRole.SUPPORT
        )
        near_resistances = tuple(
            level for level in level_book.near_levels if level.role is LevelRole.RESISTANCE
        )
        if opinion.side is Side.LONG:
            entry = require_opinion_anchor(opinion, level_book, LevelRole.SUPPORT)
            deeper = [
                level
                for level in level_book.supports + near_supports
                if level.kind is _LEVEL_KIND and entry and level.hi < entry.lo
            ]
            invalidation_anchor = max(deeper, key=lambda level: level.mid) if deeper else entry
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
            boundary = (
                invalidation_anchor.lo - max(invalidation_anchor.uncertainty, 1e-12)
                if invalidation_anchor
                else 0.0
            )
            claim = "trend pullback holds structural support and resumes higher"
            expected_path = "support reclaim then continuation to overhead resistance"
        else:
            entry = require_opinion_anchor(opinion, level_book, LevelRole.RESISTANCE)
            deeper = [
                level
                for level in level_book.resistances + near_resistances
                if level.kind is _LEVEL_KIND and entry and level.lo > entry.hi
            ]
            invalidation_anchor = min(deeper, key=lambda level: level.mid) if deeper else entry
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
            boundary = (
                invalidation_anchor.hi + max(invalidation_anchor.uncertainty, 1e-12)
                if invalidation_anchor
                else 0.0
            )
            claim = "trend pullback rejects structural resistance and resumes lower"
            expected_path = "resistance rejection then continuation to underlying support"

        if entry is None or invalidation_anchor is None or target is None:
            raise BlueprintCannotMaterialize("pullback_geometry_incomplete", defer=True)
        if boundary <= 0:
            raise BlueprintCannotMaterialize("invalidation_boundary_invalid")

        digest_payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "frame": opinion.frame_id,
            "entry": entry.id,
            "invalidation": invalidation_anchor.id,
            "target": target.id,
        }
        digest = hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        created_at = snapshot.captured_at
        # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22: "수명을 없애 ... 무효화되면
        # 없애"). expires_at=None = 시간 만료 없음 — 이 시나리오는 invalidation 경계를
        # 가격이 깰 때만 죽는다. 라이브 실측이 근거: scenario_expired 5444 vs
        # structural_invalidation 14 — 타이머가 실제 논제 검증을 388:1로 앞질러 죽였다.
        expires_at = None

        # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
        # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
        # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
        leg = LegSpec(
            leg_id="leg1",
            role=LegRole.LEG1,
            anchor_id=entry.id,
            band=PriceBand(entry.lo, entry.hi, entry.mid),
            trigger=TriggerSpec(
                "touch_anchor",
                "close_reclaims_anchor",
                _TRIGGER_PATIENCE_SECONDS,
                "1h",
                not_before=source_boundary,
            ),
            allocation_frac=0.90,
            on_fail="cancel_leg",
        )
        invalidation = InvalidationSpec(
            anchor_id=invalidation_anchor.id,
            boundary=boundary,
            observation_rule="closed_bar_beyond_boundary",
            noise_buffer=invalidation_anchor.uncertainty,
        )
        target_spec = TargetSpec(
            target_id="tp1",
            anchor_id=target.id,
            band=PriceBand(target.lo, target.hi, target.mid),
            exit_frac=0.60,
        )
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        thesis = ThesisPlan(
            thesis_id=f"thesis-{digest[:16]}",
            claim=claim,
            evidence_refs=evidence_refs + (entry.id,),
            disqualifiers=("closed_bar_invalidates_structure",),
            eligibility_conditions=("data_healthy", "trend_regime"),
            geometry_refs=(entry.id, invalidation_anchor.id, target.id),
            expected_path=expected_path,
            invalidation_ref=invalidation_anchor.id,
        )
        # Plan a grade-differentiated conditional 2nd-entry (ADD) rung on the structure-anchored
        # pullback between the entry and the invalidation boundary; a degenerate gap falls back to the
        # original single leg (byte-identical). The rung only FIRES under the 08 dynamic composite.
        legs, allocation = ladder_legs_and_allocation(
            leg1=leg,
            side=opinion.side,
            invalidation_boundary=boundary,
            opinion=opinion,
            config=LadderConfig(),
            add_trigger=ladder_add_trigger(
                timeframe=leg.trigger.timeframe,
                max_wait_seconds=leg.trigger.max_wait_seconds,
                not_before=leg.trigger.not_before,
            ),
            add_anchor_id=invalidation_anchor.id,
            fallback_reserve_frac=0.10,
            single_leg_reason="single structural pullback entry",
            ladder_reason="structural pullback entry with a conditional 2nd-entry ladder rung",
        )
        return ScenarioCandidate(
            scenario_id=f"scenario-{digest[:20]}",
            input_digest=digest,
            strategy_id=opinion.strategy_id,
            blueprint_id=self.blueprint_id,
            blueprint_version=self.version,
            opinion_id=opinion.opinion_id,
            frame_id=opinion.frame_id,
            symbol=opinion.symbol,
            side=opinion.side,
            style=opinion.style,
            created_at=created_at,
            expires_at=expires_at,
            legs=legs,
            invalidation=invalidation,
            payoff=PayoffPlan((target_spec,), "structure_trail", 14400),
            allocation=allocation,
            thesis_plan=thesis,
        )


__all__ = ["PullbackSwingBlueprint"]
