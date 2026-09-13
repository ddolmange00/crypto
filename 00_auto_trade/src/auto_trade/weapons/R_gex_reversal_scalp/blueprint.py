"""04 geometry for R_gex_reversal_scalp — entry on the turn, target ON the expiry pin.

The detector supplies three coordinates and this blueprint places them:

  * ``REJECTION_BODY`` -> the entry leg. The trigger is a NEW closed 15m bar that leaves the body
    on the pin side (``new_closed_reclaim_evaluator``, the A5/A6/C1/C2 confirmation), not the mark
    merely sitting inside the band: the body IS the bar that just turned, so a mark-inside
    confirmation reduces to an immediate chase.
  * ``GEX`` -> the single target band. This weapon is the rare case where the target is NOT chosen
    from the level book: the thesis names its own destination (the max-pain strike), and picking
    "the nearest structure" instead would target a coordinate the thesis says nothing about.
  * ``PRIOR_STOP`` -> the invalidation boundary (swing extreme beyond the displacement + ATR
    buffer). Its band ``mid`` carries the entry reference so the noise buffer is the cushion
    between the entry and the boundary, exactly as in the RF3/RF4/RF6 fade blueprints.

COST FLOOR. Because the target is not level-sourced, the "push it to the next structure" remedy
(``nearest_target_clearing_cost``) does not exist here: there IS no next pin. So the check is the
plain economic predicate — if the worst-case fill leaves less than
the break-even reward floor to the near edge of the pin band, the pin is inside the cost floor
and the scenario DEFERS (a market condition that the next bar can change, never a REJECT). The
threshold and the worst-fill convention are taken from the same SSOT the universal gate uses
(``scenario/geometry.py`` re-checks every candidate with the identical rule), so this is a
fail-fast with a diagnosable code — not a second source of truth.

THE OPTION CLOCK IS ENFORCED, NOT DOCUMENTED. The premise ends at settlement — the max-pain pin the
thesis is built on stops existing there, whatever price is doing. That is an EXTERNAL EVENT, not the
position's own age, so it is declared through ``resolve_external_deadline`` and lands on
``ExitPolicy.external_deadline_at``; the manage lane uses it as the TIME_BUDGET deadline VERBATIM
(absolute instant, no grace, independent of the fill time). Without that declaration the churn fix
(2026-07-22) would suppress every clock exit for this signal-driven scenario and the "holding budget
= option clock" claim would be pure decoration — which is exactly what the 3-channel review found.
``max_holding_seconds`` is kept as the SECOND defence and is derived from the same instant with a
ZERO tail, so the two clocks cannot disagree.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone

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
    target_reward_fraction,
)
from auto_trade.scenario.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisKind,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategy.models import AnchorKind, Side

from . import (
    POST_EXPIRY_HOLDING_SECONDS,
    RETEST_BARS,
    TIMEFRAME_SECONDS,
)


_TRIGGER_KEY = ("r_gex_pin_fade_limit", "new_closed_15m_leaves_reversal_body_toward_pin")
_INVALIDATION_RULE = "r_gex_closed_bar_runs_past_swing_from_pin"
_SUPPORTED_TIMEFRAMES = {Timeframe.M15.value}
_ALLOWED_REGIMES = frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION})
#: The detection fact carrying the settlement instant (produced by this weapon's own detector).
_EXPIRY_FACT = "gex_pin_expiry"


class GexReversalScalpBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 레벨북을 아예 읽지 않는다(``del level_book``) — 기하는 옵션 GEX 최대고통 핀이다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset({_TRIGGER_KEY})
    declared_invalidation_rules = frozenset({_INVALIDATION_RULE})
    # S6: signal-driven exit — a fade's signal dies as it reaches fair value (here: the pin).
    thesis_kind = ThesisKind.MEAN_REVERSION
    # A pin is a destination, not a trend: little is left to run once price is back at it, so the
    # runner is the smallest in the fade family (RF3/L2 keep 0.35 toward open structure).
    runner_fraction = 0.3
    # A swing break away from the pin or the external expiry ends the pin thesis.
    second_entry = "NONE"

    def __init__(self) -> None:
        super().__init__(
            blueprint_id="R_GEX_REVERSAL_SCALP_V1",
            version=1,
            owner_strategy_id="R_gex_reversal_scalp",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(
                all_of=frozenset(
                    {
                        AnchorKind.GEX.value,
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
        del level_book  # the target is the pin, not a level-book coordinate (see module docstring)
        if snapshot.market_conditions.primary_regime not in _ALLOWED_REGIMES:
            raise BlueprintCannotMaterialize("r_gex_regime_unsupported", defer=True)
        policy = target_policy or DEFAULT_STRUCTURAL_TARGET_POLICY
        pin = require_micro_anchor(opinion, AnchorKind.GEX)
        body = require_micro_anchor(opinion, AnchorKind.REJECTION_BODY)
        stop = require_micro_anchor(opinion, AnchorKind.PRIOR_STOP)
        if any(
            anchor.owner_strategy_id != self.owner_strategy_id
            for anchor in (pin, body, stop)
        ):
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")

        timeframe = self._resolve_timeframe(opinion)
        entry = PriceBand(body.band.low, body.band.high, body.band.mid)
        target_band = PriceBand(pin.band.low, pin.band.high, pin.band.mid)
        extreme = stop.band.mid  # the entry reference the detector anchored the cushion on
        if opinion.side is Side.LONG:
            boundary = stop.band.low
            if boundary >= entry.low:
                raise BlueprintCannotMaterialize("r_gex_long_stop_invalid")
            if target_band.low <= entry.high:
                raise BlueprintCannotMaterialize("r_gex_long_pin_not_above_entry")
            worst_entry, target_near_edge = entry.high, target_band.low
        else:
            boundary = stop.band.high
            if boundary <= entry.high:
                raise BlueprintCannotMaterialize("r_gex_short_stop_invalid")
            if target_band.high >= entry.low:
                raise BlueprintCannotMaterialize("r_gex_short_pin_not_below_entry")
            worst_entry, target_near_edge = entry.low, target_band.high
        noise_buffer = abs(boundary - extreme)
        if noise_buffer <= 0:
            raise BlueprintCannotMaterialize("r_gex_stop_buffer_invalid")

        reward = target_reward_fraction(
            entry_price=worst_entry,
            target_near_edge=target_near_edge,
            side=opinion.side,
        )
        # 자는 하나(2026-09-05): 핀 목표도 스타일별 하한(수수료 바닥 ∨ 무장스톱×RR)으로 잰다 — 06 과 동일 자.
        if reward <= policy.min_target_reward_fraction_for(opinion.side, opinion.style):
            # 시장 조건이지 프로그래밍 오류가 아니다 — 다음 봉이면 달라진다(DEFER).
            raise BlueprintCannotMaterialize("pin_inside_cost_floor", defer=True)

        created_at = snapshot.captured_at
        # 셋업은 시계가 아니라 가격이 죽인다 (대표님 2026-07-22): expires_at=None. 이 시나리오는
        # invalidation 경계를 가격이 깰 때만 죽는다.
        expires_at = None
        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "timeframe": timeframe,
            "pin": pin.anchor_id,
            "body": body.anchor_id,
            "stop": stop.anchor_id,
            "boundary": boundary,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        legs = (
            # S12 집행 성격: closed-bar 확정(reclaim/돌파)이 트리거다 — 확정 순간 시장은 이미 밴드
            # 밖이고 논지는 그 순간부터 소멸하므로 대기가 곧 기회 소실이다. 그래서 총비용 비교에
            # 넘기지 않고 ``AGGRESSIVE_REQUIRED``(기본값) 을 유지한다 = resolver 첫 분기에서 taker.
            LegSpec(
                leg_id="leg1",
                role=LegRole.LEG1,
                anchor_id=body.anchor_id,
                band=entry,
                trigger=TriggerSpec(
                    _TRIGGER_KEY[0],
                    _TRIGGER_KEY[1],
                    TIMEFRAME_SECONDS * RETEST_BARS,
                    timeframe,
                    body.confirmed_at,
                ),
                allocation_frac=1.0,
                on_fail="cancel_all_legs",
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
                observation_rule=_INVALIDATION_RULE,
                noise_buffer=noise_buffer,
            ),
            payoff=PayoffPlan(
                (TargetSpec("tp1", pin.anchor_id, target_band, 1.0),),
                "close_full_position_at_expiry_pin",
                self._max_holding_seconds(opinion),
            ),
            allocation=AllocationPlan(
                {LegRole.LEG1: 1.0},
                0.0,
                "single closed-bar fade back toward the nearest expiry's max-pain strike",
            ),
            thesis_plan=ThesisPlan(
                thesis_id=f"thesis-{digest[:16]}",
                claim=(
                    "price displaced from the nearest option expiry's max-pain strike rotates back "
                    "toward it as settlement approaches"
                ),
                evidence_refs=evidence_refs + (pin.anchor_id, body.anchor_id, stop.anchor_id),
                # Two thesis-specific labels (the option clock and the pin coordinate) plus two
                # EXISTING vocabulary members rather than new aliases: the failed turn is the fade
                # family's ``reversal_structure_failed`` and the cost check is the identical
                # deferred predicate RF3 already declares. "Price ran past the swing" is NOT listed
                # — that is the invalidation boundary itself, owned by STRUCTURAL_INVALIDATION with
                # closed-bar confirmation (manage/disqualifiers.py notes the same subsumption).
                disqualifiers=(
                    "expiry_passed",
                    "pin_coordinate_moved",
                    "reversal_structure_failed",
                    "fade_distance_consumed_by_execution_cost",
                ),
                eligibility_conditions=(
                    "closed_bar_data_healthy",
                    "risk_overlays_absent",
                ),
                geometry_refs=(pin.anchor_id, body.anchor_id, stop.anchor_id),
                expected_path=(
                    "the reversal bar's turn carries price back into the max-pain band before "
                    "settlement"
                ),
                invalidation_ref=stop.anchor_id,
            ),
        )

    @staticmethod
    def _resolve_timeframe(opinion) -> str:
        timeframes = {str(item.facts.get("timeframe")) for item in opinion.detections}
        if len(timeframes) != 1:
            raise BlueprintCannotMaterialize("r_gex_timeframe_ambiguous", defer=True)
        timeframe = next(iter(timeframes))
        if timeframe not in _SUPPORTED_TIMEFRAMES:
            raise BlueprintCannotMaterialize("r_gex_timeframe_unsupported")
        return timeframe

    def resolve_external_deadline(self, opinion):
        """The option's settlement instant — the outside event that ends this thesis.

        Read from the DETECTION's own measurement (the absolute instant it recorded at the judged
        frame) rather than reconstructed from a duration here, so the enforced line and the gate
        that admitted the setup can never drift apart. Ambiguity DEFERS rather than falling back to
        "no deadline": silently dropping the clock is precisely how this became decoration.
        """
        instants = {
            str(item.facts.get(_EXPIRY_FACT))
            for item in opinion.detections
            if isinstance(item.facts.get(_EXPIRY_FACT), str)
        }
        if len(instants) != 1:
            raise BlueprintCannotMaterialize("r_gex_expiry_ambiguous", defer=True)
        try:
            expiry = datetime.fromisoformat(next(iter(instants)))
        except ValueError:
            raise BlueprintCannotMaterialize("r_gex_expiry_unparseable") from None
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            raise BlueprintCannotMaterialize("r_gex_expiry_unparseable")
        return expiry.astimezone(timezone.utc)

    @staticmethod
    def _max_holding_seconds(opinion) -> int:
        """SECOND defence on the same clock: the seconds remaining to settlement, zero tail.

        The enforced line is ``resolve_external_deadline`` (absolute, hard). This duration exists so
        a consumer that only sees the payoff plan — the 04 management charter, any future
        exit_policy-less path — reads the SAME horizon rather than a bar count that outlives the
        option. Derived from the detection's own measurement for the same no-drift reason.
        """
        hours = {
            float(item.facts["gex_hours_to_expiry"])
            for item in opinion.detections
            if isinstance(item.facts.get("gex_hours_to_expiry"), (int, float))
        }
        if len(hours) != 1:
            raise BlueprintCannotMaterialize("r_gex_expiry_ambiguous", defer=True)
        remaining = next(iter(hours)) * 3600.0
        if not math.isfinite(remaining) or remaining <= 0.0:
            raise BlueprintCannotMaterialize("r_gex_expiry_passed", defer=True)
        # ``max_holding_seconds`` must be positive (PayoffPlan contract); the detector's own
        # MIN_SECONDS_TO_EXPIRY floor means a live setup always clears one bar anyway.
        return max(TIMEFRAME_SECONDS, int(remaining) + POST_EXPIRY_HOLDING_SECONDS)


__all__ = ["GexReversalScalpBlueprint"]
