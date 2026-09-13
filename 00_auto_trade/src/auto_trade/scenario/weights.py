"""Bounded scenario-weight updating (U6) — log-scores that move only on NEW information.

WHY THIS ORGAN EXISTS
---------------------
``scenario/materializer.build_hypothesis_set`` decides MEMBERSHIP: which concurrent
interpretations of the tape exist right now (continuation / countertrend / reversal / range),
what their TTL is and when an episode is reborn. What it does NOT have is a memory of belief:
its ``weight`` is recomputed from the CURRENT tick's detections and normalised across the active
members, so it moves whenever the poller runs, it cannot tell a genuinely new 15 m bar from the
same bar re-polled 20 times in 15 minutes, and it has no notion of evidence getting old.

This module owns that missing axis and nothing else:

* **Only new information moves a score.** Every increment is recorded in an
  :class:`~auto_trade.scenario.models.EvidenceContribution` keyed by
  ``(cluster_id, source_event_id, window_revision)``. A re-polled identical 5 m bucket carries the
  same ``window_revision`` and its cluster is already gated for that window, so it adds nothing —
  the score decays instead of "confirming" again.
* **Correlated evidence counts once.** CVD, taker ratio, absorption, OBI and liquidation-derived
  estimates re-express the same trades, so they share one FROZEN cluster (:data:`EVIDENCE_CLUSTERS`)
  and one cluster contributes at most once per window. Dedup by correlation *coefficient* would be
  fitted online and is deliberately absent — clusters are constants from a past window, versioned.
* **Decay is elapsed TIME, never poll count.** ``log_score`` is a pure reduction over the ledger —
  ``Σ contribution_i · 2^(-(now - at_i) / half_life_i)`` — so N polls and 1 poll over the same
  interval give the identical number, and the update is idempotent.
* **TTL and structural invalidation beat hysteresis.** An expired or invalidated hypothesis is out
  regardless of how high its score or how long its dwell; it is closed (``status`` + ``closed_at``)
  and never touched again. A re-born hypothesis gets a fresh id and an EMPTY ledger.
* **Hypotheses overlap, so this is not a probability simplex.** Scores are bounded per-hypothesis
  log-scores on a shared scale; ``evidence_share`` is a softmax-free relative share exposed for
  DISPLAY ONLY next to ``not_probability=True``. ``exp(logit)+ε`` is not implemented and must not be.

WHAT THIS MODULE IS NOT
-----------------------
NOT an order gate. Nothing here admits, refuses or sizes anything — 05/06 never read these numbers.
The single order path (``(05|08) → 06 → 07``) is untouched by this slice.

DIGEST HYGIENE (A1 item 9)
--------------------------
``observe/market_view.py`` hashes the WHOLE candle window into an evidence ``ref_id``. Widening the
fetched history later therefore changes that id even though the market said nothing new. This
module never keys on that digest: :func:`evidence_window_revision` identifies the **terminal closed
bar of the calculation window actually used**, which is invariant to how far back history is
fetched. ``scenario/materializer`` uses the same primitive via :func:`closed_setup_window_digest` so
widening cannot regenerate an expired episode either. ``observe/**`` is not edited.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Tuple

from auto_trade.observe.models import (
    MarketEvidenceItem,
    MarketEvidenceState,
    SymbolSnapshot,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.scenario.models import (
    HYPOTHESIS_LOG_SCORE_LIMIT,
    TERMINAL_HYPOTHESIS_STATUS,
    EvidenceContribution,
    EvidenceWindowGate,
    ScenarioHypothesis,
)
from auto_trade.strategy.models import Side

HypothesisSet = Tuple[ScenarioHypothesis, ...]

#: Version of the FROZEN constants below. Bump it whenever a cluster, half-life or cap changes so a
#: stored score says which policy produced it. These are constants from a past window — nothing in
#: this module is fitted online.
#: v2 (astra A4): the v1 label survived a policy change it should not have — the ledger cap moved
#: 64 -> 128, eviction became retention-deadline instead of oldest-first, and ``1w`` gained a
#: half-life. A stored score must say which constants produced it, so the label moves with them.
#: It rides in ``ScenarioHypothesis.digest`` (never popped), so the first update after a bump is a
#: real durable revision rather than a silent re-labelling, and the replay ``run_id`` binds it
#: through ``replay/driver.runtime_source_content_digest`` (this file's bytes).
WEIGHT_POLICY_VERSION = "hypothesis-weights-v2"

#: FROZEN correlation clusters: evidence groups that re-express the SAME underlying trades or the
#: same price window. One cluster contributes at most once per window revision, so adding a new
#: order-flow derivative later cannot silently multiply the same information into several votes.
#: Keys are ``MarketEvidenceItem.group`` values; an unmapped group is its own cluster (fail-open on
#: naming, fail-closed on double counting only for what is declared correlated here).
EVIDENCE_CLUSTERS: Mapping[str, str] = MappingProxyType({
    "price_structure": "price_structure",
    # Order flow: every one of these is a reduction of the same taker prints.
    "perp_taker_flow": "order_flow",
    "cvd": "order_flow",
    "taker_ratio": "order_flow",
    "absorption": "order_flow",
    "order_book_imbalance": "order_flow",
    "liquidation_estimate": "order_flow",
})

#: The evidence lineages this module assumes are INDEPENDENT, as ``source_event_id -> cluster_id``.
#: A MIRROR of what ``observe/market_view.build_market_evidence_state`` actually emits (the only
#: producer of :class:`MarketEvidenceItem` — ``observe/**`` is not edited from here), locked by
#: ``test_hypothesis_weights.test_the_producer_never_emits_one_source_under_two_timeframes``.
#:
#: WHY IT IS PINNED (astra review item 18). The dedup key is ``(cluster_id, window_revision)``, and
#: two timeframes of the same cluster are two DIFFERENT windows, so each contributes once. That is
#: correct exactly while every timeframe is its own physical measurement — and it is: the producer
#: reads ``snapshot.candles[tf]`` / ``snapshot.trend_facts[tf]`` per timeframe and writes the
#: timeframe INTO the lineage id (``trend:15m`` vs ``trend:1h``), so one physical source can never
#: arrive under two timeframe labels. It stops being correct the moment a producer emits one source
#: under two timeframes (a ``macro:funding:15m`` / ``macro:funding:1h`` pair would collapse to the
#: single lineage ``macro:funding`` and double count). This mirror makes such a producer fail the
#: contract test instead of silently multiplying one fact into several votes.
INDEPENDENT_EVIDENCE_LINEAGES: Mapping[str, str] = MappingProxyType({
    "trend:4h": "price_structure",
    "trend:1h": "price_structure",
    "trend:15m": "price_structure",
    "trend:5m": "price_structure",
    "flow:15m": "order_flow",
})

#: Half-life of one piece of evidence, in SECONDS of elapsed wall-clock time, by the timeframe that
#: produced it. Slice brief ranges, taken at their midpoint and expressed in seconds:
#: 15m = 3 bars, 1h = 6 bars, 4h = 3 bars.  # unverified initial
#:
#: COVERS EVERY FIXED-CADENCE ``Timeframe``. A timeframe missing here silently falls back to
#: ``default_half_life_seconds`` (45 min), which for a WEEKLY reading would be absurd — ``1w`` was
#: missing exactly that way (astra review item S2-3). ``Timeframe.MO1`` ("1M") is deliberately
#: absent and is the ONLY permitted absence: a calendar month has no fixed second count, so
#: ``observe.models.timeframe_seconds`` raises for it and no half-life can be derived from the code
#: rather than invented. ``test_every_fixed_cadence_timeframe_has_a_half_life`` pins both halves of
#: that statement, so a future enum member cannot slip through on the 45-minute default.
DECAY_HALF_LIFE_SECONDS: Mapping[str, float] = MappingProxyType({
    "1m": 180.0,
    "3m": 540.0,
    "5m": 900.0,
    "15m": 2700.0,
    "30m": 5400.0,
    "1h": 21600.0,
    "4h": 43200.0,
    "1d": 259200.0,
    "1w": 1814400.0,
})


@dataclass(frozen=True)
class HypothesisWeightConfig:
    """Churn control and bounds. Every number here is an initial constant, not a fitted one."""

    #: Shared scale bound on a single hypothesis log-score.  # unverified initial
    log_score_limit: float = 3.0
    #: Largest signed log-score one cluster may add FOR ONE WINDOW in one update.
    #:
    #: Named for what it actually bounds (astra review item S2-2). It was ``per_cluster_cap`` and
    #: documented as "one cluster per update", which the code never did and MUST not do: the
    #: clamp is applied per ``(cluster, window_revision)`` representative, so a cluster speaking
    #: for four timeframes adds up to 4x this. That is the DESIGNED behaviour, not a leak — two
    #: timeframes are two different windows and therefore two independent facts
    #: (:data:`INDEPENDENT_EVIDENCE_LINEAGES`), and collapsing them to one cap would silently
    #: discard the multi-timeframe evidence this layer exists to weigh. The per-UPDATE total is
    #: what bounds a cluster's total voice, and it has its own dial below.  # unverified initial
    per_window_cap: float = 0.25
    #: Largest signed log-score ALL clusters and windows together may add in one update. This is
    #: the real ceiling on "how much can one tick move a belief".  # unverified initial
    per_update_cap: float = 0.75
    #: Gain applied to an item's signed strength in [-1,1] before the per-window clamp.
    #: Equal to ``per_window_cap`` so a perfectly aligned reading saturates exactly at the cap.
    cluster_gain: float = 0.25
    #: A challenger must exceed the incumbent top by at least this many log-score units.  # unverified initial
    top_change_margin: float = 0.15
    #: Cycles the incumbent must have held ``active`` before the top may change at all.  # unverified initial
    min_dwell_cycles: int = 2
    #: Cycles a challenger must stay above the margin (``transition``) before promotion.  # unverified initial
    challenger_confirm_cycles: int = 2
    #: Cycles a candidate must survive before it may be named the top with no incumbent.  # unverified initial
    candidate_confirm_cycles: int = 2
    #: Half-life multiples after which a ledger entry is dropped (contribution < 2% by then).  # unverified initial
    ledger_retention_half_lives: float = 6.0
    #: Hard cap on ledger length per hypothesis — a payload bound, and a LAST resort.
    #:
    #: Sized above the steady-state live-window count so it does not fire in production at all
    #: (astra review item S2-1): the real producer keeps 108 ``(cluster, window)`` pairs alive
    #: inside the retention horizon, and at 64 the cap fired constantly while dropping the OLDEST
    #: entries — which are exactly the 4 h / 1 h readings, the ones with the most decay left to
    #: give. The long-horizon component of every score was being thrown away first.
    #: ``test_the_ledger_cap_sits_above_the_live_window_count`` pins the arithmetic.  # unverified initial
    max_ledger_entries: int = 128
    #: Half-life for a timeframe absent from :data:`DECAY_HALF_LIFE_SECONDS`.  # unverified initial
    default_half_life_seconds: float = 2700.0
    policy_version: str = WEIGHT_POLICY_VERSION

    def __post_init__(self) -> None:
        for name in ("log_score_limit", "per_window_cap", "per_update_cap", "cluster_gain",
                     "top_change_margin", "ledger_retention_half_lives", "default_half_life_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive finite")
        for name in ("min_dwell_cycles", "challenger_confirm_cycles", "candidate_confirm_cycles",
                     "max_ledger_entries"):
            value = getattr(self, name)
            if isinstance(value, bool) or type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive int")
        if self.log_score_limit > HYPOTHESIS_LOG_SCORE_LIMIT:
            raise ValueError("log_score_limit exceeds the ScenarioHypothesis contract ceiling")
        if self.per_window_cap > self.per_update_cap:
            raise ValueError("per-window cap cannot exceed the per-update cap")
        if not self.policy_version.strip():
            raise ValueError("policy_version must be non-empty")

    @property
    def dwell_cap(self) -> int:
        """Dwell saturates here: past every threshold it stops changing, so a quiet hypothesis
        stops minting durable revisions instead of counting cycles forever."""
        return max(self.min_dwell_cycles, self.challenger_confirm_cycles,
                   self.candidate_confirm_cycles)


DEFAULT_HYPOTHESIS_WEIGHT_CONFIG = HypothesisWeightConfig()


def snapshot_closed_bar_event_ids(snapshot: SymbolSnapshot) -> Mapping[str, str]:
    """Terminal closed-bar identity per timeframe, derived from the bars actually consumed.

    Returned ids are ``"<tf>@<close_time UTC>"``. They depend ONLY on the newest closed bar, so
    prepending older history to the same window yields the identical id.
    """
    return MappingProxyType({
        timeframe.value: _bar_event_id(timeframe.value, bars[-1].close_time)
        for timeframe, bars in snapshot.candles.items() if bars
    })


def evidence_window_revision(
    item: MarketEvidenceItem, closed_bar_event_ids: Mapping[str, str] = MappingProxyType({}),
) -> str:
    """Identity of the CALCULATION WINDOW an evidence item was measured on.

    Priority: the caller's closed-bar event id for that timeframe, else the same fact recovered
    from the item's own expiry (``expires_at == last_close + one bar``), else the raw expiry. It is
    NEVER the item's ``raw_digest``/``ref_id`` content hash — those cover the whole fetched window,
    so widening history would forge a new "confirmation" (A1 item 9).
    """
    declared = closed_bar_event_ids.get(item.timeframe)
    if declared:
        return declared
    close_time = _bar_close_from_expiry(item)
    if close_time is not None:
        return _bar_event_id(item.timeframe, close_time)
    return f"{item.timeframe}@expiry:{_utc(item.expires_at)}"


def evidence_source_event_id(item: MarketEvidenceItem) -> str:
    """The producing stream without its content digest — ``trend:15m:<hash>`` -> ``trend:15m``.

    Lineage must survive a re-hash of the same window; the window identity is carried separately by
    :func:`evidence_window_revision`.
    """
    parts = item.ref_id.split(":")
    return ":".join(parts[:2]) if len(parts) > 2 else item.ref_id


def evidence_cluster_id(item: MarketEvidenceItem) -> str:
    return EVIDENCE_CLUSTERS.get(item.group, item.group)


def evidence_lineage_violations(state: MarketEvidenceState) -> Tuple[str, ...]:
    """Ways a producer would break the independence :data:`INDEPENDENT_EVIDENCE_LINEAGES` assumes.

    Returned reasons, never raised: this is the contract test's assertion surface, not a runtime
    gate — 04 must keep scoring whatever 01 hands it. Two violations exist:

    * ``undeclared`` — a lineage this module never analysed for correlation. Its cluster (an
      unmapped ``group`` is its own cluster) is assumed independent of everything, which is a
      claim, not a fact.
    * ``lineage_spans_timeframes`` — the SAME lineage id arriving under two timeframes. That is
      the one shape the ``(cluster, window)`` key cannot dedup: one physical source would count
      once per timeframe (astra review item 18).
    """
    by_lineage: dict[str, set] = {}
    reasons: list[str] = []
    for item in state.items:
        lineage = evidence_source_event_id(item)
        declared = INDEPENDENT_EVIDENCE_LINEAGES.get(lineage)
        cluster = evidence_cluster_id(item)
        if declared is None:
            reasons.append(f"undeclared:{lineage}:{cluster}")
        elif declared != cluster:
            reasons.append(f"cluster_moved:{lineage}:{declared}->{cluster}")
        by_lineage.setdefault(lineage, set()).add(item.timeframe)
    for lineage, timeframes in sorted(by_lineage.items()):
        if len(timeframes) > 1:
            reasons.append(f"lineage_spans_timeframes:{lineage}:{'|'.join(sorted(timeframes))}")
    return tuple(sorted(set(reasons)))


def closed_setup_window_digest(
    state: MarketEvidenceState, *, decision_at: datetime,
    closed_bar_event_ids: Mapping[str, str] = MappingProxyType({}),
) -> Optional[str]:
    """Episode-birth identity for the closed setup window (used by ``build_hypothesis_set``).

    Same intent as ``materializer.closed_setup_source_digest`` — "a closed setup source event, not a
    later receipt" — but keyed on the TERMINAL CLOSED BAR instead of the fetched window's content
    hash. The two differ exactly when history width changes with the market unchanged, and in that
    case only this one refuses to declare a new source event. The candidate lane keeps the original
    digest; this is the hypothesis lane's key.
    """
    if decision_at.tzinfo is None or decision_at.utcoffset() is None or state.as_of > decision_at:
        raise ValueError("closed setup requires a causal market state")
    revisions = tuple(sorted({
        evidence_window_revision(item, closed_bar_event_ids) for item in state.items
        if item.role == "setup" and item.group == "price_structure"
        and item.available_at <= decision_at < item.expires_at and item.strength is not None
    }))
    if not revisions:
        return None
    return hashlib.sha256(json.dumps(revisions, separators=(",", ":")).encode()).hexdigest()


def update_hypothesis_weights(
    prev_set: HypothesisSet,
    evidence_state: MarketEvidenceState,
    *,
    now: datetime,
    closed_bar_event_ids: Mapping[str, str] = MappingProxyType({}),
    config: HypothesisWeightConfig = DEFAULT_HYPOTHESIS_WEIGHT_CONFIG,
) -> HypothesisSet:
    """Advance bounded log-scores, the evidence ledger and the top-hypothesis churn machine.

    Pure and deterministic: the same ``(prev_set, evidence_state, now, closed_bar_event_ids)`` always
    yields the same output, and re-running it at the SAME ``now`` returns the input untouched (no
    score change, no ledger growth). Membership, TTL and episode identity are NOT decided here —
    they arrive already decided from ``build_hypothesis_set``.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("weight update requires an aware decision clock")
    if evidence_state.as_of > now:
        raise ValueError("weight update requires a causal market state")
    if any(item.symbol != evidence_state.symbol for item in prev_set):
        raise ValueError("hypothesis set is cross-symbol with the evidence")
    _refuse_future_state(prev_set, now=now)
    representatives = _cluster_representatives(evidence_state, now=now,
                                               closed_bar_event_ids=closed_bar_event_ids)
    scored = tuple(_update_one(item, representatives, now=now, config=config) for item in prev_set)
    previous_top = next((item.hypothesis_id for item in prev_set if item.status == "active"), None)
    return _resolve_top(prev_set, scored, now=now, previous_top=previous_top, config=config)


