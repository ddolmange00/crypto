"""S4 (2026-07-22) — signal-driven scale-out: the SIGNAL_DECAY situation + its exit fraction.

대표님 2026-07-22: 청산을 미리 정한 가격(TP)이 아니라 **신호가 죽어서** 한다. This module turns a
:mod:`auto_trade.position.signal_health` reading into a single-path partial exit, replacing the
``TP1_REACHED`` price-target partial for any scenario that declares an ``ExitPolicy``.

Mechanism — a STATELESS health-proportional ratchet (no durable peak-health state; the live
``open_quantity`` *is* the memory of how far we have already scaled):

    MEAN_REVERSION (peak_gated=False):
        desired_remaining = runner + (1 - runner) · alive**gamma            # ∈ [runner, 1]
    MOMENTUM / CONTINUATION (peak_gated=True, 2026-07-23 "먹을 때 크게"):
        desired_remaining = 1 - (1 - runner) · (1 - alive**gamma) · price_confirm
        where price_confirm = clamp01((giveback - g0)/(g1 - g0)), giveback = max_favorable_r - favorable_r

    ``alive = min(1, health/hold_full_health)``. As health decays the target shrinks toward
    ``runner_fraction``; each tick, if we hold MORE than the target, shed the excess. A partial only
    ever *reduces* ``open_quantity`` (we never buy back) so the position tracks the health LOWS and
    latches once ``open_quantity`` reaches the target. The PRICE-PEAK gate (MOM/CONT) additionally
    withholds banking until price has GIVEN BACK from its peak: at the peak (price_confirm 0) it holds
    FULL even if health died (a signal dip at the high must not sell the trend); at a full giveback
    (price_confirm 1) it reduces EXACTLY to the health ratchet above. So a structure-intact CONTINUATION
    winner (health stays high → alive 1) is not signal-banked at all — its MFE giveback is bounded by
    the P4 trail (EXHAUSTION_GIVEBACK / TREND_ALIVE no-retreat TIGHTEN), not by a size cut. That
    trail-delegation is intentional (trend-follow: hold + trail, not bank-early); paper net-R confirms
    whether the trail catches the giveback (grok+quant REFUTE 2026-07-23, uncertain — Stage-2 measure).

Guards (the review contracts, locked here):

* **Winners only** (contract 1 / A+ 기준 5): fires only when ``favorable_r > 0``. ``signal_health``
  can legitimately read 0 on a LOSING position (a stalled momentum underwater); banking that would
  flatten a loser at a bad price. The profit gate lives HERE, not in the health calculator.
* **Planned adds JOIN the base (S5-b — the §1.7-b cliff removed)**: the ratchet base is
  ``initial + add_filled_quantity`` (:func:`ratchet_base_quantity` — the durable sum of planned 08
  ADD fills), so a pyramid/secondary/ladder fill re-bases the ratchet instead of killing it (the
  pre-S5-b rule abstained forever after ONE add, permanently disabling SIGNAL_DECAY for that
  position). The quant-REFUTE-C fail-safe survives NARROWED: quantity BEYOND the recorded fills
  (``open > base``) still abstains — shedding against an understated base would dump the
  unattributed leg. (The ``open_fraction > 1`` guard in :func:`signal_exit_fraction` stays as the
  defensive belt.)
* **Always leaves a runner** (``partial_ceiling``): never sheds more than the ceiling in one tick, so
  a soft signal decay never fully flattens a position — full exits belong to the hard lines.
* **Dust-avoidance** (``min_exit_fraction``): a sub-threshold overhang does not fire a nibble.

Pure: no I/O, no clock, no order submission. It reads the frame + the already-computed
``signal_health`` scalar and emits a :class:`SituationFact`; the elected fraction is recomputed by
the SAME pure function in the service geometry lane from the SAME ``health`` (no dualization).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

from auto_trade.position.charter import effective_proof_r
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.position.lifecycle import _DEFAULT_PROOF_R
from auto_trade.position.models import Situation, SituationFact
from auto_trade.position.ports import ManageFrame
from auto_trade.setup.models import ExitStyle, ThesisKind

# Floating-point slack for the defensive open_fraction > 1 belt (S5-b: the base helper already
# refuses an unattributed excess, so this only absorbs rounding on the reachable <= 1 domain).
_ADD_EPS = 1e-9

# Registered operator dials (C6, 대표님 "섀도우 모드 돌리면서 튜닝 가능하도록"). The KEYS + sanity
# BOUNDS live in ``infra.config`` (NUMERIC_TUNING_KEYS / _BOUNDS); the DEFAULT VALUES stay here at
# the consumer — the established 다이얼 규약 (entry.buffer_atr / conditions.* / risk.*), so an
# un-tuned runtime is byte-identical to the hard-coded defaults. ``manage`` must not import
# ``infra`` (layer 08 -> 10 inversion), so the key strings are declared here and a contract test
# (tests/auto_trade/app/test_manage_config_tuning.py) locks them against the registry.
SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY = "manage.signal_exit_hold_full_health"
SIGNAL_EXIT_HOLD_FULL_HEALTH_CONTINUATION_KEY = (
    "manage.signal_exit_hold_full_health_continuation"
)
SIGNAL_EXIT_HOLD_FULL_HEALTH_MEAN_REVERSION_KEY = (
    "manage.signal_exit_hold_full_health_mean_reversion"
)
SIGNAL_EXIT_SCALP_GAMMA_KEY = "manage.signal_exit_scalp_gamma"
SIGNAL_EXIT_SWING_GAMMA_KEY = "manage.signal_exit_swing_gamma"
SIGNAL_EXIT_GIVEBACK_FLOOR_R_KEY = "manage.signal_exit_giveback_floor_r"
SIGNAL_EXIT_GIVEBACK_SPAN_TOP_R_KEY = "manage.signal_exit_giveback_span_top_r"


@dataclass(frozen=True)
class SignalExitConfig:
    """Validated signal-exit thresholds (bounds checked at build, PayoffConfig pattern).

    ``min_exit_fraction`` — do not fire a partial smaller than this (dust-avoidance; the residual
    guard in ``build_reduce_directive`` handles absolute dust, this avoids frequent tiny nibbles).
    ``partial_ceiling`` — never shed more than this of the current open in one tick, so a soft signal
    decay always leaves a runner (a full flatten is a hard-line decision, never a soft one).

    ``scalp_gamma`` / ``swing_gamma`` (S5) — the ExitStyle SENSITIVITY exponent shaping the ratchet
    target ``desired = runner + (1-runner)·health**gamma``. SCALP ``> 1`` sheds STEEPLY on the first
    weakening (첫 약화에 크게·빨리); SWING ``< 1`` stays flat early (되돌림 관용) and only sheds hard
    near a dead signal — BOTH reach the runner at ``health == 0``. The SIGN/ordering is principled
    (aggressive > 1 > tolerant); the magnitudes are forward-reweight priors (09 IC), the same
    discipline as the conviction weight priors — not intuited hard constants.
    """

    min_exit_fraction: float = 0.05
    partial_ceiling: float = 0.90
    scalp_gamma: float = 2.0
    swing_gamma: float = 0.6
    # HOLD-FULL band (2026-07-22 라이브 실사고 수정): the health at/above which the position holds its
    # FULL open — the ratchet only scales DOWN as the signal DECAYS below it. Without this the absolute
    # target `runner+(1-runner)·health**γ` is < 1 for ANY health < 1, so a still-STRONG fresh entry gets
    # shed minutes after entry (A6 SOLUSDT: health dipped transiently, banked, then recovered to
    # trend_alive). Normalizing health by this makes health>=hold_full_health = no scale-out. Forward-
    # reweight prior (entries fire at high signal; bank only as it genuinely fades).
    hold_full_health: float = 0.6
    # CONTINUATION health = structure × trend_ramp(momentum) tops out at ~0.5 for a textbook healthy
    # pullback (structure intact, neutral momentum → trend_ramp=0.5), so a 0.6 hold-full band would
    # scale a healthy pullback anyway — undermining 되돌림 관용 (quant+grok REFUTE). CONTINUATION gets a
    # lower band so a structure-intact mild pullback holds full. Forward-reweight prior.
    hold_full_health_continuation: float = 0.45
    # MEAN_REVERSION hold-full band (2026-07-22 라이브 실사고 근본수정, 대표님 확정 "목적지 근처까지 홀드
    # 후 뱅크"): a fade's health = REMAINING distance to the reversion target, so at the 0.6 default it
    # started shedding at only 40% travelled — a close-target fade (small total distance) then banked
    # ~85% at ~0.1R, minutes after entry ("3분만에 축소"; DOGEUSDT: 66358 shed at fav_r 0.099). A MUCH
    # lower band holds the FULL position until price is NEAR the target (~75% travelled = health < 0.25),
    # then banks toward the runner — classic fade behaviour (익절 at the destination), not a ratchet that
    # bleeds the position out on the way there. If the reversion fails first, SL/invalidation exits (a
    # tiny-edge fade banking near a ~0.1R target is then an ENTRY-quality question, not this ratchet's).
    hold_full_health_mean_reversion: float = 0.25
    # PROOF gate: signal-exit engages only once the position has EARNED this favorable_r (an R-multiple).
    # A barely-green 3-minute-old position is not banked (라이브: "진입 3분만에 축소" 방지). Reuses the
    # lifecycle proof_r (0.5R) SSOT so "proven" means the same everywhere. Still strictly excludes
    # losers/breakeven (any positive floor > 0 does). S2 role demotion: a chartered position uses its
    # OWN ``charter.proof_r`` (same constant, position units) and this stays the BOOK FALLBACK.
    min_scale_favorable_r: float = _DEFAULT_PROOF_R
    # PRICE-PEAK giveback gate (2026-07-23, "먹을 때 크게" 수술 — codex+grok 수렴). For MOMENTUM/
    # CONTINUATION only, the ratchet no longer banks the moment SIGNAL health dips; it banks only once
    # PRICE has actually GIVEN BACK from its peak (max_favorable_r). ``giveback = peak - favorable_r``
    # (in R); ``price_confirm = clamp01((giveback - g0)/(g1 - g0))`` ramps 0→1 across [g0, g1]. At the
    # price peak (giveback ≤ g0) price_confirm = 0 → hold FULL even if the momentum bar died; at a full
    # give-back (giveback ≥ g1) it reduces to the old health ratchet. This stops "먹을 때 크게 못 함"
    # (MFE 반납 −67%: +1.5R banked at +0.06R) at its mechanical root — a signal dip at the high is not a
    # reason to sell the trend. MEAN_REVERSION is EXEMPT (it banks AS it nears its destination = the peak;
    # a peak gate would disable its 익절-at-target edge). Forward-reweight priors (09 IC), grid-tuned.
    giveback_floor_r: float = 0.25
    giveback_span_top_r: float = 0.75

    def __post_init__(self) -> None:
        for name in ("min_exit_fraction", "partial_ceiling"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 < value < 1
            ):
                raise ValueError(f"{name} must be a float in (0, 1)")
        if self.min_exit_fraction > self.partial_ceiling:
            raise ValueError("min_exit_fraction must not exceed partial_ceiling")
        for name in (
            "hold_full_health",
            "hold_full_health_continuation",
            "hold_full_health_mean_reversion",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 < value < 1
            ):
                # STRICTLY < 1: at exactly 1.0 the normalization is a no-op and the pre-fix over-scaling
                # returns (health<1 -> desired<1 -> sheds a strong fresh entry). Excluded so the fix
                # can't be silently reverted by config (quant REFUTE S3).
                raise ValueError(f"{name} must be a float in (0, 1)")
        if (
            isinstance(self.min_scale_favorable_r, bool)
            or not isinstance(self.min_scale_favorable_r, (int, float))
            or not math.isfinite(self.min_scale_favorable_r)
            or self.min_scale_favorable_r <= 0
        ):
            raise ValueError("min_scale_favorable_r must be a positive float (proven-winner floor)")
        for name in ("scalp_gamma", "swing_gamma"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a positive float")
        if not self.scalp_gamma > self.swing_gamma:
            raise ValueError("scalp_gamma must exceed swing_gamma (SCALP more aggressive than SWING)")
        for name in ("giveback_floor_r", "giveback_span_top_r"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(f"{name} must be a non-negative float (R-multiple giveback threshold)")
        if not self.giveback_span_top_r > self.giveback_floor_r:
            # STRICT: the ramp denominator (g1 - g0) must be positive so price_confirm is well-defined.
            raise ValueError("giveback_span_top_r must exceed giveback_floor_r (positive ramp span)")

    @classmethod
    def from_tuning(cls, tuning: Optional[Mapping[str, float]]) -> "SignalExitConfig":
        """Build from the runtime ``numeric_tuning`` dials; every unset dial keeps its default.

        The seven exposed dials are the load-bearing shape of the ratchet (the three hold-full bands,
        the two style gammas, the giveback ramp). ``min_exit_fraction`` / ``partial_ceiling`` /
        ``min_scale_favorable_r`` stay fixed: the first two are dust/runner mechanics rather than a
        tuning question, and the third is DERIVED from the proof SSOT (``lifecycle._DEFAULT_PROOF_R``)
        — exposing it would fork that constant (§7-6 no dial sprawl).

        The __post_init__ invariants still bind (scalp_gamma > swing_gamma, bands strictly in (0,1),
        positive ramp span), so an incoherent dial COMBINATION fails at boot rather than silently
        distorting the ratchet.
        """
        if not tuning:
            return cls()
        base = cls()
        d = dict(tuning)
        return cls(
            min_exit_fraction=base.min_exit_fraction,
            partial_ceiling=base.partial_ceiling,
            scalp_gamma=float(d.get(SIGNAL_EXIT_SCALP_GAMMA_KEY, base.scalp_gamma)),
            swing_gamma=float(d.get(SIGNAL_EXIT_SWING_GAMMA_KEY, base.swing_gamma)),
            hold_full_health=float(
                d.get(SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY, base.hold_full_health)
            ),
            hold_full_health_continuation=float(
                d.get(
                    SIGNAL_EXIT_HOLD_FULL_HEALTH_CONTINUATION_KEY,
                    base.hold_full_health_continuation,
                )
            ),
            hold_full_health_mean_reversion=float(
                d.get(
                    SIGNAL_EXIT_HOLD_FULL_HEALTH_MEAN_REVERSION_KEY,
                    base.hold_full_health_mean_reversion,
                )
            ),
            min_scale_favorable_r=base.min_scale_favorable_r,
            giveback_floor_r=float(
                d.get(SIGNAL_EXIT_GIVEBACK_FLOOR_R_KEY, base.giveback_floor_r)
            ),
            giveback_span_top_r=float(
                d.get(SIGNAL_EXIT_GIVEBACK_SPAN_TOP_R_KEY, base.giveback_span_top_r)
            ),
        )


def style_gamma(style: ExitStyle, config: SignalExitConfig) -> float:
    """The ratchet sensitivity exponent for an ExitStyle: SCALP steep (>1), SWING tolerant (<1).

    Binds ``ExitPolicy.style`` (the enum — S5 contract 3), NEVER the legacy ``ScenarioCandidate.style``
    string. An unrecognized style falls back to the neutral linear exponent 1.0 (defensive; the enum
    is closed today).
    """
    if style is ExitStyle.SCALP:
        return config.scalp_gamma
    if style is ExitStyle.SWING:
        return config.swing_gamma
    return 1.0


def hold_full_health_for(thesis_kind: ThesisKind, config: SignalExitConfig) -> float:
    """The hold-full band for a ThesisKind. CONTINUATION uses a lower band because its health scale
    tops out ~0.5 for a healthy pullback. MEAN_REVERSION uses a MUCH lower band (2026-07-22 대표님
    "목적지 근처까지 홀드 후 뱅크") because its health = remaining distance to the target: the default
    would bleed the fade out at 40% travelled, so it holds full until price is near the target (~75%)
    then banks. MOMENTUM uses the default (its healthy signal reads near 1.0). Keeps the "hold full
    while healthy" promise commensurate per thesis."""
    if thesis_kind is ThesisKind.CONTINUATION:
        return config.hold_full_health_continuation
    if thesis_kind is ThesisKind.MEAN_REVERSION:
        return config.hold_full_health_mean_reversion
    return config.hold_full_health


