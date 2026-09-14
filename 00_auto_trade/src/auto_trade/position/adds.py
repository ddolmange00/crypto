"""Pure P5 add-precondition classifier: ``ManageFrame`` + reads -> ADD ``SituationFact`` (42i-f).

Goal.md §3 lists two P5 planned-add situations; this module is their producer:

* ``PLANNED_LADDER_READY``  — the scenario's planned (unconsumed) add leg's price band was reached
                              AND a shallow-pullback-then-resume was confirmed (터치≠확정, 확인봉 필요).
* ``PYRAMID_PROOF_READY``   — a *proven winner* (favorable_r past the proof threshold) with
                              thesis-aligned momentum gave back only a shallow retrace and resumed.

Both consume the SAME scenario add leg (a candidate carries at most one ``LegRole.ADD`` leg —
roles are unique, scenario/models.py), so they are two *triggers* for one planned add; the resolver
selects one ``ADD_PARTIAL`` action either way. The add is a **conditional split, never a martingale**
(feedback_scale_in_conditional_not_martingale): every fire requires a PRE-PLANNED unconsumed leg,
an intact thesis, and a CONFIRMED resume bar — an unplanned average-down, a bare level touch, or a
loser add can structurally never produce a fact here.

## Proof discipline (PYR-1 2026-07-26 — one continuous rule, not a lattice race)

**The "BE suppresses PYRAMID" narrative that used to sit here is REFUTED and has been deleted**
(quant REFUTE S2, verified in code): the augmentation lane assembles an ADD whenever the ELECTED
protective action is ``HOLD`` **or ``TIGHTEN_STOP``** (``service.py`` — ``_assemble_augmentation_add_
intent``), and ``BREAKEVEN_EARNED``'s action IS a TIGHTEN. A firing pyramid fact therefore rides
ALONGSIDE the BE stop move (Turtle 계보: 스탑 인상 + 증량 동시) instead of being demoted by it. Only a
reduce/exit elect (never co-produced — the ≤P2 gate blocks add PRODUCTION) or the F3-stale check (a
TIGHTEN that raised the stop INTO the add band) suppresses the assembly.

What actually governs the pyramid is one continuous PROOF rule with two coupled halves:

* the **gate** — ``favorable_r >= pyramid_proof_r``, derived from the system proof SSOT
  (``lifecycle._DEFAULT_PROOF_R`` = 0.5R, == ``payoff.min_proven_r``);
* the **cushion-dependent unit size** — :func:`proof_preserving_add_quantity_cap` bounds the add so
  the position is still PROVEN after the blended fill (``peak_R_post >= min_proven_r``), because the
  peak R is recomputed off the blended average entry. Without it a full-size unit halves the peak R
  and freezes the runner trail (``payoff.noise_floored_stop_outcome`` BELOW_PROOF) — the S1 the
  quant lens reproduced. The bound makes the gate emerge naturally from sizing: at exactly 0.5R the
  affordable unit is 0, at 1.0R it is a full 1:1 unit.

The retrace band shares the other half of that SSOT: a retrace in ``[0.2, 0.5]`` co-fires
``TREND_ALIVE`` (P4) and any retrace ABOVE the lifecycle giveback cap (0.5) fires
``EXHAUSTION_GIVEBACK`` (P3) — which the caller feeds back as ``pyramid_blocked_by_adverse_context``,
so the producer's own band is capped at that same 0.5 (:attr:`AddConfig.effective_retrace_max_r`, F4
below). ``PLANNED_LADDER_READY`` is reachable in its intended regime — an underwater pullback rung
(``favorable_r <= 0``), where no cushion bound applies (an add cannot un-prove an unproven position).

## Goal §4.3 preconditions (ALL required — a miss ABSTAINS, 결측=발화 없음)

1. an unconsumed planned add leg exists (``planned_add_leg is not None`` — the caller passes the
   scenario's ``LegRole.ADD`` leg only when its durable leg runtime is not yet FILLED);
2. thesis intact — NO hard fact fired this tick (``hard_fact_present`` is False). A hard fact means
   liquidation / kill / structural-invalidation / protection-debt / scenario-expiry / tp1 / time
   budget — any of which the lattice would rank above a P5 add anyway, but the producer abstains
   *outright* so an add fact is never even journaled beside a hard exit (Goal §4.3-2/4);
3. no unknown orders (``has_unknown_orders`` is False — Goal §4.3-4, risk increase forbidden while a
   reconcile is pending);
4. the trigger: LADDER = the leg band reached + a confirmed dip-hold-resume bar; PYRAMID = winner
   proof + momentum proof + a shallow peak retrace + a confirmed resume bar.

## 05 / 08 boundary (judgment 3)

Pre-fill multi-leg entry (LEG1 + a planned LEG2/ADD scale-in filled during the ENTRY phase) is owned
by **05 (entry lane)** — those legs open their own positions. This module owns only the **post-fill
08 ADD lane**: growing an ALREADY-OPEN position by consuming the scenario's reserved ``LegRole.ADD``
leg (the physical order + effect-store blend re-parent to the PARENT position, judgment 2). The P5
add here is a fresh 06 re-approval (Goal §4.3-5), not a resting-leg fill.

**L4 JUDGMENT (42i-g review — DORMANT latent coupling, no code change):** the 05 entry lane routes a
``LegRole.ADD`` intent to ``evaluate_entry_intent`` (isolated sizing, ``app/entry_service.py``), NOT
the R4'' blended re-check ``evaluate_management_intent`` this 08 lane uses. This is NOT a live gap:
(a) no producer currently emits a ``LegRole.ADD`` ENTRY intent (the 05 LEG2 path is unwired); and
(b) a 05 LEG2 carries its OWN ``leg_id`` -> a DISTINCT position_id -> the effect-store blend (keyed on
``leg_id``) opens a SEPARATE isolated position (its own liquidation buffer), never a blend into LEG1.
So there is no blended-buffer bypass today. **Lock when a 05 LEG2 producer is wired**: if that producer
is ever meant to BLEND into the parent (reuse LEG1's ``leg_id``), it MUST route through
``evaluate_management_intent`` (the blended R4'' gate), not ``evaluate_entry_intent`` — else it forks
the blended-liquidation SSOT. Fixing it now would be dead code (no producer to gate).

## Not price-move-alone (대표님 2026-07-17: "레벨 터치 즉시 매수 금지")

A bare touch of the add level never fires. LADDER requires the last CLOSED bar to have dipped INTO
the band, closed back on the thesis side of the band floor (held), AND closed in the thesis
direction (a resume bar). PYRAMID additionally requires the R-space retrace from the peak to sit
inside ``[rebound_retrace_min_r, effective_retrace_max_r]`` (a *shallow* pullback — not a new high, not
a trend-breaking collapse) — the V2 ``pyramiding_engine.is_rebound_confirmed`` 4-condition rebound
prior (``trade/manage/pyramiding_engine.py`` reference only, never imported), re-expressed in the V3
price-based R unit the manage tick already computes.

No I/O, no env, no order submission — only reads the frame + already-computed scalars + closed bars.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import List, Mapping, Optional, Tuple

from auto_trade.position.charter import (
    MANAGE_TIMEFRAME,
    effective_giveback_cap_r,
    effective_proof_r,
    effective_rebound_retrace_min_r,
)
from auto_trade.position.lifecycle import _DEFAULT_GIVEBACK_CAP, _DEFAULT_PROOF_R
from auto_trade.position.ports import ManageFrame
from auto_trade.position.models import Situation, SituationFact
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.position.soft_facts import _finite
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.indicators import confirmed_swing_highs, confirmed_swing_lows
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side

# Registered operator dials (C6). Keys + sanity bounds live in ``infra.config``; the DEFAULT VALUES
# stay here at the consumer. ``manage`` never imports ``infra`` (layer inversion), so the key strings
# are declared here and a contract test locks them against the registry.
PYRAMID_PROOF_R_KEY = "manage.pyramid_proof_r"
PYRAMID_MAX_ADDS_KEY = "manage.pyramid_max_adds"
PYRAMID_RETRACE_MIN_R_KEY = "manage.pyramid_retrace_min_r"
PYRAMID_RETRACE_MAX_R_KEY = "manage.pyramid_retrace_max_r"
SECONDARY_MAX_ADDS_KEY = "manage.secondary_max_adds_per_position"
SECONDARY_MAX_CHASE_BAND_WIDTHS_KEY = "manage.secondary_max_chase_band_widths"
#: U9-c: 구 키 ``manage.add_confirm_window_bars`` 는 **봉 수** 다이얼이었다. 같은 3 이 M3 에서는
#: 9분이고 다른 관리 cadence 에서는 다른 시간인데 같은 뜻인 척했으므로, 등록 계약을 **초**로
#: 옮기고 봉 수는 관리 TF 로 파생한다(값 불변: 540s / M3 = 3봉). 구 키는 ``infra.config`` 가
#: 새 키를 안내하며 거절한다(조용한 무시 없음).
ADD_CONFIRM_WINDOW_SECONDS_KEY = "manage.add_confirm_window_seconds"


@dataclass(frozen=True)
class AddConfig:
    """Validated P5 add-precondition thresholds (SoftFactConfig/PayoffConfig pattern).

    Every default cites a documented basis (0-A: not intuited constants) and is a forward-reweight /
    tuning target (09 IC), the same discipline as the conviction/soft-fact priors.
    """

    # PYRAMID winner-proof threshold in the price-based R unit — DERIVED from the system proof SSOT
    # (``lifecycle._DEFAULT_PROOF_R``, the same 0.5R constant ``payoff.min_proven_r`` and
    # ``signal_exit.min_scale_favorable_r`` use), never a second literal (PYR-1 2026-07-26).
    # The retired 1.0R literal was BOTH a duplicate of that constant AND late vs the Turtle original:
    # Faith's Original Turtle Rules add a unit every +0.5N under an initial 2N stop, i.e. 1R = 2N, so
    # the units go on at +0.25R / +0.5R / +0.75R and the LAST unit is on BEFORE 1R — gating the FIRST
    # add at 1.0R is "pyramiding after the pyramid is over". 0.5R is the earliest excursion this system
    # already calls PROVEN, so the add rides the Turtle window while staying inside one proof SSOT.
    # S2 role demotion: a chartered position gates on ``charter.proof_r`` (the same constant in the
    # units of ITS stop — a 0.5-ATR stop's "0.5R" is not the Turtle's 1N), and this dial stays the BOOK
    # FALLBACK for a legacy row.
    pyramid_proof_r: float = _DEFAULT_PROOF_R
    # PYRAMID unit cap — Turtle bounds pyramiding by UNIT COUNT (max 4 units per market), NOT by an
    # R-distance ceiling. PYR-1 retires the old ``pyramid_favorable_max_r`` (2.0R) R-cap, which had no
    # documented basis and blocked exactly the strong trends Turtle adds into, and replaces it with this
    # per-position count of pyramid ADDs (LEG1 + 3 adds = the 4-unit Turtle maximum). Enforced by the
    # permission producer (``app/manage_execution._planned_add_leg``) off the DURABLE consumed-rung set
    # (``filled_add_rung_ids``), so it needs no new runtime state; LADDER rungs are scenario-planned legs
    # and are NOT counted against it. The 끝물 defence is unchanged and STRUCTURAL: adverse-context
    # exclusion (exhaustion / reversal / regime / time), barrier room, and the continuation
    # forward-barrier requirement — all threaded by the caller.
    pyramid_max_adds: int = 3
    # SECONDARY add unit cap PER POSITION (ADD-1 2026-07-27). The secondary family keyed its single
    # add on the FRESH SCENARIO ID (``secondary:<scenario_id>`` — manage/secondary.py), which is a
    # per-SIGNAL idempotency key and therefore no bound at all on the position: the scanner emits a
    # new scenario id every few ticks, so each one granted its own fresh add. Live consequence
    # (2026-07-26 ledger, ``execution_order_facts`` action='add'): ONE DOGE position took 15 adds and
    # two ETH positions took 10 each — ALL of them secondary, while the pyramid family sat at its
    # cap of 3. This is the count bound that family lacked, and it is deliberately the SAME 3 as
    # ``pyramid_max_adds``: both are "units added to one position", and Turtle's 4-units-per-market
    # ceiling (LEG1 + 3 adds) is the documented basis already cited above — a second, looser number
    # for the same physical thing would just be the old defect with a dial on it. Enforced by the
    # permission producer (:func:`~auto_trade.position.secondary.secondary_permission`) off the SAME
    # durable consumed-rung set the pyramid counts (``EffectStore.filled_add_rung_ids``), so it needs
    # no new runtime state and survives a restart. LADDER rungs are scenario-planned splits and are
    # counted by neither cap.
    secondary_max_adds_per_position: int = 3
    # SECONDARY 근접 핀 — 체결 좌표가 rung 에서 몇 밴드폭까지 벗어나도 되나 (B6 F-2, 2026-09-03).
    # WHY IT EXISTS: the LADDER lane pins the live mark INSIDE the rung band (``_classify_add_facts``
    # ``in_band``) so its fill coordinate IS the rung, but the SECONDARY lane's only location test is
    # ``_is_pullback_band`` — a ONE-SIDED inequality (LONG ``band_low <= mark``) with NO distance
    # limit — while its fill is a MARKET order at the mark
    # (``app/manage_execution._fill_add`` -> ``simulate_aggressive_fill(reference_price=mark)``). A dip
    # that confirmed inside the window and then ran away therefore filled at the chase price, bounded
    # only by the fill-time risk-drift ceiling (``max_fill_risk_drift`` 1.8x), which is a RISK bound,
    # not a location one. This dial is the location bound: the mark must sit within
    # ``N x (band width)`` of the rung's near edge (LONG ``mark <= high + N·W``, SHORT mirror).
    # 1.0 = "one band width past the rung" — a PRIOR borrowed from the band's own geometry (the rung
    # width is the scenario's declared price tolerance for this level), NOT a measured optimum. Its
    # forward-reweight target is the 09 add-fill drift census (realized |fill − rung| in band widths
    # per outcome bucket). Raising it re-opens the chase; there is no "off" value (bounds are
    # lower-EXCLUSIVE), which is deliberate — an unbounded chase is the defect this closes.
    secondary_max_chase_band_widths: float = 1.0
    # LADDER / SECONDARY dip-hold-resume confirmation WINDOW, in closed M3 bars (M2-1, 2026-09-03).
    # ``_ladder_dip_hold_resume`` used to judge exactly ONE bar and require all three of (dipped into
    # the rung, closed INSIDE the rung, closed in the thesis direction) on that same bar. The middle
    # clause is the needle: a rung band is ~1 VPVR profile bin wide, so demanding a CLOSE inside it —
    # on the one bar that also had to dip and to close directional — is a conjunction of three
    # low-probability events in a 3-minute window. MEASURED consequence (manage journal, 2026-09-03):
    # 4,352 secondary support signals produced 12 assembled ADD intents and ONE fill, with
    # ``secondary_add_no_permission`` (584) the top refusal, and a 5s manage tick re-failed the SAME
    # closed bar ~36 times before it rolled.
    # The window turns that AND into "the dip happened somewhere in the last N closed bars AND the
    # LAST bar closed in the thesis direction", with the adverse-close invalidation below as the
    # discipline (see :func:`_ladder_dip_hold_resume`). 3 bars = 9 minutes on the M3 organ — the same
    # order as the 2-closed-bar shapes this module already judges (``_structural_retest_hold``) and
    # short enough that the confirmation is still a the-moment read, not a stale memory. A
    # forward-reweight target (09 IC) like the rest of this dataclass, not an intuited constant;
    # 한 봉 창(``MANAGE_TIMEFRAME`` 1봉 = 180초)이 pre-M2-1 단일봉 창을 정확히 복원한다(밴드-안-종가
    # 조항 제외). U9-c: 선언은 **시간**이고 봉 수는 :attr:`add_confirm_window_bars` 가 관리 TF 로
    # 파생한다 — 값 불변(540s = 9분 = 구 3봉 @M3), 단위만 정직해졌다.
    add_confirm_window_seconds: int = 9 * 60
    # PYRAMID shallow-retrace band (peak - current, in R). V2 rebound band
    # ``CRYPTO_ADDON_REBOUND_RETRACE_MIN_R`` / ``..._MAX_R`` defaults 0.2 / 1.0
    # (``trade/manage/pyramiding_engine.py::_rebound_retrace_band``, reference only): below the min is
    # "no pullback / new high" (do not chase), above the max is "trend broken" (do not add).
    # F4 (PYR-1): the DECLARED 1.0 upper bound was partly 사문 — a retrace above the lifecycle giveback
    # cap (``_DEFAULT_GIVEBACK_CAP`` 0.5) makes the tick EXHAUSTION_GIVEBACK, which the caller feeds back
    # as ``pyramid_blocked_by_adverse_context``, so the ``(0.5, 1.0]`` slice could never fire an add.
    # The upper bound is therefore DERIVED from the giveback SSOT (:attr:`effective_retrace_max_r` =
    # ``min(declared, giveback cap)``) and the declared default is that same constant, so the declared
    # band and the effective band are ONE interval.
    rebound_retrace_min_r: float = 0.2
    rebound_retrace_max_r: float = _DEFAULT_GIVEBACK_CAP
    # Confirmed-swing half-window for the PYRAMID dynamic add band anchor — V2/PayoffConfig
    # swing_pivot_k = 2 (parity with the trail's structure anchor, no new constant).
    swing_pivot_k: int = 2
    # --- Dynamic composite add-favorability (대표님 2026-07-21: "실제 트레이더처럼 ... 진짜 동적으로") ---
    # The band-reach + dip-hold-resume structural precondition is only the "consider this add" trigger;
    # whether to actually add is a DYNAMIC composite of the-moment reads (thesis signal strength /
    # trend regime / US-macro), blended CONTINUOUSLY — not one fixed threshold on one factor. The blend
    # (:func:`add_favorability`) must clear ``favorability_floor`` for a rung to fire; below it the add
    # ABSTAINS (애매/나쁨 = 스킵) and setup COLLAPSE is handled upstream by the <=P2 blocking-fact gate
    # (붕괴 = 청산). ``0.0`` floor = block a NET-ADVERSE composite (the martingale guard: "동적 판단이
    # 나쁘면 add 안 함"); an absent composite (no evaluable read at all) FAIL-CLOSES the add (판단
    # 불가 = add 안 함 — a 2nd entry needs a the-moment judgment; with none, don't add). Weights grade
    # the reads by evidence strength, mirroring the
    # conviction group-weight hierarchy: the strategy's own multi-group conviction is primary, the
    # trend-continuation regime secondary, the US-macro a tertiary nudge (risk_score.py docstring).
    # Floor + weights are documented forward-reweight targets (09 IC), tightened on paper data, not
    # intuited constants (feedback_run_on_paper_not_kill_on_offline: start permissive, tune live).
    favorability_floor: float = 0.0
    favor_weight_conviction: float = 1.0
    favor_weight_regime: float = 0.5
    favor_weight_macro: float = 0.3
    # S8 (P1 early-add 가산 증거): the strategy layer re-firing this side above its own measured
    # base rate — the F5-C independent evidence for an early unit. Macro-tier weight (tertiary
    # nudge, same 0.3 the macro read carries — no new tier invented); forward-reweight prior.
    favor_weight_flow: float = 0.3
    #: S10: conformance blend weight — the flow/macro tier (0.3), the same entry convention every
    #: post-S8 factor lands at pending the 09 IC reweight (forward-reweight prior, not tuned).
    favor_weight_conformance: float = 0.3

    def effective_retrace_max_r_for(self, giveback_cap: float) -> float:
        """The retrace upper bound actually reachable = ``min(declared, this tick's giveback cap)``.

        F4 (PYR-1): a retrace ABOVE the giveback cap fires ``EXHAUSTION_GIVEBACK``, which the caller
        threads back as ``pyramid_blocked_by_adverse_context``, so a declared bound above the cap is
        unreachable (사문). Deriving the effective bound from the giveback SSOT keeps the declaration
        and the behaviour identical instead of leaving a dead parameter range. Boundary parity holds:
        the giveback fact is STRICT ``>`` cap while this band is inclusive ``<=`` cap, so a retrace of
        exactly the cap is a pyramid-eligible live runner, never an exhaustion contradiction.

        ``giveback_cap`` is the PER-POSITION cap (S2, from the charter + its profit-milestone ladder);
        :attr:`effective_retrace_max_r` keeps the book-level view for the boot-time coherence check.
        """
        return min(float(self.rebound_retrace_max_r), float(giveback_cap))

    @property
    def effective_retrace_max_r(self) -> float:
        """The BOOK-level reachable bound (no charter) — the declaration's own coherence check."""
        return self.effective_retrace_max_r_for(_DEFAULT_GIVEBACK_CAP)

    @property
    def add_confirm_window_bars(self) -> int:
        """확인 창을 관리 cadence 의 봉 수로 읽은 값 — 선언(초)에서 **파생**된다.

        소비자(``_ladder_dip_hold_resume``·``manage/secondary``)는 닫힌 봉을 세므로 이 판독을
        그대로 쓰고, 그 봉 수가 어느 시간을 뜻하는지는 선언 하나
        (:attr:`add_confirm_window_seconds`)가 소유한다.
        """
        return bars_in(self.add_confirm_window_seconds, MANAGE_TIMEFRAME)

    def __post_init__(self) -> None:
        if (
            isinstance(self.pyramid_proof_r, bool)
            or not isinstance(self.pyramid_proof_r, (int, float))
            or not math.isfinite(self.pyramid_proof_r)
            or self.pyramid_proof_r <= 0
        ):
            raise ValueError("pyramid_proof_r must be finite and positive")
        for name in (
            "pyramid_max_adds",
            "secondary_max_adds_per_position",
            "add_confirm_window_seconds",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")
        # 파생 봉 수가 0 이면 확인 창이 조용히 꺼진다(= 확인 없이 ADD) — 초 선언이 관리 cadence 보다
        # 짧다는 뜻이므로 크게 거절한다(§3-O② 조용한 폴백 금지).
        if bars_in(self.add_confirm_window_seconds, MANAGE_TIMEFRAME) < 1:
            raise ValueError(
                "add_confirm_window_seconds must cover at least one manage-tick bar"
            )
        for name in ("rebound_retrace_min_r", "rebound_retrace_max_r"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be finite and non-negative")
        # Validated against the EFFECTIVE bound (F4) so a declaration whose reachable band would be
        # empty (min at/above the giveback cap) is rejected loudly instead of abstaining forever.
        if self.rebound_retrace_min_r >= self.effective_retrace_max_r:
            raise ValueError(
                "rebound_retrace_min_r must be below the effective retrace max "
                "(min(rebound_retrace_max_r, lifecycle giveback cap))"
            )
        if (
            isinstance(self.secondary_max_chase_band_widths, bool)
            or not isinstance(self.secondary_max_chase_band_widths, (int, float))
            or not math.isfinite(self.secondary_max_chase_band_widths)
            or self.secondary_max_chase_band_widths <= 0
        ):
            raise ValueError(
                "secondary_max_chase_band_widths must be finite and positive"
            )
        if isinstance(self.swing_pivot_k, bool) or not isinstance(self.swing_pivot_k, int) or self.swing_pivot_k < 1:
            raise ValueError("swing_pivot_k must be an integer of at least one")
        if (
            isinstance(self.favorability_floor, bool)
            or not isinstance(self.favorability_floor, (int, float))
            or not math.isfinite(self.favorability_floor)
            or not -1.0 <= float(self.favorability_floor) <= 1.0
        ):
            raise ValueError("favorability_floor must be finite in [-1, 1]")
        for name in (
            "favor_weight_conviction",
            "favor_weight_regime",
            "favor_weight_macro",
            "favor_weight_flow",
            "favor_weight_conformance",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be finite and non-negative")
        if (
            self.favor_weight_conviction
            + self.favor_weight_regime
            + self.favor_weight_macro
            + self.favor_weight_flow
            + self.favor_weight_conformance
        ) <= 0:
            raise ValueError("favor weights must sum to a positive total")

    @classmethod
    def from_tuning(cls, tuning: Optional[Mapping[str, float]]) -> "AddConfig":
        """Build from the runtime ``numeric_tuning`` dials; an unset dial keeps its default.

        The exposed dials are the add families' firing envelope: the pyramid proof gate, the two
        per-position unit caps (pyramid / secondary), the shallow-retrace band, the
        LADDER/SECONDARY confirmation window (M2-1), and the SECONDARY chase pin (B6 F-2).
        ``swing_pivot_k``
        (an indicator organ period) and the favorability floor/weights (a 09-IC reweight family, not
        a live knob) stay fixed (§7-6).

        SCOPE CAVEAT — ``pyramid_proof_r`` governs only the PYRAMID_PROOF_READY *gate*. The separate
        proof-PRESERVING quantity cap (:func:`proof_preserving_add_quantity_cap`) answers a different
        question — "does the blended peak R stay above the level the runner TRAIL needs?" — so it is fed
        the PAYOFF bars, not this dial: ``payoff.min_proven_r`` AND the trail's own ``payoff.trail_proof_r``
        (B6 F-1 — the cap takes the MIN of the bounds at the two), each normalized by the position's
        charter when it carries one (S2, resolved by the service). Lowering this dial therefore opens the
        gate earlier while the cap still bounds (or refuses, ``None`` below both bars) the unit — the
        sizing rule remains the binding constraint, so the dial cannot smuggle in a pyramid the trail
        would not protect.

        ``rebound_retrace_max_r`` above the giveback cap is INERT by construction (the effective bound
        takes the min — the BOOK cap here, the position's ladder-resolved cap at classification time),
        and the __post_init__ emptiness check still rejects a band whose min sits at/above that
        book-level effective max.
        """
        if not tuning:
            return cls()
        base = cls()
        d = dict(tuning)
        return cls(
            pyramid_proof_r=float(d.get(PYRAMID_PROOF_R_KEY, base.pyramid_proof_r)),
            # One numeric registry -> the dial arrives as a float; the field is an int the dataclass
            # validates as >= 1, so truncate deterministically here.
            pyramid_max_adds=int(d.get(PYRAMID_MAX_ADDS_KEY, base.pyramid_max_adds)),
            secondary_max_adds_per_position=int(
                d.get(SECONDARY_MAX_ADDS_KEY, base.secondary_max_adds_per_position)
            ),
            secondary_max_chase_band_widths=float(
                d.get(
                    SECONDARY_MAX_CHASE_BAND_WIDTHS_KEY,
                    base.secondary_max_chase_band_widths,
                )
            ),
            add_confirm_window_seconds=int(
                d.get(ADD_CONFIRM_WINDOW_SECONDS_KEY, base.add_confirm_window_seconds)
            ),
            rebound_retrace_min_r=float(
                d.get(PYRAMID_RETRACE_MIN_R_KEY, base.rebound_retrace_min_r)
            ),
            rebound_retrace_max_r=float(
                d.get(PYRAMID_RETRACE_MAX_R_KEY, base.rebound_retrace_max_r)
            ),
            swing_pivot_k=base.swing_pivot_k,
            favorability_floor=base.favorability_floor,
            favor_weight_conviction=base.favor_weight_conviction,
            favor_weight_regime=base.favor_weight_regime,
            favor_weight_macro=base.favor_weight_macro,
            favor_weight_flow=base.favor_weight_flow,
            favor_weight_conformance=base.favor_weight_conformance,
        )


@dataclass(frozen=True)
class PlannedAddLeg:
    """An unconsumed ADD permission (its identity + OPTIONAL ladder band).

    ``leg_id`` is the consumption-bookkeeping identity — 06's ``leg_already_consumed`` keys on it
    (a plain set membership, NOT a scenario-store lookup — judgment 2), NOT the parent position leg.

    ``band`` (2026-07-23 #1-body — PYRAMID 부활): the planned LADDER rung's ``(low, high)`` when the
    scenario carries a fee-covered ``LegRole.ADD`` rung; **``None`` = a PERMISSION-ONLY add plan** — the
    weapon is PYRAMID-eligible (MOMENTUM/CONTINUATION) but has NO fee-covered ladder rung. A
    permission-only plan gates PYRAMID_PROOF_READY (which anchors its OWN dynamic band, ``pyramid_add_band``)
    but NOT PLANNED_LADDER_READY (a pullback rung needs a real fee-covered band — and the ladder rung is
    adverse-selected, ladder.py:121-134, so it is deliberately NOT synthesized). The mere presence of a
    ``PlannedAddLeg`` (band or permission) IS the "unconsumed plan exists" precondition (Goal §4.3-1).
    """

    leg_id: str
    band: Optional[Tuple[float, float]]
    # Persisted fixed reward coordinate for this plan, already reduced to the conservative
    # band edge nearest entry (LONG low / SHORT high). ``None`` is legal for a genuine
    # open-runway/signal-only plan. It travels with the rung so TP1-consumption display state
    # cannot silently erase the ADD's own payoff proof.
    target_near_edge: Optional[float] = None
    # Birth-plan LEG1 edge used by the ladder's marginal fee-benefit proof (LONG low / SHORT
    # high). None marks a permission-only PYRAMID plan, whose economics are target/proof driven.
    ladder_entry_near_edge: Optional[float] = None

    def __post_init__(self) -> None:
        leg_id = self.leg_id.strip()
        if not leg_id:
            raise ValueError("planned_add_leg_id must be non-empty")
        object.__setattr__(self, "leg_id", leg_id)
        band = self.band
        if band is not None:
            if not isinstance(band, tuple) or len(band) != 2:
                raise ValueError("band must be a (low, high) tuple or None")
            low, high = band
            for value in (low, high):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or value <= 0
                ):
                    raise ValueError("band bounds must be finite and positive")
            if not low < high:
                raise ValueError("band low must be below high")
            object.__setattr__(self, "band", (float(low), float(high)))
        target = self.target_near_edge
        if target is not None:
            if (
                isinstance(target, bool)
                or not isinstance(target, (int, float))
                or not math.isfinite(target)
                or target <= 0
            ):
                raise ValueError("target_near_edge must be finite and positive")
            object.__setattr__(self, "target_near_edge", float(target))
        ladder_entry = self.ladder_entry_near_edge
        if ladder_entry is not None:
            if (
                isinstance(ladder_entry, bool)
                or not isinstance(ladder_entry, (int, float))
                or not math.isfinite(ladder_entry)
                or ladder_entry <= 0
            ):
                raise ValueError("ladder_entry_near_edge must be finite and positive")
            if self.band is None:
                raise ValueError("ladder_entry_near_edge requires a concrete ladder band")
            object.__setattr__(self, "ladder_entry_near_edge", float(ladder_entry))


PYRAMID_LEG_PREFIX = "pyramid"
# S5: owned HERE (single source) so the unified family budget can count both namespaces without an
# import cycle — ``manage/secondary.py`` re-exports it (its historical home) and already imports
# this module.
SECONDARY_LEG_PREFIX = "secondary"


def family_units_on(consumed_rung_ids: frozenset[str]) -> int:
    """PYRAMID + SECONDARY units durably on — the unified F5 budget's counter (S5).

    Both families' synthetic rung ids live in the caller's per-position consumed set
    (``EffectStore.filled_add_rung_ids``); LADDER rungs are scenario-planned legs in neither
    namespace and stay outside every unit budget (기존 계약).
    """
    if not isinstance(consumed_rung_ids, frozenset):
        raise ValueError("consumed_rung_ids must be a frozenset")
    pyramid = f"{PYRAMID_LEG_PREFIX}:"
    secondary = f"{SECONDARY_LEG_PREFIX}:"
    return sum(
        1
        for rung in consumed_rung_ids
        if rung.startswith(pyramid) or rung.startswith(secondary)
    )

#: Downward float margin on the cushion bound so the boundary unit lands at
#: ``peak_R_post >= min_proven_r`` even after the notional→quantity round trip in 06.
_CUSHION_EPS = 1e-9


def _proof_cushion_bound(
    *,
    fav: float,
    anchor: float,
    open_quantity: float,
    proof_r: float,
) -> Optional[float]:
    """The cushion bound for ONE proof bar, or ``None`` when that bar imposes none.

    Split out of :func:`proof_preserving_add_quantity_cap` (B6 F-1) because the cap is now solved
    against TWO bars — the pyramid/scale-out proof bar and the TRAIL's own, lower one — and a second
    copy of this two-arm solve is exactly the dualization that let the two bars disagree.
    """
    if anchor < proof_r:
        return None  # not proven on this bar's axis -> it cannot cost proof never earned
    if fav >= proof_r:
        return open_quantity * (fav / proof_r - 1.0)
    denominator = proof_r + fav - anchor
    if denominator > 0:
        return open_quantity * (anchor - proof_r) / denominator
    return None


def proof_preserving_add_quantity_cap(
    favorable_r: Optional[float],
    open_quantity: float,
    *,
    proof_r: float = _DEFAULT_PROOF_R,
    giveback_bound_r: Optional[float] = None,
    max_favorable_r: Optional[float] = None,
    trail_proof_r: Optional[float] = None,
) -> Optional[float]:
    """Max add quantity that keeps a PROVEN position proven after the fill, or ``None`` (no bound).

    **The S1 mechanism this closes (quant REFUTE, verified in code).** ``max_favorable_r`` is not a
    stored R — it is recomputed every tick as ``(peak_price − average_entry_price) / stop_distance``
    (``app/manage_execution._favorable_r_pair`` → ``_favorable_r``; the DENOMINATOR is pinned to the
    original entry risk but the ``average_entry_price`` NUMERATOR is the blended one). A pyramid fills
    at ~the mark, so for a fill of size ``q`` on an open ``Q``::

        peak_price − blended_avg = P − (Q·E + q·P)/(Q + q) = (P − E)·Q/(Q + q)
        ⇒ peak_R_post = fav_pre · Q/(Q + q)

    A 1:1 unit therefore HALVES the peak R. Below ``min_proven_r`` the runner trail abstains
    (``payoff.noise_floored_stop_outcome`` BELOW_PROOF) — the add would freeze the very trail that is
    supposed to protect it (worked case: E=100, d=1, stop 99.80, fav 0.6, q=Q ⇒ a retrace books −1.0R
    where the un-added position books −0.2R).

    **The bound (B5 감사 F-2 + safety S1-1 합성, 2026-07-27).** The invariant this cap protects is
    judged by the trail on the PEAK axis (``payoff.noise_floored_stop_outcome`` reads
    ``peak_favorable_r``), so proven-ness must be judged on the same axis. The exact solve, with
    peak ``p`` and fill ``f`` (both in R, ``p ≥ f``)::

        peak_R_post = [Q·p + q·(p − f)] / (Q + q)   ≥ min_proven_r
        ⇒ q ≤ Q·(p − proof) / (proof + f − p)       when proof + f − p > 0

    reduces at ``f == p`` to the original ``q ≤ Q·(fav/min_proven_r − 1)`` — a CONTINUOUS Turtle
    "이익이 커질수록 더 크게" rule: fav = 0.5R → 0, 0.75R → 0.5Q, 1.0R → 1.0Q, 1.5R → 2.0Q. But the
    two arms of the exact solve have opposite review verdicts, so the shipped bound is a COMPOSITE:

    * ``fav ≥ proof`` (proven runner at strength): **legacy fav-only solve kept.** The exact peak
      solve is strictly looser here and carries ZERO slip margin at its own bound (safety S1-1);
      the legacy solve prices the fill at an understated peak, erring only tight. No live behavior
      change on this — the dominant — cohort.
    * ``peak ≥ proof > fav`` (proven runner mid-pullback): **exact solve applied.** The legacy
      judgment returned ``None`` (no bound) here while the trail WAS armed on the peak, so a
      SECONDARY/LADDER add could dilute ``peak_R_post`` below proof and freeze the very trail
      protecting the position (STOP_ABSTAIN_BELOW_PROOF) — the S1 this cap exists to prevent.
      ``denominator ≤ 0`` (fill ≥proof below peak) stays unbounded from this arm: each added unit
      carries its own proof headroom. Residual model gap (grok, 2026-07-27): the solve prices the
      fill at the MARK; the real fill adds λ/book-walk slip (≈0.01-0.02R at live stop widths), so
      at the exact boundary ``peak_R_post`` can land that far below proof — bounded in practice by
      the giveback arm (chartered rows) and 06's risk-budget min-combine.

    ``min_proven_r`` is the proof SSOT (``lifecycle._DEFAULT_PROOF_R`` == ``payoff.min_proven_r``),
    not a third literal.

    Returns ``None`` = NO bound when it cannot apply: an unevaluable ``favorable_r``, a non-positive
    ``open_quantity``, or a position not yet proven ON THE PEAK AXIS at the GOVERNING bar (below
    ``trail_proof_r`` when one is supplied, else below ``proof_r`` — the trail really is BELOW_PROOF,
    so an add cannot cost proof that was never earned). ``max_favorable_r``
    unavailable (legacy row / missing peak) falls back to the fav-only judgment — byte-identical
    legacy behavior. The caller treats ``0.0`` as "no add is possible this tick" (abstain), never
    as "unbounded".

    ``proof_r`` (S2) is the position's RISK-INCREASE proof bar (``payoff.min_proven_r`` normalized by
    the charter, 0.5R at the book). ``trail_proof_r`` is the bar the runner TRAIL actually arms on
    (``payoff.trail_proof_r``, 0.2R at the book — M1-1, 2026-09-03, split the two apart).

    **B6 F-1 — WHY A SECOND BAR.** The invariant this cap protects belongs to the TRAIL, and after the
    M1-1 split the trail arms from 0.2R while this cap still judged 0.5R only. On
    ``peak ∈ [trail bar, proof_r)`` the trail was therefore ARMED while the cap was OFF
    (``anchor < proof_r`` → ``None`` = unbounded), which is exactly where a LADDER/SECONDARY add could
    dilute ``peak_R_post`` back under the trail bar and freeze the runner stop at its original wide
    stop (``STOP_ABSTAIN_BELOW_PROOF``) — the S1 mechanism above, re-opened by the split.

    **WHERE the second bar applies, and why not everywhere.** It is consulted ONLY in that band
    (``anchor < proof_r``), not as a blanket second bound, because above it the pyramid bar's judgment
    already implies the trail's: every bound this function returns at ``proof_r`` lands
    ``peak_R_post >= proof_r > trail bar`` by construction, so a min against the trail bar could never
    be the binding invariant there — it would only import the ARM-1 (pessimistic fill-at-peak) model at
    a bar the position clears with room, silently cutting the proven-runner pullback unit (measured on
    the fixture cohort: 3.0Q → 1.0Q at peak 0.8 / fav 0.4) for no invariant. The deliberate
    ``None`` abstentions at ``proof_r`` (deep-pullback fill, each unit carrying its own headroom) are
    part of that judgment and are likewise not overridden.

    ``None`` for ``trail_proof_r`` keeps the single-bar (pre-M1-1) judgment byte-identically. The caller
    must resolve the trail bar through the trail's OWN function (``charter.effective_proof_r(charter,
    payoff.trail_proof_r)``), never a second literal — a bar resolved from a different source than the
    trail re-opens the same hole: a tight (policy-floor) stop demands MORE proof, and an add sized
    against a looser bar leaves a position the trail still reads as unproven.
    """
    fav = _finite(favorable_r)
    if fav is None or not math.isfinite(open_quantity) or open_quantity <= 0:
        return None
    if not math.isfinite(proof_r) or proof_r <= 0:
        raise ValueError("proof_r must be finite and positive")
    if trail_proof_r is not None and (
        not math.isfinite(trail_proof_r) or trail_proof_r <= 0
    ):
        raise ValueError("trail_proof_r must be finite and positive when provided")
    # F-2: proven-ness is judged on the axis the trail reads (peak), not the current excursion.
    # A missing peak keeps the legacy fav-only judgment. A stale peak below fav is clamped up to
    # fav — the store's peak is monotone ≥ fav, so fav is the MINIMUM feasible true peak; the
    # bound is increasing in the anchor, so the minimum feasible peak is the TIGHTEST feasible
    # bound (quant S3 정정: "clamping tightens" was the wrong direction — the clamp picks the
    # conservative end of the feasible set, which is why the choice stands).
    peak = _finite(max_favorable_r)
    anchor = fav if peak is None else max(peak, fav)
    # B6 F-1: the pyramid bar governs a position proven on it; the TRAIL bar governs the band M1-1
    # opened below it (see the docstring's WHERE section). Each bar's own solve is the two-arm
    # composite (:func:`_proof_cushion_bound`):
    #   * ARM 1 ``fav >= bar`` (safety S1-1, 2026-07-27) — the legacy fav-only solve is kept. The
    #     exact peak solve is LOOSER here (increasing in peak at fixed fav — e.g. fav 1.0/peak
    #     1.2/proof 0.5: 1.0Q → 2.33Q) and leaves ZERO margin at its own bound (peak_R_post == proof
    #     exactly, so any fill slip lands the trail below proof). The legacy solve prices the fill AT
    #     the peak — an understated peak that only ever errs tight.
    #   * ARM 2 ``peak >= bar > fav`` (B5 F-2) — the proven-runner pullback the legacy judgment
    #     escaped entirely (None = unbounded exactly where the armed trail could be diluted below
    #     proof). The exact solve applies; denominator <= 0 ⇒ the fill sits ≥bar below the peak, so
    #     each added unit carries its own headroom and no finite bound is NEEDED from that arm.
    # The bar that OWNS this tick: the pyramid bar while the position is proven on it, else (only
    # then) the trail bar for the band M1-1 opened below it.
    governing_bar = (
        proof_r
        if trail_proof_r is None or anchor >= proof_r
        else trail_proof_r
    )
    if anchor < governing_bar:
        # Below the governing bar -> nothing is armed on this position's peak axis, so an add cannot
        # cost proof that was never earned (and the giveback arm below stays unreached, as before F-1).
        return None
    bounds: list[float] = []
    bound = _proof_cushion_bound(
        fav=fav, anchor=anchor, open_quantity=open_quantity, proof_r=governing_bar
    )
    if bound is not None:
        bounds.append(bound)
    if (
        giveback_bound_r is not None
        and math.isfinite(giveback_bound_r)
        and giveback_bound_r > 0
        and fav > giveback_bound_r
    ):
        # S5 (⑧-1) + quant F3 정직화 (2026-07-27): the add dilutes the PEAK-R BASIS by
        # ``q·f/(Q+q)`` (fill price relative to the blended average — peak-independent), and this
        # branch solves ``dilution <= g`` for the tick-resolved giveback allowance g (milestone
        # ladder applied by the caller):
        #     q <= Q·g / (fav − g)        (binding only when fav > g)
        # What it bounds is exactly that basis dilution — NOT the EXHAUSTION_GIVEBACK retrace,
        # which is ``(P − M)/d`` and provably ADD-INVARIANT (the blended average cancels; quant
        # F3). The earlier claim that this makes "최대 반납 = giveback_cap" true tied it to the
        # wrong observable; the branch is kept because it only ever SHRINKS the unit (safe
        # direction) and bounding basis dilution by the same allowance is the conservative read.
        # None = legacy unbounded cushion.
        bounds.append(open_quantity * giveback_bound_r / (fav - giveback_bound_r))
    if not bounds:
        return None  # both arms genuinely unbounded (deep-pullback fill on a proven runner)
    raw = min(bounds)
    if not math.isfinite(raw) or raw <= 0:
        return 0.0  # exactly at proof: the cushion affords no unit at all
    return raw * (1.0 - _CUSHION_EPS)


def pyramid_permission(
    scenario_id: str,
    consumed_rung_ids: frozenset[str],
    config: AddConfig,
    *,
    retired: bool = False,
    unit_budget: Optional[int] = None,
) -> Optional[PlannedAddLeg]:
    """The NEXT pyramid unit's permission-only plan, or ``None`` once the Turtle unit cap is reached.

    PYR-1 (2026-07-26) — Turtle bounds pyramiding by UNIT COUNT (4 units per market), never by an
    R-distance ceiling, so this is where the retired ``pyramid_favorable_max_r`` cap is replaced. The
    counter needs NO new runtime state: ``consumed_rung_ids`` is the caller's DURABLE per-position
    consumption set (``EffectStore.filled_add_rung_ids``, scoped by scenario/leg/symbol/side), so the
    pyramid ids it already holds ARE the units on. Each permission takes the next sequenced synthetic
    id (``pyramid:<scenario>:<n>``), which keeps 06's ``leg_already_consumed`` idempotency intact (a
    re-fire of the SAME rung is still blocked) while letting the next unit through; a zero-fill add
    never enters the set, so its id is simply re-issued (clean-cancel re-open, unchanged).

    LADDER rungs are scenario-planned legs with their own ids and are NOT counted here (they are also
    not capped by ``pyramid_max_adds`` — a planned ladder is a pre-approved split, not a Turtle unit).
    Legacy un-sequenced ids written before this slice still count (the ``==`` arm), so a live position
    carrying one filled pyramid resumes at unit 1 instead of re-using a consumed id.

    ``retired`` (S2-3) — the caller observed a rung-retirement directive for this scenario's pyramid
    namespace (a thesis invalidation retiring the add permission). The permission is then permanently
    refused instead of being silently re-derived on the next tick.
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    scenario_id = scenario_id.strip()
    if not scenario_id:
        raise ValueError("scenario_id must be non-empty")
    if retired:
        return None
    prefix = f"{PYRAMID_LEG_PREFIX}:{scenario_id}"
    units_on = sum(
        1 for rung in consumed_rung_ids if rung == prefix or rung.startswith(f"{prefix}:")
    )
    if units_on >= config.pyramid_max_adds:
        # The per-family operator dial ALWAYS binds (quant REFUTE S2-3 — FIX-1: a chartered budget
        # must never let a position ignore an operator who TIGHTENED the registered cap; the kill
        # add-rate ceiling is derived from this same dial, so decoupling them would make normal
        # activity trip freq-kill). At the defaults the unified budget (<=3) is the stricter bound.
        return None
    if unit_budget is not None and family_units_on(consumed_rung_ids) >= unit_budget:
        # S5 (F5 판정 1) — the charter's UNIFIED family budget: pyramid AND secondary draw one pool
        # ON TOP of the per-family dials (두 계열이 같은 물리량을 센다). The sequenced synthetic id
        # below still uses the pyramid-only count, preserving 06's per-rung idempotency.
        return None
    return PlannedAddLeg(leg_id=f"{prefix}:{units_on}", band=None)


def _resume_bar(side: Side, candle: CandleBar) -> bool:
    """A confirmed bar closing in the thesis direction (a resume bar, not a bare touch).

    LONG = a bullish close (``close > open``); SHORT = a bearish close. This is the '확인봉' the
    pullback-resume requires so a level touch alone never fires an add.
    """
    if side is Side.LONG:
        return candle.close > candle.open
    return candle.close < candle.open


# Float-boundary tolerance so a retrace at exactly ``min_r`` (e.g. ``1.2 - 1.0`` = 0.19999… in IEEE
# float) is not rejected by the comparison (grok S3).
_RETRACE_EPS = 1e-9


def _ladder_dip_hold_resume(
    side: Side,
    band: Tuple[float, float],
    candles: Sequence[CandleBar],
    *,
    window: int,
) -> bool:
    """LADDER / SECONDARY confirmation: a dip into the rung inside the window, held, then resumed.

    Judged over the last ``window`` CLOSED bars (``AddConfig.add_confirm_window_bars``), three
    clauses, in order:

    * **HELD** — no bar in the window CLOSED past the rung on the ADVERSE side (LONG: ``close < lo``;
      SHORT: ``close > hi``). A closed bar beyond the rung is the structure being LOST, not tested,
      and it invalidates the whole window (터치≠확정 has a mirror: 이탈≠눌림).
    * **DIPPED** — some bar in the window reached into the rung (LONG: ``low <= hi``; SHORT mirror).
    * **RESUMED** — the LAST closed bar closed in the thesis direction (the 확인봉).

    M2-1 (2026-09-03) — WHY THE WINDOW. The pre-M2-1 rule judged ONE bar and required dip AND a close
    INSIDE the band AND a directional close on that SAME bar. A rung band is ~1 VPVR profile bin
    wide, so the in-band-close clause was a needle: the three had to coincide inside one 3-minute
    bar, and a 5s manage tick then re-failed that identical closed bar ~36 times before it rolled.
    Measured (manage journal, 2026-09-03): 4,352 secondary support signals -> 12 assembled ADD
    intents -> 1 fill, ``secondary_add_no_permission`` 584 the top refusal.

    The retired in-band-close clause was a STALE-retouch guard (grok S2-2): with no state, an old
    confirmed bar could otherwise be reused after price left the rung. Two things replace it, and
    neither is the needle:

    * the WINDOW itself bounds recency (the dip must be within ``window`` closed bars), and
    * every caller independently pins the LIVE price to the rung — but NOT the same way, and the
      earlier text here claimed one rule for both (B6 F-2 정정):

      - **LADDER** requires the mark INSIDE the band (:func:`_classify_add_facts` ``in_band``), and its
        rung is the fill coordinate — a dip that resumed and ran away simply stops firing.
      - **SECONDARY** fills at the MARKET mark (``app/manage_execution._fill_add``), so its location
        rule is a PROXIMITY PIN, not an in-band test: the band must be a pullback zone under the mark
        (``_is_pullback_band``) AND the mark must sit within
        ``AddConfig.secondary_max_chase_band_widths`` band widths of the rung
        (:func:`~auto_trade.position.secondary.secondary_permission`). Beyond that pin the add refuses;
        the fill-time risk-drift ceiling (1.8x) remains the last-resort backstop, not the location rule.

    A bar that reclaims BEYOND the rung in the thesis direction (LONG: ``close > hi``) is no longer
    disqualified — that was the old rule reading a strong hold as a breakout, and it is exactly the
    shape a pullback scale-in wants.

    ``window`` must be a positive int; ``window=1`` is the single-bar rule (minus the in-band close).
    Empty ``candles`` -> ``False`` (no confirmed bar -> nothing to confirm, 결측=발화 없음).
    """
    if isinstance(window, bool) or not isinstance(window, int) or window < 1:
        raise ValueError("window must be an integer of at least one")
    if not candles:
        return False
    recent = tuple(candles[-window:])
    low, high = band
    if side is Side.LONG:
        if any(bar.close < low for bar in recent):
            return False  # 구조 이탈 마감 = 눌림이 아니라 상실
        dipped = any(bar.low <= high for bar in recent)
    else:
        if any(bar.close > high for bar in recent):
            return False
        dipped = any(bar.high >= low for bar in recent)
    return dipped and _resume_bar(side, recent[-1])


def _structural_retest_hold(
    side: Side,
    band: Optional[Tuple[float, float]],
    candles: Sequence[CandleBar],
) -> bool:
    """S6 dedicated retest confirmation — the classic break→retest 2-closed-bar shape.

    LONG: prior closed bar closed ABOVE the whole band (clear), last bar's low reached the band
    (a genuine retest) and its close is back ABOVE the band in the thesis direction (held —
    ``close > hi``, the strong confirmation; an in-band close is a level still being fought).
    SHORT mirrors below the band. Needs two closed bars; fewer -> False (결측=발화 없음).
    """
    if band is None or len(candles) < 2:
        return False
    lo, hi = band
    prior, last = candles[-2], candles[-1]
    if side is Side.LONG:
        return (
            prior.close > hi
            and last.low <= hi
            and last.close > hi
            and last.close > last.open
        )
    return (
        prior.close < lo
        and last.high >= lo
        and last.close < lo
        and last.close < last.open
    )


def _pyramid_retrace_ok(
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    config: AddConfig,
    *,
    giveback_cap: float = _DEFAULT_GIVEBACK_CAP,
    retrace_min_r: Optional[float] = None,
) -> bool:
    """A shallow peak retrace inside ``[min_r, effective_max_r]`` (V2 rebound band), else False.

    Peak is normalized against the current read (``peak = max(peak, fav)``) exactly as the lifecycle
    reducer / soft giveback do, so observation lag never manufactures a negative retrace. The upper
    bound is the F4-derived effective max (declared band ∩ giveback cap) so the band declared here is
    the band that can actually fire — S2 threads the POSITION's cap (its charter, profit-milestone
    ladder applied) rather than the book constant, because the whole point of that bound is that a
    retrace above the cap fires EXHAUSTION_GIVEBACK and blocks the add anyway; the two must be the same
    number for the same tick. The comparison carries a small float epsilon so a retrace at exactly the
    min/max boundary is not rejected by IEEE rounding (grok S3). False when either R read is
    missing/non-finite (unevaluable — the pyramid then abstains, 결측=발화 없음).

    A DEEP runner whose ladder-tightened cap falls below the declared ``rebound_retrace_min_r`` has an
    EMPTY pullback band, and that is coherent rather than a mis-configuration: at that point any retrace
    big enough to qualify is already exhaustion, so its remaining add mode is the continuation break.
    """
    fav = _finite(favorable_r)
    peak_raw = _finite(max_favorable_r)
    if fav is None or peak_raw is None:
        return False
    peak = max(peak_raw, fav)
    retrace = peak - fav
    # S5 (F5 판정 2): a chartered position's lower edge is its ATR-derived spacing (0.5 A_t in ITS
    # R unit) — Turtle's +0.5N, not the book's 0.2R (0.08 ATR on the policy-floor cohort = noise).
    # The UPPER edge follows the same unit discipline (safety REFUTE F2): min-ing the position-
    # normalized giveback cap with the book's DECLARED 0.5R (an R constant in an alien unit) left
    # the band EMPTY for every kappa < 1 — the 71% policy-floor cohort — silently disabling the
    # pullback 불타기 mode. Chartered upper = the tick giveback cap alone; S2's per-rung ATR noise
    # floor guarantees cap >= noise/kappa = spacing_r, so the chartered band is non-empty by
    # construction at every milestone rung. Legacy (no charter) keeps the F4-derived book band.
    if retrace_min_r is None:
        min_r = config.rebound_retrace_min_r
        max_r = config.effective_retrace_max_r_for(giveback_cap)
    else:
        min_r = retrace_min_r
        max_r = giveback_cap
    return min_r - _RETRACE_EPS <= retrace <= max_r + _RETRACE_EPS


def add_favorability(
    conviction_delta: Optional[float],
    regime_alignment: Optional[float],
    macro_bias: Optional[float],
    config: AddConfig,
    flow_alignment: Optional[float] = None,
    conformance: Optional[float] = None,
) -> Optional[float]:
    """The dynamic composite add-favorability ∈ [-1, +1] (present-only weighted mean), or None.

    Blends the-moment thesis reads the way a discretionary trader weighs a scale-in — signal strength
    (``conviction_delta``, the strategy's own multi-group conviction), trend context
    (``regime_alignment``: +1 trend-aligned continuation, -1 a regime in transition, 0 range) and the
    US-macro nudge (``macro_bias`` ∈ {-1, 0, +1}). Each is oriented so ``+`` favors the add. Missing
    reads (``None`` / non-finite) are DROPPED and the remaining weights renormalized (a neutral 0 IS a
    present read, an absent one is not — same missingness discipline as the conviction synthesizer).
    All-missing -> ``None`` (unevaluable: the caller then FAIL-CLOSES the add — no 2nd entry without a
    dynamic read). This is a CONTINUOUS blend of multiple factors, never one fixed threshold on one
    factor (대표님: "뭐 하나
    정해서 하는 게 아니라 진짜 동적으로").
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    pairs = (
        (_finite(conviction_delta), config.favor_weight_conviction),
        (_finite(regime_alignment), config.favor_weight_regime),
        (_finite(macro_bias), config.favor_weight_macro),
        # S8: +1 same-side flow excess / -1 opposite excess / 0 neither / None unmeasured (dropped —
        # the same present-only missingness discipline as the other three reads).
        (_finite(flow_alignment), config.favor_weight_flow),
        # S10 (§6.4 P5): the outlook conformance — the persistent-narrative read. OVERLAP HONESTY
        # (forward-reweight 대상): regime and flow evidence enter this blend both directly (their own
        # pairs above) and diluted inside conformance (its c_regime/c_flow axes) — the 09 IC
        # reweight owns de-duplication; until then the tier weight keeps the double-entry small.
        (_finite(conformance), config.favor_weight_conformance),
    )
    acc = 0.0
    wsum = 0.0
    direct_wsum = 0.0
    for index, (value, weight) in enumerate(pairs):
        if value is None or weight <= 0:
            continue
        v = -1.0 if value < -1.0 else 1.0 if value > 1.0 else value
        acc += v * weight
        wsum += weight
        if index < 4:
            direct_wsum += weight
    # Evaluability = the DIRECT the-moment reads only (S10 3-lens convergence): conformance is a
    # MODIFIER of an evaluable composite, never the evidence that makes it evaluable — "판단 불가면
    # add 안 함" keeps its pre-S10 coverage (all four direct reads missing -> None, picture or not).
    if wsum <= 0 or direct_wsum <= 0:
        return None
    blended = acc / wsum
    return -1.0 if blended < -1.0 else 1.0 if blended > 1.0 else blended


def _favorability_permits_add(favorability: Optional[float], config: AddConfig) -> bool:
    """The composite gate (FAIL-CLOSED): an unevaluable composite blocks; a present one must clear the floor.

    대표님 2026-07-21 ("판단 불가면 2차 add 안 함"): the 2nd entry IS a discretionary the-moment
    judgment, so with NO evaluable dynamic read (``None`` — conviction, regime, AND macro all absent)
    the conservative default is to NOT add (fail-CLOSED), never a permissive fall-through. A present
    composite BELOW the floor also abstains (애매/나쁨 = 스킵 — the martingale guard "동적 판단이
    나쁘면 add 안 함"); at/above the floor it is permitted. This gate is layered ON TOP of the
    structural preconditions (planned leg / pullback band / dip-hold-resume / thesis-intact), which
    still gate independently — fail-closed here means "no add without a dynamic score", it does NOT
    replace or weaken the structure.
    """
    fav = _finite(favorability)
    if fav is None:
        return False  # unevaluable dynamic judgment -> fail-closed (대표님: 판단 불가면 add 안 함)
    return fav >= config.favorability_floor


def _is_pullback_band(side: Side, band: Tuple[float, float], entry: float) -> bool:
    """A LADDER rung must be a PULLBACK zone relative to the average entry (grok S2-1).

    LONG: the rung reaches at/below entry (``band_low <= entry``). SHORT: the rung reaches at/above
    entry (``band_high >= entry``). This is an early structural classifier only; the 06/current-fill
    fee gate prices the conservative whole-band edge against the actual average and rejects any
    straddling zone whose loss-side fill would worsen it.
    """
    band_low, band_high = band
    if side is Side.LONG:
        return band_low <= entry
    return band_high >= entry


def _classify_add_facts(
    frame: ManageFrame,
    *,
    planned_add_leg: Optional[PlannedAddLeg],
    has_unknown_orders: bool,
    blocking_fact_present: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    momentum_value: Optional[float],
    candles: Sequence[CandleBar],
    config: AddConfig,
    favorability: Optional[float] = None,
    continuation_break: bool = False,
    barrier_room_ok: bool = False,
    forward_barrier: bool = False,
    pyramid_blocked_by_adverse_context: bool = False,
    trend_alive: bool = False,
    retest_level_band: Optional[Tuple[float, float]] = None,
) -> Tuple[SituationFact, ...]:
    """Emit the concurrent P5 add situation facts for one position on one tick (pure, no I/O).

    Returns an empty tuple unless every Goal §4.3 precondition holds (unconsumed planned leg, intact
    thesis, no unknown orders) AND a trigger confirms with a resume bar. LADDER and PYRAMID are not
    mutually exclusive; the resolver selects the single ``ADD_PARTIAL`` action. The caller
    concatenates these onto the hard/soft/disqualifier facts before resolving.

    ``blocking_fact_present`` is the generalized thesis-intact gate (grok S1-2): the caller sets it
    when ANY fact of priority <= P2 (forced-reduce-and-above — a hard fact OR a P1 thesis
    disqualifier OR any future adverse producer) fired this tick, so an add is never even PRODUCED
    beside a compromised thesis (not merely lattice-suppressed at execution). P3+ facts (TP1 /
    exhaustion / hold) do not block production — the lattice ranks them ahead at resolve time.

    ``favorability`` (대표님 2026-07-21) is the-moment DYNAMIC composite read (:func:`add_favorability`
    of conviction / regime / macro) the caller computes. Band-reach + dip-hold-resume is only the
    "consider" trigger; a NET-ADVERSE composite (below ``config.favorability_floor``) ABSTAINS both
    triggers (애매/나쁨 = 스킵; the martingale guard is this dynamic judgment, not a separate gate).
    ``None`` (unevaluable — no dynamic read at all) FAIL-CLOSES: the add abstains (대표님: 판단 불가면
    2차 add 안 함). The structural preconditions above still gate independently.

    ``continuation_break`` / ``barrier_room_ok`` / ``forward_barrier`` / ``pyramid_blocked_by_adverse_
    context`` (B1, the caller computes them from the structure engine
    :func:`~auto_trade.position.barrier_facts.pyramid_structure_reads` + the firing fact set) gate the
    PYRAMID trigger ONLY (LADDER is untouched). ALL default to the SAFE (fail-closed) value so a caller
    that omits them can never fire a pyramid it did not vet:
    * ``continuation_break`` (default ``False``) — a decisive thesis-direction close through a major
      level: a SECOND structure-confirmed fire mode beside pullback-resume (§3.3).
    * ``barrier_room_ok`` (default ``False`` = fail-closed) — the nearest opposing major barrier ahead
      has ≥ the ATR runway (or is clear); the caller fails it closed on an unusable book. Required by BOTH
      modes.
    * ``forward_barrier`` (default ``False``) — there IS a defined next objective ahead. Required by the
      CONTINUATION mode only (no blue-sky blow-off chase, 2-lens review); the pullback mode ignores it.
    * ``pyramid_blocked_by_adverse_context`` (default ``False``) — a caution/adverse fact that reaches
      the augmentation lane (``EXHAUSTION_GIVEBACK`` / ``PROFIT_BARRIER_REJECTION`` / ``REGIME_TRANSITION``
      / ``TIME_BUDGET_EXHAUSTED`` / ``EVENT_WINDOW_APPROACHING`` / ``INVALIDATION_ZONE_APPROACHED``;
      the caller's SSOT is ``service._PYRAMID_BLOCK_SITUATIONS``) fired this tick; a pyramid abstains so
      it never adds into an exhausting / reversing / regime-shifting / time-spent / event-approaching /
      invalidation-approaching context (반전·끝물 신호). WHAT THEY SHARE is not one priority band —
      the first five are P3 and ``INVALIDATION_ZONE_APPROACHED`` is P4_HOLD (``priority._POLICY``;
      the earlier "all P3" enumeration predates its joining the set) — but that NONE of them is
      caught by the ≤P2 ``blocking_fact_present`` gate, while each can still soften to a benign
      HOLD/TIGHTEN elect the pyramid would ride beside.
    """
    if not isinstance(config, AddConfig):
        raise ValueError("config must be an AddConfig")
    # Goal §4.3 common gate: an unconsumed planned add leg, an intact thesis (no <=P2 blocking fact
    # this tick), and no unknown orders. A martingale (no planned leg) is blocked here outright.
    charter = frame.position.charter
    second_entry = "NONE" if charter is None else charter.second_entry
    if second_entry == "NONE" or planned_add_leg is None or has_unknown_orders or blocking_fact_present:
        return ()
    # Dynamic composite gate (FAIL-CLOSED): a net-adverse the-moment read abstains outright (the add is
    # never even produced beside an unfavorable dynamic judgment), AND an unevaluable composite (None —
    # no conviction/regime/macro read at all) also abstains here (판단 불가 = add 안 함). The
    # LADDER/PYRAMID structural triggers below only decide WHEN the composite is evaluable and non-adverse.
    if not _favorability_permits_add(favorability, config):
        return ()
    if not candles:
        return ()  # no confirmed bar -> no resume can be proven -> abstain (never a touch-fire)

    position = frame.position
    side = position.side
    last = candles[-1]
    observed_at = frame.observed_at
    frame_ref = f"frame:{frame.frame_id}"
    leg_ref = f"planned_add_leg:{planned_add_leg.leg_id}"
    facts: List[SituationFact] = []

    def _emit(situation: Situation, *evidence: str) -> None:
        facts.append(
            SituationFact(
                situation=situation,
                observed_at=observed_at,
                evidence_refs=(frame_ref, leg_ref, *evidence),
            )
        )

    # PLANNED_LADDER_READY — the mark is at/within the planned rung band, the rung is a PULLBACK zone
    # (not an upward chase, S2-1), AND the confirmation window held: a dip into the rung within the
    # last ``config.add_confirm_window_bars`` closed bars, no adverse close past it, and a thesis-
    # direction last bar (M2-1 — the live-mark ``in_band`` test below is what keeps the widened
    # window from confirming a rung price has already left).
    # A PERMISSION-ONLY plan (band None — PYRAMID-eligible, no fee-covered ladder rung) fires no LADDER:
    # a pullback rung needs a real band, and the ladder rung is adverse-selected (ladder.py:121-134).
    mark = frame.mark_price
    if second_entry in {"PULLBACK_ADD", "BOTH"} and planned_add_leg.band is not None:
        band_low, band_high = planned_add_leg.band
        in_band = band_low <= mark <= band_high
        if (
            in_band
            and _is_pullback_band(side, planned_add_leg.band, position.entry_price)
            and _ladder_dip_hold_resume(
                side,
                planned_add_leg.band,
                candles,
                window=config.add_confirm_window_bars,
            )
        ):
            _emit(
                Situation.PLANNED_LADDER_READY,
                f"mark:{mark}",
                f"band:({band_low},{band_high})",
                "resume_bar:confirmed",
            )

    # PYRAMID_PROOF_READY (B1 structure-confirmed pyramid) — a proven winner (favorable_r AT/past the
    # proof gate) with thesis-aligned momentum, structure CONFIRMED via EITHER (a) a shallow
    # pullback-then-resume OR (b) a decisive thesis-direction continuation break, a resume 확인봉,
    # RUNWAY to the next opposing barrier, and NOT in an exhaustion / opposing-rejection tick. PYR-1
    # dropped the R-distance 끝물 cap (Turtle bounds by UNIT COUNT — ``pyramid_max_adds``, enforced on
    # the durable consumed-rung set by the permission producer); the remaining 끝물 defence here is the
    # STRUCTURAL one (adverse-context exclusion + barrier-room + the continuation forward-barrier
    # requirement, 대표님 실패①). The structure-behind stop is 대표님 실패② and lives in the trail
    # (payoff), not here.
    fav = _finite(favorable_r)
    momentum = _finite(momentum_value)
    # §3.3 structure, gated so a blow-off can never masquerade as a continuation (2-lens review):
    #   (a) pullback-resume — a shallow retrace + resume 확인봉 in an ESTABLISHED trend. Clear runway
    #       ahead (no forward barrier) is fine here (a resuming trend runs to new highs), so it needs
    #       only ``barrier_room_ok``.
    #   (b) continuation break — a decisive close through a major level. This REQUIRES a DEFINED forward
    #       objective (``forward_barrier``): breaking the TOP-MOST level into blue sky is a climax /
    #       blow-off at the moment of the break, so a continuation add fires only as a MEASURED move
    #       toward a real next node (``forward_barrier`` AND ``barrier_room_ok``).
    # Both still require the thesis-direction resume 확인봉 (a continuation-break bar is a resume bar by
    # construction, so the gate is a redundant belt for (b) and the sole confirm for (a)).
    # S2 per-position thresholds: the pyramid gate and the retrace band read THIS position's charter
    # (proof + the profit-milestone giveback ladder), falling back to the book constants for a legacy
    # row. Resolved once here so the gate and the band cannot disagree about the same tick.
    charter = position.charter
    pyramid_proof_r = effective_proof_r(charter, config.pyramid_proof_r)
    giveback_cap_r = effective_giveback_cap_r(
        charter,
        _DEFAULT_GIVEBACK_CAP,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
    )
    pullback_resume = _pyramid_retrace_ok(
        favorable_r,
        max_favorable_r,
        config,
        giveback_cap=giveback_cap_r,
        retrace_min_r=effective_rebound_retrace_min_r(
            charter,
            config.rebound_retrace_min_r,
            book_default=type(config)().rebound_retrace_min_r,
        ),
    )
    # S6 (F5-D / owner P3 row — 돌파→되돌림→구조 홀드 확인→추가): the third trigger, judged on TWO
    # closed bars against the structural band behind the position (3렌즈 재설계 — the role-flip
    # query was refuted; the band arrives from the positional-role read and the break→retest SHAPE
    # is judged here): the PRIOR closed bar closed clear ABOVE the whole band (we came from above —
    # recency built in), the LAST bar dipped INTO it (low <= hi) and closed back ABOVE it in the
    # thesis direction. Close-above-the-band is the STRONG hold confirmation (the S3b rejection
    # mirror — safety F3), not an in-band close: the level band is ~1 profile bin wide (≪ the fee
    # floor), so requiring a close inside that sliver was a needle, and an in-band close is a level
    # still being FOUGHT, not held (터치≠확정).
    retest_hold = _structural_retest_hold(side, retest_level_band, candles)
    pullback_pass = pullback_resume and barrier_room_ok
    continuation_pass = continuation_break and forward_barrier and barrier_room_ok
    retest_pass = retest_hold and barrier_room_ok
    structure_and_room_ok = pullback_pass or continuation_pass or retest_pass
    if (
        fav is not None
        and second_entry in {"PYRAMID_ADD", "BOTH"}
        and trend_alive
        and fav >= pyramid_proof_r  # §3.2 proof gate (system proof SSOT, PYR-1)
        and momentum is not None
        and momentum > 0
        and not pyramid_blocked_by_adverse_context  # §3.2 소진/반전/전환/시간소진 배제 (반전 신호에 불타지 않음)
        and structure_and_room_ok                    # §3.2 배리어 여유 + §3.3 (a)|(b) 구조 확인
        and _resume_bar(side, last)                  # 확인봉 필수 (both modes: thesis-direction close)
    ):
        _emit(
            Situation.PYRAMID_PROOF_READY,
            f"favorable_r:{fav}",
            f"max_favorable_r:{_finite(max_favorable_r)}",
            f"momentum_value:{momentum}",
            # grok S2 (라벨 정합): the label names the branch that actually PASSED the structure
            # gate, never a raw flag (a continuation_break with no forward barrier must not steal
            # the retest's attribution — 저널/학습 귀인 오염 방지).
            f"trigger:{'pullback' if pullback_pass else 'continuation' if continuation_pass else 'broken_level_retest'}",
            "resume_bar:confirmed",
        )

    return tuple(facts)


def evaluate_add_situations(
    frame: ManageFrame,
    *,
    planned_add_leg: Optional[PlannedAddLeg],
    has_unknown_orders: bool,
    blocking_fact_present: bool,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    momentum_value: Optional[float],
    candles: Sequence[CandleBar],
    config: AddConfig,
    favorability: Optional[float] = None,
    continuation_break: bool = False,
    barrier_room_ok: bool = False,
    forward_barrier: bool = False,
    pyramid_blocked_by_adverse_context: bool = False,
    trend_alive: bool = False,
    retest_level_band: Optional[Tuple[float, float]] = None,
) -> ProducerEvaluationBatchV1:
    """Canonical typed ADD evaluation; facts are a projection of its two trigger predicates."""
    facts = _classify_add_facts(
        frame,
        planned_add_leg=planned_add_leg,
        has_unknown_orders=has_unknown_orders,
        blocking_fact_present=blocking_fact_present,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=momentum_value,
        candles=candles,
        config=config,
        favorability=favorability,
        continuation_break=continuation_break,
        barrier_room_ok=barrier_room_ok,
        forward_barrier=forward_barrier,
        pyramid_blocked_by_adverse_context=pyramid_blocked_by_adverse_context,
        trend_alive=trend_alive,
        retest_level_band=retest_level_band,
    )
    by_situation = {fact.situation: fact for fact in facts}
    common_unavailable = (
        not candles
        or _finite(favorability) is None
    )
    common_blocked = (
        has_unknown_orders
        or blocking_fact_present
        or (
            _finite(favorability) is not None
            and not _favorability_permits_add(favorability, config)
        )
    )

    def row(predicate_id: str, situation: Situation, specific_unavailable: bool):
        fact = by_situation.get(situation)
        if fact is not None:
            return (predicate_id, situation, PredicateState.FIRED, "trigger_confirmed", fact.evidence_refs)
        charter = frame.position.charter
        allowed = {"PULLBACK_ADD", "BOTH"} if situation is Situation.PLANNED_LADDER_READY else {"PYRAMID_ADD", "BOTH"}
        if charter is None or charter.second_entry not in allowed:
            return (predicate_id, situation, PredicateState.NOT_FIRED, "second_entry_not_permitted", ())
        if blocking_fact_present or (situation is Situation.PYRAMID_PROOF_READY and not trend_alive):
            return (predicate_id, situation, PredicateState.NOT_FIRED, "thesis_or_trend_gate_blocked", ())
        if planned_add_leg is None:
            return (predicate_id, situation, PredicateState.NOT_FIRED,
                    "no_add_candidate", ())
        if common_unavailable or specific_unavailable:
            return (predicate_id, situation, PredicateState.UNEVALUABLE,
                    "required_add_input_unavailable", ())
        return (predicate_id, situation, PredicateState.NOT_FIRED,
                "common_add_gate_blocked" if common_blocked else "trigger_not_confirmed", ())

    rows = (
        row(
            "planned_ladder_ready",
            Situation.PLANNED_LADDER_READY,
            planned_add_leg is not None and planned_add_leg.band is None,
        ),
        row(
            "pyramid_proof_ready",
            Situation.PYRAMID_PROOF_READY,
            _finite(favorable_r) is None or _finite(momentum_value) is None,
        ),
    )
    return build_producer_batch(
        producer_id="manage.add",
        producer_version="add.v2",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "planned_add_leg": planned_add_leg,
            "has_unknown_orders": has_unknown_orders,
            "blocking_fact_present": blocking_fact_present,
            "favorable_r": favorable_r,
            "max_favorable_r": max_favorable_r,
            "momentum_value": momentum_value,
            "candles": tuple(candles),
            "config": config,
            "favorability": favorability,
            "continuation_break": continuation_break,
            "barrier_room_ok": barrier_room_ok,
            "forward_barrier": forward_barrier,
            "pyramid_blocked_by_adverse_context": pyramid_blocked_by_adverse_context,
            "trend_alive": trend_alive,
            "retest_level_band": retest_level_band,
        },
        rows=rows,
    )


def classify_add_situations(frame: ManageFrame, **kwargs) -> Tuple[SituationFact, ...]:
    """Compatibility fact projection of :func:`evaluate_add_situations`."""
    return evaluate_add_situations(frame, **kwargs).facts


def pyramid_add_band(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: AddConfig,
    retest_level_band: Optional[Tuple[float, float]] = None,
) -> Optional[Tuple[float, float]]:
    """The PYRAMID dynamic add band = the recent pullback zone between structure and the mark.

    LONG: ``(latest confirmed swing low below mark, mark)`` — the add fills on a pullback toward the
    freshest support, worst-filling at the current mark (06 F2). SHORT mirrors: ``(mark, latest swing
    high above mark)``. Structure-anchored (no intuited magic): if no confirmed swing sits on the
    protective side, or the resulting band is degenerate, returns ``None`` (the service then journals
    a visible add-band skip rather than fabricating a band). ``candles`` must be closed bars.

    S6 (⑧-3): when a structural level sits behind the position (``retest_level_band`` — the SAME
    positional-role read the trail anchors to), that structure IS the pullback zone: LONG
    ``(band.lo, mark)`` / SHORT ``(mark, band.hi)``, with the structure edge CLIPPED to the
    protective side of ``current_stop`` (the secondary lane's nextafter pattern — quant F2: an
    unclipped ``band.lo`` below a ratcheted stop trips 06's F3 ``add_band_crosses_stop`` on every
    tick, silently disabling the very adds this band exists to enable). Structure-first beats the
    swing proxy (owner 요구 ②: 되돌림 허용폭을 구조 기준으로). ``None`` band = pre-S6 swing anchor,
    byte-identical.
    """
    if not candles:
        return None
    mark = frame.mark_price
    side = frame.position.side
    if retest_level_band is not None:
        lo, hi = retest_level_band
        stop = frame.position.current_stop
        if side is Side.LONG and math.isfinite(lo) and 0 < lo < mark:
            floor_edge = lo
            if stop is not None and math.isfinite(stop) and stop >= lo:
                floor_edge = math.nextafter(stop, math.inf)  # clip above the stop (quant F2)
            if floor_edge < mark:
                return (float(floor_edge), float(mark))
        elif side is Side.SHORT and math.isfinite(hi) and hi > mark > 0:
            ceil_edge = hi
            if stop is not None and math.isfinite(stop) and stop <= hi:
                ceil_edge = math.nextafter(stop, -math.inf)
            if ceil_edge > mark:
                return (float(mark), float(ceil_edge))
        # degenerate for this side (level not behind / stop swallowed the zone) -> swing fallback
    if side is Side.LONG:
        lows = confirmed_swing_lows(candles, config.swing_pivot_k)
        anchor = _latest_on_side(lows, below=mark)
        if anchor is None:
            return None
        low, high = anchor, mark
    else:
        highs = confirmed_swing_highs(candles, config.swing_pivot_k)
        anchor = _latest_on_side(highs, above=mark)
        if anchor is None:
            return None
        low, high = mark, anchor
    if not (math.isfinite(low) and math.isfinite(high) and 0 < low < high):
        return None
    return (float(low), float(high))


def _latest_on_side(
    pivots: Sequence[Tuple[int, float]], *, below: Optional[float] = None, above: Optional[float] = None
) -> Optional[float]:
    """Most recent confirmed pivot strictly on the requested side of the reference (newest first)."""
    for _index, price in reversed(pivots):
        if below is not None and price < below:
            return price
        if above is not None and price > above:
            return price
    return None


__all__ = [
    "ADD_CONFIRM_WINDOW_SECONDS_KEY",
    "PYRAMID_LEG_PREFIX",
    "PYRAMID_MAX_ADDS_KEY",
    "PYRAMID_PROOF_R_KEY",
    "PYRAMID_RETRACE_MAX_R_KEY",
    "PYRAMID_RETRACE_MIN_R_KEY",
    "SECONDARY_MAX_ADDS_KEY",
    "SECONDARY_MAX_CHASE_BAND_WIDTHS_KEY",
    "AddConfig",
    "PlannedAddLeg",
    "add_favorability",
    "classify_add_situations",
    "evaluate_add_situations",
    "proof_preserving_add_quantity_cap",
    "pyramid_add_band",
    "pyramid_permission",
]
