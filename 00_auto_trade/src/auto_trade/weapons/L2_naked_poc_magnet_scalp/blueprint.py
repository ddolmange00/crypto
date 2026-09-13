"""Exact structural geometry for L2 untouched session-POC magnet setups."""

from __future__ import annotations

import hashlib
import json

from auto_trade.scenario.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.scenario.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.scenario.models import EntryExecutionPreference
from auto_trade.scenario.models import AllocationPlan, InvalidationSpec, LegRole, LegSpec, PayoffPlan, PriceBand, ScenarioCandidate, TargetSpec, ThesisPlan, TriggerSpec
from auto_trade.scenario.models import ThesisKind
from auto_trade.strategy.models import AnchorKind, Side


class NakedPocMagnetScalpBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 기하가 ``level_book.naked_pocs`` 파티션(detectors.py:130)이라 S/R 파티션에서 찾을 수 없다.
    #: 목표가 곧 그 POC 이므로 runway 검사는 자기 목표를 장애물로 세지 않는다(게이트가 목표
    #: 밴드를 제외한다).
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {("npoc_reversal_entry_window", "mark_remains_inside_closed_reversal_body")}
    )
    declared_invalidation_rules = frozenset({"closed_break_or_poc_pretouch"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.MEAN_REVERSION
    runner_fraction = 0.35
    # POC pretouch invalidates the magnet; the 3600s plan banks 90% at the POC.
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="L2_NAKED_POC_MAGNET_SCALP_V1",
            version=1,
            owner_strategy_id="L2_naked_poc_magnet_scalp",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {
                        AnchorKind.NAKED_POC.value,
                        AnchorKind.BAND.value,
                        AnchorKind.PRIOR_STOP.value,
                    }
                )
            ),
        )

    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        target = require_micro_anchor(opinion, AnchorKind.NAKED_POC)
        entry_anchor = require_micro_anchor(opinion, AnchorKind.BAND)
        invalidation_anchor = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (target, entry_anchor, invalidation_anchor)
        ):
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")
        entry = PriceBand(entry_anchor.band.low, entry_anchor.band.high, entry_anchor.band.mid)
        target_band = PriceBand(target.band.low, target.band.high, target.band.mid)
        boundary = invalidation_anchor.band.mid
        if opinion.side is Side.LONG:
            if entry.high >= target_band.low:
                raise BlueprintCannotMaterialize("npoc_long_entry_target_overlap")
            if boundary >= entry.low:
                raise BlueprintCannotMaterialize("npoc_long_invalidation_not_structural")
            claim = "a closed bullish rejection rotates toward an untouched higher UTC-session POC"
        else:
            if entry.low <= target_band.high:
                raise BlueprintCannotMaterialize("npoc_short_entry_target_overlap")
            if boundary <= entry.high:
                raise BlueprintCannotMaterialize("npoc_short_invalidation_not_structural")
            claim = "a closed bearish rejection rotates toward an untouched lower UTC-session POC"
        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "target": target.anchor_id,
            "target_source": target.source,
            "entry": entry_anchor.anchor_id,
            "invalidation": invalidation_anchor.anchor_id,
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
        return ScenarioCandidate(
            second_entry=self.second_entry,
            scenario_id=f"scenario-{digest[:20]}", input_digest=digest,
            strategy_id=opinion.strategy_id, blueprint_id=self.blueprint_id,
            blueprint_version=self.version, opinion_id=opinion.opinion_id,
            frame_id=opinion.frame_id, symbol=opinion.symbol, side=opinion.side,
            style=opinion.style, created_at=created_at, expires_at=expires_at,
            legs=(LegSpec(
                leg_id="leg1", role=LegRole.LEG1, anchor_id=entry_anchor.anchor_id,
                band=entry,
                trigger=TriggerSpec("npoc_reversal_entry_window", "mark_remains_inside_closed_reversal_body", 900, "15m"),
                allocation_frac=0.90, on_fail="cancel_leg",
                # S12: mark-inside-band 트리거 = "가격이 이 밴드로 와야 유효" — 논지가 밴드 안에서
                # 살아 있는 동안 유효하므로 지연이 곧 기회 소실이 아니다. 그래서 경로를 **총비용
                # 비교**에 맡긴다(ADAPTIVE). 실제 maker 선택은 05 resolver 가 그 tick 의 스프레드·
                # 임팩트·잔여 TTL·원장 실측 체결확률로 판정하고, 측정이 없으면 taker 다
                # (무조건 maker-first 아님).
                execution_preference=EntryExecutionPreference.ADAPTIVE,
            ),),
            invalidation=InvalidationSpec(
                anchor_id=invalidation_anchor.anchor_id, boundary=boundary,
                observation_rule="closed_break_or_poc_pretouch", noise_buffer=0.0,
            ),
            payoff=PayoffPlan((TargetSpec("tp1", target.anchor_id, target_band, 0.90),), "post_poc_structure_trail", 3600),
            allocation=AllocationPlan({LegRole.LEG1: 0.90}, 0.10, "single closed-reversal entry toward exact untouched POC"),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}", claim=claim,
                evidence_refs=evidence_refs + (target.anchor_id, entry_anchor.anchor_id),
                disqualifiers=("session_poc_touched", "reversal_structure_failed"),
                eligibility_conditions=("data_healthy", "npoc_untouched"),
                geometry_refs=(entry_anchor.anchor_id, target.anchor_id, invalidation_anchor.anchor_id),
                expected_path="closed reversal rotates through the prior value void into the untouched POC band",
                invalidation_ref=invalidation_anchor.anchor_id,
            ),
        )


__all__ = ["NakedPocMagnetScalpBlueprint"]