def ratchet_base_quantity(position) -> Optional[float]:
    """The quantity the stateless ratchet measures "how much have we already shed" against (S5-b).

    ``initial + add_filled_quantity``: a PLANNED unit's fill (pyramid / secondary / ladder — every
    V3 add is a planned permission through 06) is an expected event, so it JOINS the base instead of
    killing the ratchet (the pre-S5-b cliff: one ADD → ``SIGNAL_DECAY`` permanently abstained — the
    §1.7-b 절벽 the charter design names). ``None`` (abstain) only when the base is unprovable:

    * no positive ``initial_quantity`` (an older snapshot) — the pre-S5-b behavior, unchanged;
    * ``open_quantity`` EXCEEDS the recorded base beyond float tolerance — quantity this plane
      cannot attribute (the quant-REFUTE-C fail-safe, narrowed from "any add" to "unaccounted
      quantity only"): shedding against an understated base would dump the unattributed leg.

    ONE helper for BOTH consumers (the classifier's gate and the service's fraction recompute) so
    the fire decision and the elected fraction can never disagree about the base (§3-J).
    """
    initial = position.initial_quantity
    if initial is None or initial <= 0:
        return None
    added = getattr(position, "add_filled_quantity", 0.0) or 0.0
    if not math.isfinite(added) or added < 0:
        return None
    if getattr(position, "has_filled_add", False) and added <= 0:
        # grok REFUTE S1 (belt at the PURE contract, not just the assembler): the flag says adds
        # filled but the quantity was not threaded — an UNDERSTATED base with open <= base would
        # over-shed exactly like the original REFUTE-C dump. The live assembler always sums when
        # the flag is set; this belt makes the pure layer refuse any future caller that does not.
        return None
    base = initial + added
    if position.open_quantity > base * (1.0 + 1e-9):
        return None
    return base


