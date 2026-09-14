"""Pure soft-fact classifier: ``ManageFrame`` + payoff/context reads -> concurrent ``SituationFact``.

Goal.md §3 lists 21 concurrent situations; the hard-fact subset (7) lives in
:mod:`auto_trade.position.classifier`. This slice (42i-d) adds the **first five soft facts** — the
payoff/context reads whose triggers are continuous R-multiples, soft-conviction group evidence, or
a regime change rather than unambiguous geometry:

* ``BREAKEVEN_EARNED``     — favorable excursion earned the breakeven-protection threshold (and the
                             stop has not already ratcheted to/beyond the NET-BE line — the same
                             ``payoff.net_breakeven_price`` the BE stop is placed at, F10).
* ``EXHAUSTION_GIVEBACK``  — a *proven* runner has given back more than the cap from its peak.
* ``TREND_ALIVE``          — in favorable profit with thesis-aligned momentum and no exhaustion.
* ``HEALTHY_PULLBACK``     — favorable but momentum weakened while structure holds ("눌림 not 붕괴").
* ``REGIME_TRANSITION``    — the live regime differs from the one the position was born in.
* ``MACRO_FAVORABLE_HOLD``  — (B4) a winner whose side is aligned with a favorable US-macro read
                             (risk_score sign). A P4-HOLD observability fact; the actual "hold
                             longer" behavior is the service-layer ManageHoldContext seam.

Discipline (mirrors the hard classifier):

* **Silence on missing input** — a fact whose driving input is ``None``/non-finite *abstains*
  (결측=발화 없음), never fabricates a situation. This is the soft parallel of the hard classifier's
  boundary-``None`` abstain. MACRO_FAVORABLE_HOLD abstains on an absent ``macro_context`` OR when the
  synthesizer returns ``None`` (no healthy ETF field) — 미장 부재/전멸 = 미발화.
* **Soft-only band** — these six map (in :mod:`auto_trade.position.priority`) to P3/P4 only; a soft
  read must never fabricate a P0/P1 safety/hard-invalidation fact (locked by test).
* **Not mutually exclusive** — the resolver selects the single action from the concurrent tuple.
  The one guaranteed exclusion is TREND_ALIVE vs HEALTHY_PULLBACK, which split on the momentum
  boundary (``>=`` vs ``<`` ``trend_align_min``), so at most one of the pair fires per tick.
* **Side-normalized** — ``favorable_r``/``momentum_value``/``structure_value`` are already
  side-oriented upstream (42i-a R unit, 42i-c thesis-support evidence), so the payoff facts are
  side-agnostic here; only the BREAKEVEN already-at-breakeven stop comparison is side-aware.

No I/O, no env, no order submission — this only reads the frame + already-computed scalars and
emits situation facts for the resolver to rank.

Peak-coupling note: the three giveback-dependent facts (EXHAUSTION_GIVEBACK / TREND_ALIVE /
HEALTHY_PULLBACK) all require an EVALUABLE giveback — a finite ``favorable_r`` AND
``max_favorable_r``. A missing/non-finite peak leaves ``_giveback_exhausted`` ``None`` and all three
ABSTAIN (결측=발화 없음): an unevaluable peak can neither fabricate an exhaustion nor fail open to a
live-runner fact. Only the peak-independent ``BREAKEVEN_EARNED`` (favorable-only) can still fire
without a peak.

Post-ADD giveback invariance (42j-c #2, lead judgment — matrix cell #8 ``ADD 직후 EXHAUSTION_GIVEBACK``,
locked, NO code here): after an 08 ADD blends the position the caller re-derives BOTH ``favorable_r``
and ``max_favorable_r`` from the SAME post-blend average entry over the SAME ORIGINAL entry per-unit
risk denominator (the 42i-f denominator lock, ``app/manage_execution._favorable_r``), and the durable
peak PRICE keeps folding across the blend (``note_position_mark``, position_id-scoped). So the giveback
this fact keys on — ``max_favorable_r − favorable_r = (peak_price − mark) / original_stop_distance`` —
is ENTRY-INVARIANT: the blended average entry cancels in the difference, leaving a purely price-based
peak-to-mark retrace in the ORIGINAL trade's R unit. The absolute R level shifts with the blend (a LONG
pullback add lowers the average entry, so both R reads rise together), but the EXHAUSTION_GIVEBACK
verdict (giveback > cap AND peak ≥ proof) is judged in the same original-R unit before and after the
ADD — the pyramid ADD's own blend can never reset a proven runner's exhaustion judgment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Mapping, Optional

from auto_trade.position.charter import effective_be_earn_r
from auto_trade.position.lifecycle import _DEFAULT_GIVEBACK_CAP, _DEFAULT_PROOF_R
from auto_trade.position.models import Situation, SituationFact
from auto_trade.position.evaluations import (
    PredicateState,
    ProducerEvaluationBatchV1,
    build_producer_batch,
)
from auto_trade.position.payoff import (
    PayoffConfig,
    net_breakeven_price,
    stop_at_or_beyond,
)
from auto_trade.position.ports import ManageFrame
from auto_trade.market_data.market_context import MarketContext
from auto_trade.market_data.models import MarketRegime
from auto_trade.market_data.risk_score import (
    RiskScoreConfig,
    macro_side_bias,
    synthesize_risk_score,
)
from auto_trade.strategies.models import Side

# EXHAUSTION_GIVEBACK reuses the lifecycle payoff-core thresholds VERBATIM (SSOT — no duplicate
# threshold declaration, per slice contract): a position is "proven" once its peak reaches
# ``proof_r``, and gives back a runner once it retreats more than ``giveback_cap`` from that peak.
# Both are the ats-validated 0.5 defaults owned by :mod:`auto_trade.position.lifecycle`; importing
# them here keeps a single source so the soft fact and the lifecycle reducer can never disagree.
#
# S2 (2026-07-27) ROLE DEMOTION: these two are now the BOOK FALLBACK. A position carrying a management
# charter is judged against ITS thresholds, which the caller resolves ONCE per tick and injects (see
# ``classify_soft_situations``) precisely so the reducer and this fact cannot resolve them differently.
_PROOF_R = _DEFAULT_PROOF_R
_GIVEBACK_CAP = _DEFAULT_GIVEBACK_CAP

# Registered operator dial (C6). Key + sanity bounds live in ``infra.config``; the DEFAULT VALUE
# stays here at the consumer. ``manage`` never imports ``infra`` (layer inversion), so the key
# string is declared here and a contract test locks it against the registry.
BREAKEVEN_EARNED_R_KEY = "manage.breakeven_earned_r"


@dataclass(frozen=True)
class SoftFactConfig:
    """Validated soft-fact thresholds (PayoffConfig/LevelConfig pattern; bounds checked at build).

    Both defaults cite a documented basis (0-A: not intuited constants) and are forward-reweight
    targets (09 IC), the same discipline as the conviction weight priors.
    """

    # BREAKEVEN_EARNED threshold. V2 SSOT = ``trade/manage/breakeven_r.py::trigger_multiple()``
    # default 1.0R ("+R multiple required to trigger BE move" — the validated basis, reference only,
    # never imported). Strictly above ``proof_r`` (0.5) so "breakeven earned" is a stronger proof
    # than the lifecycle proof gate, i.e. a runner is proven before it has earned BE protection.
    # 2026-07-23 (#3): the BE STOP LEVEL is now net-BE (payoff.breakeven_stop, entry + round-trip fee)
    # so a "breakeven" exit is genuinely risk-free after both taker fees, not a raw-entry loss. The
    # EARLIER-BE tuning (this threshold 1.0R → 0.5R) is DEFERRED to a focused follow-up: at 0.5R
    # BREAKEVEN_EARNED (P3, alphabetically < exhaustion_giveback) would preempt the EXHAUSTION/TREND
    # structure trail's FIRST tighten in the [0.5R, 1.0R) band — analysably safe (net-BE is a one-shot
    # floor, then it abstains and the trail supersedes via no-retreat), but an election-behavior change
    # that needs the 3-channel interaction review + paper data before shipping. Kept at 1.0R here.
    be_earn_r: float = 1.0
    # TREND_ALIVE / HEALTHY_PULLBACK momentum boundary. ``momentum_value`` (42i-c) is already
    # side-normalized to [-1, +1] where +1 = strong thesis-aligned momentum; ``>= 0.0`` = the
    # conservative neutral boundary (a non-negative directional read = trend still aligned), ``<``
    # = weakened (a pullback). 0.0 is the neutral center, not an intuited magnitude.
    trend_align_min: float = 0.0

    def __post_init__(self) -> None:
        if (
            isinstance(self.be_earn_r, bool)
            or not isinstance(self.be_earn_r, (int, float))
            or not math.isfinite(self.be_earn_r)
            or self.be_earn_r <= 0
        ):
            raise ValueError("be_earn_r must be finite and positive")
        # STRICTLY above the lifecycle proof gate (C6 REFUTE): the field docstring's "Strictly above
        # ``proof_r``" was prose only, so the DEFERRED election-behavior change it describes (BE 1.0R
        # → 0.5R, which lets P3 BREAKEVEN_EARNED preempt the EXHAUSTION/TREND trail's first tighten in
        # the [0.5R, 1.0R) band) could be shipped by one line of operator JSON — bypassing the
        # 3-channel interaction review the docstring requires. Codifying it means the invariant fails
        # LOUDLY at boot instead of silently re-ordering the P3 election. Lowering BE to/below proof is
        # a DESIGN slice (review + paper data), not a dial.
        # BOOK-level invariant (both sides are book constants). The per-position charter preserves the
        # same ordering by construction — ``charter.be_earn_r >= charter.proof_r * 1.5`` is clamped at
        # resolution (``manage/charter``) — so re-unitizing the pair cannot smuggle the deferred
        # election change past this boot check.
        if self.be_earn_r <= _PROOF_R:
            raise ValueError(
                "be_earn_r must exceed the lifecycle proof_r "
                f"({_PROOF_R}) — an earlier BE is a design change, not a dial"
            )
        if (
            isinstance(self.trend_align_min, bool)
            or not isinstance(self.trend_align_min, (int, float))
            or not math.isfinite(self.trend_align_min)
        ):
            raise ValueError("trend_align_min must be finite")

    @classmethod
    def from_tuning(cls, tuning: Optional[Mapping[str, float]]) -> "SoftFactConfig":
        """Build from the runtime ``numeric_tuning`` dials; an unset dial keeps its default.

        Only ``be_earn_r`` is a dial — the R multiple at which BREAKEVEN_EARNED arms the net-BE stop.
        It is tunable UPWARD (later BE = longer trail runway) and downward only to just above the
        lifecycle ``proof_r``; at/below it ``__post_init__`` fails the boot, because that is the
        DEFERRED election-behavior change (BE preempting the trail's first tighten), not a dial.
        ``trend_align_min`` stays fixed at the neutral 0.0 boundary of an already-normalized momentum
        read: it is a SIGN convention, not a magnitude to tune (§7-6 no dial sprawl).
        """
        if not tuning:
            return cls()
        base = cls()
        return cls(
            be_earn_r=float(dict(tuning).get(BREAKEVEN_EARNED_R_KEY, base.be_earn_r)),
            trend_align_min=base.trend_align_min,
        )


def _finite(value: Optional[float]) -> Optional[float]:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _giveback_exhausted(
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    *,
    proof_r: float,
    giveback_cap: float,
) -> Optional[bool]:
    """Whether a proven runner has given back MORE than the cap from its peak (lifecycle core), or
    ``None``.

    ``None`` when either R read is missing/non-finite (unevaluable — the fact then abstains). The
    peak is normalized against the current read (``peak = max(max, fav)``) exactly as the lifecycle
    reducer does, so observation lag (a stale recorded max below a fresh new-high favorable read)
    never manufactures a negative giveback. Fires only when the peak actually PROVED
    (``peak >= proof_r``) — a big relative giveback on a runner that never proved is not exhaustion.

    Boundary parity (S1 fix): the giveback test is STRICT ``>``, the exact complement of the
    lifecycle reducer's alive test (``giveback <= giveback_cap`` -> TREND_ALIVE). At ``giveback ==
    cap`` the reducer keeps the runner alive, so this soft fact must NOT call it exhausted, else the
    two SSOTs contradict at the boundary (the module docstring's "VERBATIM" claim would be false).
    Both thresholds are therefore INJECTED (S2): the caller resolves the position's charter once and
    hands the SAME two numbers to the reducer, so the complement holds per position, not just globally.
    """
    fav = _finite(favorable_r)
    peak_raw = _finite(max_favorable_r)
    if fav is None or peak_raw is None:
        return None
    peak = max(peak_raw, fav)
    return peak >= proof_r and (peak - fav) > giveback_cap


def _already_breakeven(position, side: Side, payoff_config: PayoffConfig) -> bool:
    """True when the stop already sits at/beyond the NET-BE line (side-aware) — nothing to add.

    F10 (SL-1) — THE LINE IS ``payoff.net_breakeven_price``, NOT RAW ENTRY. The BE move this fact
    authorizes places the stop at the round-trip-cost-covering line (``payoff.breakeven_stop``), so
    judging "already breakeven" against RAW entry compared two different lines: a LONG stop anywhere in
    ``[entry, net_BE)`` — e.g. exactly at entry 100.00 when the line is ~100.10 (cost 0.0010) — read as
    already-breakeven, so the fee-covering upgrade was suppressed for as long as the stop stayed in
    that band. It was NOT unconditional: any other advance (the structure trail, when it has an anchor
    and clears the noise floor) still lifts the stop past the line. SHORT is the mirror image. Sharing
    ``net_breakeven_price`` AND the ``stop_at_or_beyond`` predicate with the producer ends both the
    line disagreement and the boundary disagreement (S2).
    """
    stop = position.current_stop
    if stop is None:
        return False
    net_be = net_breakeven_price(side, position.entry_price, payoff_config)
    return stop_at_or_beyond(side, stop, net_be)


def _is_resolvable_regime(regime: Optional[MarketRegime]) -> bool:
    """A regime usable for a transition read: present and not the UNKNOWN (판정 불가) sentinel."""
    return regime is not None and regime is not MarketRegime.UNKNOWN


def _classify_soft_facts(
    frame: ManageFrame,
    *,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    momentum_value: Optional[float],
    structure_value: Optional[float],
    current_regime: Optional[MarketRegime],
    birth_regime: Optional[MarketRegime],
    config: SoftFactConfig,
    payoff_config: PayoffConfig,
    macro_context: Optional[MarketContext] = None,
    risk_score_config: Optional[RiskScoreConfig] = None,
    proof_r: Optional[float] = None,
    giveback_cap_r: Optional[float] = None,
) -> tuple[SituationFact, ...]:
    """Emit the concurrent soft situation facts for one position on one tick (pure, no I/O).

    Facts are order-deterministic and NOT mutually exclusive (the resolver selects one action),
    except TREND_ALIVE / HEALTHY_PULLBACK which are split by the momentum boundary. Every fact
    abstains when its driving input is missing (결측=발화 없음). Returns an empty tuple when nothing
    fires (the caller concatenates these onto the hard facts before resolving).

    ``proof_r`` / ``giveback_cap_r`` (S2) are the PER-POSITION payoff-core thresholds the caller
    resolved from this position's management charter — the SAME two numbers it feeds the lifecycle
    reducer, so the reducer's alive test and this fact's exhaustion test stay exact complements. Both
    ``None`` (an offline caller, or a position with no charter) falls back to the module's book
    constants = byte-identical to the pre-S2 tick. ``be_earn_r`` is charter-resolved off the frame
    (``charter.be_earn_r``) because the BE fact is the only consumer of that threshold, so there is no
    second resolution to keep in step.
    """
    if not isinstance(config, SoftFactConfig):
        raise ValueError("config must be a SoftFactConfig")
    # F10: the BE fact and the BE stop producer must read ONE net-BE line, so the caller passes the
    # SAME PayoffConfig it will hand ``breakeven_stop`` (no default instance here — a silently
    # defaulted fee would re-create the dual-SSOT this fix removes).
    if not isinstance(payoff_config, PayoffConfig):
        raise ValueError("payoff_config must be a PayoffConfig")
    position = frame.position
    side = position.side
    observed_at = frame.observed_at
    frame_ref = f"frame:{frame.frame_id}"
    facts: List[SituationFact] = []

    def _emit(situation: Situation, *evidence: str) -> None:
        facts.append(
            SituationFact(
                situation=situation,
                observed_at=observed_at,
                evidence_refs=(frame_ref, *evidence),
            )
        )

    fav = _finite(favorable_r)
    momentum = _finite(momentum_value)
    structure = _finite(structure_value)
    resolved_proof_r = _PROOF_R if proof_r is None else proof_r
    resolved_giveback_cap = _GIVEBACK_CAP if giveback_cap_r is None else giveback_cap_r
    resolved_be_earn_r = effective_be_earn_r(position.charter, payoff_config.breakeven_min_r)
    exhausted = _giveback_exhausted(
        favorable_r,
        max_favorable_r,
        proof_r=resolved_proof_r,
        giveback_cap=resolved_giveback_cap,
    )

    # BREAKEVEN_EARNED — favorable excursion earned BE protection, and the stop is not already
    # at/beyond the NET-BE line (a re-fire would be a no-op protection move).
    if (
        fav is not None
        and fav >= resolved_be_earn_r
        and not _already_breakeven(position, side, payoff_config)
    ):
        _emit(
            Situation.BREAKEVEN_EARNED,
            f"favorable_r:{fav}",
            f"be_earn_r:{resolved_be_earn_r}",
        )

    # EXHAUSTION_GIVEBACK — a proven runner retreated more than the cap from its peak.
    if exhausted is True:
        _emit(
            Situation.EXHAUSTION_GIVEBACK,
            f"favorable_r:{fav}",
            f"max_favorable_r:{_finite(max_favorable_r)}",
            f"giveback_cap:{resolved_giveback_cap}",
        )

    # TREND_ALIVE — in favorable profit, momentum still thesis-aligned, and PROVEN-NOT-exhausting.
    # ``exhausted is False`` (not ``is not True``): a missing/non-finite peak leaves ``exhausted``
    # None, and a runner whose giveback is UNEVALUABLE must not fail open to a live-runner fact
    # (계약 1 결측=발화 없음, matching the lifecycle reducer's conservative fallback). Split from
    # HEALTHY_PULLBACK on the momentum boundary (>= vs <), so at most one of the pair fires.
    if (
        fav is not None
        and fav > 0
        and momentum is not None
        and momentum >= config.trend_align_min
        and exhausted is False
    ):
        _emit(
            Situation.TREND_ALIVE,
            f"favorable_r:{fav}",
            f"momentum_value:{momentum}",
        )

    # HEALTHY_PULLBACK — favorable but momentum weakened while structure holds ("눌림 not 붕괴").
    # Same ``exhausted is False`` fail-closed as TREND_ALIVE: an unevaluable giveback abstains.
    if (
        fav is not None
        and fav > 0
        and momentum is not None
        and momentum < config.trend_align_min
        and structure is not None
        and structure > 0
        and exhausted is False
    ):
        _emit(
            Situation.HEALTHY_PULLBACK,
            f"favorable_r:{fav}",
            f"momentum_value:{momentum}",
            f"structure_value:{structure}",
        )

    # REGIME_TRANSITION — the live regime differs from the birth regime (both resolvable, i.e.
    # present and not UNKNOWN). A missing birth regime (no producer yet) or an UNKNOWN read abstains.
    if (
        _is_resolvable_regime(birth_regime)
        and _is_resolvable_regime(current_regime)
        and birth_regime is not current_regime
    ):
        _emit(
            Situation.REGIME_TRANSITION,
            f"birth_regime:{birth_regime.value}",
            f"current_regime:{current_regime.value}",
        )

    # MACRO_FAVORABLE_HOLD (B4, 대표님 2026-07-20 "지수/뉴스가 유리하고 수익권이면 좀 더 홀드") — a
    # 3-condition AND: (1) a macro read exists (risk_score not None: at least one healthy ETF field
    # — 미장 부재/전멸 = 미발화, 결측=발화 없음), (2) the position is in profit (favorable_r>0, the
    # 수익권 gate — never manufactured on a missing/losing R), and (3) the position side is ALIGNED
    # with a favorable macro read (macro_side_bias == +1: LONG under risk-on, SHORT under risk-off).
    # Adverse (side vs macro opposed) or neutral (inside the deadband) = 미발화. This soft P4-HOLD
    # fact is observability; its BEHAVIORAL effect (holding past the time-stop) is the service-layer
    # ManageHoldContext seam, derived from the SAME macro read — never a hard action here.
    if macro_context is not None:
        risk_score = synthesize_risk_score(macro_context.us_market, risk_score_config)
        if (
            risk_score is not None
            and fav is not None
            and fav > 0
            and macro_side_bias(risk_score, side is Side.LONG, risk_score_config) == 1
        ):
            _emit(
                Situation.MACRO_FAVORABLE_HOLD,
                f"favorable_r:{fav}",
                f"risk_score:{risk_score}",
                f"side:{side.value}",
            )

    return tuple(facts)


_SOFT_SITUATIONS = (
    Situation.BREAKEVEN_EARNED,
    Situation.EXHAUSTION_GIVEBACK,
    Situation.TREND_ALIVE,
    Situation.HEALTHY_PULLBACK,
    Situation.REGIME_TRANSITION,
    Situation.MACRO_FAVORABLE_HOLD,
)


def evaluate_soft_situations(
    frame: ManageFrame,
    *,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    momentum_value: Optional[float],
    structure_value: Optional[float],
    current_regime: Optional[MarketRegime],
    birth_regime: Optional[MarketRegime],
    config: SoftFactConfig,
    payoff_config: PayoffConfig,
    macro_context: Optional[MarketContext] = None,
    risk_score_config: Optional[RiskScoreConfig] = None,
    proof_r: Optional[float] = None,
    giveback_cap_r: Optional[float] = None,
) -> ProducerEvaluationBatchV1:
    """Evaluate each soft predicate once with explicit missing-input states."""
    facts = _classify_soft_facts(
        frame,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=momentum_value,
        structure_value=structure_value,
        current_regime=current_regime,
        birth_regime=birth_regime,
        config=config,
        payoff_config=payoff_config,
        macro_context=macro_context,
        risk_score_config=risk_score_config,
        proof_r=proof_r,
        giveback_cap_r=giveback_cap_r,
    )
    by_situation = {fact.situation: fact for fact in facts}
    fav = _finite(favorable_r)
    peak = _finite(max_favorable_r)
    momentum = _finite(momentum_value)
    structure = _finite(structure_value)
    regime_missing = not (
        _is_resolvable_regime(birth_regime) and _is_resolvable_regime(current_regime)
    )
    macro_missing = macro_context is None or fav is None
    if macro_context is not None and synthesize_risk_score(
        macro_context.us_market, risk_score_config
    ) is None:
        macro_missing = True
    unavailable = {
        Situation.BREAKEVEN_EARNED: fav is None,
        Situation.EXHAUSTION_GIVEBACK: fav is None or peak is None,
        Situation.TREND_ALIVE: fav is None or peak is None or momentum is None,
        Situation.HEALTHY_PULLBACK: (
            fav is None or peak is None or momentum is None or structure is None
        ),
        Situation.REGIME_TRANSITION: regime_missing,
        Situation.MACRO_FAVORABLE_HOLD: macro_missing,
    }
    rows = []
    for situation in _SOFT_SITUATIONS:
        fact = by_situation.get(situation)
        if fact is not None:
            state, reason, refs = (
                PredicateState.FIRED,
                "predicate_true",
                fact.evidence_refs,
            )
        elif unavailable[situation]:
            state, reason, refs = PredicateState.UNEVALUABLE, "required_input_missing", ()
        else:
            state, reason, refs = PredicateState.NOT_FIRED, "predicate_false", ()
        rows.append((situation.value, situation, state, reason, refs))
    return build_producer_batch(
        producer_id="manage.soft",
        producer_version="soft.v1",
        observed_at=frame.observed_at,
        input_payload={
            "frame": frame,
            "favorable_r": favorable_r,
            "max_favorable_r": max_favorable_r,
            "momentum_value": momentum_value,
            "structure_value": structure_value,
            "current_regime": current_regime,
            "birth_regime": birth_regime,
            "config": config,
            "payoff_config": payoff_config,
            "macro_context": macro_context,
            "risk_score_config": risk_score_config,
            "proof_r": proof_r,
            "giveback_cap_r": giveback_cap_r,
        },
        rows=rows,
    )


def classify_soft_situations(
    frame: ManageFrame,
    *,
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
    momentum_value: Optional[float],
    structure_value: Optional[float],
    current_regime: Optional[MarketRegime],
    birth_regime: Optional[MarketRegime],
    config: SoftFactConfig,
    payoff_config: PayoffConfig,
    macro_context: Optional[MarketContext] = None,
    risk_score_config: Optional[RiskScoreConfig] = None,
    proof_r: Optional[float] = None,
    giveback_cap_r: Optional[float] = None,
) -> tuple[SituationFact, ...]:
    """Compatibility projection of the canonical three-state soft evaluation."""
    return evaluate_soft_situations(
        frame,
        favorable_r=favorable_r,
        max_favorable_r=max_favorable_r,
        momentum_value=momentum_value,
        structure_value=structure_value,
        current_regime=current_regime,
        birth_regime=birth_regime,
        config=config,
        payoff_config=payoff_config,
        macro_context=macro_context,
        risk_score_config=risk_score_config,
        proof_r=proof_r,
        giveback_cap_r=giveback_cap_r,
    ).facts


__all__ = [
    "BREAKEVEN_EARNED_R_KEY",
    "SoftFactConfig",
    "classify_soft_situations",
    "evaluate_soft_situations",
]
