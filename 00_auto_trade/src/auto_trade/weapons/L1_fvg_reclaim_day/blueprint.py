"""Exact micro-anchor geometry for the L1 FVG reclaim strategy."""

from __future__ import annotations

import hashlib
import json

from auto_trade.observe.indicators import warmed_wilder_atr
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
    EntryExecutionPreference,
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


# Wilder ATR period — the shared project convention (observe/conditions.py ``_ATR_PERIOD``).
_ATR_PERIOD = 14


class FVGReclaimDayBlueprint(ScenarioBlueprint):
    #: U12 진입 위치 게이트 선언 (``scenario/structure_location``). 진입을 받치는 것은 FVG(공정가치 갭) 중앙값이다(detectors.py:101-102) — 갭은 책에 없다.
    location_rule = LocationRule.OWN_STRUCTURE
    declared_trigger_keys = frozenset(
        {
            ("fvg_reclaim_entry_window", "anchor_fresh_and_mark_inside_fvg_band"),
            LADDER_ADD_TRIGGER_KEY,
        }
    )
    declared_invalidation_rules = frozenset({"closed_bar_beyond_fvg_far_edge"})
    # S6: signal-driven exit — this weapon's thesis_kind + runner (style is derived at materialization)
    thesis_kind = ThesisKind.CONTINUATION
    runner_fraction = 0.6

    def __init__(
        self,
        *,
        invalidation_buffer_fraction: float = 0.25,
        min_width_atr_multiple: float = 0.5,
        entry_trigger_wait_seconds: int = 900,
        ladder_add_wait_seconds: int = 900,
    ) -> None:
        if not 0 < invalidation_buffer_fraction <= 1:
            raise ValueError("FVG invalidation buffer fraction must be in (0, 1]")
        # 트리거 대기(1봉=900s)는 백테스트 변주축이 만져야 하는 다이얼이다 — 종전엔 materialize
        # 본문에 900 이 박혀 있어 SPEC 밖이었다(N9/N10). 값은 manifest SPEC.parameters 가
        # 소유하고 여기로 주입된다. WEAPON_FORMAT §3: 관측 기회 = wait / step 이므로 백테스트
        # step 을 줄이지 않은 채 이 값만 낮추면 진입 빈도가 급감한다.
        for seconds in (entry_trigger_wait_seconds, ladder_add_wait_seconds):
            if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds <= 0:
                raise ValueError("FVG trigger wait seconds must be a positive integer")
        # 0.5 = the gap must span at least half a typical 15m bar's true range to count as a
        # displacement at all. Live calibration (2026-07-21): the day's L1 gaps ran ~0.46x ATR at
        # the median and 0.03x at the worst, so this floor removes the noise-scale tail — which was
        # every one of the day's biggest losses — while leaving genuine imbalances materializable.
        if not 0 < min_width_atr_multiple <= 10:
            raise ValueError("FVG minimum width ATR multiple must be in (0, 10]")
        super().__init__(
            blueprint_id="L1_FVG_RECLAIM_DAY_V1",
            version=1,
            owner_strategy_id="L1_fvg_reclaim_day",
            supported_sides=frozenset({Side.LONG, Side.SHORT}),
            anchor_contract=AnchorContract(all_of=frozenset({AnchorKind.FVG.value})),
        )
        object.__setattr__(self, "invalidation_buffer_fraction", invalidation_buffer_fraction)
        object.__setattr__(self, "min_width_atr_multiple", min_width_atr_multiple)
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
            raise BlueprintCannotMaterialize("fvg_reclaim_regime_unsupported", defer=True)
        anchor = require_micro_anchor(opinion, AnchorKind.FVG)
        if anchor.owner_strategy_id != self.owner_strategy_id:
            raise BlueprintCannotMaterialize("micro_anchor_owner_mismatch")
        width = anchor.band.high - anchor.band.low
        if width <= 0:
            raise BlueprintCannotMaterialize("fvg_anchor_width_invalid")
        # NOISE FLOOR ON THE GAP ITSELF (2026-07-21 post-mortem root fix). Every coordinate this
        # blueprint emits is proportional to ``width``: the invalidation is ``band edge -/+ width *
        # invalidation_buffer_fraction``, so a microscopic "gap" yields a microscopic
        # entry->invalidation distance. Live evidence: L1 entered on a 0.108% median stop (min
        # 0.007% = 0.7 basis points) — 0.35x the 15m ATR, i.e. INSIDE ordinary noise — which produced
        # a 6% win rate, an average loss of -1.894R, and 18 of the day's 30 entries including every
        # one of the worst losses. The only width check here was ``> 0``, so a rounding-scale
        # imbalance passed as a tradeable structure.
        # A fair value gap IS an imbalance claim: it must be a real displacement, not a tick of
        # noise. Requiring at least ``min_width_atr_multiple`` of the trigger timeframe's ATR is the
        # volatility-normalised way to say that, so the floor adapts per symbol and per regime
        # instead of hard-coding a percentage. A gap below it is DEFERRED (not rejected): the same
        # anchor may widen into a genuine imbalance on a later bar.
        atr_bars = snapshot.candles.get(Timeframe.M15, ())
        atr = warmed_wilder_atr(atr_bars, _ATR_PERIOD) if atr_bars else None
        if atr is None:
            raise BlueprintCannotMaterialize("fvg_atr_unavailable", defer=True)
        if width < atr * self.min_width_atr_multiple:
            raise BlueprintCannotMaterialize("fvg_anchor_width_below_noise", defer=True)

        if opinion.side is Side.LONG:
            targets = tuple(
                level
                for level in level_book.resistances
                if level.lo > anchor.band.high
            )
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets,
                reference=anchor.band.high,
                side=Side.LONG,
                policy=target_policy,
                style=opinion.style,
            )
            boundary = anchor.band.low - width * self.invalidation_buffer_fraction
            claim = "a fresh bullish imbalance holds after a closed-candle midpoint reclaim"
            path = "the reclaimed imbalance rotates toward the next confirmed resistance"
        else:
            targets = tuple(
                level for level in level_book.supports if level.hi < anchor.band.low
            )
            # 비용 하한 위 최근접 목표(SSOT=structural_target) — 하한 안쪽은 수수료가 먹는다.
            target = nearest_target_clearing_cost(
                targets,
                reference=anchor.band.low,
                side=Side.SHORT,
                policy=target_policy,
                style=opinion.style,
            )
            boundary = anchor.band.high + width * self.invalidation_buffer_fraction
            claim = "a fresh bearish imbalance holds after a closed-candle midpoint reclaim"
            path = "the reclaimed imbalance rotates toward the next confirmed support"
        if target is None:
            raise BlueprintCannotMaterialize("fvg_target_missing", defer=True)
        if boundary <= 0:
            raise BlueprintCannotMaterialize("fvg_invalidation_boundary_invalid")

        payload = {
            "blueprint": self.blueprint_id,
            "version": self.version,
            "opinion": opinion.opinion_id,
            "frame": opinion.frame_id,
            "anchor": anchor.anchor_id,
            "anchor_band": (anchor.band.low, anchor.band.mid, anchor.band.high),
            "target": target.id,
            "buffer": self.invalidation_buffer_fraction,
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

        entry_band = PriceBand(anchor.band.low, anchor.band.high, anchor.band.mid)
        target_band = PriceBand(target.lo, target.hi, target.mid)
        leg1 = LegSpec(
            leg_id="leg1",
            role=LegRole.LEG1,
            anchor_id=anchor.anchor_id,
            band=entry_band,
            trigger=TriggerSpec(
                "fvg_reclaim_entry_window",
                "anchor_fresh_and_mark_inside_fvg_band",
                self.entry_trigger_wait_seconds,
                "15m",
            ),
            allocation_frac=0.90,
            on_fail="cancel_leg",
            # S12: mark-inside-band 트리거 = "가격이 이 밴드로 와야 유효" — 논지가 밴드 안에서
            # 살아 있는 동안 유효하므로 지연이 곧 기회 소실이 아니다. 그래서 경로를 **총비용
            # 비교**에 맡긴다(ADAPTIVE). 실제 maker 선택은 05 resolver 가 그 tick 의 스프레드·
            # 임팩트·잔여 TTL·원장 실측 체결확률로 판정하고, 측정이 없으면 taker 다
            # (무조건 maker-first 아님).
            execution_preference=EntryExecutionPreference.ADAPTIVE,
        )
        # Grade-differentiated conditional 2nd-entry rung = a deeper reclaim inside the FVG, on the
        # pullback between the reclaim entry and the FVG far-edge invalidation boundary (fires only
        # under the 08 dynamic composite); a degenerate gap falls back to the single leg.
        legs, allocation = ladder_legs_and_allocation(
            leg1=leg1,
            side=opinion.side,
            invalidation_boundary=boundary,
            opinion=opinion,
            config=LadderConfig(),
            add_trigger=ladder_add_trigger(
                timeframe="15m",
                max_wait_seconds=self.ladder_add_wait_seconds,
                not_before=None,
            ),
            add_anchor_id=anchor.anchor_id,
            fallback_reserve_frac=0.10,
            single_leg_reason="single strategy-owned FVG reclaim entry",
            ladder_reason="FVG reclaim entry with a conditional 2nd-entry ladder rung",
        )
        evidence_refs = tuple(item.detector_id for item in opinion.detections)
        thesis = ThesisPlan(
            thesis_id=f"thesis-{digest[:16]}",
            claim=claim,
            evidence_refs=evidence_refs + (anchor.anchor_id,),
            disqualifiers=("closed_bar_traverses_fvg_far_edge",),
            eligibility_conditions=(
                "data_healthy",
                "fvg_anchor_fresh",
            ),
            geometry_refs=(anchor.anchor_id, target.id),
            expected_path=path,
            invalidation_ref=anchor.anchor_id,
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
            invalidation=InvalidationSpec(
                anchor_id=anchor.anchor_id,
                boundary=boundary,
                observation_rule="closed_bar_beyond_fvg_far_edge",
                noise_buffer=width * self.invalidation_buffer_fraction,
            ),
            payoff=PayoffPlan(
                (
                    TargetSpec(
                        target_id="tp1",
                        anchor_id=target.id,
                        band=target_band,
                        exit_frac=0.60,
                    ),
                ),
                "structure_trail",
                14400,
            ),
            allocation=allocation,
            thesis_plan=thesis,
        )


__all__ = ["FVGReclaimDayBlueprint"]
