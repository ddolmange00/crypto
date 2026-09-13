"""S7 geometry for RF1 closed-bar band-fade mean reversion.

Both RF1 subtypes (Keltner/RSI re-entry and VWAP +/-2sigma reversal) feed the
same anchor triple, so this single blueprint owns the SL/TP coordinates: a single
entry leg at the trigger-body band, invalidation beyond the band-edge ATR buffer,
and one mean target at the envelope mid. Geometry is fail-closed (04 contract).
"""

from __future__ import annotations

import hashlib
import json

from auto_trade.observe.horizons import bars_in
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
    target_reward_fraction,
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


_TRIGGER_KEY = ("rf1_band_reentry_limit", "mark_inside_band_fade_entry")
_INVALIDATION_RULE = "closed_bar_breaks_band_fade_boundary"
# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 도면만 **두 TF**(M5·M15)를 받는다. 그래서 patience/보유 예산은 아래 소비 지점에서
# ``tf_seconds * N`` 으로 그 의견의 TF 에 맞춰 늘어난다 — 즉 이 둘은 "고정 시간"이 아니라
# "N 개 트리거 봉"이다. 그 N 을 **SPEC 이 요구하는 TF(M15)의 시간**으로 선언하고 봉 수는
# ``horizons.bars_in`` 으로 파생한다(값 불변: 45분/15m = 3봉, 2h/15m = 8봉). M5 의견이 오면
# 같은 3봉·8봉이 15분·40분으로 줄어드는 것이 종전 거동 그대로다.
_RETEST_SECONDS_M15 = 45 * 60        # 45분 — 구 3봉 @M15
_MAX_HOLDING_SECONDS_M15 = 2 * 60 * 60  # 2h — 구 8봉 @M15
_RETEST_BARS = bars_in(_RETEST_SECONDS_M15, Timeframe.M15)
_MAX_HOLDING_BARS = bars_in(_MAX_HOLDING_SECONDS_M15, Timeframe.M15)
_SUPPORTED_TIMEFRAMES = {Timeframe.M5.value, Timeframe.M15.value}


class BandFadeReversionBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 켈트너/VWAP±2σ 밴드 모서리가 진입을 받친다(detectors.py:296-308·:457-464) — 지표 밴드다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset({_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({_INVALIDATION_RULE})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MEAN_REVERSION
    runner_fraction = 0.35
    # Band-boundary invalidation ends the fade; holding is eight trigger bars.
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="RF1_BAND_FADE_SCALP_V1",
            version=1,
            owner_strategy_id="RF1_band_fade_scalp",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {
                        AnchorKind.BOLLINGER_ENVELOPE.value,
                        AnchorKind.REJECTION_BODY.value,
                        AnchorKind.PRIOR_STOP.value,
                    }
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
        if snapshot.market_conditions.primary_regime is not MarketRegime.RANGE:
            raise BlueprintCannotMaterialize("rf1_regime_unsupported", defer=True)
        envelope = require_micro_anchor(opinion, AnchorKind.BOLLINGER_ENVELOPE)
        body = require_micro_anchor(opinion, AnchorKind.REJECTION_BODY)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (envelope, body, stop)
        ):
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")

        timeframe = self._resolve_timeframe(opinion)
        tf_seconds = self._timeframe_seconds(timeframe)

        entry = PriceBand(body.band.low, body.band.high, body.band.mid)
        if opinion.side is Side.LONG:
            boundary = stop.band.low
            extreme = stop.band.mid
            if boundary >= entry.low:
                raise BlueprintCannotMaterialize("rf1_long_stop_invalid")
        else:
            boundary = stop.band.high
            extreme = stop.band.mid
            if boundary <= entry.high:
                raise BlueprintCannotMaterialize("rf1_short_stop_invalid")
        noise_buffer = abs(boundary - extreme)
        if noise_buffer <= 0:
            raise BlueprintCannotMaterialize("rf1_stop_buffer_invalid")

        # Target: range mean first, then the nearest structural level beyond the
        # entry (the RSI-50 re-entry often reclaims the mean, so the structural
        # fallback keeps the fade tradeable). Fail-closed when neither is valid.
        target = self._select_target(
            opinion.side,
            entry,
            envelope,
            level_book,
            target_policy=target_policy,
            style=opinion.style,
        )
        if target is None:
            raise BlueprintCannotMaterialize("rf1_no_valid_target")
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
            "envelope": envelope.anchor_id,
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
                    tf_seconds * _RETEST_BARS,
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
        claim = "a closed-bar band-edge rejection fades back into the range toward its mean or nearest structure"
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
                tf_seconds * _MAX_HOLDING_BARS,
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 1.0},
                0.0,
                "single closed-bar band-fade entry rotating to the range mean",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (envelope.anchor_id, body.anchor_id, stop.anchor_id),
                disqualifiers=(
                    "range_regime_ended",
                    "band_extreme_failed",
                    "mean_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(body.anchor_id, envelope.anchor_id, stop.anchor_id),
                expected_path="the band-edge rejection holds and price rotates to the range mean",
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _select_target(side, entry, envelope, level_book, *, target_policy, style):
        # TF 무필터는 의도다(2026-09-05): RF1 은 scalp 페이드라 3m~15m 노드가 정당한 목표다 — day/swing
        # 무기(A5/A6/BM3)에만 H1+ 구조 필터를 건다. 하한은 스타일별로 ``style`` 이 결정한다(자는 하나).
        if side is Side.LONG:
            mean = envelope.band.mid
            if (
                mean > entry.high
                and target_reward_fraction(
                    entry_price=entry.high,
                    target_near_edge=mean,
                    side=Side.LONG,
                )
                > target_policy.min_target_reward_fraction_for(Side.LONG, style)
            ):
                return envelope.anchor_id, PriceBand(mean, mean, mean)
            candidates = [level for level in level_book.resistances if level.lo > entry.high]
            # 손익분기 하한(왕복 집행 비용을 정확히 갚는 수익률)을 넘는 가장 가까운 목표. 하한 안쪽 후보는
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
        mean = envelope.band.mid
        if (
            mean < entry.low
            and target_reward_fraction(
                entry_price=entry.low,
                target_near_edge=mean,
                side=Side.SHORT,
            )
            > target_policy.min_target_reward_fraction_for(Side.SHORT, style)
        ):
            return envelope.anchor_id, PriceBand(mean, mean, mean)
        candidates = [level for level in level_book.supports if level.hi < entry.low]
        # 손익분기 하한(왕복 집행 비용을 정확히 갚는 수익률)을 넘는 가장 가까운 목표. 하한 안쪽 후보는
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

    @staticmethod
    def _resolve_timeframe(opinion) -> str:
        timeframes = {str(item.facts.get("timeframe")) for item in opinion.detections}
        if len(timeframes) != 1:
            raise BlueprintCannotMaterialize("rf1_timeframe_ambiguous", defer=True)
        timeframe = next(iter(timeframes))
        if timeframe not in _SUPPORTED_TIMEFRAMES:
            raise BlueprintCannotMaterialize("rf1_timeframe_unsupported")
        return timeframe

    @staticmethod
    def _timeframe_seconds(timeframe: str) -> int:
        return 300 if timeframe == Timeframe.M5.value else 900


__all__ = ["BandFadeReversionBlueprint"]
