"""Projected retest geometry for the L3 trendline bounce strategy."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.setup.blueprint import AnchorContract, BlueprintCannotMaterialize, LocationRule, ScenarioBlueprint
from auto_trade.setup.geometry_primitives.ladder import (
    LADDER_ADD_TRIGGER_KEY,
    LadderConfig,
    ladder_add_trigger,
    ladder_legs_and_allocation,
)
from auto_trade.setup.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.setup.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    nearest_target_clearing_cost,
)
from auto_trade.setup.models import (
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
from auto_trade.setup.models import ThesisKind
from auto_trade.strategies.models import AnchorKind, Side
from auto_trade.strategies.trend_resume.L3_trendline_bounce_day.detectors import TrendlineGeometry


class TrendlineBounceDayBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 진입을 받치는 것은 **적합된 추세선**(사선)이다(detectors.py:325-336). 이 무기는 터치 수를
    #: 세는 유일한 무기이지만(``minimum_touches`` 3) 그 선은 수평선이 아니라 책에 실리지 않는다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {
            ("trendline_retest_hold", "closed_bar_rejects_projected_trendline_band"),
            LADDER_ADD_TRIGGER_KEY,
        }
    )
    declared_invalidation_rules = frozenset(
        {"closed_bar_beyond_projected_trendline_buffer"}
    )
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6
    # Second-entry policy approved by the scenario owner (2026-09-14).
    second_entry = "BOTH"

    def __init__(
        self,
        *,
        invalidation_buffer_atr: float = 0.25,
        entry_trigger_wait_seconds: int = 900,
        ladder_add_wait_seconds: int = 900,
    ) -> None:
        if not 0 < invalidation_buffer_atr <= 2:
            raise ValueError("trendline invalidation buffer must be in (0, 2]")
        # 트리거 대기(1봉=900s)는 백테스트 변주축이 만져야 하는 다이얼이다 — 종전엔 materialize
        # 본문에 900 이 박혀 있어 SPEC 밖이었다(N9/N10). 값은 manifest SPEC.parameters 가
        # 소유하고 여기로 주입된다. WEAPON_FORMAT §3: 관측 기회 = wait / step.
        for seconds in (entry_trigger_wait_seconds, ladder_add_wait_seconds):
            if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds <= 0:
                raise ValueError("trendline trigger wait seconds must be a positive integer")
        super().__init__(
            blueprint_id="L3_TRENDLINE_BOUNCE_DAY_V1",
            version=1,
            owner_strategy_id="L3_trendline_bounce_day",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(all_of=frozenset({AnchorKind.TRENDLINE.value})),
        )
        object.__setattr__(self, "invalidation_buffer_atr", invalidation_buffer_atr)
        object.__setattr__(self, "entry_trigger_wait_seconds", entry_trigger_wait_seconds)
        object.__setattr__(self, "ladder_add_wait_seconds", ladder_add_wait_seconds)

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
            raise BlueprintCannotMaterialize("trendline_bounce_regime_unsupported", defer=True)
        anchor = require_micro_anchor(opinion, AnchorKind.TRENDLINE)
        geometry = anchor.geometry_payload
        if not isinstance(geometry, TrendlineGeometry):
            raise BlueprintCannotMaterialize("trendline_geometry_missing")
        if anchor.owner_strategy_id != self.owner_strategy_id:
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")
        if geometry.timeframe is not Timeframe.M15:
            raise BlueprintCannotMaterialize("trendline_trigger_timeframe_unsupported")
        source_bars = snapshot.candles.get(geometry.timeframe, ())
        if not source_bars:
            raise BlueprintCannotMaterialize("trendline_source_bar_missing", defer=True)
        # not_before must stay detection-relative, not materialization-snapshot-
        # relative: a deferred materialization advances source_bars[-1] while
        # detection_expiry stays anchored to the detection watermark, collapsing
        # the retest window to zero (quant S2, slice 9). The detection watermark
        # is max(detection.observed_at) — symmetric with the B/S derivation.
        detection_watermark = max(item.observed_at for item in opinion.detections)
        target_close_time = detection_watermark + timedelta(minutes=15)

        next_index = geometry.projected_bar_index + 1
        projected = geometry.value_at(next_index)
        tolerance = geometry.tolerance_price
        entry = PriceBand(projected - tolerance, projected + tolerance, projected)
        buffer = geometry.atr_at_confirmation * self.invalidation_buffer_atr
        if opinion.side is Side.LONG:
            targets = tuple(level for level in level_book.resistances if level.lo > entry.high)
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets, reference=entry.high, side=Side.LONG, policy=target_policy,
                style=opinion.style,
            )
            boundary = projected - buffer
            claim = "an established rising trendline holds on a projected retest"
            path = "the confirmed bounce retests dynamic support before rotating to resistance"
        else:
            targets = tuple(level for level in level_book.supports if level.hi < entry.low)
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets, reference=entry.low, side=Side.SHORT, policy=target_policy,
                style=opinion.style,
            )
            boundary = projected + buffer
            claim = "an established falling trendline rejects a projected retest"
            path = "the confirmed rejection retests dynamic resistance before rotating to support"
        if target is None:
            raise BlueprintCannotMaterialize("trendline_target_missing", defer=True)
        if opinion.side is Side.LONG and boundary >= entry.low:
            raise BlueprintCannotMaterialize("trendline_long_buffer_too_small")
        if opinion.side is Side.SHORT and boundary <= entry.high:
            raise BlueprintCannotMaterialize("trendline_short_buffer_too_small")

        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "anchor": anchor.anchor_id,
            "next_index": next_index,
            "projected": projected,
            "target": target.id,
            "buffer_atr": self.invalidation_buffer_atr,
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
        # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
        # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
        # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
        leg1 = LegSpec(
            leg_id="leg1",
            role=LegRole.LEG1,
            anchor_id=anchor.anchor_id,
            band=entry,
            trigger=TriggerSpec(
                "trendline_retest_hold",
                "closed_bar_rejects_projected_trendline_band",
                self.entry_trigger_wait_seconds,
                geometry.timeframe.value,
                target_close_time,
            ),
            allocation_frac=0.90,
            on_fail="cancel_leg",
        )
        # Grade-differentiated conditional 2nd-entry rung = a deeper retest between the projected
        # trendline entry and the trendline-buffer invalidation boundary (fires only under the 08
        # dynamic composite); a degenerate gap falls back to the single leg.
        legs, allocation = ladder_legs_and_allocation(
            leg1=leg1,
            side=opinion.side,
            invalidation_boundary=boundary,
            opinion=opinion,
            config=LadderConfig(),
            add_trigger=ladder_add_trigger(
                timeframe=geometry.timeframe.value,
                max_wait_seconds=self.ladder_add_wait_seconds,
                not_before=target_close_time,
            ),
            add_anchor_id=anchor.anchor_id,
            fallback_reserve_frac=0.10,
            single_leg_reason="single projected trendline retest entry",
            ladder_reason="projected trendline retest with a conditional 2nd-entry ladder rung",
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
                anchor_id=anchor.anchor_id,
                boundary=boundary,
                observation_rule="closed_bar_beyond_projected_trendline_buffer",
                noise_buffer=buffer,
            ),
            payoff=PayoffPlan(
                (
                    TargetSpec(
                        target_id="tp1",
                        anchor_id=target.id,
                        band=PriceBand(target.lo, target.hi, target.mid),
                        exit_frac=0.60,
                    ),
                ),
                "projected_trendline_then_structure_trail",
                14400,
            ),
            allocation=allocation,
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=claim,
                evidence_refs=evidence_refs + (anchor.anchor_id,),
                disqualifiers=("closed_bar_loses_projected_trendline",),
                eligibility_conditions=(
                    "data_healthy",
                    "trendline_anchor_fresh",
                    "retest_pending",
                ),
                geometry_refs=(anchor.anchor_id, target.id),
                expected_path=path,
                invalidation_ref=anchor.anchor_id,
            ),
        )


__all__ = ["TrendlineBounceDayBlueprint"]