def signal_exit_fraction(
    health: Optional[float],
    open_fraction: Optional[float],
    runner_fraction: float,
    config: SignalExitConfig,
    *,
    gamma: float = 1.0,
    hold_full_health: Optional[float] = None,
    favorable_r: Optional[float] = None,
    max_favorable_r: Optional[float] = None,
    peak_gated: bool = False,
) -> Optional[float]:
    """The fraction of the CURRENT open to shed so the position holds ``desired_remaining(health)``
    of its initial base, or ``None`` (no scale-out this tick).

    ``peak_gated`` (MOMENTUM/CONTINUATION) adds a PRICE-PEAK giveback gate on top of the health ratchet:
    the position banks only once price has GIVEN BACK from ``max_favorable_r`` (a signal dip at the high
    does not sell the trend). ``peak_gated=False`` (MEAN_REVERSION / default) keeps the pure health
    ratchet (a fade banks AS it nears its destination = the peak, so a peak gate would disable its edge).

    ``alive = min(1, health/hold_full_health)`` (hold FULL while healthy — 대표님 라이브 실사고 수정),
    then ``desired = runner + (1-runner)·alive**gamma``. ``gamma`` is the ExitStyle sensitivity exponent
    (S5): ``> 1`` sheds steeply on early weakening (SCALP), ``< 1`` tolerates a pullback (SWING),
    ``1.0`` (default) is the neutral linear ratchet. ``hold_full_health`` (default = config, resolved
    per-thesis by :func:`hold_full_health_for`) is the health at/above which the position holds its
    full open. All exponents reach the runner at ``health == 0``.

    ``open_fraction`` = ``open_quantity / ratchet base`` (base = initial + planned add fills —
    :func:`ratchet_base_quantity`, S5-b; NOTE the base mixes the entry's REQUESTED quantity with
    ADD FILLED quantity, so a partially-filled entry overstates it — conservative under-shed).
    ``None`` when any driver is missing/non-finite, when there is no position, when the fraction
    exceeds 1 (unreachable from the base helper — kept as the defensive belt), when we already hold
    at/below the target, or when the resulting shed is below ``min_exit_fraction``.
    The returned value is clamped into ``[min_exit_fraction, partial_ceiling] ⊂ (0, 1)`` so it is
    always a legal ``ProposedGeometry.exit_fraction``.
    """
    if health is None or not math.isfinite(health):
        return None
    if open_fraction is None or not math.isfinite(open_fraction):
        return None
    if open_fraction <= 0 or open_fraction > 1.0 + _ADD_EPS:
        # no live base, or an ADD lifted open above the initial base -> abstain (see module docstring)
        return None
    if not math.isfinite(runner_fraction) or not 0 < runner_fraction <= 1:
        # runner MUST be strictly positive (grok REFUTE): with the _cap_partial_reduce bypass, a
        # runner of 0 gives ``desired = 0`` so the ratchet never latches above zero and nibbles the
        # residual geometrically to dust (the exact Zeno the cap prevents). A signal-exit weapon must
        # declare a positive runner; a 0 runner abstains here (falls to the trail / hard lines) rather
        # than dust-loop. Inert today (all weapons declare >= 0.15) — this closes the latent trap.
        return None
    if not math.isfinite(gamma) or gamma <= 0:
        return None
    health_clamped = 0.0 if health < 0 else 1.0 if health > 1 else health
    # Hold FULL while the signal is still healthy: normalize health by hold_full_health so
    # health >= hold_full_health -> alive == 1 -> desired == 1 (no scale-out). The ratchet only
    # scales DOWN as the signal DECAYS below that band (2026-07-22 라이브 실사고: a strong fresh
    # entry was shed because absolute desired < 1 at any health < 1).
    hfh = config.hold_full_health if hold_full_health is None else hold_full_health
    alive = min(1.0, health_clamped / hfh) if hfh > 0 else health_clamped
    if peak_gated:
        # PRICE-PEAK giveback gate (MOMENTUM/CONTINUATION, 2026-07-23 "먹을 때 크게" 수술): bank only
        # once PRICE has actually retreated from its peak. favorable_r is the giveback denominator —
        # missing/non-finite -> abstain (defer to the trail / hard lines, never a blind bank).
        fav = favorable_r if (favorable_r is not None and math.isfinite(favorable_r)) else None
        if fav is None:
            return None
        mfav = (
            max_favorable_r
            if (max_favorable_r is not None and math.isfinite(max_favorable_r))
            else fav
        )
        peak = mfav if mfav > fav else fav  # fold live read into the durable monotone peak
        giveback = peak - fav
        if giveback < 0.0:
            giveback = 0.0
        # price_confirm ramps 0→1 across [g0, g1]; g1 > g0 guaranteed at config build (positive span).
        price_confirm = (giveback - config.giveback_floor_r) / (
            config.giveback_span_top_r - config.giveback_floor_r
        )
        price_confirm = 0.0 if price_confirm < 0.0 else 1.0 if price_confirm > 1.0 else price_confirm
        # severity folds signal decay (1 - alive**gamma) with price giveback. At the peak
        # (price_confirm 0) severity 0 -> desired 1 -> hold FULL even if health died. At a full giveback
        # (price_confirm 1) it reduces EXACTLY to the health ratchet: 1-(1-r)(1-alive**γ) = r+(1-r)alive**γ.
        severity = (1.0 - alive ** gamma) * price_confirm
        desired = 1.0 - (1.0 - runner_fraction) * severity
    else:
        desired = runner_fraction + (1.0 - runner_fraction) * (alive ** gamma)
    if open_fraction <= desired:
        return None  # already at/below the health-implied target -> latched, hold
    fraction = 1.0 - desired / open_fraction
    if not math.isfinite(fraction) or fraction <= 0:
        return None
    fraction = min(fraction, config.partial_ceiling)
    if fraction < config.min_exit_fraction:
        return None
    return fraction


