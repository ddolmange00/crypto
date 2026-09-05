"""③ PositionOutlook — the position's rough, persistent narrative (설계 §6, S9 계측 전용).

owner: "포지션을 관찰하면서 시장도 파악하면서 **큰 그림을 계속 대충 그리면서 그 그림대로** 포지션
관리를 할 수 있도록." "대충"이 load-bearing 하다 — 정밀 예측이 아니라 거친 서사이고, 액션(S10)은
그 서사와 도면의 정합/이탈에서 나온다.

S9 contract (계측 전용 — 거동 diff 0):

* Composed EVERY tick from that tick's own watermark-bounded observations — never authoritative
  durable state. The absorbing-trap lesson is explicit design lineage (§6.3, STOCKBOT PHASES
  ``DANGER`` MAJOR 2026-05-29): a durable outlook would let ONE bad tick pin ``conformance``
  negative and permanently lock the position's P3~P5. Only the monotone extremum
  ``conformance_trough`` persists (effect_store — the ``peak_favorable_price`` twin), because "the
  picture broke once" legitimately survives recovery without becoming a trap (it never blocks an
  action; a FUTURE slice (S11) conservatizes add ignition with it — unwired today, 정직 표기).
* ``conformance`` is defined AGAINST the charter (②가 ③의 선행조건 — §6.2): no charter -> no
  outlook, the same cohort every charter consumer falls back to the book for.
* Since S10 the outlook IS a decision input: composed BEFORE the resolve, it judges the P2/P3
  alternates (``degree_permits_alternate``), modulates the P3 fraction, and joins the P5
  favorability blend. CONTRACT (lookahead guard — 검수 F): every compose input MUST be a
  pre-decision, watermark-bounded tick local — an axis fed from anything the resolver produced
  would be a decision-input cycle, and one fed past the watermark a lookahead. ``conformance_trough``
  is journal/durable instrumentation only — its add-ignition conservatization is a FUTURE slice
  (S11), deliberately not wired here (측정된 '한 단계'의 정의가 없다 — census-pending).

Axis weights are FORWARD-REWEIGHT PRIORS (09 IC 대상), not final constants — the same honesty
convention as ``conviction.py``. Their tiers come from evidence strength (§6.2 근거): thesis /
giveback 1.0 (the two axes this system already treats as top — SIGNAL_DECAY's only input and
EXHAUSTION's only judge), approach 1.0 ONLY on a bell tick (the 5-year n=5,009 cohort was
level-touch events; outside that cohort the measured weight is not honest -> 0.4), progress /
structure 0.6 (STRUCTURE tier), regime / flow 0.4 (VOLUME_FLOW/DERIVATIVES tier).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

__all__ = [
    "OUTLOOK_AXIS_WEIGHTS",
    "PositionOutlook",
    "compose_position_outlook",
]

#: §6.2 weight table — forward-reweight priors, tiered by evidence strength (module docstring).
OUTLOOK_AXIS_WEIGHTS: Mapping[str, float] = {
    "thesis": 1.0,
    "giveback": 1.0,
    "approach": 1.0,  # bell tick only; off-bell ticks use _APPROACH_OFF_BELL_WEIGHT
    "progress": 0.6,
    "structure": 0.6,
    "regime": 0.4,
    "flow": 0.4,
}

#: Off-bell approach weight (§6.2): the 69~82% discrimination was measured on LEVEL-TOUCH events;
#: on a tick without one, ``approaching`` is derived from 6-bar speed sign alone — thin evidence,
#: so the axis is demoted to the VOLUME_FLOW tier instead of borrowing the cohort's weight
#: (§3-G: 측정 환경 밖에서 실측 가중을 쓰지 않는다).
_APPROACH_OFF_BELL_WEIGHT = 0.4


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _finite(value: Optional[float]) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


@dataclass(frozen=True)
class PositionOutlook:
    """One tick's rough narrative — derived, journalled, never authoritative (§6.1)."""

    #: LifecycleState value (기존 enum 재사용 — 신규 상태기계 0). The production caller always
    #: classifies a transition, so None occurs only for direct/pure callers without the seam.
    stage: Optional[str]
    #: "그림대로 가고 있나" ∈ [-1, +1] — present-only weighted mean of up to 7 axes (§6.2).
    conformance: float
    #: SignalFlow direction ∈ {-1, 0, +1} (present-only pair — service._flow_alignment SSOT).
    alignment: Optional[float]
    #: giveback / charter.giveback_cap_r ∈ [0, ∞) — how much of the allowed giveback is spent.
    drift: Optional[float]
    #: measured forward runway / the pyramid room floor — ``barrier_room_atr / min_room_atr``,
    #: the continuous twin of ``barrier_room_ok`` (same producer numerator; >= 1.0 <=> gate room).
    #: None when no forward barrier / ATR unmeasurable (open runway and unjudged horizons abstain —
    #: the boolean structure axis carries that distinction, a numeric here would fake precision).
    room: Optional[float]
    #: Journal-lineage counter: the latest journalled outlook's revision + 1, 0 when none —
    #: NOT an enforced monotone (a stretch of outlook-less rows restarts it at 0; the journal
    #: validates range only). A lineage hint for hysteresis, never an ordering proof.
    revision: int
    #: "composed" when >=1 axis was present; "no_evidence" when every axis was missing
    #: (conviction 규약 미러 — 결측이 0 으로 희석되어 판단을 오염시키지 않는다).
    reason: str
    #: The axes that were actually present, as (name, contribution, weight) — the test/journal
    #: audit surface (which evidence composed this conformance).
    axes: Tuple[Tuple[str, float, float], ...] = ()
    #: Evidence COVERAGE — how many of the 7 axes were present (``conviction.Conviction.n_groups``
    #: 미러). ``conformance`` is a present-only weighted mean, so +0.8 off ONE axis and +0.8 off
    #: SEVEN are the same number with completely different standing; without this count a consumer
    #: reading the scalar cannot tell them apart. It is redundant with ``len(axes)`` BY DESIGN and
    #: validated to equal it — the scalar exists because the surfaces that carry the outlook
    #: (``manage/journal`` records three flat keys, not the axes tuple) can only carry scalars, and
    #: a coverage number that could drift from the axes it counts would be worse than none.
    n_groups: int = 0

    def __post_init__(self) -> None:
        if self.stage is not None and (
            not isinstance(self.stage, str) or not self.stage
        ):
            raise ValueError("stage must be a non-empty string or None")
        conformance = _finite(self.conformance)
        if conformance is None or not -1.0 <= conformance <= 1.0:
            raise ValueError("conformance must be finite in [-1, 1]")
        alignment = self.alignment
        if alignment is not None and (
            _finite(alignment) is None or not -1.0 <= float(alignment) <= 1.0
        ):
            raise ValueError("alignment must be finite in [-1, 1] or None")
        drift = self.drift
        if drift is not None and (_finite(drift) is None or float(drift) < 0.0):
            raise ValueError("drift must be finite and non-negative or None")
        room = self.room
        if room is not None and (_finite(room) is None or float(room) < 0.0):
            raise ValueError("room must be finite and non-negative or None")
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 0
        ):
            raise ValueError("revision must be a non-negative int")
        if self.reason not in ("composed", "no_evidence"):
            raise ValueError("reason must be 'composed' or 'no_evidence'")
        if (
            isinstance(self.n_groups, bool)
            or not isinstance(self.n_groups, int)
            or self.n_groups < 0
        ):
            raise ValueError("n_groups must be a non-negative integer")
        if self.n_groups != len(self.axes):
            raise ValueError("n_groups must equal the number of present axes")


