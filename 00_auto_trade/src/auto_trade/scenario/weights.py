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
    ScenarioHypothesis,
)
from auto_trade.strategy.models import Side

HypothesisSet = Tuple[ScenarioHypothesis, ...]

#: Version of the FROZEN constants below. Bump it whenever a cluster, half-life or cap changes so a
#: stored score says which policy produced it. These are constants from a past window — nothing in
#: this module is fitted online.
WEIGHT_POLICY_VERSION = "hypothesis-weights-v1"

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

#: Half-life of one piece of evidence, in SECONDS of elapsed wall-clock time, by the timeframe that
#: produced it. Slice brief ranges, taken at their midpoint and expressed in seconds:
#: 15m = 3 bars, 1h = 6 bars, 4h = 3 bars.  # unverified initial
DECAY_HALF_LIFE_SECONDS: Mapping[str, float] = MappingProxyType({
    "1m": 180.0,
    "3m": 540.0,
    "5m": 900.0,
    "15m": 2700.0,
    "30m": 5400.0,
    "1h": 21600.0,
    "4h": 43200.0,
    "1d": 259200.0,
})


@dataclass(frozen=True)
class HypothesisWeightConfig:
    """Churn control and bounds. Every number here is an initial constant, not a fitted one."""

    #: Shared scale bound on a single hypothesis log-score.  # unverified initial
    log_score_limit: float = 3.0
    #: Largest signed log-score one cluster may add in one update.  # unverified initial
    per_cluster_cap: float = 0.25
    #: Largest signed log-score ALL clusters together may add in one update.  # unverified initial
    per_update_cap: float = 0.75
    #: Gain applied to an item's signed strength in [-1,1] before the per-cluster clamp.
    #: Equal to ``per_cluster_cap`` so a perfectly aligned reading saturates exactly at the cap.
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
    #: Hard cap on ledger length per hypothesis; the OLDEST entries are dropped first.  # unverified initial
    max_ledger_entries: int = 64
    #: Half-life for a timeframe absent from :data:`DECAY_HALF_LIFE_SECONDS`.  # unverified initial
    default_half_life_seconds: float = 2700.0
    policy_version: str = WEIGHT_POLICY_VERSION

    def __post_init__(self) -> None:
        for name in ("log_score_limit", "per_cluster_cap", "per_update_cap", "cluster_gain",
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
        if self.per_cluster_cap > self.per_update_cap:
            raise ValueError("per-cluster cap cannot exceed the per-update cap")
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
    if any(item.created_at > now for item in prev_set):
        raise ValueError("hypothesis set is in the future")
    representatives = _cluster_representatives(evidence_state, now=now,
                                               closed_bar_event_ids=closed_bar_event_ids)
    scored = tuple(_update_one(item, representatives, now=now, config=config) for item in prev_set)
    previous_top = next((item.hypothesis_id for item in prev_set if item.status == "active"), None)
    return _resolve_top(prev_set, scored, now=now, previous_top=previous_top, config=config)


# --------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------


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


def _prune(entries: Iterable[EvidenceContribution], *, now: datetime,
           config: HypothesisWeightConfig) -> Tuple[EvidenceContribution, ...]:
    """Drop entries whose decayed contribution is spent, then cap the length (oldest first).

    Retention is measured in half-lives of the entry ITSELF, so a 4 h reading is remembered far
    longer than a 5 m one. By the retention horizon a dropped entry is worth under 2% of its
    original size AND its window is long closed, so dropping it cannot re-open double counting.
    """
    kept = [entry for entry in entries
            if (now - entry.at).total_seconds() <= config.ledger_retention_half_lives * entry.half_life_seconds]
    kept.sort(key=lambda entry: (entry.at, entry.cluster_id, entry.source_event_id, entry.window_revision))
    if len(kept) > config.max_ledger_entries:
        kept = kept[-config.max_ledger_entries:]
    return tuple(kept)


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


def _update_one(
    item: ScenarioHypothesis,
    representatives: Mapping[Tuple[str, str], MarketEvidenceItem],
    *, now: datetime, config: HypothesisWeightConfig,
) -> ScenarioHypothesis:
    if item.status in TERMINAL_HYPOTHESIS_STATUS:
        # A closed episode is never re-scored, re-shared or re-topped. Its id is retired with it —
        # ``build_hypothesis_set`` mints a new one (and an empty ledger) for a re-birth.
        return item
    terminal = _terminal_status(item, now=now)
    if terminal is not None:
        return replace(
            item, status=terminal, closed_at=item.closed_at or now, dwell_cycles=1,
            log_score=_log_score(item.evidence_ledger, now=now, config=config),
            evidence_share=None, top_hypothesis_id=None, last_update_at=now,
            last_change_reason="ttl_expired" if terminal == "expired" else "structurally_invalidated",
            weight_policy_version=config.policy_version,
        )
    additions = _contributions(item, representatives, now=now, config=config)
    if item.last_update_at == now and not additions:
        # Identical poll at an identical decision clock: no new information, no elapsed time.
        return item
    ledger = _prune(item.evidence_ledger + additions, now=now, config=config)
    return replace(
        item, evidence_ledger=ledger, log_score=_log_score(ledger, now=now, config=config),
        last_update_at=now, weight_policy_version=config.policy_version,
    )


def _contributions(
    item: ScenarioHypothesis,
    representatives: Mapping[Tuple[str, str], MarketEvidenceItem],
    *, now: datetime, config: HypothesisWeightConfig,
) -> Tuple[EvidenceContribution, ...]:
    gated = {entry.cluster_window for entry in item.evidence_ledger}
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
            contribution=_clamp(config.cluster_gain * sign * evidence.strength, config.per_cluster_cap),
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
    "HypothesisSet",
    "HypothesisWeightConfig",
    "WEIGHT_POLICY_VERSION",
    "closed_setup_window_digest",
    "evidence_cluster_id",
    "evidence_source_event_id",
    "evidence_window_revision",
    "snapshot_closed_bar_event_ids",
    "update_hypothesis_weights",
]
