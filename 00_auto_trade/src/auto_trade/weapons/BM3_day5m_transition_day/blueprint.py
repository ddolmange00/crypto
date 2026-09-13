"""S6 geometry for BM3_day5m_transition_day Supertrend-flip entries.

The STRUCTURE detector owns the flip break-leg (upper half of the flip leg up to
the trigger close) and the legacy day_5m Supertrend stop (min of the Supertrend
line and entry - 0.5*ATR). This blueprint places one entry leg on that break leg,
invalidation at that Supertrend-line stop, and one target at the nearest
structural level in the flip direction (the legacy fixed-R:R target is replaced by
the LevelBook, per the slice brief). The stop is a hard price with no separate ATR
cushion (the buffer is embedded in the SL candidate), so the invalidation noise
buffer is zero. Geometry is fail-closed (04 contract).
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
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.scenario.models import (
    EntryExecutionPreference,
    AllocationPlan,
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


_TRIGGER_KEY = ("bm3_supertrend_flip_limit", "mark_inside_supertrend_flip_leg")
_INVALIDATION_RULE = "bm3_closed_bar_breaks_supertrend_line"
# Mirrors the detector gate: the chop gate suppresses flat-EMA (RANGE-like) 1h, so
# {TREND, TRANSITION} is allowed and RANGE/UNKNOWN stay fail-closed
# (session_20260718 slice21 lead call).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# patience(재시도 창)와 보유 예산은 **시간**이 SSOT 다. 구 선언은 봉 수였고 소비 지점이
# ``_TF_SECONDS * N`` 으로 다시 시간으로 바꿨다 — 같은 양을 두 번 적으면서 단위만 잃는 형태였다.
# 값은 동일하다: 20분 = 구 4봉 @M5 · 1h = 구 12봉 @M5 (구 주석 'legacy hold 15m~1h' 를 선언으로 승격).
_RETEST_SECONDS = 20 * 60
_MAX_HOLDING_SECONDS = 60 * 60
_TF_SECONDS = 300  # M5 trigger cadence


class Day5mTransitionBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 슈퍼트렌드 플립 라인이 진입을 받친다(detectors.py:212-223) — 지표선은 책에 없다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset({_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({_INVALIDATION_RULE})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6
    # Supertrend-line invalidation and a single 3600s payoff plan: keep one entry.
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="BM3_DAY5M_TRANSITION_DAY_V1",
            version=1,
            owner_strategy_id="BM3_day5m_transition_day",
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
            raise BlueprintCannotMaterialize("bm3_regime_unsupported", defer=True)
        leg = require_micro_anchor(opinion, AnchorKind.IMPULSE_LEG)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (leg, stop)
        ):
            raise BlueprintCannotMaterialize("bm3_micro_anchor_owner_mismatch")

        entry = PriceBand(leg.band.low, leg.band.high, leg.band.mid)
        boundary = stop.band.mid  # degenerate PRIOR_STOP band carries the SL price
        if opinion.side is Side.LONG:
            if boundary >= entry.low:
                raise BlueprintCannotMaterialize("bm3_long_stop_invalid")
        else:
            if boundary <= entry.high:
                raise BlueprintCannotMaterialize("bm3_short_stop_invalid")

        target = self._select_target(
            opinion.side,
            entry,
            level_book,
            target_policy=target_policy,
            style=opinion.style,
        )
        if target is None:
            raise BlueprintCannotMaterialize("bm3_no_valid_target")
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
        legs = (
            LegSpec(
                leg_id="leg1",
                role=LegRole.LEG1,
                anchor_id=leg.anchor_id,
                band=entry,
                trigger=TriggerSpec(
                    _TRIGGER_KEY[0],
                    _TRIGGER_KEY[1],
                    _RETEST_SECONDS,
                    Timeframe.M5.value,
                    leg.confirmed_at,
                ),
                allocation_frac=1.0,
                on_fail="cancel_scenario",
                # S12: mark-inside-band 트리거 = "가격이 이 밴드로 와야 유효" — 논지가 밴드 안에서
                # 살아 있는 동안 유효하므로 지연이 곧 기회 소실이 아니다. 그래서 경로를 **총비용
                # 비교**에 맡긴다(ADAPTIVE). 실제 maker 선택은 05 resolver 가 그 tick 의 스프레드·
                # 임팩트·잔여 TTL·원장 실측 체결확률로 판정하고, 측정이 없으면 taker 다
                # (무조건 maker-first 아님).
                execution_preference=EntryExecutionPreference.ADAPTIVE,
            ),
        )
        claim = (
            "a 5m Supertrend flip aligns with the 1h trend and continues toward the "
            "nearest structural level"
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
                noise_buffer=0.0,
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", target_anchor_id, target_band, 1.0),),
                "structure_trail_while_supertrend_holds",
                _MAX_HOLDING_SECONDS,
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 1.0},
                0.0,
                "single closed-bar Supertrend-flip entry toward the nearest structure",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (leg.anchor_id, stop.anchor_id),
                disqualifiers=(
                    "supertrend_flip_reversed",
                    "flip_relative_volume_faded",
                    "target_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(leg.anchor_id, stop.anchor_id, target_anchor_id),
                expected_path="the Supertrend flip holds and price extends to the nearest structure",
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _select_target(side, entry, level_book, *, target_policy, style):
        """진입 너머 H1+ 구조 중 하한을 넘는 최근접 목표. 없으면 ``None``.

        TF 필터(2026-09-05): 레벨북에는 전 타임프레임 프로파일이 같은 ``VPVR_HVN`` kind 로 섞여
        있다(levels/book.py). BM3 는 day 무기이므로 5m 노드가 아니라 H1+ 구조를 목표로 삼는다.
        "구조" 판정 SSOT = levels/query(``level_meets_min_timeframe``).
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


__all__ = ["Day5mTransitionBlueprint"]