def evaluate_signal_exit(
    frame: ManageFrame,
    *,
    health: Optional[float],
    favorable_r: Optional[float],
    max_favorable_r: Optional[float] = None,
    config: SignalExitConfig,
) -> ProducerEvaluationBatchV1:
    """Evaluate ``SIGNAL_DECAY`` with an exact fired/false/unavailable state.

    Winners-only (``favorable_r > 0``); abstains on any missing driver (결측 = 발화 없음). The elected
    scale-out fraction is recomputed downstream by :func:`signal_exit_fraction` with the SAME
    ``health`` (deterministic — no second, drifting computation).
    """
    if not isinstance(config, SignalExitConfig):
        raise ValueError("config must be a SignalExitConfig")
    position = frame.position
    input_payload = {
        "frame": frame,
        "health": health,
        "favorable_r": favorable_r,
        "max_favorable_r": max_favorable_r,
        "config": config,
    }

    def result(
        state: PredicateState, reason: str, refs: Tuple[str, ...] = ()
    ) -> ProducerEvaluationBatchV1:
        return build_producer_batch(
            producer_id="manage.signal_exit",
            producer_version="signal_exit.v2",
            observed_at=frame.observed_at,
            input_payload=input_payload,
            rows=(("signal_decay", Situation.SIGNAL_DECAY, state, reason, refs),),
        )

    if position.exit_policy is None:
        return result(PredicateState.UNEVALUABLE, "exit_policy_not_declared")
    fav = favorable_r
    if fav is None or isinstance(fav, bool) or not isinstance(fav, (int, float)):
        return result(PredicateState.UNEVALUABLE, "favorable_r_unavailable")
    if not math.isfinite(fav):
        return result(PredicateState.UNEVALUABLE, "favorable_r_nonfinite")
    if fav <= 0:
        return result(PredicateState.NOT_FIRED, "position_not_profitable")
    # PROOF gate for MOMENTUM/CONTINUATION: a barely-green 3-minute-old position must earn
    # min_scale_favorable_r before the ratchet engages (2026-07-22 라이브: "진입 3분만에 축소" — a
    # momentum dip on a fresh unproven position). MEAN_REVERSION is EXEMPT: a fade banks AS it travels
    # toward its destination, and its hold_full_health distance band already gates that (health<0.6 ==
    # 40%+ traveled). A close-target fade's max R can be < min_scale_favorable_r, so an absolute floor
    # would DISABLE its whole edge — bank-nothing-at-the-mean instead of the intended bank (quant REFUTE
    # S1). The band + winners-only is its proof.
    # S2: the proof bar is the position's own (``charter.proof_r`` — the book's 0.5R re-expressed in the
    # units of the stop this position was born with); no charter -> the book field, unchanged.
    if (
        position.exit_policy.thesis_kind is not ThesisKind.MEAN_REVERSION
        and fav < effective_proof_r(position.charter, config.min_scale_favorable_r)
    ):
        return result(PredicateState.NOT_FIRED, "proof_not_earned")
    base = ratchet_base_quantity(position)
    if base is None:
        return result(PredicateState.UNEVALUABLE, "ratchet_base_unavailable")
    open_fraction = position.open_quantity / base
    # S5: the ExitStyle (enum — contract 3, NEVER the legacy candidate.style string) sets the ratchet
    # sensitivity. SCALP sheds steeply on the first weakening; SWING tolerates a pullback.
    gamma = style_gamma(position.exit_policy.style, config)
    hfh = hold_full_health_for(position.exit_policy.thesis_kind, config)
    # PRICE-PEAK gate for MOMENTUM/CONTINUATION only — MEAN_REVERSION banks toward its destination.
    peak_gated = position.exit_policy.thesis_kind is not ThesisKind.MEAN_REVERSION
    fraction = signal_exit_fraction(
        health,
        open_fraction,
        position.exit_policy.runner_fraction,
        config,
        gamma=gamma,
        hold_full_health=hfh,
        favorable_r=fav,
        max_favorable_r=max_favorable_r,
        peak_gated=peak_gated,
    )
    if fraction is None:
        if health is None or not isinstance(health, (int, float)) or isinstance(health, bool):
            return result(PredicateState.UNEVALUABLE, "signal_health_unavailable")
        if not math.isfinite(float(health)):
            return result(PredicateState.UNEVALUABLE, "signal_health_nonfinite")
        if max_favorable_r is not None and (
            isinstance(max_favorable_r, bool)
            or not isinstance(max_favorable_r, (int, float))
            or not math.isfinite(float(max_favorable_r))
        ):
            return result(PredicateState.UNEVALUABLE, "max_favorable_r_unavailable")
        return result(PredicateState.NOT_FIRED, "ratchet_not_triggered")
    refs = (
        f"frame:{frame.frame_id}",
        f"signal_health:{health}",
        f"favorable_r:{fav}",
        f"open_fraction:{open_fraction}",
        f"runner_fraction:{position.exit_policy.runner_fraction}",
        f"style:{position.exit_policy.style.value}",
        f"exit_fraction:{fraction}",
    )
    return result(PredicateState.FIRED, "ratchet_triggered", refs)


