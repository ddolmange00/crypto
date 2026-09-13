"""S6 geometry for A5_htf_day_pullback closed-bar continuation entries.

The STRUCTURE detector owns the break-leg entry (broken prior extreme -> trigger
close) and the pullback-swing stop (legacy day_15m_signal.py SL =
swing_low/high -/+ 0.5·ATR, :150-161); this blueprint places one entry leg on that
break leg, invalidation at the prior-swing ATR boundary, and one target at the
nearest structural level in the trend direction (the legacy fixed-R:R target is
replaced by the LevelBook, per the slice brief). Geometry is fail-closed (04
contract).
"""

from __future__ import annotations

import hashlib
import json

from auto_trade.levels.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    level_meets_min_timeframe,
)
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.scenario.blueprint import (
    AnchorContract,
    BlueprintCannotMaterialize,
    LocationRule,
    ScenarioBlueprint,
)
from auto_trade.scenario.geometry_primitives.ladder import (
    LADDER_ADD_TRIGGER_KEY,
    LadderConfig,
    ladder_add_trigger,
    ladder_legs_and_allocation,
)
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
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
from auto_trade.strategy.models import AnchorKind, Side


# WPN-1: the confirmation half of the key names the actual evaluator semantics — a new
# closed 15m bar reclaiming the break leg (evaluators.py). Scenarios persisted under the
# old ``mark_inside_*`` confirmation resolve to no evaluator and the 05 watcher defers
# them as ``trigger_unavailable`` (entry/watcher.py:224) rather than arming a chase entry,
# which is the intended outcome: they were built on the premises this slice replaced.
_TRIGGER_KEY = ("a5_pullback_breakout_limit", "new_closed_15m_reclaims_pullback_breakout_leg")
_INVALIDATION_RULE = "a5_closed_bar_breaks_pullback_swing"
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# patience(재시도 창)와 보유 예산은 **시간**이 SSOT 다. 구 선언은 봉 수였고 소비 지점이
# ``_TF_SECONDS * N`` 으로 다시 시간으로 바꿨다 — 같은 양을 두 번 적으면서 단위만 잃는 형태였다.
# 값은 동일하다: 1h = 구 4봉 @M15 · 2h = 구 8봉 @M15.
_RETEST_SECONDS = 60 * 60
_MAX_HOLDING_SECONDS = 2 * 60 * 60
_TF_SECONDS = 900  # M15 trigger cadence


class HtfDayPullbackBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 진입을 받치는 것은 15m EMA20 되돌림이다(detectors.py:166·:175) — 레벨북은 TP 후보에만 쓴다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset({_TRIGGER_KEY, LADDER_ADD_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({_INVALIDATION_RULE})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6
    # Second-entry policy approved by the scenario owner (2026-09-14).
    second_entry = "BOTH"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="A5_HTF_DAY_PULLBACK_V1",
            version=1,
            owner_strategy_id="A5_htf_day_pullback",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {AnchorKind.IMPULSE_LEG.value, AnchorKind.PRIOR_STOP.value}
                )
            ),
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
            raise BlueprintCannotMaterialize("a5_regime_unsupported", defer=True)
        leg = require_micro_anchor(opinion, AnchorKind.IMPULSE_LEG)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (leg, stop)
        ):
            raise BlueprintCannotMaterialize("a5_micro_anchor_owner_mismatch")

        entry = PriceBand(leg.band.low, leg.band.high, leg.band.mid)
        if opinion.side is Side.LONG:
            boundary = stop.band.low
            extreme = stop.band.mid
            if boundary >= entry.low:
                raise BlueprintCannotMaterialize("a5_long_stop_invalid")
        else:
            boundary = stop.band.high
            extreme = stop.band.mid
            if boundary <= entry.high:
                raise BlueprintCannotMaterialize("a5_short_stop_invalid")
        noise_buffer = abs(boundary - extreme)
        if noise_buffer <= 0:
            raise BlueprintCannotMaterialize("a5_stop_buffer_invalid")

        target = self._select_target(
            opinion.side,
            entry,
            level_book,
            target_policy=target_policy,
            style=opinion.style,
        )
        if target is None:
            raise BlueprintCannotMaterialize("a5_no_valid_target")
        target_anchor_id, target_band = target

        created_at = snapshot.captured_at
        # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22: "수명을 없애 ... 무효화되면
        # 없애"). expires_at=None = 시간 만료 없음 — 이 시나리오는 invalidation 경계를
        # 가격이 깰 때만 죽는다. 라이브 실측이 근거: scenario_expired 5444 vs
        # structural_invalidation 14 — 타이머가 실제 논제 검증을 388:1로 앞질러 죽였다.
        expires_at = None

        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "leg": leg.anchor_id,
            "stop": stop.anchor_id,
            "target": target_anchor_id,
            "boundary": boundary,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
        # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
        # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
        leg1 = LegSpec(
            leg_id="leg1",
            role=LegRole.LEG1,
            anchor_id=leg.anchor_id,
            band=entry,
            trigger=TriggerSpec(
                _TRIGGER_KEY[0],
                _TRIGGER_KEY[1],
                _RETEST_SECONDS,
                Timeframe.M15.value,
                leg.confirmed_at,
            ),
            allocation_frac=1.0,
            on_fail="cancel_scenario",
        )
        # Grade-differentiated conditional 2nd-entry rung on the pullback between the break-leg entry
        # and the prior-swing invalidation boundary (fires only under the 08 dynamic composite);
        # a degenerate gap falls back to the original single leg (byte-identical).
        legs, allocation = ladder_legs_and_allocation(
            leg1=leg1,
            side=opinion.side,
            invalidation_boundary=boundary,
            opinion=opinion,
            config=LadderConfig(),
            add_trigger=ladder_add_trigger(
                timeframe=Timeframe.M15.value,
                max_wait_seconds=_RETEST_SECONDS,
                not_before=leg.confirmed_at,
            ),
            add_anchor_id=stop.anchor_id,
            fallback_reserve_frac=0.0,
            single_leg_reason="single closed-bar pullback-break entry toward the nearest structure",
            ladder_reason="closed-bar pullback-break entry with a conditional 2nd-entry ladder rung",
        )
        claim = (
            "a HTF-aligned 15m pullback breaks the prior bar's extreme and "
            "continues toward the nearest structural level"
        )
        return ScenarioCandidate(
            second_entry=self.second_entry,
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
            invalidation=InvalidationSpec(
                anchor_id=stop.anchor_id,
                boundary=boundary,
                observation_rule=_INVALIDATION_RULE,
                noise_buffer=noise_buffer,
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", target_anchor_id, target_band, 1.0),),
                "structure_trail_while_htf_bias_holds",
                _MAX_HOLDING_SECONDS,
            ),
            allocation=allocation,
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (leg.anchor_id, stop.anchor_id),
                disqualifiers=(
                    "htf_trend_bias_flipped",
                    "pullback_swing_failed",
                    "target_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(leg.anchor_id, stop.anchor_id, target_anchor_id),
                expected_path="the pullback break holds and price extends to the nearest structure",
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _select_target(side, entry, level_book, *, target_policy, style):
        """진입 너머 H1+ 구조 중 하한을 넘는 최근접 목표. 없으면 ``None``.

        TF 필터(2026-09-05): 레벨북은 무기고가 당긴 **전** 타임프레임의 프로파일을 담으므로 3m/5m
        VPVR 노드가 4h 노드와 같은 ``VPVR_HVN`` kind 로 같은 파티션에 앉는다(levels/book.py).
        A5 는 day 무기다 — 15m 트리거로 최대 8봉(2시간)을 노리는 도면의 TP 가 3m 노드일 수는 없다.
        "구조" 판정은 levels/query 가 SSOT 다(``level_meets_min_timeframe``).
        """
        if side is Side.LONG:
            candidates = [
                level
                for level in level_book.resistances
                if level.lo > entry.high
                and level_meets_min_timeframe(level, STRUCTURAL_MIN_TIMEFRAME)
            ]
            # 하한(손익분기 = 왕복 집행 비용을 정확히 갚는 방향별 수익률)을 넘는 가장 가까운 목표.
            # 하한 안쪽 후보는 맞아도 비용이 먹거나 06 이 거부한다 — 거부가 아니라 다음 구조로
            # 민다(SSOT=structural_target).
            level = nearest_target_clearing_cost(
                candidates,
                reference=entry.high,
                side=Side.LONG,
                policy=target_policy,
                style=style,
            )
            if level is not None:
                return level.id, PriceBand(level.lo, level.hi, level.mid)
            return None
        candidates = [
            level
            for level in level_book.supports
            if level.hi < entry.low
            and level_meets_min_timeframe(level, STRUCTURAL_MIN_TIMEFRAME)
        ]
        # 하한(손익분기 = 왕복 집행 비용을 정확히 갚는 방향별 수익률)을 넘는 가장 가까운 목표.
        # 하한 안쪽 후보는 맞아도 비용이 먹거나 06 이 거부한다 — 거부가 아니라 다음 구조로
        # 민다(SSOT=structural_target).
        level = nearest_target_clearing_cost(
            candidates,
            reference=entry.low,
            side=Side.SHORT,
            policy=target_policy,
            style=style,
        )
        if level is not None:
            return level.id, PriceBand(level.lo, level.hi, level.mid)
        return None


__all__ = ["HtfDayPullbackBlueprint"]