def reduce_terminal_hypotheses(
    items: HypothesisSet, *, now: datetime,
    config: HypothesisWeightConfig = DEFAULT_HYPOTHESIS_WEIGHT_CONFIG,
) -> HypothesisSet:
    """Close what TTL / structural invalidation ended, and restate the display share. No churn.

    THE SAME terminal rule :func:`update_hypothesis_weights` applies (:func:`_close_terminal`), for
    the path that has a clock but no evidence. ``app/scan._advance_evidence_expiry`` runs at the
    START of every scan tick, before any capture, so it is where a TTL lapses when the captures
    then fail — and it is the ONLY path that advances TTL at all while every GET is failing. It
    used to move ``state`` alone, so an expired hypothesis sat at ``status='active'``,
    ``closed_at=None`` and kept its share of the display: a closed episode that still looked like
    the live top (astra review item 17).

    It deliberately does NOT promote, demote or advance dwell. Promotion answers "did new evidence
    change my mind", and an outage has no new evidence; the updater stays the sole owner of churn.
    What it must do is stop counting the dead: ``evidence_share`` is recomputed over the surviving
    non-terminal members, and a ``top_hypothesis_id`` pointing at a member that just closed is
    cleared (with it, that member's ``active`` claim) rather than left dangling.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("terminal reduction requires an aware decision clock")
    _refuse_future_state(items, now=now)
    reduced = tuple(
        item if item.status in TERMINAL_HYPOTHESIS_STATUS
        else (_close_terminal(item, now=now, config=config) or item)
        for item in items)
    live = [item for item in reduced if item.status not in TERMINAL_HYPOTHESIS_STATUS]
    surviving = {item.hypothesis_id for item in live}
    top = next((item.top_hypothesis_id for item in live if item.top_hypothesis_id is not None), None)
    incumbent_closed = top is not None and top not in surviving
    if incumbent_closed:
        top = None
    positives = {item.hypothesis_id: max(_log_score(item.evidence_ledger, now=now, config=config), 0.0)
                 for item in live}
    mass = sum(positives.values())
    result: list[ScenarioHypothesis] = []
    for item in reduced:
        if item.status in TERMINAL_HYPOTHESIS_STATUS:
            result.append(item)
            continue
        # ``active`` MEANS "I am the top" (``_resolve_top`` keeps exactly one). With the top gone
        # there is no incumbent until the updater confirms the next one.
        status = "candidate" if top is None and item.status == "active" else item.status
        result.append(replace(
            item, status=status, dwell_cycles=1 if status != item.status else item.dwell_cycles,
            log_score=_log_score(item.evidence_ledger, now=now, config=config),
            evidence_share=None if mass <= 0 else round(positives[item.hypothesis_id] / mass, 6),
            top_hypothesis_id=top,
            last_change_reason="incumbent_closed" if incumbent_closed else item.last_change_reason,
        ))
    return tuple(sorted(result, key=lambda item: item.hypothesis_id))


# --------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------


def _refuse_future_state(items: HypothesisSet, *, now: datetime) -> None:
    """Fail closed on any durable clock that sits after the decision clock.

    Covers ``created_at`` (as before) AND the ledger/gate stamps and ``last_update_at``, which the
    write boundary did not check either: a ledger entry stamped an hour ahead used to score at full
    strength (astra A4 item 2), and a clock that ran backwards restated every score undecayed. Both
    are faults to surface — skipping the offending entry would score a partial belief and call it
    whole, which is the silent use this refuses. ``ScenarioHypothesis.future_state`` is the shared
    definition, so the store's write boundary refuses exactly what this refuses.
    """
    late = [f"{item.hypothesis_id}:{'/'.join(names)}"
            for item in items for names in (item.future_state(now),) if names]
    if late:
        raise ValueError("hypothesis set is in the future: " + ", ".join(sorted(late)))


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _bar_event_id(timeframe: str, close_time: datetime) -> str:
    return f"{timeframe}@{_utc(close_time)}"


def _bar_close_from_expiry(item: MarketEvidenceItem) -> Optional[datetime]:
    """``observe/market_view`` sets ``expires_at = last_close + one bar``; invert that."""
    try:
        seconds = timeframe_seconds(Timeframe(item.timeframe))
    except (ValueError, KeyError):
        return None
    return item.expires_at - timedelta(seconds=seconds)


def _clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, value))


def _cluster_representatives(
    state: MarketEvidenceState, *, now: datetime, closed_bar_event_ids: Mapping[str, str],
) -> Mapping[Tuple[str, str], MarketEvidenceItem]:
    """One item per (cluster, window): correlated readings of the same trades vote once."""
    chosen: dict[Tuple[str, str], MarketEvidenceItem] = {}
    for item in sorted(state.items, key=lambda value: value.ref_id):
        if item.strength is None or not item.available_at <= now < item.expires_at:
            continue
        key = (evidence_cluster_id(item), evidence_window_revision(item, closed_bar_event_ids))
        incumbent = chosen.get(key)
        if incumbent is None or abs(item.strength) > abs(incumbent.strength):
            chosen[key] = item
    return chosen


def _half_life(item: MarketEvidenceItem, config: HypothesisWeightConfig) -> float:
    return DECAY_HALF_LIFE_SECONDS.get(item.timeframe, config.default_half_life_seconds)


def _retention_deadline(entry: EvidenceContribution | EvidenceWindowGate, *,
                        config: HypothesisWeightConfig) -> float:
    """When this entry stops counting, as EPOCH SECONDS — ``at`` + its own retention horizon.

    A function of stored fields only, never of ``now``, which is what makes it usable as an
    eviction order without reintroducing poll dependence. Epoch seconds rather than a ``datetime``
    because a half-life may legitimately be astronomically large (tests freeze decay that way) and
    ``datetime + timedelta`` raises ``OverflowError`` past year 9999, which is not an error here —
    it just means "effectively never expires", and float ordering says exactly that.
    """
    return entry.at.timestamp() + config.ledger_retention_half_lives * entry.half_life_seconds


def _expired(entry: EvidenceContribution | EvidenceWindowGate, *, now: datetime,
             config: HypothesisWeightConfig) -> bool:
    """Past the retention horizon measured in half-lives of the entry ITSELF, so a 4 h reading is
    remembered far longer than a 5 m one. ONE rule for the score ledger and the dedup memory, so
    the two can never disagree about whether a window is still remembered.

    Kept as elapsed-vs-horizon (NOT ``now >= deadline``) so this boundary is bit-for-bit the one it
    has always been; the deadline above is an ordering key, not a second definition of expiry.
    """
    return (now - entry.at).total_seconds() > config.ledger_retention_half_lives * entry.half_life_seconds


def _prune(entries: Iterable[EvidenceContribution], *, now: datetime,
           config: HypothesisWeightConfig) -> Tuple[EvidenceContribution, ...]:
    """Drop entries whose decayed contribution is spent, then cap the length — SHORTEST-LIVED first.

    By the retention horizon a dropped entry is worth under 2% of its original size. The LENGTH cap
    is an arithmetic bound and nothing else: it used to double as the dedup horizon, so evicting an
    entry erased the record that its cluster had already spoken and let that cluster contribute
    again (astra review item 16). Dedup now lives in ``evidence_gate``, which this cap does not
    touch — dropping a score entry can no longer re-open double counting.

    The cap used to evict by ``at``, i.e. OLDEST first, which is backwards (astra review item
    S2-1): the oldest live entries are the 4 h and 1 h readings, the ones with the most decay left
    to give, so the cap systematically amputated each score's long-horizon component while keeping
    nearly-spent 5 m entries. Eviction is now by RETENTION DEADLINE — whatever stops counting
    soonest goes first. That deadline is a function of stored fields only (``at`` + the entry's own
    horizon), never of ``now``, so unlike "evict the smallest decayed magnitude" it cannot make the
    surviving set depend on WHEN the pruning happened — the poll-independence this module is built
    on (N polls == 1 poll) survives the cap. With ``max_ledger_entries`` now above the live-window
    count the cap should never fire in production at all; this is what happens if it ever does.
    """
    kept = [entry for entry in entries if not _expired(entry, now=now, config=config)]
    kept.sort(key=lambda entry: (_retention_deadline(entry, config=config), entry.at,
                                 entry.cluster_id, entry.source_event_id, entry.window_revision))
    if len(kept) > config.max_ledger_entries:
        kept = kept[-config.max_ledger_entries:]
    return tuple(sorted(kept, key=lambda entry: (entry.at, entry.cluster_id, entry.source_event_id,
                                                 entry.window_revision)))


def _prune_gate(item: ScenarioHypothesis, additions: Iterable[EvidenceContribution], *,
                now: datetime, config: HypothesisWeightConfig) -> Tuple[EvidenceWindowGate, ...]:
    """Advance the once-per-window dedup memory: time-bounded, never length-bounded.

    Seeded from the stored gate, BACKFILLED from any ledger entry the gate does not yet know (that
    is the migration path for rows written before the gate existed — their ledger is the only
    record of what already spoke), and extended by this update's additions. A window that is
    already remembered keeps its ORIGINAL ``at``: refreshing it on every poll would make the memory
    immortal, which is the poll-count dependence this module exists to remove.
    """
    seen: dict[Tuple[str, str], EvidenceWindowGate] = {}
    candidates = list(item.evidence_gate)
    candidates += [EvidenceWindowGate(entry.cluster_id, entry.window_revision,
                                      entry.half_life_seconds, entry.at)
                   for entry in tuple(item.evidence_ledger) + tuple(additions)]
    for entry in candidates:
        incumbent = seen.get(entry.cluster_window)
        if incumbent is None or entry.at < incumbent.at:
            seen[entry.cluster_window] = entry
    kept = [entry for entry in seen.values() if not _expired(entry, now=now, config=config)]
    return tuple(sorted(kept, key=lambda entry: (entry.at, entry.cluster_id, entry.window_revision)))


def _log_score(entries: Iterable[EvidenceContribution], *, now: datetime,
               config: HypothesisWeightConfig) -> float:
    total = sum(entry.decayed(at=now) for entry in entries)
    # Rounded so float jitter alone cannot mint a durable revision; the bound is the shared scale.
    return round(_clamp(total, config.log_score_limit), 6)


def _terminal_status(item: ScenarioHypothesis, *, now: datetime) -> Optional[str]:
    """TTL and structural invalidation take precedence over every hysteresis rule."""
    if item.state == "invalid":
        return "invalidated"
    if item.state in {"expired", "completed"} or now >= item.expires_at:
        return "expired"
    return None


def _close_terminal(item: ScenarioHypothesis, *, now: datetime,
                    config: HypothesisWeightConfig) -> Optional[ScenarioHypothesis]:
    """THE terminal reducer — the one place a hypothesis becomes closed.

    Returns the closed form, or ``None`` when it stays live. Shared by the updater and the outage
    sweep (:func:`reduce_terminal_hypotheses`) so a TTL that lapses while every GET is failing
    lands the identical contract as one that lapses on a healthy tick: terminal ``status``, a
    stamped ``closed_at``, no share and no claim on the top.
    """
    terminal = _terminal_status(item, now=now)
    if terminal is None:
        return None
    return replace(
        item, status=terminal, closed_at=item.closed_at or now, dwell_cycles=1,
        log_score=_log_score(item.evidence_ledger, now=now, config=config),
        evidence_share=None, top_hypothesis_id=None, last_update_at=now,
        last_change_reason="ttl_expired" if terminal == "expired" else "structurally_invalidated",
        weight_policy_version=config.policy_version,
    )


def _update_one(
    item: ScenarioHypothesis,
    representatives: Mapping[Tuple[str, str], MarketEvidenceItem],
    *, now: datetime, config: HypothesisWeightConfig,
) -> ScenarioHypothesis:
    if item.status in TERMINAL_HYPOTHESIS_STATUS:
        # A closed episode is never re-scored, re-shared or re-topped. Its id is retired with it —
        # ``build_hypothesis_set`` mints a new one (and an empty ledger) for a re-birth.
        return item
    closed = _close_terminal(item, now=now, config=config)
    if closed is not None:
        return closed
    additions = _contributions(item, representatives, now=now, config=config)
    gate = _prune_gate(item, additions, now=now, config=config)
    if item.last_update_at == now and not additions and gate == item.evidence_gate:
        # Identical poll at an identical decision clock: no new information, no elapsed time.
        return item
    ledger = _prune(item.evidence_ledger + additions, now=now, config=config)
    return replace(
        item, evidence_ledger=ledger, evidence_gate=gate,
        log_score=_log_score(ledger, now=now, config=config),
        last_update_at=now, weight_policy_version=config.policy_version,
    )


def _contributions(
    item: ScenarioHypothesis,
    representatives: Mapping[Tuple[str, str], MarketEvidenceItem],
    *, now: datetime, config: HypothesisWeightConfig,
) -> Tuple[EvidenceContribution, ...]:
    # The dedup memory is the AUTHORITY; the ledger is unioned in so a row written before the gate
    # existed is still gated by what it already scored (migration, see ``_prune_gate``).
    gated = ({entry.cluster_window for entry in item.evidence_gate}
             | {entry.cluster_window for entry in item.evidence_ledger})
    sign = 1.0 if item.side is Side.LONG else -1.0
    additions: list[EvidenceContribution] = []
    for key in sorted(representatives):
        if key in gated:
            # This cluster already spoke for this window. Re-polling it is not a confirmation.
            continue
        evidence = representatives[key]
        cluster_id, window_revision = key
        additions.append(EvidenceContribution(
            cluster_id=cluster_id,
            source_event_id=evidence_source_event_id(evidence),
            window_revision=window_revision,
            contribution=_clamp(config.cluster_gain * sign * evidence.strength, config.per_window_cap),
            half_life_seconds=_half_life(evidence, config),
            at=now,
        ))
    total = sum(entry.contribution for entry in additions)
    if abs(total) > config.per_update_cap:
        scale = config.per_update_cap / abs(total)
        additions = [replace(entry, contribution=entry.contribution * scale) for entry in additions]
    return tuple(additions)


def _prospective_dwell(previous: ScenarioHypothesis, *, now: datetime,
                       config: HypothesisWeightConfig) -> int:
    """Dwell if the status does NOT change this cycle. A cycle is an advance of the decision
    clock, never a repeated poll of the same instant."""
    if previous.last_update_at is not None and now <= previous.last_update_at:
        return previous.dwell_cycles
    return min(previous.dwell_cycles + 1, config.dwell_cap)


def _resolve_top(
    prev_set: HypothesisSet, scored: HypothesisSet, *, now: datetime,
    previous_top: Optional[str], config: HypothesisWeightConfig,
) -> HypothesisSet:
    """Pick the top hypothesis under dwell + margin hysteresis and stamp the display share."""
    priors = {item.hypothesis_id: item for item in prev_set}
    live = [item for item in scored if item.status not in TERMINAL_HYPOTHESIS_STATUS]
    statuses = {item.hypothesis_id: item.status for item in live}
    top: Optional[str] = None
    reason = "no_live_hypothesis"
    if live:
        best = max(live, key=lambda item: (item.log_score, item.hypothesis_id))
        incumbent = next((item for item in live if item.status == "active"), None)
        if incumbent is None:
            reason = "incumbent_closed" if previous_top is not None else "awaiting_confirmation"
            if _prospective_dwell(priors[best.hypothesis_id], now=now,
                                  config=config) >= config.candidate_confirm_cycles:
                statuses[best.hypothesis_id] = "active"
                top = best.hypothesis_id
                reason = "initial_top_confirmed" if previous_top is None else "top_replaced_after_close"
        elif best.hypothesis_id == incumbent.hypothesis_id:
            top, reason = incumbent.hypothesis_id, "top_unchanged"
            for item in live:
                if item.hypothesis_id != incumbent.hypothesis_id and item.status == "transition":
                    statuses[item.hypothesis_id] = "candidate"
        elif best.log_score - incumbent.log_score < config.top_change_margin:
            top, reason = incumbent.hypothesis_id, "challenger_below_margin"
            for item in live:
                if item.status == "transition":
                    statuses[item.hypothesis_id] = "candidate"
        else:
            statuses[best.hypothesis_id] = "transition"
            challenger_dwell = _prospective_dwell(priors[best.hypothesis_id], now=now, config=config)
            incumbent_dwell = _prospective_dwell(priors[incumbent.hypothesis_id], now=now, config=config)
            confirmed = (best.status == "transition"
                         and challenger_dwell >= config.challenger_confirm_cycles
                         and incumbent_dwell >= config.min_dwell_cycles)
            if confirmed:
                statuses[best.hypothesis_id] = "active"
                statuses[incumbent.hypothesis_id] = "candidate"
                top, reason = best.hypothesis_id, "challenger_promoted"
            else:
                top = incumbent.hypothesis_id
                reason = ("challenger_awaiting_confirmation" if incumbent_dwell >= config.min_dwell_cycles
                          else "incumbent_dwell_floor")
        for item in live:
            # Exactly one live hypothesis may be ``active``, and it is the top. A set that arrives
            # with two (a legacy row, a hand-built set) is normalised here rather than leaving the
            # incumbent lookup to pick one arbitrarily on every later cycle.
            if statuses[item.hypothesis_id] == "active" and item.hypothesis_id != top:
                statuses[item.hypothesis_id] = "candidate"
    positives = {item.hypothesis_id: max(item.log_score, 0.0) for item in live}
    mass = sum(positives.values())
    result: list[ScenarioHypothesis] = []
    for item in scored:
        if item.status in TERMINAL_HYPOTHESIS_STATUS:
            # Closed before this update (frozen by ``_update_one``) or closed BY it (which already
            # cleared the share and the top). Either way a closed episode takes no churn stamp.
            result.append(item)
            continue
        status = statuses[item.hypothesis_id]
        dwell = (1 if status != priors[item.hypothesis_id].status
                 else _prospective_dwell(priors[item.hypothesis_id], now=now, config=config))
        share = None if mass <= 0 else round(positives[item.hypothesis_id] / mass, 6)
        result.append(replace(item, status=status, dwell_cycles=dwell, evidence_share=share,
                              top_hypothesis_id=top, last_change_reason=reason))
    return tuple(sorted(result, key=lambda item: item.hypothesis_id))


__all__ = [
    "DECAY_HALF_LIFE_SECONDS",
    "DEFAULT_HYPOTHESIS_WEIGHT_CONFIG",
    "EVIDENCE_CLUSTERS",
    "INDEPENDENT_EVIDENCE_LINEAGES",
    "HypothesisSet",
    "HypothesisWeightConfig",
    "WEIGHT_POLICY_VERSION",
    "closed_setup_window_digest",
    "evidence_cluster_id",
    "evidence_lineage_violations",
    "evidence_source_event_id",
    "evidence_window_revision",
    "reduce_terminal_hypotheses",
    "snapshot_closed_bar_event_ids",
    "update_hypothesis_weights",
]
