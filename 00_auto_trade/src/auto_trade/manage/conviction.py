"""Pure soft-conviction synthesizer for position management (Goal.md §5, 126-129).

Conviction is *not* a hard gate. It is the single continuous ``delta ∈ [-1, +1]``
that shapes the soft preferences inside P3-P5 — trail distance, partial-exit
fraction and time budget (plan.md MF2, 164-166). Hard facts (structural
invalidation, liquidation, kill) are deliberately **excluded from this layer**:
they are separate hard facts and must never be over-ridden by a soft score
(Goal.md §5, 128-129 · research.md §7 rejected: "구조 무효를 높은 conviction으로 무시").

The exclusion is enforced *by type*: the only accepted input is a mapping keyed
by :class:`ConvictionGroup`, whose members are the six soft factor groups only.
There is no field or enum member for a hard fact, so a caller structurally cannot
route liquidation/invalidation/kill through conviction.

## Six orthogonal groups (plan.md MF2, 165 — SSOT)

``momentum / structure / volume_flow / derivatives / liquidity / event``.
Each group is normalized independently by the caller to ``[-1, +1]`` where the
sign is oriented to *thesis support*: ``+1`` strongly supports holding the
position, ``-1`` strongly against. Orthogonality means each group carries a
distinct evidence axis so the weighted blend does not double-count one signal
(the V2 "거래량만" single-axis mistake — ``trade/manage/manage_conviction.py``
reference only, never imported).

## Synthesis math (V2 pattern, rewritten)

``delta = Σ(vᵢ · wᵢ_eff) / Σ(wᵢ_eff)`` over *present* groups only. This is an
odd function of the inputs, which is exactly what guarantees **LONG/SHORT
symmetry**: the caller flips every group's sign for a SHORT thesis, and the
synthesizer returns the negated delta (``synthesize(-x) == -synthesize(x)``).

## Missingness (present-only renormalization)

A missing group (``value is None`` or non-finite) is **excluded from the present
set and the weights are renormalized** — it does not dilute the blend toward
zero (V2 aggregator parity: an unobserved axis must not silently pull delta
toward 0). All groups missing -> neutral ``delta = 0`` (no evidence).

## Freshness (half-life decay)

Each group may carry ``age_sec`` and ``half_life_sec`` (research.md §7-3
"Decision half-life": stale news/orderflow must not dominate conviction). The
effective weight is ``w · 0.5^(age/half_life)``; a group aged many half-lives
decays toward ~0 weight and is renormalized away — continuous, not a cliff.
``half_life_sec`` is caller/config supplied (its horizon SSOT is the observe/TTL
layer, e.g. news/regime TTLs) — this module owns only the decay math and invents
no half-life constant.

## Corruption policy (no silent distortion)

NaN/inf are never blended. A corrupt ``value`` -> the group is treated as
**missing** (dropped + renormalized). A corrupt/negative ``age_sec`` or a
non-positive/non-finite ``half_life_sec`` on an aged group means freshness is
untrustworthy -> the whole group is dropped. Nothing is coerced to a silent 0
that would distort the mean.

Pure function, side-effect free. No env toggles: weight priors are a documented
constant, override is an explicit parameter.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Mapping, Optional

from auto_trade.scenario.models import ThesisKind


class ConvictionGroup(str, Enum):
    """The six orthogonal soft factor groups (plan.md MF2, 165). Soft only —
    no hard-fact member exists here by design (Goal.md §5, 128-129)."""

    MOMENTUM = "momentum"
    STRUCTURE = "structure"
    VOLUME_FLOW = "volume_flow"
    DERIVATIVES = "derivatives"
    LIQUIDITY = "liquidity"
    EVENT = "event"


# Prior weights (0-A: documented basis, not intuited magic). Anchored to the V2
# validated priors in ``trade/manage/manage_conviction.py:35-43`` (reference
# only) which grade groups by external evidence strength:
#   momentum   1.0  — Kaminski-Lo (JFM 2014, peer-reviewed) = the one robust
#                      anchor for regime/momentum-conditional stop policy
#                      (research.md §3, 43-47).
#   structure  0.6  — retail-lore leaning, no peer review -> backbone demoted.
#   volume_flow 0.4 — V2 "volume" soft prior.
#   derivatives 0.4 — V2 "derivatives" soft prior.
#   liquidity  0.3  — 0.3 vs V2 ``approach`` 0.2 (manage_conviction.py:42): the
#                      0.3 uplift is a deliberate forward-reweight prior for the
#                      promotion of microstructure to its own orthogonal group
#                      (re-tuned once 09 IC matures), not a copy of the V2 value.
#   event      0.3  — V2 news/macro/event tier, unvalidated crypto soft prior.
# These are forward-reweight targets (09 IC), not final constants.
DEFAULT_GROUP_WEIGHTS: Dict[ConvictionGroup, float] = {
    ConvictionGroup.MOMENTUM: 1.0,
    ConvictionGroup.STRUCTURE: 0.6,
    ConvictionGroup.VOLUME_FLOW: 0.4,
    ConvictionGroup.DERIVATIVES: 0.4,
    ConvictionGroup.LIQUIDITY: 0.3,
    ConvictionGroup.EVENT: 0.3,
}

# ── per-thesis weight profile (charter F7 seam, S2 2026-07-27) ───────────────────────────────────
# ``synthesize_conviction`` has always accepted a per-call weight override and no caller ever passed
# one, so "which evidence matters for THIS thesis" was structurally unexpressible: a mean-reversion
# fade is argued from structure/overextension while a momentum burst is argued from momentum, yet both
# were blended with one runtime-wide weight vector.
#
# ⚠️ THE MULTIPLIERS ARE DELIBERATELY EMPTY. The ORDERING the design argues for (MR: structure up,
# MOM: momentum up, CONT: unchanged) is principled, but the MAGNITUDES are not measured — and a weight
# is exactly the kind of number that must come from 09 IC rather than from intuition (0-A). An empty
# profile is the identity, so every position resolves to ``DEFAULT_GROUP_WEIGHTS`` and the seam ships
# byte-identical. What this wiring buys today is that the per-thesis reweight has ONE home instead of
# being unreachable: when a measured multiplier arrives it lands here and nothing else moves.
_THESIS_GROUP_WEIGHT_MULTS: Dict[ThesisKind, Mapping[ConvictionGroup, float]] = {}


def thesis_group_weights(
    thesis_kind: Optional[ThesisKind],
) -> Dict[ConvictionGroup, float]:
    """The group weights for a position whose thesis is ``thesis_kind`` (charter F7).

    ``DEFAULT_GROUP_WEIGHTS`` scaled by that thesis's declared multipliers. With no declared
    multipliers (every thesis today — see :data:`_THESIS_GROUP_WEIGHT_MULTS`) or an unknown/absent
    thesis this returns the book weights unchanged, so passing the result to
    :func:`synthesize_conviction` is a no-op rather than a silent re-weighting.
    """
    mults = _THESIS_GROUP_WEIGHT_MULTS.get(thesis_kind, {}) if thesis_kind is not None else {}
    return {
        group: weight * float(mults.get(group, 1.0))
        for group, weight in DEFAULT_GROUP_WEIGHTS.items()
    }


@dataclass(frozen=True)
class GroupEvidence:
    """One orthogonal group's soft reading, already oriented to thesis support.

    value:         ∈[-1, +1], +1 = supports holding, -1 = against. ``None`` or
                   non-finite = missing (excluded + renormalized).
    age_sec:       seconds since observed. ``None`` or exactly ``0`` = fresh (no
                   decay). Negative or non-finite = corrupt -> group dropped.
    half_life_sec: freshness half-life (caller/config supplied). Only consulted
                   when ``age_sec`` is a positive number; ``None``/<=0/non-finite
                   on an *aged* group -> group dropped (untrustworthy freshness).
                   Ignored when the group is fresh (``age_sec`` None or 0).
    """

    value: Optional[float]
    age_sec: Optional[float] = None
    half_life_sec: Optional[float] = None


@dataclass(frozen=True)
class Conviction:
    """Synthesized soft conviction. ``delta`` drives P3-P5 soft preferences only
    (never a hard gate)."""

    delta: float                                        # ∈[-1, +1]
    n_groups: int                                       # present groups after freshness
    contributions: Mapping[str, float] = field(default_factory=dict)  # group -> clamped value
    reason: str = ""

    def __post_init__(self) -> None:
        # Fail closed on a corrupt/over-range delta so no downstream soft calculator
        # (payoff trail distance / TP1 scale-out) can fail-open on a NaN or |delta|>1.
        # ``synthesize_conviction`` already clamps its output, so this never rejects a
        # synthesized value — it only guards hand-constructed instances.
        if not math.isfinite(self.delta) or not -1.0 <= self.delta <= 1.0:
            raise ValueError("conviction delta must be finite and within [-1, 1]")
        if isinstance(self.n_groups, bool) or not isinstance(self.n_groups, int) or self.n_groups < 0:
            raise ValueError("n_groups must be a non-negative integer")

    def is_alive(self, theta: float = 0.0) -> bool:
        """Soft-band helper: thesis leaning alive at (soft) threshold ``theta``.
        Not a hard gate — callers use it only to bias soft preferences."""
        return self.delta >= theta


def _finite(x: Optional[float]) -> Optional[float]:
    if x is None:
        return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clamp_unit(x: float) -> float:
    return -1.0 if x < -1.0 else 1.0 if x > 1.0 else x


def _effective_weight(ev: GroupEvidence, base_weight: float) -> Optional[float]:
    """Base weight scaled by freshness decay. A fresh group (``age_sec`` None or
    exactly 0) keeps its full base weight regardless of ``half_life_sec``.
    ``None`` -> drop the group (corrupt freshness). ``0`` weight groups are also
    dropped upstream."""
    if base_weight <= 0:
        return None
    age = ev.age_sec
    if age is None:
        return base_weight  # no age supplied -> treat as fresh, no decay
    a = _finite(age)
    if a is None or a < 0:
        return None  # corrupt/negative age -> untrustworthy freshness
    if a == 0.0:
        return base_weight  # age 0 = observed *now* -> fresh, half-life irrelevant
    hl = _finite(ev.half_life_sec)
    if hl is None or hl <= 0:
        return None  # aged but no usable half-life -> drop rather than distort
    decay = 0.5 ** (a / hl)
    return base_weight * decay


def synthesize_conviction(
    evidence: Mapping[ConvictionGroup, GroupEvidence],
    weights: Optional[Mapping[ConvictionGroup, float]] = None,
) -> Conviction:
    """Blend soft group evidence into a single ``delta ∈ [-1, +1]``.

    Present-only weighted mean with freshness decay. Missing / corrupt groups are
    dropped and the remaining weights renormalized. All-missing -> neutral 0.
    Odd in the inputs (guarantees LONG/SHORT symmetry). See module docstring.
    """
    w = dict(DEFAULT_GROUP_WEIGHTS)
    if weights is not None:
        for k, v in weights.items():
            fv = _finite(v)
            if fv is not None and fv >= 0:
                w[k] = fv

    contributions: Dict[str, float] = {}
    wsum = 0.0
    acc = 0.0
    for group, ev in evidence.items():
        val = _finite(ev.value)
        if val is None:
            continue  # missing / corrupt value -> excluded + renormalized
        eff_w = _effective_weight(ev, w.get(group, 0.0))
        if eff_w is None or eff_w <= 0:
            continue  # corrupt freshness or zero weight -> excluded
        v = _clamp_unit(val)
        contributions[group.value] = v
        acc += v * eff_w
        wsum += eff_w

    if wsum <= 0:
        return Conviction(0.0, 0, {}, "no_evidence")

    delta = _clamp_unit(acc / wsum)
    return Conviction(delta, len(contributions), contributions, "weighted")
