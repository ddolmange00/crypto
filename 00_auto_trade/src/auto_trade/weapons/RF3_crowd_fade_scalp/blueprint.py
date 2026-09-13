"""S7 geometry for RF3 closed-bar crowd<->smart-money divergence fade.

The detector supplies the entry body and the legacy fade stop distance (1.30 x ATR
from the trigger close, floored by the trigger wick extreme + 0.10 x ATR when the
rejection wick reaches past the ATR stop — fade_sl_tp, setup_primitives.py:468,
482,491); this blueprint owns the coordinates: one entry leg at the trigger body,
invalidation at the detector-supplied stop boundary, and a single structural
target at the nearest LevelBook level in the fade direction. No level in the fade
direction means the fade has nowhere to travel — fail-closed (04 contract). The RF6
LSR-fade blueprint is the mirror template (same REJECTION_BODY + PRIOR_STOP anchor
pair, same structural-only target).

RR floor: this blueprint deliberately has no local one, and that is no longer an open
item (2026-09-05). A reward-to-risk invariant belongs to 06, not to a weapon: the
blueprint's own invalidation is NOT the stop 06 arms, so an RR checked here would be
measured against a distance the engine then replaces. The gate lives at
``risk/models.py::RiskLimits.min_reward_to_risk``, applied universally against the
stop 06 actually arms.
"""

from __future__ import annotations

import hashlib
import json

from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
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


_TRIGGER_KEY = ("rf3_crowd_fade_limit", "mark_inside_band_fade_entry")
_INVALIDATION_RULE = "closed_bar_breaks_crowd_fade_boundary"
# E-TC patience/holding: RF1/RF6 scalp dials inherited (3 retest bars, 8 holding).
# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# patience(재시도 창)와 보유 예산은 **시간**이 SSOT 다. 구 선언은 봉 수였고 소비 지점이
# ``_TIMEFRAME_SECONDS * N`` 으로 다시 시간으로 바꿨다 — 같은 양을 두 번 적으면서 단위만 잃는 형태였다.
# 값은 동일하다: 45분 = 구 3봉 @M15 · 2h = 구 8봉 @M15.
_RETEST_SECONDS = 45 * 60
_MAX_HOLDING_SECONDS = 2 * 60 * 60
_SUPPORTED_TIMEFRAMES = {Timeframe.M15.value}
_TIMEFRAME_SECONDS = 900
_ALLOWED_REGIMES = frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})


class CrowdFadeScalpBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 진입 근거가 군중/스마트머니 포지셔닝 z-극단이라 **좌표가 아니다**(detectors.py:250-255).
    #: 이 선언은 면제가 아니다: 2026-09-13 SOLUSDT 사고를 잡는 것은 runway 와 held-counter
    #: 검사이고, 그 둘은 location_rule 과 무관하게 전 무기에 걸린다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset({_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({_INVALIDATION_RULE})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MEAN_REVERSION
    runner_fraction = 0.35
    # Second-entry policy approved by the scenario owner (2026-09-14).
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="RF3_CROWD_FADE_SCALP_V1",
            version=1,
            owner_strategy_id="RF3_crowd_fade_scalp",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {AnchorKind.REJECTION_BODY.value, AnchorKind.PRIOR_STOP.value}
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
            raise BlueprintCannotMaterialize("rf3_regime_unsupported", defer=True)
        body = require_micro_anchor(opinion, AnchorKind.REJECTION_BODY)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id for anchor in (body, stop)
        ):
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")

        timeframe = self._resolve_timeframe(opinion)

        entry = PriceBand(body.band.low, body.band.high, body.band.mid)
        if opinion.side is Side.LONG:
            boundary = stop.band.low
            extreme = stop.band.mid
            if boundary >= entry.low:
                raise BlueprintCannotMaterialize("rf3_long_stop_invalid")
        else:
            boundary = stop.band.high
            extreme = stop.band.mid
            if boundary <= entry.high:
                raise BlueprintCannotMaterialize("rf3_short_stop_invalid")
        noise_buffer = abs(boundary - extreme)
        if noise_buffer <= 0:
            raise BlueprintCannotMaterialize("rf3_stop_buffer_invalid")

        target = _nearest_fade_level(
            opinion.side,
            entry,
            level_book,
            target_policy=target_policy,
            style=opinion.style,
        )
        if target is None:
            raise BlueprintCannotMaterialize("rf3_no_valid_target")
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
            "timeframe": timeframe,
            "body": body.anchor_id,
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
                anchor_id=body.anchor_id,
                band=entry,
                trigger=TriggerSpec(
                    _TRIGGER_KEY[0],
                    _TRIGGER_KEY[1],
                    _RETEST_SECONDS,
                    timeframe,
                    body.confirmed_at,
                ),
                allocation_frac=1.0,
                on_fail="cancel_all_legs",
                # S12: mark-inside-band 트리거 = "가격이 이 밴드로 와야 유효" — 논지가 밴드 안에서
                # 살아 있는 동안 유효하므로 지연이 곧 기회 소실이 아니다. 그래서 경로를 **총비용
                # 비교**에 맡긴다(ADAPTIVE). 실제 maker 선택은 05 resolver 가 그 tick 의 스프레드·
                # 임팩트·잔여 TTL·원장 실측 체결확률로 판정하고, 측정이 없으면 taker 다
                # (무조건 maker-first 아님).
                execution_preference=EntryExecutionPreference.ADAPTIVE,
            ),
        )
        claim = (
            "a crowd<->smart-money positioning divergence extreme unwinds against "
            "the trapped crowd toward the nearest structural level"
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
                "close_full_position_at_fade_target",
                _MAX_HOLDING_SECONDS,
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 1.0},
                0.0,
                "single closed-bar crowd-fade entry toward the nearest structure",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (body.anchor_id, stop.anchor_id),
                disqualifiers=(
                    "crowd_divergence_normalized",
                    "taker_flow_left_fade_side",
                    "trend_regime_started",
                    "fade_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(body.anchor_id, stop.anchor_id),
                expected_path="the trapped crowd unwinds and price rotates to the nearest structural level",
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _resolve_timeframe(opinion) -> str:
        timeframes = {str(item.facts.get("timeframe")) for item in opinion.detections}
        if len(timeframes) != 1:
            raise BlueprintCannotMaterialize("rf3_timeframe_ambiguous", defer=True)
        timeframe = next(iter(timeframes))
        if timeframe not in _SUPPORTED_TIMEFRAMES:
            raise BlueprintCannotMaterialize("rf3_timeframe_unsupported")
        return timeframe


def _nearest_fade_level(side, entry, level_book, *, target_policy, style):
    # TF 무필터는 의도다(2026-09-05): RF3 는 scalp 페이드라 3m~15m 노드가 정당한 목표다 — day/swing
    # 무기(A5/A6/BM3)에만 H1+ 구조 필터를 건다. 하한은 스타일별로 ``style`` 이 결정한다.
    if side is Side.LONG:
        candidates = [level for level in level_book.resistances if level.lo > entry.high]
        # 손익분기 하한(왕복 집행 비용을 정확히 갚는 방향별 수익률)을 넘는 가장 가까운 목표. 하한 안쪽 후보는
        # 정확히 맞아도 수수료가 먹는다 — 거부가 아니라 다음 구조로 민다(SSOT=structural_target).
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
    candidates = [level for level in level_book.supports if level.hi < entry.low]
    # 손익분기 하한(왕복 집행 비용을 정확히 갚는 방향별 수익률)을 넘는 가장 가까운 목표. 하한 안쪽 후보는
    # 정확히 맞아도 수수료가 먹는다 — 거부가 아니라 다음 구조로 민다(SSOT=structural_target).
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


__all__ = ["CrowdFadeScalpBlueprint"]
