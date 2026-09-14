"""Per-position management charter — the birth-resolved thresholds of one position (S1).

WHAT THIS IS (설계 SSOT = ``01_flow_V3/08_manage/DESIGN_POSITION_TEAM.md`` §4).

The management BOOK (``app/bootstrap.ManageConfigs``) is ONE instance per runtime: every position on
every tick reads the same constants. This module is the second half of that contract — the
**charter**: each book threshold divided by (normalized to) the geometry the position was actually
born with, computed ONCE at the entry fill and frozen.

    charter_field = book_constant × f(birth observation)

``book_constant`` stays a single number and every ``f`` is a closed-form fixed function, so the
tunable surface does NOT grow with the number of positions (§7.1 자유도 회계): what changes is the
UNIT a threshold is expressed in, not its value. The three new normalization factors are pure
observations of the fill:

* ``kappa  = S / A_t``   — how many ATR the stop is (the core factor). Live measurement says 71% of
  entries are stopped by the POLICY floor, i.e. a fixed FRACTION of price, so "0.5R" means anywhere
  from 0.15 to 1.2 ATR depending on the symbol's volatility (§1.8).
* ``rho    = D_inv / S`` — structural room per unit of actual risk.
* ``phi    = C·E / S``   — round-trip cost per R (the same quantity 06 gates as ``entry_cost_r``).

and one derived census scalar:

* ``floor_r = floor / S``  — how much of one R the protective noise floor eats. The floor bounds how
  CLOSE a stop may sit to the mark, so a position with ``floor_r > 1`` cannot reach a break-even stop
  until it has earned ``floor_r`` of R (and its trail's first improvement over the entry stop needs
  ``favorable_r > floor_r − 1``). ``floor_no_improvement`` was the #1 live ratchet blocker at 48%.
  MEASURED only — the noise floor VALUE is not touched (07-22 스톱압착 참사의 정당한 수정 — 노브 왕복
  금지, §7.2), and it does NOT raise ``proof_r``: see the F3-1 판정 at :data:`_PROOF_R_MIN`.

  ⚠️ U15 (2026-09-14) CHANGED WHAT ``floor_r > 1`` IMPLIES — the scalar and its VALUE are unchanged,
  its reading is not. That census entry was right about the arithmetic (live: median 1.04R on the
  cost half alone, 41/79 entries above 1.0R, and only 2 of 18 give-back losers could reach the line)
  and the remedy it declined — turning the floor's knob back — stays declined. What U15 did instead
  is a REFERENCE correction: the cost half exists to guarantee "the exit pays for itself", which is a
  ``stop vs ENTRY`` property, so it may no longer hold a candidate that is ALREADY at/beyond
  ``payoff.net_breakeven_price`` on the loss side (``payoff._self_financing_floored_stop``). Break-even
  is therefore reachable at ``min_stop_atr_mult / kappa`` of R rather than at ``floor_r``; ABOVE that
  line the full floor still binds, and below it nothing moved. So ``floor_r`` remains the honest census
  of what the floor costs a position, but it is no longer the "stop advance cannot arm" signal.

IMMUTABILITY (§4.5). A charter is resolved once and never revised: the durable marker mechanism
writes it COALESCE first-write-wins, so a crash-retry keeps the first value. Adaptation to changing
conditions is the (later) Outlook's job, not a charter rewrite — otherwise two components decide the
same thing and no audit can say which won.

S2 (2026-07-27) WIRES THE CONSUMERS. The four ``effective_*`` resolvers at the bottom of this module
are the SINGLE source of the "charter if present, book value otherwise" rule that every consumer
follows, so the legacy fallback (``charter is None`` — a pre-slice row, an un-migrated weapon, an
uncomputable birth ATR) and the degenerate case (``kappa == kappa_ref`` ⇒ charter == book) travel the
SAME code path: that is what makes "the unit changed, not the value" a mechanical claim (§7.1-3)
rather than a promise. ``kappa``/``rho``/``phi``/``floor_r`` stay pure census — no threshold is
derived from them beyond ``kappa_scale``.

PURITY: no I/O, no clock, no env. Every input is a value the caller already read.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from typing import Optional, Tuple

from auto_trade.market_data.models import Timeframe, timeframe_seconds
from auto_trade.setup.models import (
    ExitStyle, ManagementCharterSpec, PriceBand, TargetSpec, ThesisKind,
)

# ── normalization anchors (NOT dials — see §7.1-b) ───────────────────────────────────────────────
# These are deliberately NOT registered in ``infra.config.NUMERIC_TUNING_KEYS``. Registering them
# would turn each into a search dimension, and the multiple-testing argument the charter rests on
# (Bailey·Borwein·López de Prado·Zhu 2014: N = ∏ values-searched-per-parameter) only holds while the
# normalizers are fixed by first principles. Same reason ``_DEFAULT_PROOF_R`` / ``min_stop_atr_mult``
# are intentionally unexposed today.
#
# ``_KAPPA_REF`` = 2.0 because the Turtle original places its initial stop at 2N (N = ATR) and adds a
# unit every +0.5N — the calibration our own ADD ladder already cites (``manage/adds.py``: "1R = 2N,
# so the units go on at +0.25R / +0.5R / +0.75R"). So "0.5R of proof" MEANS "one ATR of proof" only
# when the stop is 2 ATR wide; ``g(kappa)`` removes that illusion for every other stop.
_KAPPA_REF = 2.0
_G_MIN = 0.6
_G_MAX = 1.6
# Identity of the κ normalizer ``kappa_scale_for`` (2026-09-06). The excursion census folds this into
# its code digest so that editing any of the three constants re-estimates every coefficient instead
# of silently mixing two normalizations inside one cell quantile (safety S2-5).
KAPPA_SCALE_SIGNATURE = f"kappa_scale_for:ref={_KAPPA_REF}:g=[{_G_MIN},{_G_MAX}]"
# proof floor 0.25 = ``SignalExitConfig.giveback_floor_r`` (the giveback CONFIRMATION threshold): a
# proof threshold may never fall below the level at which a giveback is even acknowledged.
# proof ceiling 1.0 = ``SoftFactConfig.be_earn_r`` default (proof may never outgrow breakeven).
#
# 🔴 F3-1 판정 (S2, 2026-07-27) — THE NOISE FLOOR DOES NOT RAISE ``proof_r``. The design sketched an
# extra lower bound ``proof_r >= floor_r + giveback_floor_r``, which is REJECTED for three reasons,
# the first of which is decisive:
#   1. ``proof_r`` is ONE constant read by EIGHT consumers (trail arming, runner-slack tier, signal-exit
#      ratchet, pyramid gate, the proof-preserving add cushion, the lifecycle payoff core, the giveback
#      fact, the exit-substitute floor) and only ONE of them — the trail — is affected by the noise
#      floor at all. Raising it to clear the floor would distort the other seven for a defect none of
#      them has.
#   2. It is unsatisfiable inside this clamp for the very cohort it targets: the policy-floor cohort
#      measures ``floor_r ≈ 1.25``, so the bound demands ``proof_r >= 1.5`` — above the 1.0 ceiling —
#      and satisfying it would ARM THE RATCHET LATER on exactly the positions that already struggle to
#      ratchet (the opposite of the intent).
#   3. The design's own remedy for a floor-dominated position is not a threshold at all but a ROUTING
#      one (manage by partial-exit instead of by trail — ``outlook.trail_available``), which belongs to
#      the later Outlook slice.
# So the conflict is recorded, not coupled: ``floor_r`` is resolved at birth, journalled every tick
# (``manage/journal.py`` charter census) and therefore queryable — ``floor_r > 1`` IS the "the stop
# advance mechanism cannot arm on this entry" census signal, and no second flag is stored for a fact
# the stored scalar already carries.
_PROOF_R_MIN = 0.25
_PROOF_R_MAX = 1.0
# ``be_earn_r`` keeps the code's existing floor-lock (``soft_facts``: be_earn_r must STRICTLY exceed
# proof_r) but expressed as a RATIO — 1.5x, where the current constants are 1.0 vs 0.5 = 2x, so this
# is a conservative preservation, not a relaxation. Ceiling 2.0R bounds the unit conversion.
_BE_EARN_PROOF_RATIO = 1.5
_BE_EARN_R_MAX = 2.0
# LeBeau (1999, Traders Club Bulletin #35, 저자 1차 문서) profit-milestone ratchet: giveback
# tolerance is a MONOTONE FUNCTION OF ACHIEVED PROFIT (3 ATR → 1.5 ATR → 1.0 ATR → "as close as half
# an ATR"), not one constant per thesis. Only the SHAPE is adopted; the multiples are a
# forward-reweight prior (that bulletin carries zero performance statistics).
#
# 🔴 AND THE LADDER CARRIES A NOISE FLOOR (S2, 2026-07-27 — the R-vs-ATR unit constraint). Every cap
# this charter can produce — the birth cap AND every rung — is floored at ``noise_floor_atr_mult /
# kappa``, i.e. at the trail's OWN ATR noise buffer re-expressed in R. WHY: the cap is denominated in
# R while the noise it must clear is denominated in ATR, and the two only coincide at the Turtle
# anchor. If the giveback cap were SMALLER than the trail's own noise buffer, a retreat of exactly the
# size THIS SYSTEM DEFINES AS NOISE would be classified EXHAUSTION — the runner would lose its wide
# slack tier (the 07-25 missed_runner fix) and hand a P3 tighten the election on a pullback the
# protective floor would refuse to act on anyway. Measured arithmetic that forced this: in the
# unclamped kappa band the birth cap is exactly 1.0 ATR (0.5·g(kappa)·kappa), but rung 3 (×0.33) lands
# at 0.33 ATR — BELOW the 0.5 ATR buffer — and a policy-floor stop (kappa 0.5) reaches 0.13 ATR.
#
# ⚠️ THIS FLOOR IS NOT A TUNING KNOB. It invents no number: the multiple is the SAME
# ``noise_floor_atr_mult`` the protective floor already uses (injected via ``CharterBook``, sourced
# from ``PayoffConfig.min_stop_atr_mult`` — documented there as the same 0.5x the structure trail uses
# for its own buffer, ``trail_atr_buffer_mult``). It is a COHERENCE CONSTRAINT between two unit
# systems, and it mechanizes 대표님 도리: 되돌림 허용 폭은 구조/노이즈 기준이지 평단 기준이 아니다.
_GIVEBACK_LADDER = ((1.0, 1.0), (2.0, 0.6), (4.0, 0.33))
# The minimum favourable excursion at which a profit-barrier rejection may bank, kept at the CURRENT
# ratio (``ProfitBarrierConfig.profit_barrier_min_favorable_r`` 0.3 / proof 0.5 = 0.6) so the
# re-unitization preserves the existing ordering rather than inventing a level.
_BARRIER_BANK_PROOF_RATIO = 0.6
# ADD spacing = +0.5N of the Turtle original, measured from the previous fill. In R units that is
# 0.5/kappa, which is the whole point: the current ``pyramid_retrace_min_r`` 0.2R is 0.08 ATR — pure
# noise — on the 71% policy-floor cohort.
_ADD_SPACING_ATR_MULT = 0.5
# Turtle roll-up total risk: unit stops sit at 0.5N + 1.0N + 1.5N + 2.0N, i.e. 0.5N per unit, so a
# unit budget of n carries ~n × 0.5 R of add risk. Recorded so a unit COUNT can never quietly grow
# the risk (the widely repeated "worst case 2%" ignores the roll-up; the original is ~5%).
_ADD_RISK_R_PER_UNIT = 0.5
# S7 SignalFlow horizon, in THESIS bars (설계 §5.3: "창 w 는 charter 가 소유한다 — thesis TF × 20봉").
# A bar count, not a wall duration, for the same reason ``min_bars`` / ``stall_bars`` are: "20 bars"
# means the same thing to a 3m scalp (1h) and a 1h swing (20h), while "1 hour" would mean 20 bars to
# one and 1 bar to the other. ⚠️ It is a forward-tuning PRIOR (§5.3's own honesty note: z_ref, k and
# this multiple are confirmed only once the arrival distribution exists), which is why S7 records the
# window's CONTENTS and no threshold is derived from it here.
_SIGNAL_WINDOW_BARS = 20
#: 관리 레인이 봉을 세는 cadence. 08 의 **시간 다이얼**(``PayoffConfig.min_seconds_before_breakeven``
#: / ``AddConfig.add_confirm_window_seconds``)이 봉 수를 파생할 때 나누는 값이고, 이 계층이 선언한다
#: — ``manage`` 는 ``app`` 을 import 할 수 없기 때문이다(계층 역전). 조립 루트의
#: ``app/bootstrap._MANAGE_CANDLE_TIMEFRAME`` 와 같아야 하고, 다이얼 키 문자열과 같은 규약으로
#: 계약 테스트가 둘을 잠근다(``tests/auto_trade/position/test_dial_registry.py``).
MANAGE_TIMEFRAME = Timeframe.M3


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


def kappa_scale_for(kappa: float) -> float:
    """``g(kappa)`` — the charter's stop-width re-unitization, clamped to ``[_G_MIN, _G_MAX]``.

    ONE definition for two readers (2026-09-06, quant S2-4 κ 정규화 분모): the charter applies it
    at birth (``resolve_management_charter``), and the excursion census
    (``learn/exit_review`` → ``learn/excursion_stats``) re-derives the SAME value from the birth
    ``charter_kappa`` the decision journal carries, so a closed position's realized give-back can
    be divided by its own κ scaling before it enters the cell quantile. Without that division the
    cohort quantile already carried the average κ scaling and the charter multiplied ``kappa_scale``
    in a second time (the double count the product clamp was holding down).
    """
    value = float(kappa)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError("kappa must be finite and positive")
    return _clamp(_KAPPA_REF / value, _G_MIN, _G_MAX)


@dataclass(frozen=True)
class CharterBook:
    """The ONE set of book constants a charter normalizes (composition-root supplied).

    Deliberately a flat record of scalars rather than an import of the 08 config dataclasses: this
    module must stay importable by ``manage/ports.py`` (which ``manage/payoff.py`` imports), so it
    may not import the configs back. The composition root — the single place that already owns
    ``ManageConfigs`` — fills it, which also keeps ONE source per constant (no second default here).
    """

    proof_r: float
    giveback_cap_r: float
    be_earn_r: float
    min_bars_before_breakeven: int
    noise_floor_atr_mult: float
    noise_floor_fee_mult: float
    round_trip_cost_fraction: float
    manage_timeframe_seconds: int

    def __post_init__(self) -> None:
        for name in (
            "proof_r",
            "giveback_cap_r",
            "be_earn_r",
            "noise_floor_atr_mult",
            "noise_floor_fee_mult",
            "round_trip_cost_fraction",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a real number")
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name in ("min_bars_before_breakeven", "manage_timeframe_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")


@dataclass(frozen=True)
class AddLadderPlan:
    """The declared ADD plan of one position — units, spacing, relative sizes, risk budget.

    Quantities are NOT here and never will be: 06 owns every absolute size (min-combine). The
    charter declares HOW MANY units may go on, HOW FAR APART, at WHAT RELATIVE size, and the TOTAL
    add risk those units are allowed to represent.
    """

    units: int
    spacing_atr_mult: float
    spacing_r: float
    size_ratios: Tuple[float, ...]
    total_risk_r: float
    favorable_ceiling_r: float

    def __post_init__(self) -> None:
        if isinstance(self.units, bool) or not isinstance(self.units, int) or self.units < 0:
            raise ValueError("add ladder units must be a non-negative integer")
        if len(self.size_ratios) != self.units:
            raise ValueError("add ladder size ratios must match the unit budget")
        for name in ("spacing_atr_mult", "spacing_r", "total_risk_r", "favorable_ceiling_r"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        # S5 (quant REFUTE S2-4): spacing gates a risk increase — 0 would mean "add at a new high".
        if self.spacing_r <= 0 or self.spacing_atr_mult <= 0:
            raise ValueError("add ladder spacing must be strictly positive")
        ratios = tuple(float(item) for item in self.size_ratios)
        if any(not math.isfinite(item) or item <= 0 for item in ratios):
            raise ValueError("add ladder size ratios must be finite and positive")
        if any(later > earlier for earlier, later in zip(ratios, ratios[1:])):
            raise ValueError("add ladder size ratios must be non-increasing (anti-martingale)")
        object.__setattr__(self, "size_ratios", ratios)


@dataclass(frozen=True)
class PositionManagementCharter:
    """One position's frozen management thresholds + the birth census that produced them.

    ``kappa`` / ``rho`` / ``phi`` / ``floor_r`` are the CENSUS half: they are recorded so the S2
    rewiring can be based on the measured distribution of "how many ATR is this stop" and "how much
    of R does the noise floor eat" instead of an intuited number. The remaining fields are the
    resolved thresholds; nothing reads them for a decision in this slice.
    """

    version: int
    thesis_kind: ThesisKind
    exit_style: ExitStyle
    thesis_timeframe: str
    # birth observation
    entry_price: float
    stop_distance: float
    thesis_atr: float
    invalidation_distance: float
    round_trip_cost_fraction: float
    # census normalizers
    kappa: float
    rho: float
    phi: float
    volatility_ratio: float
    floor_r: float
    kappa_scale: float
    # resolved thresholds
    proof_r: float
    giveback_cap_r: float
    giveback_ladder: Tuple[Tuple[float, float], ...]
    be_earn_r: float
    min_bars: int
    stall_bars: int
    barrier_bank_min_favorable_r: float
    add_ladder: AddLadderPlan
    kind_giveback_mult: float
    kind_giveback_sample_count: int

    second_entry: str = "NONE"
    tp1_target: Optional[TargetSpec] = None
    runner_policy: str = "structure_trail"

    @property
    def breakeven_min_r(self) -> float:
        """Scenario-declared R threshold; retain the durable be_earn_r field name."""
        return self.be_earn_r

    def __post_init__(self) -> None:
        if not isinstance(self.thesis_kind, ThesisKind):
            raise ValueError("thesis_kind must be a ThesisKind")
        if not isinstance(self.exit_style, ExitStyle):
            raise ValueError("exit_style must be an ExitStyle")
        if not isinstance(self.add_ladder, AddLadderPlan):
            raise ValueError("add_ladder must be an AddLadderPlan")
        if self.second_entry not in {"NONE", "PULLBACK_ADD", "PYRAMID_ADD", "BOTH"}:
            raise ValueError("invalid second_entry declaration")
        if self.tp1_target is not None and not isinstance(self.tp1_target, TargetSpec):
            raise ValueError("tp1_target must be a TargetSpec or None")
        if not isinstance(self.runner_policy, str) or not self.runner_policy.strip():
            raise ValueError("runner_policy must be non-empty")
        for name in (
            "entry_price",
            "stop_distance",
            "thesis_atr",
            "round_trip_cost_fraction",
            "kappa",
            "phi",
            "volatility_ratio",
            "floor_r",
            "kappa_scale",
            "proof_r",
            "giveback_cap_r",
            "be_earn_r",
            "barrier_bank_min_favorable_r",
        ):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name in ("invalidation_distance", "rho"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        for name in ("version", "min_bars", "stall_bars"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")
        if self.kind_giveback_sample_count < 0:
            raise ValueError("kind_giveback_sample_count must be non-negative")
        ladder = tuple(
            (float(peak), float(mult)) for peak, mult in self.giveback_ladder
        )
        if not ladder:
            raise ValueError("giveback_ladder must be non-empty")
        for peak, mult in ladder:
            if not math.isfinite(peak) or peak <= 0 or not math.isfinite(mult) or mult <= 0:
                raise ValueError("giveback_ladder entries must be finite and positive")
        if any(later <= earlier for earlier, later in zip(
            [peak for peak, _ in ladder], [peak for peak, _ in ladder][1:]
        )):
            raise ValueError("giveback_ladder peaks must be strictly increasing")
        object.__setattr__(self, "giveback_ladder", ladder)


# 2 (S2, 2026-07-27): the giveback cap + every ladder rung gained the ATR noise floor (see
# :data:`_GIVEBACK_LADDER`). The KEY SET is unchanged and nothing branches on this number — it exists so
# an offline reader can tell a version-1 document (ladder as written by S1, un-floored) from a floored
# one instead of having to infer it from the values.
# 3: scenario-declared BE, second-entry permission and entry payoff, frozen at birth.
CHARTER_VERSION = 3


def resolve_management_charter(
    spec: ManagementCharterSpec,
    book: CharterBook,
    *,
    entry_price: float,
    stop_distance: float,
    invalidation_boundary: float,
    kind_sample_count: int = 0,
    kind_credibility_k: Optional[float] = None,
    measured_giveback_mult: Optional[float] = None,
) -> Optional[PositionManagementCharter]:
    """Resolve ``spec`` against the geometry this position actually opened with (§4.2).

    ``stop_distance`` is the per-unit risk the ENTRY order was approved with
    (``initial_risk_cash / order_quantity`` — the SAME denominator ``favorable_r`` uses; the R
    denominator is not touched by this slice, R-UNIT-1 반증 존중). ``entry_price`` is the average
    fill. ``invalidation_boundary`` is the scenario's hard boundary, carried by the intent.

    Returns ``None`` when the geometry cannot be normalized (non-finite / non-positive input): a
    position then simply has no charter, which is the same state as every legacy row and is
    behaviour-identical.

    ``kind_sample_count`` is the credibility-adjusted number of CLOSED positions this position's
    category is judged on at birth. The category multiplier is a shrinkage estimate rather than a
    fixed coefficient (§7.1: ``h = 1 + (h_raw − 1)·n/(n+k)``, Hodges·Sargent / Gelman partial
    pooling — the same ``n/(n+k)`` credibility form this project already uses). With no sample
    source wired ``n = 0`` ⇒ ``h ≡ 1.0`` ⇒ the global book value, so the declared ``h_raw`` is
    RECORDED (``kind_giveback_mult``) without moving any threshold — byte-identical to a pre-M-C
    position, and that is the DEGENERATE ARM this slice keeps exercised by construction.

    ``kind_credibility_k`` is the MEASURED credibility constant that goes with that count
    (``learn/calibration.derive_shrinkage_k``, EPV/VHM off the closed-position ledger). It is never
    chosen here: a non-zero count without a measured k raises rather than falling back to a number
    somebody liked.

    ``measured_giveback_mult`` REPLACES the spec's declared ``kind_giveback_mult`` as ``h_raw`` when
    the cell's own closed positions have measured one (M-C —
    ``learn/excursion_stats.giveback_mult_raw``: the cell's κ-NORMALIZED q75 realized give-back over the book cap,
    the same quantity in the same unit). The spec value is a forward-reweight PRIOR with no
    statistics behind it (``scenario/models.ManagementCharterSpec.kind_giveback_mult``), so measured
    evidence for this exact cell outranks it; with no measurement the prior stands, and with no
    sample count NEITHER moves the threshold. ``h_raw`` (whichever won) is what gets recorded as
    ``kind_giveback_mult``, so the durable census always says which coefficient produced the cap.

    The resulting multiplier is clamped into ``[_G_MIN, _G_MAX]`` — the SAME band ``kappa_scale``
    is saturated to, invented for neither: an evidence-driven re-unitization may re-express the book
    cap, it may not replace it, and the clamp is what stops a censored/noisy quantile (see the
    measurement-feedback note in ``learn/excursion_stats``) from walking the cap away. At the
    degenerate ``h = 1.0`` the clamp is the identity.
    """
    if not isinstance(spec, ManagementCharterSpec):
        raise TypeError("spec must be a ManagementCharterSpec")
    if not isinstance(book, CharterBook):
        raise TypeError("book must be a CharterBook")
    if isinstance(kind_sample_count, bool) or not isinstance(kind_sample_count, int):
        raise TypeError("kind_sample_count must be an int")
    if kind_sample_count < 0:
        raise ValueError("kind_sample_count must be non-negative")
    if measured_giveback_mult is not None:
        if isinstance(measured_giveback_mult, bool) or not isinstance(
            measured_giveback_mult, (int, float)
        ):
            raise TypeError("measured_giveback_mult must be a real number or None")
        if not math.isfinite(measured_giveback_mult) or measured_giveback_mult <= 0:
            raise ValueError("measured_giveback_mult must be finite and positive")
    for value in (entry_price, stop_distance, invalidation_boundary):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value) or value <= 0:
            return None

    entry = float(entry_price)
    stop = float(stop_distance)
    atr = spec.thesis_atr
    cost = book.round_trip_cost_fraction

    kappa = stop / atr
    rho = abs(entry - float(invalidation_boundary)) / stop
    phi = cost * entry / stop
    volatility_ratio = atr / entry
    if not all(math.isfinite(item) for item in (kappa, rho, phi, volatility_ratio)):
        return None
    if kappa <= 0:
        return None

    # g(kappa): a TIGHT stop (small kappa) demands MORE proof, a wide one less — the direction that
    # removes the "0.5R of a policy-floor stop is 0.15 ATR = noise" illusion.
    kappa_scale = kappa_scale_for(kappa)
    # floor_r = noise_floor_distance / stop, written out in normalized terms:
    #   cost half      mark·cost·fee_mult / S  = phi · fee_mult   (mark == entry at birth)
    #   volatility half ATR·atr_mult / S       = atr_mult / kappa
    floor_r = max(phi * book.noise_floor_fee_mult, book.noise_floor_atr_mult / kappa)

    proof_r = _clamp(book.proof_r * kappa_scale, _PROOF_R_MIN, _PROOF_R_MAX)
    # h_raw = the cell's MEASURED coefficient when one exists, else the spec's declared prior. At
    # ``n = 0`` the measurement carries ZERO weight, so the spec prior is what actually produced this
    # cap and is what gets recorded — which also makes the degenerate arm byte-identical to a
    # pre-M-C charter UNCONDITIONALLY, not merely when the caller remembers to pass nothing.
    kind_giveback_mult = (
        spec.kind_giveback_mult
        if measured_giveback_mult is None or kind_sample_count == 0
        else float(measured_giveback_mult)
    )
    kind_mult = _clamp(
        1.0
        + (kind_giveback_mult - 1.0)
        * _shrinkage_weight(kind_sample_count, kind_credibility_k),
        _G_MIN,
        _G_MAX,
    )
    # The ATR noise floor of the giveback cap, in R: the volatility half of ``floor_r`` above, i.e. the
    # trail's own noise buffer measured in this position's R. Applied to the birth cap AND to every
    # ladder rung so NO cap this charter can ever hand a consumer sits inside the band the system
    # itself calls noise (see :data:`_GIVEBACK_LADDER` for the arithmetic that forced it). It is a
    # unit-coherence constraint, not a dial — the multiple is the injected ``noise_floor_atr_mult``.
    giveback_noise_floor_r = book.noise_floor_atr_mult / kappa
    # PRODUCT CLAMP (2026-09-05 quant S2-4 / safety S2-5; κ 분모 교정 2026-09-06). ``kind_mult`` is
    # formed from the cell's κ-NORMALIZED give-back quantile — each closed position's
    # ``peak_giveback_r`` divided by its OWN birth ``kappa_scale`` before the quantile
    # (``learn/excursion_stats.PositionExcursion.peak_giveback_norm_r``, sourced from the decision
    # journal's ``charter_kappa`` through ``kappa_scale_for``) — so the quantile no longer carries
    # the cohort's average ``g(κ)`` and multiplying ``kappa_scale`` here applies ``g`` exactly ONCE.
    # HONEST RESIDUAL (quant/safety REFUTE 2026-09-06): ``g`` is not the whole birth cap. Where the
    # ATR noise floor ``noise_floor_atr_mult / κ`` is the BINDING cap (κ below ~0.625 with the live
    # book 0.5 / floor 0.5 — the policy-floor cohort this module's header says is ~71% of entries), or
    # where the product clamp saturates (κ outside [1.25, 3.33]) or ``kind_mult`` != 1, the realized
    # give-back was censored at a bound that is NOT proportional to ``g``, so dividing by ``g`` leaves
    # a residual 1/κ dependence (a κ=0.4 position's 0.5-ATR give-back normalizes to 0.78 vs 0.25
    # κ-free). The exact normalizer is the position's OWN cap ratio ``giveback_cap_r_i / book`` — a
    # birth fact the charter document carries but the decision journal does not yet; recording it
    # there is the follow-up. Until then ``kind_mult`` is a first-order correction, honest for the
    # in-band cohort and documented-biased for the floor-bound one.
    # The product is still held to the ``[_G_MIN, _G_MAX]`` band each factor honours: that is now
    # purely the CEILING POLICY ("an evidence-driven re-unitization may re-express the book cap, it
    # may not replace it" — the reachable ceiling stays ``1.6 x book``, where it was before the
    # coefficient was wired), not a stopgap for a counting error. Widening it to ``2.56 x`` is a
    # 대표님 policy decision, not an arithmetic consequence. With ``kind_mult`` == 1 this is
    # byte-identical to the pre-coefficient charter.
    giveback_cap_r = max(
        book.giveback_cap_r * _clamp(kind_mult * kappa_scale, _G_MIN, _G_MAX),
        giveback_noise_floor_r,
    )
    giveback_ladder = tuple(
        (proof_r * peak_mult, max(giveback_cap_r * cap_mult, giveback_noise_floor_r))
        for peak_mult, cap_mult in _GIVEBACK_LADDER
    )
    be_earn_r = spec.breakeven_min_r

    thesis_seconds = timeframe_seconds(Timeframe(spec.thesis_timeframe))
    # A "3 bar" protection delay currently counts MANAGE-tick bars (3m), so a swing weapon is
    # unprotected-by-policy for 9 minutes and a 3m scalp for a third of its life. Converting to
    # thesis-TF bars makes "3 bars" MEAN the same thing for every weapon — a unit correction, not a
    # value change. Time thresholds stay in BARS and are never multiplied by ATR: for a ±k·sigma
    # barrier the expected first-passage time is k² bars independent of sigma, so a price threshold
    # already carries the volatility normalization (López de Prado's triple barrier likewise scales
    # the horizontal barriers by volatility and the vertical one not at all).
    min_bars = max(
        2,
        math.ceil(
            book.min_bars_before_breakeven * thesis_seconds / book.manage_timeframe_seconds
        ),
    )
    stall_bars = max(1, math.ceil(spec.max_holding_seconds / thesis_seconds))

    ratios = spec.add_size_ratios
    add_ladder = AddLadderPlan(
        units=spec.add_units,
        spacing_atr_mult=_ADD_SPACING_ATR_MULT,
        spacing_r=_ADD_SPACING_ATR_MULT / kappa,
        size_ratios=ratios,
        total_risk_r=spec.add_units * _ADD_RISK_R_PER_UNIT,
        # ⑧-1 (F-4 주석 정정, B5 감사): DECLARATION, not enforcement — no sizing/gating consumer
        # reads ``size_ratios``/``total_risk_r``/``favorable_ceiling_r`` today (census-only fields
        # in the charter digest). The runtime bound actually enforced is the cushion cap's giveback
        # dilution solve (``adds.proof_preserving_add_quantity_cap``); wiring these declarations
        # into min-combine is a separate judged slice (intake 원장 B5 F-3).
        favorable_ceiling_r=proof_r + giveback_cap_r,
    )

    return PositionManagementCharter(
        version=CHARTER_VERSION,
        thesis_kind=spec.thesis_kind,
        exit_style=spec.exit_style,
        thesis_timeframe=spec.thesis_timeframe,
        entry_price=entry,
        stop_distance=stop,
        thesis_atr=atr,
        invalidation_distance=abs(entry - float(invalidation_boundary)),
        round_trip_cost_fraction=cost,
        kappa=kappa,
        rho=rho,
        phi=phi,
        volatility_ratio=volatility_ratio,
        floor_r=floor_r,
        kappa_scale=kappa_scale,
        proof_r=proof_r,
        giveback_cap_r=giveback_cap_r,
        giveback_ladder=giveback_ladder,
        be_earn_r=be_earn_r,
        min_bars=min_bars,
        stall_bars=stall_bars,
        barrier_bank_min_favorable_r=proof_r * _BARRIER_BANK_PROOF_RATIO,
        add_ladder=add_ladder,
        kind_giveback_mult=kind_giveback_mult,
        kind_giveback_sample_count=kind_sample_count,
        second_entry=spec.second_entry,
        tp1_target=spec.tp1_target,
        runner_policy=spec.runner_policy,
    )


def _shrinkage_weight(sample_count: int, credibility_k: Optional[float]) -> float:
    """Partial-pooling weight ``n/(n+k)`` for a category coefficient.

    ``n = 0`` is 0.0 for every ``k``, so the un-wired case needs no constant at all and collapses to
    the global book value (byte-identical to every pre-M-C position). A non-zero count REQUIRES its
    ``k``, and the constant is still not chosen here: it is the MEASURED Bühlmann-Straub credibility
    (``learn/calibration.derive_shrinkage_k`` — EPV/VHM off the closed-position ledger) that the
    caller reads together with the sample count. A count without a measurable k fails loudly rather
    than silently defaulting to a fabricated one, which is exactly the guarantee the S1 version of
    this function gave; what changed is that the ledger can now measure k, not that one was invented.
    """
    if sample_count == 0:
        return 0.0
    if (
        credibility_k is None
        or isinstance(credibility_k, bool)
        or not isinstance(credibility_k, (int, float))
        or not math.isfinite(float(credibility_k))
        or float(credibility_k) <= 0.0
    ):
        raise ValueError(
            "a non-zero category sample count needs a MEASURED credibility constant k "
            "(learn/calibration.derive_shrinkage_k); none was supplied"
        )
    return sample_count / (sample_count + float(credibility_k))


def charter_payload(charter: PositionManagementCharter) -> dict:
    """Canonical jsonable mapping of a charter (deterministic key set, byte-stable)."""
    return {
        "version": charter.version,
        "thesis_kind": charter.thesis_kind.value,
        "exit_style": charter.exit_style.value,
        "thesis_timeframe": charter.thesis_timeframe,
        "entry_price": charter.entry_price,
        "stop_distance": charter.stop_distance,
        "thesis_atr": charter.thesis_atr,
        "invalidation_distance": charter.invalidation_distance,
        "round_trip_cost_fraction": charter.round_trip_cost_fraction,
        "kappa": charter.kappa,
        "rho": charter.rho,
        "phi": charter.phi,
        "volatility_ratio": charter.volatility_ratio,
        "floor_r": charter.floor_r,
        "kappa_scale": charter.kappa_scale,
        "proof_r": charter.proof_r,
        "giveback_cap_r": charter.giveback_cap_r,
        "giveback_ladder": [[peak, mult] for peak, mult in charter.giveback_ladder],
        "be_earn_r": charter.be_earn_r,
        "min_bars": charter.min_bars,
        "stall_bars": charter.stall_bars,
        "barrier_bank_min_favorable_r": charter.barrier_bank_min_favorable_r,
        "add_units": charter.add_ladder.units,
        "add_spacing_atr_mult": charter.add_ladder.spacing_atr_mult,
        "add_spacing_r": charter.add_ladder.spacing_r,
        "add_size_ratios": list(charter.add_ladder.size_ratios),
        "add_total_risk_r": charter.add_ladder.total_risk_r,
        "add_favorable_ceiling_r": charter.add_ladder.favorable_ceiling_r,
        "kind_giveback_mult": charter.kind_giveback_mult,
        "kind_giveback_sample_count": charter.kind_giveback_sample_count,
        **({
            "second_entry": charter.second_entry,
            "tp1_target": None if charter.tp1_target is None else asdict(charter.tp1_target),
            "runner_policy": charter.runner_policy,
        } if charter.version >= 3 else {}),
    }


def serialize_charter(charter: PositionManagementCharter) -> str:
    """Serialize a charter to a deterministic JSON string (the durable ``charter_json``)."""
    return json.dumps(
        charter_payload(charter), sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def charter_digest(charter: PositionManagementCharter) -> str:
    """sha256 of the canonical serialization — the audit/replay link for this charter."""
    return hashlib.sha256(serialize_charter(charter).encode()).hexdigest()


#: The charter schemas this build understands. A document stamped by a NEWER writer (or a tampered
#: version) is not "probably compatible": it may carry a field whose meaning changed, so it is refused
#: and the position falls back to the book — the same state as a legacy row.
SUPPORTED_CHARTER_VERSIONS = frozenset(range(1, CHARTER_VERSION + 1))
#: Relative tolerance for the derived-identity checks below (float round-trip through JSON).
_VALIDATION_REL_TOL = 1e-9


def validate_charter(
    charter: PositionManagementCharter, *, noise_floor_atr_mult: float
) -> Optional[str]:
    """``None`` when this charter satisfies every invariant its writer guarantees, else the REASON.

    WHY A READER-SIDE GATE (FIX-2, 2026-07-27). ``deserialize_charter`` only proves a document is
    well-FORMED; the dataclass validators only prove each field is individually finite/positive. A
    document that is merely PARSEABLE — ``version: 99``, ``be_earn_r: 0.01`` under a 0.5 proof bar, a
    giveback cap of 999, an INCREASING ladder — would otherwise be trusted by the P3 protection lane and
    the P5 add lane, which is worse than having no charter at all: the thresholds it distorts are the
    ones that decide when a stop advances and when a unit goes on. A charter is durable, migrated, and
    written by a build that may not be this build, so the reader re-checks what the writer promised.

    EVERY RULE HERE MIRRORS A WRITER CLAMP AND SHARES ITS CONSTANT (no second source of truth):
    ``resolve_management_charter`` clamps ``proof_r`` into ``[_PROOF_R_MIN, _PROOF_R_MAX]``,
    ``kappa_scale`` into ``[_G_MIN, _G_MAX]``, ``be_earn_r`` into
    ``[proof_r x _BE_EARN_PROOF_RATIO, _BE_EARN_R_MAX]``, derives ``barrier_bank_min_favorable_r``,
    ``add_ladder.spacing_atr_mult`` / ``total_risk_r`` / ``favorable_ceiling_r`` from fixed factors, and
    floors every giveback cap at the trail's ATR noise buffer. ``noise_floor_atr_mult`` is INJECTED for
    that last rule exactly as it is injected into the writer (``CharterBook.noise_floor_atr_mult`` <-
    ``PayoffConfig.min_stop_atr_mult``), so the two sides cannot drift apart.

    The ATR-floor rule is scoped to ``version >= 2`` because that is the version that introduced it: a
    v1 document is held to what ITS writer promised, not to a later invariant (an anachronistic check
    would demote a coherent v1 row to a book fallback that is no less sub-noise).
    """
    if charter.version not in SUPPORTED_CHARTER_VERSIONS:
        return f"unsupported_version:{charter.version}"
    if not _PROOF_R_MIN <= charter.proof_r <= _PROOF_R_MAX:
        return f"proof_r_out_of_band:{charter.proof_r}"
    if not _G_MIN <= charter.kappa_scale <= _G_MAX:
        return f"kappa_scale_out_of_band:{charter.kappa_scale}"
    if not math.isclose(
        charter.kappa,
        charter.stop_distance / charter.thesis_atr,
        rel_tol=_VALIDATION_REL_TOL,
    ):
        return "kappa_inconsistent_with_geometry"
    if charter.version < 3 and charter.be_earn_r < charter.proof_r * _BE_EARN_PROOF_RATIO:
        return f"be_earn_r_below_proof_ratio:{charter.be_earn_r}"
    if charter.version < 3 and charter.be_earn_r > _BE_EARN_R_MAX:
        return f"be_earn_r_above_ceiling:{charter.be_earn_r}"
    if not math.isclose(
        charter.barrier_bank_min_favorable_r,
        charter.proof_r * _BARRIER_BANK_PROOF_RATIO,
        rel_tol=_VALIDATION_REL_TOL,
    ):
        return "barrier_bank_threshold_not_derived_from_proof"
    if charter.min_bars < 2:
        return f"min_bars_below_floor:{charter.min_bars}"
    # Ladder: rung peaks are the proof multiples the writer used, caps are NON-INCREASING (tolerance
    # only ever tightens with achieved profit), and no cap sits inside the trail's own noise buffer.
    expected_peaks = [charter.proof_r * peak_mult for peak_mult, _ in _GIVEBACK_LADDER]
    if len(charter.giveback_ladder) != len(_GIVEBACK_LADDER):
        return f"ladder_arity:{len(charter.giveback_ladder)}"
    caps = [cap for _, cap in charter.giveback_ladder]
    for expected, (peak, _) in zip(expected_peaks, charter.giveback_ladder):
        if not math.isclose(peak, expected, rel_tol=_VALIDATION_REL_TOL):
            return "ladder_peaks_not_derived_from_proof"
    if any(later > earlier for earlier, later in zip(caps, caps[1:])):
        return "ladder_caps_increase_with_profit"
    if caps[0] > charter.giveback_cap_r * (1.0 + _VALIDATION_REL_TOL):
        return f"ladder_first_rung_above_birth_cap:{caps[0]}"
    if charter.version >= 2:
        floor_r = noise_floor_atr_mult / charter.kappa
        if charter.giveback_cap_r < floor_r * (1.0 - _VALIDATION_REL_TOL):
            return f"giveback_cap_inside_noise_buffer:{charter.giveback_cap_r}"
        if min(caps) < floor_r * (1.0 - _VALIDATION_REL_TOL):
            return f"ladder_cap_inside_noise_buffer:{min(caps)}"
    ladder = charter.add_ladder
    if not math.isclose(
        ladder.spacing_atr_mult, _ADD_SPACING_ATR_MULT, rel_tol=_VALIDATION_REL_TOL
    ):
        return f"add_spacing_not_turtle:{ladder.spacing_atr_mult}"
    if charter.add_ladder.spacing_r <= 0 or not math.isclose(
        charter.add_ladder.spacing_r,
        charter.add_ladder.spacing_atr_mult / charter.kappa,
        rel_tol=_VALIDATION_REL_TOL,
    ):
        # S5 (quant REFUTE S2-4): spacing_r gates a RISK INCREASE now, so the reader re-checks the
        # writer's derivation like every other live threshold (0 would mean "add at a new high").
        return "add_spacing_not_derived_from_kappa"
    if not math.isclose(
        ladder.total_risk_r,
        ladder.units * _ADD_RISK_R_PER_UNIT,
        rel_tol=_VALIDATION_REL_TOL,
        abs_tol=_VALIDATION_REL_TOL,
    ):
        return f"add_risk_budget_not_derived_from_units:{ladder.total_risk_r}"
    if not math.isclose(
        ladder.favorable_ceiling_r,
        charter.proof_r + charter.giveback_cap_r,
        rel_tol=_VALIDATION_REL_TOL,
    ):
        return "add_favorable_ceiling_not_derived"
    return None


def load_charter(
    document: Optional[str], *, noise_floor_atr_mult: float
) -> Tuple[Optional[PositionManagementCharter], Optional[str]]:
    """Decode + validate a durable charter document: ``(charter, None)`` or ``(None, reason)``.

    The ONE reader path (the app lane wraps this with its logging). ``document is None`` is the ordinary
    absence and yields ``(None, None)`` — no reason, nothing to report. Anything undecodable or
    invariant-violating yields a REASON so the demotion to book thresholds is announced rather than
    silent: a position quietly managed by different thresholds than its journal implies is the class of
    defect this gate exists to prevent.
    """
    if document is None:
        return None, None
    try:
        charter = deserialize_charter(document)
    except Exception as exc:  # noqa: BLE001 — any malformed document is one rejection class
        return None, f"undecodable:{type(exc).__name__}"
    reason = validate_charter(charter, noise_floor_atr_mult=noise_floor_atr_mult)
    if reason is not None:
        return None, reason
    return charter, None


def deserialize_charter(encoded: str) -> PositionManagementCharter:
    """Reconstruct a charter from :func:`serialize_charter` output (round-trip inverse).

    Decoding ONLY — a decoded charter is not yet a trusted one. Durable documents go through
    :func:`load_charter`, which adds the invariant gate (:func:`validate_charter`).
    """
    payload = json.loads(encoded)
    target = payload["tp1_target"] if int(payload["version"]) >= 3 else None
    return PositionManagementCharter(
        version=int(payload["version"]),
        thesis_kind=ThesisKind(payload["thesis_kind"]),
        exit_style=ExitStyle(payload["exit_style"]),
        thesis_timeframe=payload["thesis_timeframe"],
        entry_price=float(payload["entry_price"]),
        stop_distance=float(payload["stop_distance"]),
        thesis_atr=float(payload["thesis_atr"]),
        invalidation_distance=float(payload["invalidation_distance"]),
        round_trip_cost_fraction=float(payload["round_trip_cost_fraction"]),
        kappa=float(payload["kappa"]),
        rho=float(payload["rho"]),
        phi=float(payload["phi"]),
        volatility_ratio=float(payload["volatility_ratio"]),
        floor_r=float(payload["floor_r"]),
        kappa_scale=float(payload["kappa_scale"]),
        proof_r=float(payload["proof_r"]),
        giveback_cap_r=float(payload["giveback_cap_r"]),
        giveback_ladder=tuple(
            (float(peak), float(mult)) for peak, mult in payload["giveback_ladder"]
        ),
        be_earn_r=float(payload["be_earn_r"]),
        min_bars=int(payload["min_bars"]),
        stall_bars=int(payload["stall_bars"]),
        barrier_bank_min_favorable_r=float(payload["barrier_bank_min_favorable_r"]),
        add_ladder=AddLadderPlan(
            units=int(payload["add_units"]),
            spacing_atr_mult=float(payload["add_spacing_atr_mult"]),
            spacing_r=float(payload["add_spacing_r"]),
            size_ratios=tuple(float(item) for item in payload["add_size_ratios"]),
            total_risk_r=float(payload["add_total_risk_r"]),
            favorable_ceiling_r=float(payload["add_favorable_ceiling_r"]),
        ),
        kind_giveback_mult=float(payload["kind_giveback_mult"]),
        kind_giveback_sample_count=int(payload["kind_giveback_sample_count"]),
        second_entry=payload["second_entry"] if int(payload["version"]) >= 3 else "NONE",
        tp1_target=None if target is None else TargetSpec(
            target_id=target["target_id"], anchor_id=target["anchor_id"],
            band=PriceBand(**target["band"]), exit_frac=target["exit_frac"],
        ),
        runner_policy=payload["runner_policy"] if int(payload["version"]) >= 3 else "structure_trail",
    )


# ── S2 consumer resolvers ────────────────────────────────────────────────────────────────────────
# ONE place decides "charter value or book value" for every consumer. Each takes the charter the frame
# carries (``None`` = a legacy row / no declared thesis / an uncomputable birth ATR) and the book
# constant that consumer owns, and returns the value to use THIS tick. Keeping the rule here rather
# than at eight call sites is what makes the legacy fallback and the degenerate identity ONE code path
# (§7.1-3) — and what stops the constant from silently forking again.


def effective_proof_r(
    charter: Optional[PositionManagementCharter], book_value: float
) -> float:
    """The R excursion that counts as PROVEN for this position (F1).

    🔴 THE CHARTER NORMALIZES THE CALLER'S BOOK VALUE — it does not REPLACE it (FIX-1, 2026-07-27).
    ``kappa_scale`` (frozen at birth) is a UNIT CONVERSION, so applying it to whatever book value the
    consumer owns preserves every ordering between those consumers while letting each keep its own
    source. Returning the stored ``charter.proof_r`` to everyone was a real defect: the proof constant
    has THREE consumer-owned names (``payoff.min_proven_r`` / ``signal_exit.min_scale_favorable_r`` /
    ``adds.pyramid_proof_r``) and the last one is a REGISTERED OPERATOR DIAL
    (``manage.pyramid_proof_r``), so a chartered position ignored an operator who raised the pyramid
    gate — the exact direction that permits an EARLIER risk increase than was asked for.

    For the default book (0.5 — every consumer whose value is not dialled) this is byte-identical to
    ``charter.proof_r``: same factor, same clamps, locked by test. The clamp band WIDENS to include a
    dialled book value (``[min(0.25, book), max(1.0, book)]``) so the normalized bar can never cross
    the operator's own number in the direction the normalizer does not point — the absolute band is the
    DEFAULT family's coherence guard (proof >= giveback confirmation floor, proof <= BE default), not a
    ceiling on operator intent.

    Dial semantics are therefore unchanged from every other book dial: it is resolved at boot
    (``from_tuning``) and applies to every live position after a restart. What stays birth-FROZEN is the
    charter document itself — ``kappa_scale``, ``be_earn_r``, ``min_bars``, the giveback ladder and the
    add plan — so moving a dial never rewrites a position's stored charter.
    """
    if charter is None:
        return book_value
    return _clamp(
        book_value * charter.kappa_scale,
        min(_PROOF_R_MIN, book_value),
        max(_PROOF_R_MAX, book_value),
    )


def effective_be_earn_r(
    charter: Optional[PositionManagementCharter], book_value: float
) -> float:
    """Use the birth declaration (v3), or the already-frozen legacy BE threshold.

    Only an absent charter reads the PayoffConfig fallback supplied by the caller.
    """
    return book_value if charter is None else charter.breakeven_min_r


def effective_min_bars(
    charter: Optional[PositionManagementCharter], book_value: int
) -> int:
    """Bars of protection delay before break-even may arm, in MANAGE bars (F4).

    The book counts them in manage-tick bars, so "3 bars" is 9 minutes for a swing weapon and a third
    of a scalp's life. The charter converted the same 3 bars into the thesis timeframe (and back into
    manage bars for this counter), which makes the delay MEAN the same thing for every weapon — a unit
    correction, not a value change. Time thresholds stay in bars and are never scaled by volatility
    (for a ±k·sigma barrier the expected first-passage time is k² bars, independent of sigma).
    """
    return book_value if charter is None else charter.min_bars


def effective_add_unit_budget(
    charter: Optional[PositionManagementCharter],
) -> Optional[int]:
    """The UNIFIED pyramid+secondary unit budget of this position, or ``None`` = legacy caps (S5).

    F5 판정 1: the two add families count the same physical thing ("units added to one position")
    yet ran separate 3+3 counters — up to 6 units on one position. A chartered position declares ONE
    budget (``add_ladder.units`` — CONT/TREND 3 · MOM 2 · MR 1, Turtle's 4-units-per-market ceiling
    minus LEG1 as the documented basis) and BOTH families draw from it. ``None`` (no charter) keeps
    the legacy per-family dials byte-identically — the degenerate contract every resolver here obeys.
    LADDER rungs stay outside the budget (a scenario-planned split, not a Turtle unit — 기존 계약).
    """
    return None if charter is None else charter.add_ladder.units


def effective_rebound_retrace_min_r(
    charter: Optional[PositionManagementCharter],
    book_value: float,
    *,
    book_default: float,
) -> float:
    """The pyramid pullback-band lower edge in this position's R units (F5 판정 2 — 간격을 ATR 로).

    Turtle's original spacing is +0.5N (ATR), not an R fraction: the book's 0.2R is 0.08 ATR on the
    71% policy-floor cohort (§1.8) — noise, not a pullback. The charter carries the ATR spacing
    re-expressed in ITS OWN R unit at birth (``spacing_r = 0.5 / kappa``). FIX-1 form (quant REFUTE
    S2-3): the charter NORMALIZES the caller's registered dial rather than replacing it —
    ``spacing_r x (dial / default)`` — so an operator who tightens/loosens
    ``manage.pyramid_retrace_min_r`` keeps steering chartered positions proportionally, and the
    default dial is bit-identical to the raw ATR spacing. ``None`` charter -> the book dial.
    """
    if charter is None:
        return book_value
    return charter.add_ladder.spacing_r * (book_value / book_default)


def effective_barrier_bank_min_favorable_r(
    charter: Optional[PositionManagementCharter], book_value: float
) -> float:
    """The R excursion the S3b barrier bank requires before banking, in this position's units (F6).

    FIX-1 form like every resolver here: ``kappa_scale`` normalizes the CALLER's book value (the C6
    ``manage.profit_barrier_min_favorable_r`` dial), it does not replace it — so the operator dial
    keeps scaling chartered positions. At the default dial (0.3) this is bit-identical to the stored
    ``charter.barrier_bank_min_favorable_r`` (= ``proof_r x 0.6``; ``validate_charter`` locks that
    derivation and ``kappa_scale`` is the only R normalizer), which therefore serves as the durable
    CENSUS document of the default-book floor — a dialled runtime intentionally diverges from the
    stored default-book value exactly as ``effective_proof_r`` does (quant REFUTE S2: one source,
    the stored field is census-not-runtime, stated here so it cannot silently fork again).

    No extra clamp: ``kappa_scale`` is already saturated to ``[0.6, 1.6]`` at birth, bounding the
    default floor to ``[0.18, 0.48]R``.
    """
    if charter is None:
        return book_value
    return book_value * charter.kappa_scale


def effective_giveback_cap_r(
    charter: Optional[PositionManagementCharter],
    book_value: float,
    *,
    favorable_r: Optional[float] = None,
    max_favorable_r: Optional[float] = None,
) -> float:
    """How much of its peak this position may hand back before it is EXHAUSTION (F2 + the ladder).

    Two layers, both from the charter:

    * the birth-normalized cap (``charter.giveback_cap_r``);
    * the PROFIT-MILESTONE LADDER (``charter.giveback_ladder``) — tolerance is a monotone function of
      ACHIEVED profit, not one constant per position: the deepest milestone the peak has reached wins.
      LeBeau's ratchet (3 ATR → 1.5 → 1.0 → "as close as half an ATR") is the documented shape; the
      multiples are a forward-reweight prior (that bulletin carries zero performance statistics).

    Both layers were already floored at the trail's ATR noise buffer when the charter was RESOLVED
    (:data:`_GIVEBACK_LADDER`), so this function needs no volatility read of its own and every stored
    document carries its floor with it — one more reason the charter is resolved once and frozen.

    The peak is normalized against the current read (``peak = max(max_favorable_r, favorable_r)``) the
    same way the lifecycle reducer and the giveback fact do, so observation lag (a stale recorded max
    below a fresh new high) can never step the ladder DOWN a rung. An unevaluable peak keeps the birth
    cap — the ladder only ever tightens, and tightening on an unknown peak would be a fabricated read.

    Callers resolve this ONCE per tick and inject it, because the lifecycle reducer's alive test
    (``giveback <= cap``) and the soft fact's exhaustion test (``giveback > cap``) are exact
    complements: two independent resolutions could disagree at the boundary.
    """
    if charter is None:
        return book_value
    peak = _normalized_peak_r(favorable_r, max_favorable_r)
    if peak is None:
        return charter.giveback_cap_r
    cap = charter.giveback_cap_r
    for milestone_r, milestone_cap in charter.giveback_ladder:
        if peak >= milestone_r:
            cap = milestone_cap
    return cap


def signal_window_seconds(
    charter: Optional[PositionManagementCharter],
) -> Optional[float]:
    """The horizon over which this position's SIGNAL arrivals are counted, or ``None`` (S7 §5.3).

    ``thesis TF × _SIGNAL_WINDOW_BARS``. ``None`` = no window owner, so the SignalFlow plane records
    nothing for this position: a legacy row / an un-migrated weapon / an uncomputable birth ATR (all
    the ordinary ``charter is None`` cases), or a document whose stored ``thesis_timeframe`` is not a
    timeframe this build knows. The last case degrades rather than raising because this is an
    OBSERVATION plane: it may not abort a tick that must protect a live position.

    Deliberately DERIVED rather than stored: adding a key to :func:`charter_payload` would change every
    digest and make the already-committed v2 documents undecodable (:func:`deserialize_charter` requires
    its key set), demoting every live position to the book fallback for a census field.
    """
    if charter is None:
        return None
    try:
        seconds = timeframe_seconds(Timeframe(charter.thesis_timeframe))
    except ValueError:
        return None
    return float(_SIGNAL_WINDOW_BARS * seconds)


def _normalized_peak_r(
    favorable_r: Optional[float], max_favorable_r: Optional[float]
) -> Optional[float]:
    """``max(max_favorable_r, favorable_r)``, or ``None`` when either read is unusable."""
    for value in (favorable_r, max_favorable_r):
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(float(value)):
            return None
    return max(float(favorable_r), float(max_favorable_r))


__all__ = [
    "AddLadderPlan",
    "CHARTER_VERSION",
    "CharterBook",
    "PositionManagementCharter",
    "SUPPORTED_CHARTER_VERSIONS",
    "charter_digest",
    "charter_payload",
    "deserialize_charter",
    "effective_add_unit_budget",
    "effective_barrier_bank_min_favorable_r",
    "effective_be_earn_r",
    "effective_giveback_cap_r",
    "effective_rebound_retrace_min_r",
    "effective_min_bars",
    "effective_proof_r",
    "KAPPA_SCALE_SIGNATURE",
    "MANAGE_TIMEFRAME",
    "kappa_scale_for",
    "load_charter",
    "resolve_management_charter",
    "serialize_charter",
    "signal_window_seconds",
    "validate_charter",
]
