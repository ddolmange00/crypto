"""Exact S7 geometry for L4 native-M3 closed-band mean reversion."""

from __future__ import annotations

import hashlib
import json

from auto_trade.observe.models import MarketRegime
from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.scenario.models import EntryExecutionPreference
from auto_trade.scenario.models import AllocationPlan, InvalidationSpec, LegRole, LegSpec, PayoffPlan, PriceBand, ScenarioCandidate, TargetSpec, ThesisPlan, TriggerSpec
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import AnchorKind, Side

from .evaluators import MARK_WINDOW_TRIGGER_KEY


class Scalp3mMeanReversionBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 볼린저 엔벌로프 모서리가 진입을 받친다(detectors.py:76-90) — 레벨북을 읽지 않는다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {
            MARK_WINDOW_TRIGGER_KEY,
            (
                "scalp3m_outer_band_deeper_pocket",
                "new_closed_3m_outer_band_reclaim_after_source_trigger",
            ),
        }
    )
    declared_invalidation_rules = frozenset(
        {"closed_3m_breaks_rejection_extreme_with_prior_atr_buffer"}
    )
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MEAN_REVERSION
    runner_fraction = 0.35
    # A rejection-extreme break invalidates the 1800s mean-reversion plan.
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="L4_SCALP3M_MR_SCALP_V1",
            version=1,
            owner_strategy_id="L4_scalp3m_mr_scalp",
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

    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        if snapshot.market_conditions.primary_regime is not MarketRegime.RANGE:
            raise BlueprintCannotMaterialize("scalp3m_regime_unsupported", defer=True)
        envelope = require_micro_anchor(opinion, AnchorKind.BOLLINGER_ENVELOPE)
        body = require_micro_anchor(opinion, AnchorKind.REJECTION_BODY)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (envelope, body, stop)
        ):
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")

        leg1 = PriceBand(body.band.low, body.band.high, body.band.mid)
        mean_target = PriceBand(envelope.band.mid, envelope.band.mid, envelope.band.mid)
        if opinion.side is Side.LONG:
            extreme = stop.band.mid
            boundary = stop.band.low
            pocket_low = extreme + 0.25 * (envelope.band.low - extreme)
            pocket_high = envelope.band.low
            if not boundary < pocket_low < pocket_high <= leg1.low < leg1.high < mean_target.low:
                raise BlueprintCannotMaterialize("scalp3m_long_geometry_invalid")
            claim = "a native 3m lower-envelope rejection rotates back to the frozen range mean"
        else:
            extreme = stop.band.mid
            boundary = stop.band.high
            pocket_low = envelope.band.high
            pocket_high = extreme - 0.25 * (extreme - envelope.band.high)
            if not mean_target.high < leg1.low < leg1.high <= pocket_low < pocket_high < boundary:
                raise BlueprintCannotMaterialize("scalp3m_short_geometry_invalid")
            claim = "a native 3m upper-envelope rejection rotates back to the frozen range mean"
        pocket = PriceBand(pocket_low, pocket_high, (pocket_low + pocket_high) / 2.0)
        noise_buffer = abs(boundary - extreme)
        if noise_buffer <= 0:
            raise BlueprintCannotMaterialize("scalp3m_stop_buffer_invalid")

        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "envelope": envelope.anchor_id,
            "envelope_source": envelope.source,
            "body": body.anchor_id,
            "stop": stop.anchor_id,
            "leg2": (pocket.low, pocket.reference, pocket.high),
            "boundary": boundary,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        created_at = snapshot.captured_at
        # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22: "수명을 없애 ... 무효화되면
        # 없애"). expires_at=None = 시간 만료 없음 — 이 시나리오는 invalidation 경계를
        # 가격이 깰 때만 죽는다. 라이브 실측이 근거: scenario_expired 5444 vs
        # structural_invalidation 14 — 타이머가 실제 논제 검증을 388:1로 앞질러 죽였다.
        expires_at = None
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        legs = (
            LegSpec(
                leg_id="leg1",
                role=LegRole.LEG1,
                anchor_id=body.anchor_id,
                band=leg1,
                trigger=TriggerSpec(
                    *MARK_WINDOW_TRIGGER_KEY,
                    360,
                    "3m",
                    body.confirmed_at,
                ),
                allocation_frac=0.65,
                on_fail="cancel_all_legs",
                # S12: mark-inside-band 트리거 = "가격이 이 밴드로 와야 유효" — 논지가 밴드 안에서
                # 살아 있는 동안 유효하므로 지연이 곧 기회 소실이 아니다. 그래서 경로를 **총비용
                # 비교**에 맡긴다(ADAPTIVE). 실제 maker 선택은 05 resolver 가 그 tick 의 스프레드·
                # 임팩트·잔여 TTL·원장 실측 체결확률로 판정하고, 측정이 없으면 taker 다
                # (무조건 maker-first 아님).
                execution_preference=EntryExecutionPreference.ADAPTIVE,
            ),
            # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
            # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
            # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
            LegSpec(
                leg_id="leg2",
                role=LegRole.LEG2,
                anchor_id=envelope.anchor_id,
                band=pocket,
                trigger=TriggerSpec(
                    "scalp3m_outer_band_deeper_pocket",
                    "new_closed_3m_outer_band_reclaim_after_source_trigger",
                    360,
                    "3m",
                    body.confirmed_at,
                ),
                allocation_frac=0.25,
                on_fail="cancel_leg",
            ),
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
                observation_rule="closed_3m_breaks_rejection_extreme_with_prior_atr_buffer",
                noise_buffer=noise_buffer,
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", envelope.anchor_id, mean_target, 0.85),),
                "trail_remainder_only_while_range_envelope_remains_valid",
                1800,
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 0.65, LegRole.LEG2: 0.25},
                0.10,
                "confirmed body first, finite outer-envelope pocket second",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (envelope.anchor_id, body.anchor_id, stop.anchor_id),
                disqualifiers=(
                    "range_regime_ended",
                    "rejection_extreme_failed",
                    "mean_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "native_m3_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(body.anchor_id, envelope.anchor_id, stop.anchor_id),
                expected_path="outer-band rejection holds and price rotates to the frozen pre-trigger mean",
                invalidation_ref=stop.anchor_id,
            ),
        )


__all__ = ["Scalp3mMeanReversionBlueprint"]