def classify_signal_exit(
    frame: ManageFrame,
    *,
    health: Optional[float],
    favorable_r: Optional[float],
    max_favorable_r: Optional[float] = None,
    config: SignalExitConfig,
) -> Tuple[SituationFact, ...]:
    """Compatibility fact projection of :func:`evaluate_signal_exit`."""

    return evaluate_signal_exit(
        frame,
        health=health,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        config=config,
    ).facts


__all__ = [
    "ratchet_base_quantity",
    "SIGNAL_EXIT_GIVEBACK_FLOOR_R_KEY",
    "SIGNAL_EXIT_GIVEBACK_SPAN_TOP_R_KEY",
    "SIGNAL_EXIT_HOLD_FULL_HEALTH_CONTINUATION_KEY",
    "SIGNAL_EXIT_HOLD_FULL_HEALTH_KEY",
    "SIGNAL_EXIT_HOLD_FULL_HEALTH_MEAN_REVERSION_KEY",
    "SIGNAL_EXIT_SCALP_GAMMA_KEY",
    "SIGNAL_EXIT_SWING_GAMMA_KEY",
    "SignalExitConfig",
    "classify_signal_exit",
    "evaluate_signal_exit",
    "hold_full_health_for",
    "signal_exit_fraction",
    "style_gamma",
]
