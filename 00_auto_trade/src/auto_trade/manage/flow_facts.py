"""Pure 42i-h P2 forced-reduce detectors: ``ManageFrame`` + flow reads -> ``SituationFact``.

Goal.md §3 #8 (``ADVERSE_LIQUIDITY_SHIFT`` -> ``PARTIAL_EXIT``) and #9 (``REVERSAL_EVIDENCE`` ->
``EXIT_ONLY``) are the two P2 detector facts the hard/soft classifiers do NOT produce. This slice
(42i-h) adds both, sharing ONE caller-supplied flow-factor SSOT (no dualization):

* ``ADVERSE_LIQUIDITY_SHIFT`` (flow / positioning ONLY) — derivatives/order-flow crowd shift against
  the position. Fires when **>= ``adverse_min_factors`` (2)** of three flow factors co-fire:
    (a) OI unwind      — 1h ΔOI rolling z <= ``oi_unwind_z`` (-2.5) AND price adverse (price×OI decomp)
    (b) taker flip     — >= ``taker_min_run`` (3) consecutive adverse taker bars AND rolling z <= -1.5
    (c) funding crowding — held-side funding at >= ``funding_crowd_pct`` (95th) percentile AND price
                           adverse (sign-flip trigger is FORBIDDEN — research.md §3, a negative flip
                           coincides with local bottoms and would kill a winner at the low).
* ``REVERSAL_EVIDENCE`` (heterogeneous confluence) — a genuine trend reversal, NOT mere flow. Fires
  ONLY when **all three heterogeneous categories** confirm (research.md §4 "이질 카테고리 >=3"):
    (1) HTF (>=15m) reversal candle pattern AGAINST the position + volume expansion
    (2) momentum collapse (the 42i-c momentum evidence turned <= ``momentum_collapse`` against thesis)
    (3) >= 1 flow factor (the SAME (a)/(b)/(c) SSOT above).
  A 2-category confluence does NOT fire REVERSAL and is NOT downgraded to ADVERSE here — ADVERSE is
  the flow-only fact and is emitted independently by :func:`classify_adverse_situation` from its own
  >= 2-factor gate; the two detectors never re-label each other (lead override of research §4's
  "2->ADVERSE 강등", to keep the semantics disjoint: ADVERSE = flow, REVERSAL = reversal).

Discipline (mirrors :mod:`auto_trade.manage.soft_facts` / :mod:`~.disqualifiers`):

* **Winner protection is paramount.** A P2 REVERSAL flattens (``EXIT_ONLY``) and a P2 ADVERSE trims
  (``PARTIAL_EXIT``); a false fire kills a winner, so every factor ABSTAINS on a missing/non-finite
  input (결측=발화 없음) and a **single candle can never fire REVERSAL** (the pattern needs >= 3 bars
  AND all three categories must confirm). No absolute price/OI threshold is invented — every gate is
  a rolling-distribution z / percentile the caller supplies (research.md §5 "percentile/z 만이 문헌-
  정합"; absolute % is explicitly forbidden).
* **Side-symmetric.** ``price_change_frac`` (signed) + ``side`` decides "adverse" INSIDE the detector,
  the taker run/z and funding percentile are re-oriented by ``side`` here, and the reversal pattern is
  matched for the OPPOSITE side — so a LONG and a mirrored SHORT produce mirrored facts (locked by
  test), and no orientation leaks to the producer.
* **Caller-supplied flow reads — WIRED AND LIVE (no longer a dormant seam).** research.md §5 requires
  the 1h-ΔOI / taker distributions be **self-measured from collected frames THEN confirmed** before any
  threshold is load-bearing, and inventing a rolling z with no measured distribution would violate 0-A
  (직관 하드코딩) and could trim winners on garbage z. So the detector stays a PURE function over
  caller-supplied :class:`FlowReads` (each field ``None`` -> that factor abstains) — but the producer it
  once waited for EXISTS and is injected: ``app/bootstrap.py`` builds a
  :class:`~auto_trade.app.flow_reader.FlowObservationReader` over the durable
  :class:`~auto_trade.infra.flow_observations.SqliteFlowObservationStore` history the scan lane writes,
  and passes it as ``flow_reads_source`` (``bootstrap.py:602``); ``app/manage_execution`` reads it at
  each frame watermark. Each derivation self-gates on its own min-n, so a read is ``None`` only while
  ITS window is thin — never because the wiring is missing. Live evidence (lead, journal 실측
  2026-07-26): ``ADVERSE_LIQUIDITY_SHIFT`` fired **102** times (so >= 2 flow factors really do co-fire
  live), ``REVERSAL_EVIDENCE`` **0** times — REVERSAL additionally needs categories (1) HTF pattern +
  volume expansion and (2) momentum collapse to co-occur, and WHICH of those was missing is unmeasured
  (not asserted here). Thresholds remain 09-IC forward-tuning dials throughout.
* **Bar-aligned flow is annotated, not judged (DC-2).** The HTF window already passed in carries the
  per-bar taker aggregates, so :func:`bar_flow_evidence` attaches the bar-level readings (imbalance,
  robust delta z, CVD 빗각, price-vs-CVD rank gap) to a fact that ALREADY fired. That distribution is
  unmeasured, so it gates nothing: both detectors' firing conditions are byte-identical with or without
  it (mutation-locked by test). Promoting any of these readings to a factor requires a measured
  distribution first — the same rule the ``FlowReads`` thresholds live under.

The ``EXIT_ONLY`` a fired REVERSAL routes to is a *terminal* exit ONLY: the opposite (reverse) entry
must re-enter through a fresh 03->07 pipeline in a NEW frame (Goal.md §1 REVERSE / §9 #5, research §6).
08 emits no opposite entry here — that "종결 전 반대 진입 0" invariant is M6's (secondary/reverse)
responsibility; this detector only produces the terminal-exit fact.

No I/O, no env, no order submission — reads the frame + caller-supplied scalars only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.ports import ManageFrame
from auto_trade.manage.soft_facts import _finite
from auto_trade.observe.indicators import build_bar_flow_facts
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side
from auto_trade.strategy.pattern_primitives import directional_reversal_pattern


@dataclass(frozen=True)
class AdverseFlowConfig:
    """Validated flow-factor thresholds (SoftFactConfig/DisqualifierConfig pattern).

    Every default is the research-consensus METHOD anchor (rolling z / percentile), NOT a measured
    magnitude — the real distributions are self-measured from collected frames before the thresholds
    are load-bearing (research.md §5, "미실측=미확정"). All are 09-IC forward-tuning dials.
    """

    # (a) OI unwind — 1h ΔOI rolling z gate (research.md §3.1 "z<=-2.5~-3"). Must be finite negative:
    # an unwind is a LOW z (open interest bleeding out), so the gate sits on the negative tail. NOT an
    # absolute % (explicitly forbidden). Paired with a price-adverse gate (price×OI 4-quadrant decomp).
    oi_unwind_z: float = -2.5
    # (b) taker flip — minimum consecutive adverse taker bars (research.md §3.2 ">=3봉@5m") ...
    taker_min_run: int = 3
    # ... AND the adverse-oriented taker rolling z gate ("z<=-1.5~-2"). Finite negative (adverse tail).
    taker_flip_z: float = -1.5
    # (c) funding crowding — held-side funding percentile within its 30d distribution (research.md §3.3
    # "보유 방향 funding >=95pct"). Must be strictly above the 0.5 median so the LONG (>= pct) and SHORT
    # (<= 1-pct) crowding bands never overlap. Paired with a price-adverse gate (역행 시작); a bare
    # funding sign-flip is FORBIDDEN (research.md §3.3 — flip coincides with local bottoms).
    funding_crowd_pct: float = 0.95
    # ADVERSE fires when at least this many of the three factors co-fire (research.md §3 ">=2 합류").
    adverse_min_factors: int = 2

    def __post_init__(self) -> None:
        for name in ("oi_unwind_z", "taker_flip_z"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value >= 0
            ):
                raise ValueError(f"{name} must be a finite negative z (adverse tail)")
        if isinstance(self.taker_min_run, bool) or not isinstance(self.taker_min_run, int) or self.taker_min_run < 1:
            raise ValueError("taker_min_run must be a positive integer")
        if (
            isinstance(self.funding_crowd_pct, bool)
            or not isinstance(self.funding_crowd_pct, (int, float))
            or not math.isfinite(self.funding_crowd_pct)
            or not 0.5 < self.funding_crowd_pct <= 1.0
        ):
            raise ValueError("funding_crowd_pct must be in (0.5, 1.0]")
        if (
            isinstance(self.adverse_min_factors, bool)
            or not isinstance(self.adverse_min_factors, int)
            or not 2 <= self.adverse_min_factors <= 3
        ):
            raise ValueError("adverse_min_factors must be 2 or 3")


@dataclass(frozen=True)
class ReversalConfig:
    """Validated reversal-confluence thresholds (09-IC forward-tuning dials)."""

    # (2) momentum collapse — the 42i-c momentum evidence (side-normalized to [-1, +1], +1 = thesis
    # aligned) turned MEANINGFULLY against the thesis. Must be finite and in [-1, 0): a mild negative
    # (e.g. -0.3) is a HEALTHY_PULLBACK (soft_facts, structure holds), not a reversal — the reversal
    # gate requires a strong collapse. -0.5 is the conservative mid-adverse anchor, a 09-IC dial.
    momentum_collapse: float = -0.5
    # (1) volume expansion — the last closed HTF bar's volume must exceed this multiple of the prior
    # window mean (a reversal candle on expanding volume, research.md §4). > 1.0 (expansion, not merely
    # average). Forward-tuning dial (research pins no magnitude).
    vol_expansion_mult: float = 1.5
    # Prior-window length (in bars) for the volume baseline, and the minimum prior bars required to
    # compute a meaningful baseline (fewer -> the volume read abstains, so category (1) abstains).
    vol_lookback: int = 20
    vol_min_bars: int = 5

    def __post_init__(self) -> None:
        if (
            isinstance(self.momentum_collapse, bool)
            or not isinstance(self.momentum_collapse, (int, float))
            or not math.isfinite(self.momentum_collapse)
            or not -1.0 <= self.momentum_collapse < 0.0
        ):
            raise ValueError("momentum_collapse must be finite and in [-1, 0)")
        if (
            isinstance(self.vol_expansion_mult, bool)
            or not isinstance(self.vol_expansion_mult, (int, float))
            or not math.isfinite(self.vol_expansion_mult)
            or self.vol_expansion_mult <= 1.0
        ):
            raise ValueError("vol_expansion_mult must be finite and > 1.0")
        for name in ("vol_lookback", "vol_min_bars"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.vol_min_bars > self.vol_lookback:
            raise ValueError("vol_min_bars must not exceed vol_lookback")


@dataclass(frozen=True)
class FlowReads:
    """Caller-supplied rolling-distribution flow reads (each ``None`` -> that factor abstains).

    RAW / signed values — the detector applies ``side`` internally so side-symmetry is owned here (not
    the producer). Every field is a self-measured rolling statistic (research.md §5), filled live by
    :class:`~auto_trade.app.flow_reader.FlowObservationReader` over the durable flow-observation history
    (injected at ``app/bootstrap.py:602``). A field is ``None`` only when ITS own derivation abstained —
    below its min-n, no lagged partner, or a store fault the app swallows fail-soft — so an absent read
    means "that statistic is not trustworthy yet on this frame", never "nothing produces it".
    """

    # Rolling z-score of the 1h open-interest change (coin units, as ``binance_rest`` already reports).
    oi_delta_z: Optional[float] = None
    # Signed 1h price return (fraction). Adverse = opposes the position side (long: < 0, short: > 0).
    # Shared by the OI-unwind and funding-crowding price-adverse gates.
    price_change_frac: Optional[float] = None
    # Rolling z-score of the taker buy/sell ratio (> 0 = more aggressive BUYING than usual).
    taker_ratio_z: Optional[float] = None
    # SIGNED consecutive-run of the taker imbalance: +N = N bars of net buying, -N = N bars of net
    # selling. The detector converts it to an adverse-run by side (long: selling run, short: buying).
    taker_ratio_run_signed: Optional[int] = None
    # Percentile RANK of the current funding within its 30d distribution ([0, 1]; 0 = most negative,
    # 1 = most positive). The detector re-orients "held-side crowding" by side.
    funding_pct_rank: Optional[float] = None


def _fmt(value: float) -> str:
    return f"{value:.6g}"


def _finite_int(value: Optional[int]) -> Optional[int]:
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _price_adverse(price_change_frac: float, side: Side) -> bool:
    """True when a signed price move opposes the held position (long: down, short: up)."""
    return price_change_frac < 0 if side is Side.LONG else price_change_frac > 0


def _oi_unwind(frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig) -> Optional[str]:
    z = _finite(reads.oi_delta_z)
    price = _finite(reads.price_change_frac)
    if z is None or price is None:
        return None
    if z <= config.oi_unwind_z and _price_adverse(price, frame.position.side):
        return f"oi_unwind:z={_fmt(z)},dprice={_fmt(price)}"
    return None


def _taker_flip(frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig) -> Optional[str]:
    run = _finite_int(reads.taker_ratio_run_signed)
    z = _finite(reads.taker_ratio_z)
    if run is None or z is None:
        return None
    side = frame.position.side
    # Re-orient to the adverse direction by side: a LONG suffers a SELLING run (negative signed run)
    # and a LOW buy/sell z; a SHORT suffers a BUYING run (positive signed run) and a HIGH z.
    adverse_run = -run if side is Side.LONG else run
    adverse_z = z if side is Side.LONG else -z
    if adverse_run >= config.taker_min_run and adverse_z <= config.taker_flip_z:
        return f"taker_flip:run={run},z={_fmt(z)}"
    return None


def _funding_crowding(
    frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig
) -> Optional[str]:
    rank = _finite(reads.funding_pct_rank)
    price = _finite(reads.price_change_frac)
    if rank is None or price is None or not 0.0 <= rank <= 1.0:
        return None
    side = frame.position.side
    # Held-side crowding: a LONG is crowded when funding sits at the TOP of its range (longs paying),
    # a SHORT when funding sits at the BOTTOM (shorts paying) — the mirror percentile.
    crowded = (
        rank >= config.funding_crowd_pct
        if side is Side.LONG
        else rank <= (1.0 - config.funding_crowd_pct)
    )
    if crowded and _price_adverse(price, side):
        return f"funding_crowding:rank={_fmt(rank)},dprice={_fmt(price)}"
    return None


def _flow_factor_details(
    frame: ManageFrame, reads: FlowReads, config: AdverseFlowConfig
) -> List[str]:
    """The fired flow-factor evidence details (SSOT shared by ADVERSE and REVERSAL category (3))."""
    details: List[str] = []
    for factor in (_oi_unwind, _taker_flip, _funding_crowding):
        detail = factor(frame, reads, config)
        if detail is not None:
            details.append(detail)
    return details


def classify_adverse_situation(
    frame: ManageFrame,
    *,
    flow_reads: FlowReads,
    config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
) -> tuple[SituationFact, ...]:
    """Emit 0-or-1 ``ADVERSE_LIQUIDITY_SHIFT`` (P2 PARTIAL_EXIT) from the flow factors (pure).

    Returns a single-element tuple when at least ``adverse_min_factors`` (2) factors co-fire, else
    an empty tuple. S8 (가산): OPPOSITE-side signal flow running above its measured base rate
    (``opposite_flow_excess`` — signal_flow.flow_excess, all measured quantities) counts as one
    additional factor beside the three market-flow factors — the min stays 2, so the seam is purely
    ADDITIVE evidence (None/False = the pre-S8 three-factor read, byte-identical). Flow-only
    otherwise: never reads the reversal pattern / momentum (REVERSAL's confluence). Every factor
    abstains on a missing read.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(flow_reads, FlowReads):
        raise ValueError("flow_reads must be a FlowReads")
    if not isinstance(config, AdverseFlowConfig):
        raise ValueError("config must be an AdverseFlowConfig")
    details = _flow_factor_details(frame, flow_reads, config)
    if opposite_flow_excess is True:
        details = (*details, "opposite_flow:excess")
    if len(details) < config.adverse_min_factors:
        return ()
    return (
        SituationFact(
            situation=Situation.ADVERSE_LIQUIDITY_SHIFT,
            observed_at=frame.observed_at,
            evidence_refs=(f"frame:{frame.frame_id}", *details),
        ),
    )


def _volume_expanded(candles: Sequence[CandleBar], config: ReversalConfig) -> Optional[bool]:
    """Whether the last closed bar's volume exceeds the prior-window baseline, or ``None`` (abstain).

    ``None`` when fewer than ``vol_min_bars`` prior bars exist (no meaningful baseline) or the baseline
    is non-positive — category (1) then abstains rather than fabricating an expansion.
    """
    n = len(candles)
    if n < config.vol_min_bars + 1:
        return None
    window = candles[-(config.vol_lookback + 1) : -1] if n > config.vol_lookback else candles[:-1]
    vols = [float(bar.volume) for bar in window]
    if not vols:
        return None
    mean_vol = sum(vols) / len(vols)
    if not math.isfinite(mean_vol) or mean_vol <= 0:
        return None
    last = float(candles[-1].volume)
    return last >= config.vol_expansion_mult * mean_vol


def bar_flow_evidence(candles: Sequence[CandleBar]) -> Tuple[str, ...]:
    """RECORD-ONLY per-bar order-flow companion ref for a fired fact (never a firing input).

    The HTF window this detector already reads carries the DC-1 taker aggregates (the same kline
    response the OHLCV came from), so the bar-aligned flow readings — taker imbalance, robust delta z,
    CVD 빗각, price-vs-CVD rank gap — are available here at zero extra cost and with none of the 5m
    bucket lag of the ``FlowReads`` series. They are attached as an ANNOTATION on a fact that already
    fired, deliberately NOT as a factor:

    * no threshold is invented (0-A) — the live distribution of these bar-level reads is unmeasured, and
      a gate built on a guessed magnitude could trim/flatten a winner on garbage;
    * so the firing conditions of BOTH detectors stay byte-identical (mutation-locked by test), and the
      readings only ride along on the elected decision's evidence for later measurement.

    Derived through the ONE observe organ (:func:`~auto_trade.observe.indicators.build_bar_flow_facts`)
    — no manage-local dialect of the delta math. Returns ``()`` when every member abstains (a window
    whose source carried no taker aggregate, or one shorter than the organ's lookback), so a pre-DC-1
    caller's evidence set is unchanged.
    """
    facts = build_bar_flow_facts(candles)
    parts = [
        f"{name}={_fmt(value)}"
        for name, value in (
            ("ratio", facts.delta_ratio),
            ("z", facts.delta_z),
            ("cvd_slope", facts.cvd_slope),
            ("div", facts.divergence),
        )
        if value is not None
    ]
    if not parts:
        return ()
    if facts.delta_z is not None:
        # A z read without its sample size invites the reader to compare it against a z measured over
        # a different HTF window, so the two travel together (same rule the durable observation plane
        # follows in ``app/scan.py::_summarize_bar_flow``).
        parts.append(f"zn={facts.delta_z_baseline_bars}")
    return (f"bar_flow:{','.join(parts)}",)


def _htf_reversal_pattern(
    htf_candles: Sequence[CandleBar], side: Side, config: ReversalConfig
) -> Optional[str]:
    """Category (1): an HTF reversal candle AGAINST the position + volume expansion, or ``None``.

    The reversal pattern is matched for the OPPOSITE side (a bearish pattern threatens a LONG, a
    bullish pattern a SHORT) via the reused :func:`directional_reversal_pattern` (>= 3 bars — a single
    candle can never satisfy this), AND the volume must have expanded. Missing either -> ``None``.
    """
    bars = tuple(htf_candles)
    reversal_side = Side.SHORT if side is Side.LONG else Side.LONG
    if not directional_reversal_pattern(bars, reversal_side):
        return None
    expanded = _volume_expanded(bars, config)
    if expanded is not True:
        return None
    return f"reversal_pattern:{reversal_side.value},vol_expanded"


def _momentum_collapsed(momentum_value: Optional[float], config: ReversalConfig) -> Optional[str]:
    """Category (2): the 42i-c momentum evidence collapsed against the thesis, or ``None`` (abstain)."""
    momentum = _finite(momentum_value)
    if momentum is None:
        return None
    if momentum <= config.momentum_collapse:
        return f"momentum_collapse:{_fmt(momentum)}"
    return None


def classify_reversal_situation(
    frame: ManageFrame,
    *,
    htf_candles: Sequence[CandleBar],
    momentum_value: Optional[float],
    flow_reads: FlowReads,
    reversal_config: ReversalConfig,
    flow_config: AdverseFlowConfig,
    opposite_flow_excess: Optional[bool] = None,
) -> tuple[SituationFact, ...]:
    """Emit 0-or-1 ``REVERSAL_EVIDENCE`` (P2 EXIT_ONLY) from a >= 3-category confluence (pure).

    S8 (스위칭 점화 — ≥3 요구 불변): FOUR heterogeneous categories are now available — (1) HTF
    reversal pattern + volume expansion, (2) momentum collapse, (3) >= 1 flow factor,
    (4) OPPOSITE-side signal flow running above its own measured base rate
    (``opposite_flow_excess`` — the S7 arrival plane judged by ``signal_flow.flow_excess``, all
    quantities measured, no invented threshold) — and the fact fires when **at least THREE**
    confirm. The bar itself never drops (a 2-category confluence still emits nothing — lock-tested)
    and the pre-S8 caller (``opposite_flow_excess=None`` = unconfirmed 4th) needs all three original
    categories exactly as before, byte-identically. What changes is the IGNITION: live 실측 had
    REVERSAL at 0 fires because category (1)+(2) rarely co-confirm with (3); the strategy layer
    re-firing the OPPOSITE side is the independent evidence §5.7 named as the missing 점화원.

    ``momentum_value`` is the SAME 42i-c momentum evidence the soft classifier / conviction consume
    (single source, no dualization); ``flow_reads`` is the SAME SSOT ADVERSE reads.

    Heterogeneity honesty (검수 S2 — 문서 lock): categories (3) and (4) are POSITIVELY correlated
    by construction — opposite-side scenarios materialize from the same klines/flow that produce the
    (3) factors — so "≥3 heterogeneous" is weaker than four fully independent witnesses (V3 carries
    no cross-category ρ̂ yet; the journal's S8 keys exist precisely so the census can measure it).
    The same excess read may also confirm ADVERSE and REVERSAL on ONE tick (one shared input, two
    P2 detectors) — the journal shows both with the same ``signal_opposite_excess``, so a reader
    must not count them as two independent confirmations.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(flow_reads, FlowReads):
        raise ValueError("flow_reads must be a FlowReads")
    if not isinstance(reversal_config, ReversalConfig):
        raise ValueError("reversal_config must be a ReversalConfig")
    if not isinstance(flow_config, AdverseFlowConfig):
        raise ValueError("flow_config must be an AdverseFlowConfig")
    side = frame.position.side
    pattern_ref = _htf_reversal_pattern(htf_candles, side, reversal_config)
    momentum_ref = _momentum_collapsed(momentum_value, reversal_config)
    flow_details = _flow_factor_details(frame, flow_reads, flow_config)
    # >= 3 heterogeneous categories required (research.md §4 — the BAR is invariant; S8 only added
    # a 4th independent category to confirm against).
    confirmed = [
        ref
        for ref in (
            pattern_ref,
            momentum_ref,
            flow_details[0] if flow_details else None,
            "opposite_flow:excess" if opposite_flow_excess is True else None,
        )
        if ref is not None
    ]
    if len(confirmed) < 3:
        return ()
    return (
        SituationFact(
            situation=Situation.REVERSAL_EVIDENCE,
            observed_at=frame.observed_at,
            evidence_refs=(
                f"frame:{frame.frame_id}",
                *((pattern_ref,) if pattern_ref is not None else ()),
                *((momentum_ref,) if momentum_ref is not None else ()),
                *flow_details,
                *(("opposite_flow:excess",) if opposite_flow_excess is True else ()),
                # Record-only annotation of the bar-aligned flow at the reversal bar (DC-2). Computed
                # AFTER the three-category gate above, so it cannot participate in the decision.
                *bar_flow_evidence(htf_candles),
            ),
        ),
    )


__all__ = [
    "AdverseFlowConfig",
    "FlowReads",
    "ReversalConfig",
    "bar_flow_evidence",
    "classify_adverse_situation",
    "classify_reversal_situation",
]
