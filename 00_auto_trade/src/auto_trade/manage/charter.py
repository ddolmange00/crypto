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

* ``floor_r = floor / S``  — how much of one R the protective noise floor eats. A position whose
  floor is WIDER than its R can never ratchet its stop forward at all (``floor_no_improvement`` was
  the #1 live ratchet blocker at 48%). This slice MEASURES it; the noise floor VALUE is not touched
  (07-22 스톱압착 참사의 정당한 수정 — 노브 왕복 금지, §7.2).

IMMUTABILITY (§4.5). A charter is resolved once and never revised: the durable marker mechanism
writes it COALESCE first-write-wins, so a crash-retry keeps the first value. Adaptation to changing
conditions is the (later) Outlook's job, not a charter rewrite — otherwise two components decide the
same thing and no audit can say which won.

⚠️ THIS SLICE (S1) HAS NO DECISION CONSUMER. Nothing in the manage lane reads these fields to choose
an action; the charter is produced, persisted, and journalled as census so the thresholds S2 rewires
can be chosen from measured distributions instead of intuition. Behaviour diff must be ZERO.

PURITY: no I/O, no clock, no env. Every input is a value the caller already read.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Optional, Tuple

from auto_trade.observe.models import Timeframe, timeframe_seconds
from auto_trade.scenario.models import ExitStyle, ManagementCharterSpec, ThesisKind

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
# proof floor 0.25 = ``SignalExitConfig.giveback_floor_r`` (the giveback CONFIRMATION threshold): a
# proof threshold may never fall below the level at which a giveback is even acknowledged.
# proof ceiling 1.0 = ``SoftFactConfig.be_earn_r`` default (proof may never outgrow breakeven).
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


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else (high if value > high else value)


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

    def __post_init__(self) -> None:
        if not isinstance(self.thesis_kind, ThesisKind):
            raise ValueError("thesis_kind must be a ThesisKind")
        if not isinstance(self.exit_style, ExitStyle):
            raise ValueError("exit_style must be an ExitStyle")
        if not isinstance(self.add_ladder, AddLadderPlan):
            raise ValueError("add_ladder must be an AddLadderPlan")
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


CHARTER_VERSION = 1


def resolve_management_charter(
    spec: ManagementCharterSpec,
    book: CharterBook,
    *,
    entry_price: float,
    stop_distance: float,
    invalidation_boundary: float,
    kind_sample_count: int = 0,
) -> Optional[PositionManagementCharter]:
    """Resolve ``spec`` against the geometry this position actually opened with (§4.2).

    ``stop_distance`` is the per-unit risk the ENTRY order was approved with
    (``initial_risk_cash / order_quantity`` — the SAME denominator ``favorable_r`` uses; the R
    denominator is not touched by this slice, R-UNIT-1 반증 존중). ``entry_price`` is the average
    fill. ``invalidation_boundary`` is the scenario's hard boundary, carried by the intent.

    Returns ``None`` when the geometry cannot be normalized (non-finite / non-positive input): a
    position then simply has no charter, which is the same state as every legacy row and is
    behaviour-identical.

    ``kind_sample_count`` is the number of CLOSED positions of this ``thesis_kind`` known at birth.
    It exists because the category multiplier must be a shrinkage estimate rather than a fixed
    coefficient (§7.1: ``h = 1 + (h_raw − 1)·n/(n+k)``, Hodges·Sargent / Gelman partial pooling —
    the same ``n/(n+k)`` credibility form this project already uses). With no sample source wired
    (this slice) ``n = 0`` ⇒ ``h ≡ 1.0`` ⇒ the global book value, so the declared ``h_raw`` is
    RECORDED (``kind_giveback_mult``) without yet moving any threshold. The credibility constant
    ``k`` is NOT chosen here: at ``n = 0`` it cannot affect the result, and picking it without a
    sample distribution would be an intuited number.
    """
    if not isinstance(spec, ManagementCharterSpec):
        raise TypeError("spec must be a ManagementCharterSpec")
    if not isinstance(book, CharterBook):
        raise TypeError("book must be a CharterBook")
    if isinstance(kind_sample_count, bool) or not isinstance(kind_sample_count, int):
        raise TypeError("kind_sample_count must be an int")
    if kind_sample_count < 0:
        raise ValueError("kind_sample_count must be non-negative")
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
    kappa_scale = _clamp(_KAPPA_REF / kappa, _G_MIN, _G_MAX)
    # floor_r = noise_floor_distance / stop, written out in normalized terms:
    #   cost half      mark·cost·fee_mult / S  = phi · fee_mult   (mark == entry at birth)
    #   volatility half ATR·atr_mult / S       = atr_mult / kappa
    floor_r = max(phi * book.noise_floor_fee_mult, book.noise_floor_atr_mult / kappa)

    proof_r = _clamp(book.proof_r * kappa_scale, _PROOF_R_MIN, _PROOF_R_MAX)
    kind_mult = 1.0 + (spec.kind_giveback_mult - 1.0) * _shrinkage_weight(kind_sample_count)
    giveback_cap_r = book.giveback_cap_r * kind_mult * kappa_scale
    giveback_ladder = tuple(
        (proof_r * peak_mult, giveback_cap_r * cap_mult)
        for peak_mult, cap_mult in _GIVEBACK_LADDER
    )
    be_earn_r = _clamp(
        book.be_earn_r * kappa_scale, proof_r * _BE_EARN_PROOF_RATIO, _BE_EARN_R_MAX
    )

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
        # ⑧-1: cap the favourable excursion at which a unit may still be added. The cushion cap
        # forces the post-add excursion back to the proof line, so leg-1 profit handed back on a
        # stop-out grows LINEARLY with the pre-add excursion and is otherwise unbounded.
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
        kind_giveback_mult=spec.kind_giveback_mult,
        kind_giveback_sample_count=kind_sample_count,
    )


def _shrinkage_weight(sample_count: int) -> float:
    """Partial-pooling weight for a category coefficient — 0.0 until a sample source is wired.

    ``n/(n+k)`` with ``n = 0`` is 0.0 for every ``k``, so the weight is derivable WITHOUT choosing a
    credibility constant while no closed-position count reaches this layer. Any non-zero count is a
    wiring change that must arrive together with its ``k`` (a forward-reweight decision, 09 IC), and
    it fails loudly here rather than silently defaulting to a fabricated ``k``.
    """
    if sample_count == 0:
        return 0.0
    raise ValueError(
        "a non-zero thesis-kind sample count needs a credibility constant k, which is not "
        "yet declared (see DESIGN_POSITION_TEAM.md §7.1 shrinkage)"
    )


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
    }


def serialize_charter(charter: PositionManagementCharter) -> str:
    """Serialize a charter to a deterministic JSON string (the durable ``charter_json``)."""
    return json.dumps(
        charter_payload(charter), sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def charter_digest(charter: PositionManagementCharter) -> str:
    """sha256 of the canonical serialization — the audit/replay link for this charter."""
    return hashlib.sha256(serialize_charter(charter).encode()).hexdigest()


def deserialize_charter(encoded: str) -> PositionManagementCharter:
    """Reconstruct a charter from :func:`serialize_charter` output (round-trip inverse)."""
    payload = json.loads(encoded)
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
    )


__all__ = [
    "AddLadderPlan",
    "CHARTER_VERSION",
    "CharterBook",
    "PositionManagementCharter",
    "charter_digest",
    "charter_payload",
    "deserialize_charter",
    "resolve_management_charter",
    "serialize_charter",
]