def compose_position_outlook(
    *,
    stage: Optional[str],
    signal_health: Optional[float],
    hold_full_health: Optional[float],
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    proof_r: Optional[float],
    giveback_cap_r: Optional[float],
    birth_regime: Optional[str],
    current_regime: Optional[str],
    barrier_room_ok: bool,
    barrier_room_unjudged: bool,
    continuation_caution: bool,
    forward_barrier: bool,
    barrier_room_atr: Optional[float],
    min_room_atr: Optional[float],
    flow_alignment: Optional[float],
    approach_predicts: Optional[str],
    approach_thesis_aligned: Optional[bool],
    bell_tick: bool,
    prior_revision: Optional[int],
) -> PositionOutlook:
    """Compose one tick's outlook from already-measured inputs (pure — no I/O, §6.2 formulas).

    Every axis is PRESENT-ONLY: a missing input drops its axis and the weights renormalize
    (``conviction.py`` 규약) — MISSING evidence never dilutes toward 0. A MEASURED zero is a
    different thing and deliberately stays in the denominator (검수 F6 정직 표기): the approach
    axis maps two of its four quadrants to 0 (§6.2 — the measured cohort only covered the other
    two: hold∧aligned=+1, break∧misaligned=−1; extending the favorable quadrants to nonzero would
    be an unmeasured prior), and an UNJUDGED structure horizon contributes 0. Both cap a perfect
    picture below +1.0 on ticks where they are present — that is the axis reporting "measured,
    verdict neutral", not dilution-by-absence. All inputs are the caller's watermark-bounded tick
    observations; nothing here re-reads anything, so replaying the same inputs reproduces the same
    outlook byte-for-byte (S9 replay-determinism gate).
    """
    axes: list[Tuple[str, float, float]] = []

    # c_thesis = 2·(signal_health / hold_full_health) − 1, clamp[-1, 1]
    health = _finite(signal_health)
    full = _finite(hold_full_health)
    if health is not None and full is not None and full > 0:
        axes.append(
            ("thesis", _clamp(2.0 * (health / full) - 1.0, -1.0, 1.0),
             OUTLOOK_AXIS_WEIGHTS["thesis"])
        )

    # drift = giveback / giveback_cap ; c_giveback = 1 − 2·clamp01(drift)
    fav = _finite(favorable_r)
    peak = _finite(max_favorable_r)
    cap = _finite(giveback_cap_r)
    drift: Optional[float] = None
    if fav is not None and peak is not None and cap is not None and cap > 0:
        giveback = max(0.0, peak - fav)
        drift = giveback / cap
        axes.append(
            ("giveback", 1.0 - 2.0 * _clamp(drift, 0.0, 1.0),
             OUTLOOK_AXIS_WEIGHTS["giveback"])
        )

    # c_approach — bell tick 1.0, off-bell 0.4 (§6.2 근거 코호트 규율)
    if approach_predicts is not None:
        if approach_predicts == "hold" and approach_thesis_aligned is True:
            c_approach = 1.0
        elif approach_predicts == "break" and approach_thesis_aligned is not True:
            c_approach = -1.0
        else:
            c_approach = 0.0
        axes.append(
            ("approach", c_approach,
             OUTLOOK_AXIS_WEIGHTS["approach"] if bell_tick else _APPROACH_OFF_BELL_WEIGHT)
        )

    # c_progress = 2·clamp01(max_favorable_r / proof_r) − 1
    proof = _finite(proof_r)
    if peak is not None and proof is not None and proof > 0:
        axes.append(
            ("progress", 2.0 * _clamp(peak / proof, 0.0, 1.0) - 1.0,
             OUTLOOK_AXIS_WEIGHTS["progress"])
        )

    # c_structure: +1 measured-clear · 0 unjudged · −1 measured-tight/caution · MISSING on the
    # fail-closed no-read shape (자가캐치): ``pyramid_structure_reads`` returns ``_NO_STRUCTURE``
    # (room_ok False, forward_barrier False, unjudged False) for a flat position, an UNUSABLE book,
    # or no candle. That is missingness, not a measured-tight verdict — mapping it to −1 would let
    # a book outage poison every position's conformance. It stays fail-closed where it matters
    # (the pyramid gate); here it drops like every other missing axis.
    if barrier_room_unjudged:
        axes.append(("structure", 0.0, OUTLOOK_AXIS_WEIGHTS["structure"]))
    elif forward_barrier or barrier_room_ok:
        axes.append(
            ("structure",
             1.0 if (barrier_room_ok and not continuation_caution) else -1.0,
             OUTLOOK_AXIS_WEIGHTS["structure"])
        )

    # c_regime = ±1 birth vs current (기존 REGIME_TRANSITION 과 같은 축)
    if birth_regime is not None and current_regime is not None:
        axes.append(
            ("regime", 1.0 if current_regime == birth_regime else -1.0,
             OUTLOOK_AXIS_WEIGHTS["regime"])
        )

    # c_flow = alignment (present-only pair — service._flow_alignment SSOT)
    alignment = _finite(flow_alignment)
    if alignment is not None:
        axes.append(("flow", alignment, OUTLOOK_AXIS_WEIGHTS["flow"]))

    total_weight = sum(weight for _, _, weight in axes)
    if axes and total_weight > 0:
        conformance = sum(c * w for _, c, w in axes) / total_weight
        reason = "composed"
    else:
        conformance, reason = 0.0, "no_evidence"

    # room = measured runway (ATR) / the pyramid room floor — the CONTINUOUS twin of
    # ``barrier_room_ok`` off the producer's OWN numerator (검수 S2 봉합: re-deriving it here from
    # the band edge was systematically tighter than the gate's mid-based yardstick). room >= 1.0
    # <=> the boolean gate's room condition, by construction.
    room: Optional[float] = None
    room_atr = _finite(barrier_room_atr)
    floor = _finite(min_room_atr)
    if room_atr is not None and floor is not None and floor > 0:
        room = room_atr / floor

    return PositionOutlook(
        stage=stage,
        conformance=_clamp(conformance, -1.0, 1.0),
        alignment=alignment,
        drift=drift,
        room=room,
        revision=(prior_revision + 1) if prior_revision is not None else 0,
        reason=reason,
        axes=tuple(axes),
        n_groups=len(axes),
    )
