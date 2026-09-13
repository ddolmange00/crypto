"""S6 geometry for A6_breakdown_short_swing dead-cat breakdown entries.

The STRUCTURE detector owns the dead-cat breakdown leg (trigger close -> rejected
15m EMA20, the full break leg per the BM2/A5 IMPULSE_LEG convention — not the BM3
upper-half truncation) and the breakdown stop. That stop is the FARTHER of two
prices (2026-09-05 게이트 감사): the re-anchored ATR buffer (rejected 15m EMA20 +
1.50·ATR — the legacy trigger-close anchor translated onto the V3 retest-limit entry
reference line, so ATR > 0 keeps the stop above entry.high even for deep breakdowns)
and the structural coordinate that actually invalidates the thesis (the rejected
dead-cat extreme + 0.25·ATR). This blueprint places one retest-limit entry leg on the
break leg, invalidation at the hard boundary, and one target at the nearest LevelBook
support below the entry (the legacy fixed-R:R target is replaced by the LevelBook,
per the slice brief).

The PRIOR_STOP band therefore carries BOTH prices (the A5/RF3/RF4 shape): the far
edge is the hard boundary and the mid is the structural line, so the invalidation
noise buffer is the gap between them — i.e. 08 begins judging the thesis when price
reclaims the rejected bounce extreme, before the hard stop. The buffer is 0 exactly
when the structure IS the boundary (it sits beyond the ATR buffer), which is the
strongest case, so a zero buffer is admitted here rather than fail-closed as in A5.
Geometry is otherwise fail-closed (04 contract).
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
# closed 15m bar reclaiming the breakdown leg (evaluators.py). Scenarios persisted under
# the old ``mark_inside_*`` confirmation resolve to no evaluator and the 05 watcher defers
# them as ``trigger_unavailable`` (entry/watcher.py:224) rather than arming a chase entry,
# which is the intended outcome: they were built on the premises this slice replaced.
_SHORT_TRIGGER_KEY = (
    "a6_breakdown_retest_limit",
    "new_closed_15m_reclaims_breakdown_leg",
)
_LONG_TRIGGER_KEY = (
    "a6_breakout_retest_limit",
    "new_closed_15m_holds_breakout_leg",
)
# Backward-compatible module name used by historical tests and persisted tooling.
_TRIGGER_KEY = _SHORT_TRIGGER_KEY
_SHORT_INVALIDATION_RULE = "a6_closed_bar_recovers_breakdown_stop"
_LONG_INVALIDATION_RULE = "a6_closed_bar_loses_breakout_stop"
# Mirrors the detector gate: a 1h downtrend premise, so {TREND, TRANSITION} is
# allowed and RANGE/UNKNOWN stay fail-closed (slice-23 design pass).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# patience(재시도 창)와 보유 예산은 **시간**이 SSOT 다. 구 선언은 봉 수였고 소비 지점이
# ``_TF_SECONDS * N`` 으로 다시 시간으로 바꿨다 — 같은 양을 두 번 적으면서 단위만 잃는 형태였다.
# 값은 동일하다: 75분 = 구 5봉 @M15 (구 주석 '5 * 900s = 4500s' 를 선언으로 승격) · 2h = 구 8봉 @M15.
_RETEST_SECONDS = 75 * 60
_MAX_HOLDING_SECONDS = 2 * 60 * 60
_TF_SECONDS = 900  # M15 trigger cadence


class BreakdownShortSwingBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). "저항"이 15m EMA20 이다(detectors.py:290-302) — 레벨북 레벨이 아니라 이동평균이다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {_SHORT_TRIGGER_KEY, _LONG_TRIGGER_KEY, LADDER_ADD_TRIGGER_KEY}
    )
    declared_invalidation_rules = frozenset(
        {_SHORT_INVALIDATION_RULE, _LONG_INVALIDATION_RULE}
    )
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6
    # Second-entry policy approved by the scenario owner (2026-09-14).
    second_entry = "BOTH"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="A6_BREAKDOWN_SHORT_SWING_V1",
            version=1,
            owner_strategy_id="A6_breakdown_short_swing",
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
            raise BlueprintCannotMaterialize("a6_regime_unsupported", defer=True)
        if opinion.side not in (Side.LONG, Side.SHORT):
            raise BlueprintCannotMaterialize("a6_side_unsupported")
        is_short = opinion.side is Side.SHORT
        trigger_key = _SHORT_TRIGGER_KEY if is_short else _LONG_TRIGGER_KEY
        invalidation_rule = (
            _SHORT_INVALIDATION_RULE if is_short else _LONG_INVALIDATION_RULE
        )
        leg = require_micro_anchor(opinion, AnchorKind.IMPULSE_LEG)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (leg, stop)
        ):
            raise BlueprintCannotMaterialize("a6_micro_anchor_owner_mismatch")

        entry = PriceBand(leg.band.low, leg.band.high, leg.band.mid)
        # PRIOR_STOP band: far edge = hard boundary, mid = structural judgment line.
        boundary = stop.band.high if is_short else stop.band.low
        structural_line = stop.band.mid
        if is_short and boundary <= entry.high:
            raise BlueprintCannotMaterialize("a6_short_stop_invalid")
        if not is_short and (boundary >= entry.low or boundary <= 0):
            raise BlueprintCannotMaterialize("a6_long_stop_invalid")
        # Zero is legitimate (the structure IS the boundary) — not fail-closed, unlike A5,
        # whose stop cushion is a separate ATR pad that must exist.
        noise_buffer = abs(boundary - structural_line)

        target = self._select_target(
            entry,
            level_book,
            side=opinion.side,
            target_policy=target_policy,
            style=opinion.style,
        )
        if target is None:
            raise BlueprintCannotMaterialize("a6_no_valid_target")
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
                trigger_key[0],
                trigger_key[1],
                _RETEST_SECONDS,
                Timeframe.M15.value,
                leg.confirmed_at,
            ),
            allocation_frac=1.0,
            on_fail="cancel_scenario",
        )
        # 조건부 2차 진입 사다리 (2026-07-22, 대표님 "1차만 매수 쳐때리고 걍 청산하고 끝").
        # 이 전략은 자본 100% 를 leg1 에 배정하고 ADD 예비를 0 으로 두어, 시나리오가 아무리 오래
        # 살아도 2차를 살 돈이 없었다 — 라이브 진입 16건이 전부 1차만이었던 직접 원인이다.
        # 사다리 rung 기하(``add_rung_band``)는 이미 정상이었고(실측 gap>0 200/200) 호출되지 않고
        # 있었을 뿐이므로, A5/L1 이 이미 쓰는 그 primitive 를 그대로 호출한다.
        # 마틴게일이 아니다: rung 은 진입~무효화 갭 ANE 안에 있고(무효화 너머로는 절대 안 간다),
        # 2차 발화 시점에 셋업 유효성이 재판정된다(§8 leg2 게이트).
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
            single_leg_reason=(
                "single closed-bar dead-cat breakdown entry toward the nearest support"
                if is_short
                else "single closed-bar pullback breakout entry toward the nearest resistance"
            ),
            ladder_reason=(
                "closed-bar dead-cat breakdown entry with a conditional 2nd-entry ladder rung"
                if is_short
                else "closed-bar pullback breakout entry with a conditional 2nd-entry ladder rung"
            ),
        )
        claim = (
            (
                "a 1h downtrend rejects a 15m dead-cat bounce at the EMA20 and continues "
                "down toward the nearest structural support"
            )
            if is_short
            else (
                "a 1h uptrend rejects a 15m pullback at the EMA20 and continues "
                "up toward the nearest structural resistance"
            )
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
                observation_rule=invalidation_rule,
                noise_buffer=noise_buffer,
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", target_anchor_id, target_band, 1.0),),
                (
                    "structure_trail_while_downtrend_holds"
                    if is_short
                    else "structure_trail_while_uptrend_holds"
                ),
                _MAX_HOLDING_SECONDS,
            ),
            allocation=allocation,
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (leg.anchor_id, stop.anchor_id),
                disqualifiers=(
                    (
                        "downtrend_bias_flipped"
                        if is_short
                        else "uptrend_bias_flipped"
                    ),
                    (
                        "dead_cat_bounce_reclaimed_ema20"
                        if is_short
                        else "pullback_lost_ema20"
                    ),
                    "target_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(leg.anchor_id, stop.anchor_id, target_anchor_id),
                expected_path=(
                    "the dead-cat rejection holds and price extends to the nearest support"
                    if is_short
                    else "the pullback rejection holds and price extends to the nearest resistance"
                ),
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _select_target(entry, level_book, *, side, target_policy, style):
        """진입 너머 H1+ 구조 중 하한을 넘는 최근접 목표. 없으면 ``None``.

        TF 필터(2026-09-05): 레벨북에는 무기고가 당긴 전 타임프레임의 프로파일이 같은
        ``VPVR_HVN`` kind 로 섞여 있다(levels/book.py). A6 는 swing 무기이므로 TP 는 H1+ 구조여야
        한다 — 3m 노드를 스윙 목표로 무는 것은 도면의 논지와 어긋난다. "구조" 판정 SSOT =
        levels/query(``level_meets_min_timeframe``).
        """
        candidates = [
            level
            for level in (
                level_book.supports if side is Side.SHORT else level_book.resistances
            )
            if (level.hi < entry.low if side is Side.SHORT else level.lo > entry.high)
            and level_meets_min_timeframe(level, STRUCTURAL_MIN_TIMEFRAME)
        ]
        # 하한(손익분기 = 왕복 집행 비용을 정확히 갚는 방향별 수익률)을 넘는 가장 가까운 목표.
        # 하한 안쪽 후보는 맞아도 비용이 먹거나 06 이 거부한다 — 거부가 아니라 다음 구조로
        # 민다(SSOT=structural_target).
        level = nearest_target_clearing_cost(
            candidates,
            reference=(entry.low if side is Side.SHORT else entry.high),
            side=side,
            policy=target_policy,
            style=style,
        )
        if level is not None:
            return level.id, PriceBand(level.lo, level.hi, level.mid)
        return None


__all__ = ["BreakdownShortSwingBlueprint"]
