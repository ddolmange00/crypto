"""Concrete ScanPipelinePort — observe.capture -> levels -> strategy -> materialize.

Assembles the read-only scan lane for one tick: for each configured symbol it captures a
coherent :class:`SymbolSnapshot` from injected public GETs, builds the level book, asks
every active weapon for a side-wise opinion, and runs the materialization boundary on
each CANDIDATE. The result is a :class:`ScanReport` of observations only.

Boundaries:
  * Persistence stops at the ScenarioStore. When a store is injected (I-3b) each
    MATERIALIZED candidate is written durably with SETUP-LEVEL dedup (04-6, 2026-08-05):
    ``write_candidate`` returns a typed disposition — a persistent setup re-presenting the
    same geometry is a REPLAY_NOOP against its kept row (no per-tick accumulation), a
    geometry drift supersedes the pristine sibling, and a progressed sibling makes the new
    candidate SKIPPED_PROGRESS. Only INSERTED/SUPERSEDED count as ``stored`` below. With no
    store the scan stays read-only and candidates are only counted. The write is the sole
    scenario mutation — leg CAS advancement is the scenario-watch loop (I-3b watch tick),
    and the full loop wiring is I-4.
  * No EntryIntent / risk / execution. ``run_scan`` stops at materialization+persistence;
    the 05->06->07 order path stays behind the entry service / watch tick (I-3c).
  * Read-only public GETs only (the transport allowlist is the hard boundary).

The blocking synchronous transport is bridged to asyncio with ``run_in_executor`` (the
observe transport Protocol is synchronous by design — I-1a). A per-symbol failure is
isolated so one bad symbol never aborts the tick, and HTTP 429/418 cooldowns are consumed
with the pure :class:`CooldownRetryPolicy` verdict.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Awaitable, Callable, Mapping, Optional, Sequence, Tuple

from auto_trade.app.composition import WeaponAssembly
from auto_trade.app.flow_reader import FlowObservationConfig
from auto_trade.app.gamma_pin import (
    REASON_CLOCK_FAILED,
    REASON_READ_FAILED,
    REASON_UNWIRED,
    blind_facts,
    currency_for_symbol,
)
from auto_trade.app.snapshot_registry import CoherentSnapshotRegistry
from auto_trade.app.source_catalog import BinanceSourceCatalog
from auto_trade.storage.source_availability import (
    BACKGROUND_WRITE_BUDGET,
    DEFAULT_SOURCE_RAW_RETENTION_DAYS,
    WriteDeadline,
)
from auto_trade.app.types import (
    DEFAULT_SCAN_INTERVAL_SECONDS,
    ScanReport,
    SymbolScanOutcome,
    TickContext,
)
from auto_trade.storage.candle_history import CandleHistoryPort
from auto_trade.storage.config import (
    APP_SCAN_INTERVAL_KEY,
    SOURCE_RAW_RETENTION_DAYS_KEY,
    RuntimeConfig,
)
from auto_trade.storage.flow_observations import SqliteFlowObservationStore
from auto_trade.storage.liquidation_estimates import SqliteLiquidationEstimateStore
from auto_trade.storage.observation_snapshots import (
    ObservationSnapshotConfig,
    SqliteObservationSnapshotStore,
)
from auto_trade.storage.scenario_store import (
    WRITE_INSERTED,
    WRITE_SUPERSEDED,
    SqliteScenarioStore,
)
from auto_trade.research.learn.scan_disposition import (
    CLASSIFIER_CODE_DIGEST,
    FRAME_ERROR_REASON_PREFIX,
    OPINION_NOT_PRODUCED_REASON,
    WEAPON_ERROR_REASON_PREFIX,
    ScanDisposition,
    ScanDispositionRecord,
    ScanDispositionWriteResult,
    SqliteScanDispositionStore,
    arsenal_digest,
    classify_reasons,
    disposition_for_materialization,
    new_capture_session_id,
)
from auto_trade.research.learn.capture_completeness import (
    CaptureCoordinator,
    CaptureExpectation,
    CapturePlane,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.structure.book import build_level_book
from auto_trade.structure.config import LevelConfig
from auto_trade.structure.models import LevelBook, near_level_summary
from auto_trade.position.evidence import MANAGE_CANDLE_WINDOW_BARS
from auto_trade.strategies.requirements import effective_candle_bars
from auto_trade.strategies.spec import DerivedOrgan
from auto_trade.market_data.horizons import required_window_bars
from auto_trade.market_data.indicators import (
    DEFAULT_EMA_STACK_PERIODS,
    TREND_ATR_PERIOD,
    ema_lookback,
    warmed_wilder_atr,
)
from auto_trade.market_data.kinetics import KINETICS_Z_WINDOW_SECONDS
from auto_trade.market_data.liquidation_estimate import (
    DEFAULT_EVALUATION_HORIZONS_SECONDS,
    DEFAULT_LIQUIDATION_ESTIMATE_POLICY,
    LIQUIDATION_ESTIMATE_EVIDENCE_KIND,
    LIQUIDATION_ESTIMATE_METRIC,
    LIQUIDATION_ESTIMATE_POLICY_VERSION,
    LIQUIDATION_ESTIMATE_PROVIDER,
    LIQUIDATION_ESTIMATE_UNIT,
    ESTIMATE_STATUS_ESTIMATED,
    LiquidationEstimate,
    MaintenanceBracketTable,
    MaintenanceBracketTier,
    estimate_definition_payload,
    estimate_liquidation_distribution,
    evaluate_liquidation_estimate,
    leverage_prior_for,
)
from auto_trade.market_data.capture import (
    CLOSED_BAR_FETCH_MARGIN,
    FUNDING_FIELD,
    MARK_FIELD,
    O5_H1_MIN_HISTORY_BARS,
    build_symbol_frame,
)
from auto_trade.market_data.event_window import EventWindowFact, EventWindowPublisher
from auto_trade.market_data.gamma_fact import GammaPinFact
from auto_trade.market_data.macro_alignment import (
    MACRO_ALIGNMENT_MAX_AGE_SECONDS,
    REASON_CLOCK_UNREADABLE as MACRO_REASON_CLOCK_UNREADABLE,
    REASON_COLLECTOR_UNWIRED as MACRO_REASON_COLLECTOR_UNWIRED,
    REASON_CONTEXT_UNAVAILABLE as MACRO_REASON_CONTEXT_UNAVAILABLE,
    REASON_READ_FAILED as MACRO_REASON_READ_FAILED,
    MacroAlignmentFact,
    abstain as macro_abstain,
    from_market_context,
)
from auto_trade.market_data.macro_relation import (
    REASON_READ_FAILED as MACRO_RELATION_READ_FAILED,
    REASON_STORE_UNWIRED as MACRO_RELATION_STORE_UNWIRED,
    MacroRelationFact,
    abstain as macro_relation_abstain,
)
from auto_trade.market_data.health import describe_data_health
from auto_trade.market_data.latest_context import LatestMarketContextHolder
from auto_trade.market_data.market_view import (
    ANCHOR_SYMBOL,
    MARKET_VIEW_H4_MIN_HISTORY_BARS,
    SHARED_MARKET_VIEW_HOLDER,
    MarketView,
    MarketViewHolder,
    MarketViewInput,
    build_market_view,
    build_market_view_input,
    build_market_evidence_state,
    expire_market_evidence_state,
)
from auto_trade.market_data.cascade import CASCADE_ATR15_WINDOW_BARS
from auto_trade.market_data.sources.binance_ws import ForceOrderCollector
from auto_trade.market_data.models import (
    SourceAvailability,
    SourceMetricIdentity,
    SymbolSnapshot,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.market_data.quality import FieldQuality
from auto_trade.market_data.source_fields import INDEX_PRICE_FIELD, mark_max_age_for_scan_cadence
from auto_trade.market_data.sources.base import (
    CooldownRequired,
    CooldownRetryPolicy,
    TransportNetworkError,
)
from auto_trade.market_data.sources.binance_rest import BinancePublicRestSource
from auto_trade.setup.materializer import (
    MaterializationAction,
    MaterializationResult,
    materialize_scenario,
    build_hypothesis_set,
)
from auto_trade.setup.geometry_primitives.ladder import DEFAULT_LADDER_POLICY, LadderPolicy
from auto_trade.setup.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
)
from auto_trade.setup.structure_location import (
    DEFAULT_STRUCTURE_LOCATION_POLICY,
    StructureLocationPolicy,
)
from auto_trade.setup.weights import (
    reduce_terminal_hypotheses,
    snapshot_closed_bar_event_ids,
    update_hypothesis_weights,
)
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.evaluator import StrategyEvaluator
from auto_trade.strategies.models import OpinionDisposition, Side, StrategyOpinion
from auto_trade.strategies.spec import StrategySpec


# Bounded per-tick symbol concurrency. Each symbol issues ~14 public GETs (one per
# fetch_limits timeframe [6: M1·M3·M5·M15·H1·H4 — H4 is an unconditional floor since 2026-09-05,
# ``MARKET_VIEW_H4_MIN_HISTORY_BARS``] + 8 field-producer fetches: premiumIndex, openInterest,
# takerlongshortRatio, globalLongShortAccountRatio, topLongShortPositionRatio, fundingRate, depth
# and — added 2026-09-13 for the U4 change-rate organ — openInterestHist, which is ONE extra GET
# and replaces nothing; fundingInfo rides a 5-minute TTL cache so only a cold tick pays a 15th).
# Measured, not estimated: one capture against the 6-timeframe fixture issues 15 GETs including
# the cold fundingInfo. At the default 30s cadence that is ~84 GETs/tick for the 6-symbol core
# universe (~168/min) — well under the Binance USD-M per-IP weight budget.
# A cooldown (HTTP 429/418) retry re-runs the *entire*
# per-symbol fetch batch (``_scan_symbol_sync`` is retried whole), so each retry re-issues
# all ~12 of that symbol's GETs — the retry cost is bounded by
# ``CooldownRetryPolicy.max_attempts``, not a couple of extra calls. Concurrency bounds the
# in-flight burst without changing the per-tick total.
_DEFAULT_SCAN_CONCURRENCY = 2
_TOP_DISQUALIFIERS = 8

# Connection-failure (``TransportNetworkError`` — DNS/connect/timeout, NO HTTP status) retry
# (network 순단 복원력 Fix③, 2026-07-21). A brief wire blip (fapi connection reset) should be
# retried WITHIN the tick with a short backoff so it does not null the mark registry for a whole 30s
# cadence (V2 governor parity). Kept SMALL and STRICTLY budget-bound: retries never sleep past the
# scan tick deadline (a HARD outage's 10s connect timeouts must not let the retry loop itself blow
# the 20s scan-tick budget — the kill-side Fix① is the real backstop for a SUSTAINED outage, not this
# retry). A sustained outage simply exhausts the small attempt/budget and isolates the symbol this
# tick; the next cadence retries fresh. Separate (tighter) curve from the cooldown policy's 2s/4s/8s
# because a connection failure often already burned a 10s connect timeout, so the backoff must stay
# sub-second-to-seconds, not add another exponential ramp.
_NETWORK_RETRY_BASE_SECONDS = 0.5
_NETWORK_RETRY_CAP_SECONDS = 2.0
# Transport already retries a single GET once on wire blips (urllib_transport). Keep the
# *whole-symbol* re-fetch budget small so a hard outage cannot burn the scan tick on
# 3 × ~12 GETs (that path was a major contributor to 20s TimeoutError cascades).
_NETWORK_RETRY_MAX_ATTEMPTS = 2

logger = logging.getLogger(__name__)

#: How often at most the retention lane runs. Hourly: the removal is time-based, so running it
#: more often than the resolution anyone cares about only repeats an empty query.
_SOURCE_RAW_PRUNE_MIN_INTERVAL_SECONDS = 3600.0
#: Rows emptied per pass. 500 x ~19 KB avg = ~9 MB of payload per pass, which at hourly cadence
#: clears more than a day of capture per day — enough to converge on the window from a large
#: backlog without any single pass becoming a long write.
_SOURCE_RAW_PRUNE_ROW_BUDGET = 500

# 42i-h flow-observation field keys in ``snapshot.fields``. ``mark`` / ``funding_rate`` are imported
# canonical constants; the OI + taker keys are the producer names (binance_rest.CORE_FIELD_NAMES) that
# ride into the snapshot unrenamed — drift-locked against that SSOT by test_scan_flow_observation.
_OI_FIELD = "open_interest"
_TAKER_FIELD = "taker_buy_sell_ratio"

# How far back ONE tick's U4 kinetics history read may reach into the flow plane. The horizon
# policy declares a 30-day normalization span for the 4h lens, but the flow plane stores one row
# PER SCAN TICK, so 30 days is ~86k rows per symbol. MEASURED on a seeded store (2026-09-13,
# 172,800 rows, this host): 30d = 1009 ms + 169 ms per symbol, 7d = 100 ms + 27 ms, 1d = 13 ms.
# At six symbols a 30-day read would add ~7 s of work to every tick — an observation plane that
# is supposed to stay OFF the critical path. The bound is therefore set at the measured knee.
# It is NOT a silent shortening: the organ records the span it actually got and names
# ``z_window`` in ``insufficient_history`` whenever it falls short of the declared policy, so a
# consumer sees the shortfall instead of a confident z built on less history than it claims.
# Lifting it needs a rolled-up series (a different storage shape), not a bigger query.
_KINETICS_HISTORY_MAX_WINDOW_SECONDS = 604800.0  # 7 days

# What one symbol's turn may spend retiring sealed liquidation-ESTIMATE scores. The lane is pure
# post-hoc bookkeeping (a sqlite read of prints + an in-memory comparison), so it is capped rather
# than drained: a backlog after downtime must not turn one scan tick into a catch-up batch.
#
# The cap is WALL TIME, not a count. A per-call COUNT budget is a permanent debt whenever it is
# smaller than the number of scores one surface creates (A6 #4): every surface eventually owes
# three scores (1h/4h/24h) while the old budget of 2 could retire two, so a synthetic 40-scan run
# grew the backlog monotonically (1 at scan 24 -> 7 at scan 30 -> 16 at scan 39). A time budget
# bounds the thing that actually must not be eaten — the tick — and scales with how cheap a score
# turns out to be. unverified initial: 200 ms is 0.5% of the 40s scan tick.
_LIQUIDATION_EVALUATION_TIME_BUDGET_MS = 200.0
# Hard stop so a pathologically cheap score cannot spin the lane for a whole tick anyway, and a
# page size for the underlying query. unverified initial.
_LIQUIDATION_EVALUATION_MAX_PER_TURN = 64
_LIQUIDATION_EVALUATION_PAGE = 8


def _assumption_count(assumptions: Mapping[str, object]) -> int:
    """How many declared assumptions produced a surface — the number the Desk label carries.

    Counted as the leaves of the assumption payload rather than its top-level keys, because the
    reader's question is "how many unverified numbers is this picture standing on", and a nested
    coefficient is exactly as load-bearing as a top-level one.
    """

    def leaves(value: object) -> int:
        if isinstance(value, Mapping):
            return sum(leaves(item) for item in value.values())
        if isinstance(value, (list, tuple)):
            return sum(leaves(item) for item in value)
        return 1

    return leaves(assumptions)

# Per-symbol observation-summary level cap (observation_snapshots plane). The level book can hold
# many VPVR nodes across timeframes; the dashboard only needs the nearest structure around the mark
# plus the POC/LVN reference, so the summary keeps the nearest N of each partition (the book already
# sorts supports/resistances closest-first). Bounds the fat levels_json row so the 3-day retention
# stays disk-modest. Observation only — nothing downstream trades off this cap.
_OBS_MAX_SUPPORTS = 6
_OBS_MAX_RESISTANCES = 6
_OBS_MAX_NODES = 8
# Near-level (U12 ``LevelBook.near_levels``) cap for the same row. Sized from the measured density
# rather than a round number: the U12 retrospective rebuilt 102 books from the candle ledger and
# found **책당 평균 4.6 개(중앙 5, 최대 10)** (``pipeline/results/session_20260913_upgrade_bundle/
# research/U12_structure_audit.md`` §(d)). 8 therefore keeps the whole partition for the large
# majority of books while still bounding the row; whatever the cap drops is COUNTED in
# ``near_levels_truncated`` so a reader never mistakes a trimmed list for the whole book.
_OBS_MAX_NEAR_LEVELS = 8

# The denominator's cell width per weapon: the evaluator produces one explicit opinion per side for
# every ACTIVE strategy (``strategy/evaluator.py`` iterates exactly these two), so a frame's scan
# denominator is ``active_specs x SCAN_SIDES`` — the sides a weapon does not support are recorded
# too (they REJECT with ``unsupported_side``), because "we never asked" and "we asked and it cannot
# trade this side" are different facts.
SCAN_SIDES: Tuple[Side, Side] = (Side.LONG, Side.SHORT)


@dataclass(frozen=True)
class _WeaponOutcome:
    """What one ``strategy x side`` cell produced on this frame — raw facts, no classification.

    Collected INSIDE the per-weapon isolation block but deliberately validation-free (a plain frozen
    holder with no ``__post_init__``): the P2-D0 evidence capture must never be able to raise where a
    raise would be caught by the weapon-isolation ``except`` and turn a working weapon into an error.
    Classification and record construction happen after the loop, in a fail-soft block.
    """

    spec: StrategySpec
    side: Side
    opinion: Optional[StrategyOpinion] = None
    materialization: Optional[MaterializationResult] = None
    error: Optional[BaseException] = None
    # True when ``error`` killed the whole frame rather than this one weapon — the two faults get
    # different typed reasons so a consumer can tell "this weapon broke" from "the frame broke".
    frame_level: bool = False


@dataclass(frozen=True)
class _SymbolScanResult:
    """One symbol's scan product: the funnel outcome plus this frame's denominator records.

    The records travel OUT of the per-symbol executor instead of being written inside it: a durable
    write inside the deadline-guarded section can delay the symbol and push later symbols past
    ``TickContext.deadline_monotonic`` (codex S1 — a 1s store lock skipped a symbol). They are
    persisted once, after every symbol has finished.
    """

    outcome: SymbolScanOutcome
    disqualifiers: Tuple[str, ...]
    materialization_codes: Counter
    dispositions: Tuple[ScanDispositionRecord, ...] = ()
    # V-2: this symbol's contribution to the tick's cross-symbol market view, extracted from the
    # coherent frame right after capture. Travels OUT with the result (rather than being written
    # from inside the executor) for the same reason the disposition records do: the view can only
    # be assembled once EVERY symbol of the tick has been seen, so the assembly belongs to the
    # tick, not to any one symbol. ``None`` = no frame existed, or the extraction failed.
    market_view_input: Optional[MarketViewInput] = None


class _FrameFailed(Exception):
    """A frame that was captured and then died downstream, carrying the denominator it still owes.

    Once a coherent frame exists, its cells were real: letting the exception unwind without them
    would silently drop the whole symbol's denominator for that tick (codex S1 — a level-book fault
    censored 36 cells at once). The scan lane converts this into the same error outcome the bare
    exception produced, and writes the records.
    """

    def __init__(
        self,
        cause: BaseException,
        dispositions: Tuple[ScanDispositionRecord, ...],
        market_view_input: Optional[MarketViewInput] = None,
    ) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.dispositions = dispositions
        # A frame that died DOWNSTREAM still observed the market: its market-view extract was taken
        # right after capture and is just as valid as the denominator this exception already
        # carries. Dropping it would silently shrink the tick's cross-symbol coverage (and could
        # deselect a symbol) because a weapon or level-book fault happened later.
        self.market_view_input = market_view_input


def _valid_field(
    snapshot: SymbolSnapshot, name: str
) -> Tuple[Optional[float], Optional[datetime]]:
    """A VALID finite field value + its source event_time, or (None, None) to abstain that field.

    Same VALID/finite gate the manage tick applies (any sign — funding is legitimately negative), so a
    STALE/MISSING/non-VALID field is simply not sampled this tick rather than recorded as garbage.
    """
    observed = snapshot.fields.get(name)
    if observed is None or observed.meta.quality is not FieldQuality.VALID:
        return None, None
    value = observed.value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None, None
    return float(value), observed.meta.event_time


def _level_summary(level) -> dict:
    """One VPVR level -> a plain JSON dict (mirror: the coordinates the book already assigned)."""
    provenance = level.provenance[0] if level.provenance else None
    return {
        "price": level.mid,
        "kind": level.kind.value,
        "role": level.role.value,
        "strength": level.base_strength,
        "timeframe": provenance.timeframe if provenance is not None else None,
    }


def _nearest_near_levels(level_book: LevelBook, mark_price: Optional[float]) -> Tuple[tuple, int]:
    """The ``_OBS_MAX_NEAR_LEVELS`` near levels closest to the mark, plus how many were dropped.

    Selection is by distance to the mark (the S/R partitions get the same treatment for free because
    the book already sorts them closest-first; ``near_levels`` is a single ASCENDING-PRICE ladder
    holding both roles, so proximity has to be applied here). The kept levels are then emitted back
    in the book's own ascending-price order — a mirror must not invent an ordering the producer does
    not have.

    A mark that is not a finite positive number cannot rank anything, so the head of the ladder is
    kept instead. That branch is unreachable in practice rather than a silent fallback: a book whose
    mark is unusable is built EMPTY (``levels/book.build_level_book`` returns ``_empty_book`` before
    any lineage runs), so there is nothing to rank — the guard exists so the arithmetic can never
    raise inside the observation lane.
    """
    levels = tuple(level_book.near_levels)
    if len(levels) <= _OBS_MAX_NEAR_LEVELS:
        return levels, 0
    if mark_price is None or not math.isfinite(mark_price) or mark_price <= 0:
        return levels[:_OBS_MAX_NEAR_LEVELS], len(levels) - _OBS_MAX_NEAR_LEVELS
    ranked = sorted(levels, key=lambda level: (abs(level.mid - mark_price), level.id))
    kept = frozenset(level.id for level in ranked[:_OBS_MAX_NEAR_LEVELS])
    return (
        tuple(level for level in levels if level.id in kept),
        len(levels) - len(kept),
    )


def _summarize_levels(level_book: LevelBook, mark_price: Optional[float]) -> dict:
    """Summarize the level book to the nearest structure around the mark (observation mirror only).

    Keeps the nearest ``_OBS_MAX_*`` supports (below the mark) and resistances (above) — the book
    already sorts them closest-first — plus the POC/LVN reference nodes. No re-derivation: every
    coordinate is the book's own ``Level.mid`` / kind / role / strength.

    ``structure_abstained_timeframes`` is recorded too (LV-1, codex S2): without it an EMPTY partition
    is ambiguous forever — "that horizon judged the runway and found nothing" and "that horizon could
    not judge at all (sub-fee window)" serialize identically, so a post-hoc replay could never tell
    which one the bot acted on. Additive key; existing readers fetch by explicit key
    (``dashboard/crypto_reader.py`` ``_obs_levels``) and are unaffected.

    ``near_levels`` / ``near_levels_truncated`` (U14) mirror the U12 partition for the same reason.
    U12 gave the pipeline a lineage that decides entries (``scenario/structure_location`` rejects on
    ``structure_conflict:*`` using exactly these levels) but gave the OBSERVATION plane no copy of it,
    so a post-hoc "왜 거기서 숏을 쳤나" could see the verdict and never the shelf it was measured
    against. Both keys are always written together: their joint ABSENCE is what tells a reader the row
    predates U14 ("미기록"), while ``near_levels: []`` is a real reading ("그 프레임엔 없었다").
    """
    near_levels, near_dropped = _nearest_near_levels(level_book, mark_price)
    return {
        "mark_price": mark_price,
        "supports": [
            _level_summary(level) for level in level_book.supports[:_OBS_MAX_SUPPORTS]
        ],
        "resistances": [
            _level_summary(level) for level in level_book.resistances[:_OBS_MAX_RESISTANCES]
        ],
        "nodes": [_level_summary(level) for level in level_book.nodes[:_OBS_MAX_NODES]],
        "structure_abstained_timeframes": list(level_book.structure_abstained_timeframes),
        # Shape SSOT = ``levels/models.near_level_summary`` — the Desk's live plane serializes the
        # SAME partition and must not grow a second dict shape (a single renamed key would make one
        # of the two read as an empty list forever).
        "near_levels": [near_level_summary(level) for level in near_levels],
        # COUNT, not a flag: "the cap bit" and "the cap bit hard" are different facts, and a reader
        # that wants a boolean gets one for free (`> 0`).
        "near_levels_truncated": near_dropped,
    }


def _summarize_bar_flow(snapshot: SymbolSnapshot) -> Optional[dict]:
    """The snapshot's per-timeframe DC-2 order-flow facts as a plain JSON dict (observation mirror).

    One entry per timeframe the snapshot derived facts for, quoting ``BarFlowFacts`` VERBATIM — the
    scan lane summarizes, it never re-derives the delta math (the organ already ran inside
    ``observe/builder``, over exactly the closed window the snapshot exposes).

    Why this plane: these readings are the bar-aligned taker-flow facts DC-1/DC-2 produced, and their
    live distribution is UNMEASURED — so nothing gates on them yet (``manage/flow_facts`` only
    annotates a fired fact). Persisting them here, on the always-visible per-symbol/per-tick plane the
    bot already writes (~30s cadence, every configured symbol, 3-day retention), is what makes that
    distribution measurable at all: it is the only plane that samples symbols the bot looked at and
    moved on from. Additive key — existing readers fetch by explicit column/key and are unaffected.

    A member serialized as ``null`` means that reading ABSTAINED on this frame (window shorter than
    the organ's lookback, a taker hole, or a source that carried no aggregate); the whole value is
    ``None`` (SQL NULL) only when the snapshot derived no facts at all, so "abstained" and "not
    recorded" never collapse into one another.
    """
    if not snapshot.bar_flow_facts:
        return None
    return {
        timeframe.value: {
            "formula_version": facts.formula_version,
            "cutoff_policy": facts.cutoff_policy,
            "lookback": facts.lookback,
            "delta_ratio": facts.delta_ratio,
            "delta_z": facts.delta_z,
            # The z's own sample size + the window it was measured over. Without these a later pooled
            # measurement is INVALID: the fetched window differs per timeframe and moves whenever the
            # deployed arsenal's requirements change (``_derive_fetch_limits``), so z values from
            # different baselines are differently-scaled statistics. Neither number is recoverable
            # after the frame is gone, so they are recorded now rather than reconstructed never.
            # ``window_bars`` is the plain count of closed bars the snapshot exposed for this
            # timeframe (no re-derivation); the baseline is that minus the newest bar minus any bar
            # whose taker aggregate was missing, so the gap between them also exposes taker holes.
            "delta_z_baseline_bars": facts.delta_z_baseline_bars,
            "window_bars": len(snapshot.candles.get(timeframe, ())),
            "cvd_slope": facts.cvd_slope,
            "divergence": facts.divergence,
        }
        for timeframe, facts in sorted(
            snapshot.bar_flow_facts.items(), key=lambda item: item[0].value
        )
    }


def _summarize_range_vol(snapshot: SymbolSnapshot) -> Optional[dict]:
    """The snapshot's per-timeframe S1a OHLC range-volatility facts as a JSON dict (observation mirror).

    One entry per timeframe the snapshot derived facts for, quoting ``RangeVolFacts`` VERBATIM — the
    scan lane summarizes, it never re-derives the estimator math (the organ already ran inside
    ``observe/builder``, over exactly the closed window the snapshot exposes).

    Why this plane: the Garman-Klass / Rogers-Satchell readings are new facts with no consumer yet, and
    their live distribution is UNMEASURED — a percentile only means something against the instrument's
    own history, and that history has to be recorded before anything can size off it. This is the only
    plane that samples every configured symbol every tick (~30s, 3-day retention), including the ones
    the bot looked at and moved on from. Additive key — existing readers fetch by explicit column/key.

    A member serialized as ``null`` means that reading ABSTAINED on this frame (the window fell short of
    the smoothing period, or the percentile had no usable prior distribution); the whole value is
    ``None`` (SQL NULL) only when the snapshot derived no facts at all, so "abstained" and "not
    recorded" never collapse into one another.
    """
    if not snapshot.range_vol_facts:
        return None
    return {
        timeframe.value: {
            "formula_version": facts.formula_version,
            "cutoff_policy": facts.cutoff_policy,
            "gk_vol": facts.gk_vol,
            "rs_vol": facts.rs_vol,
            "gk_pct": facts.gk_pct,
            # The horizon each reading was measured over + the prior window its percentile ranked
            # against. Neither is recoverable after the frame is gone, and pooling readings measured
            # over different windows compares differently-scaled statistics — so both are recorded
            # beside the values, exactly as the DC-2 summary records its z's baseline size.
            "samples": facts.samples,
            "baseline_bars": facts.baseline_bars,
            # The plain count of closed bars the snapshot exposed for this timeframe (no
            # re-derivation): the gap to ``samples`` shows how much history the smoothing had left to
            # rank against, which is what explains an absent percentile.
            "window_bars": len(snapshot.candles.get(timeframe, ())),
        }
        for timeframe, facts in sorted(
            snapshot.range_vol_facts.items(), key=lambda item: item[0].value
        )
    }


def _summarize_trend(snapshot: SymbolSnapshot) -> Optional[dict]:
    """The snapshot's per-timeframe DC-4 trend facts as a JSON dict (observation mirror).

    One entry per timeframe the snapshot derived facts for, quoting ``TrendFacts`` VERBATIM —
    EMA stack values by period plus the ATR-normalized least-squares slope. The scan lane
    summarizes, it never re-derives (the single EMA/slope definition already ran inside
    ``observe/builder`` over exactly the closed window the snapshot exposes).

    Why this plane (2026-08-04, grok T1 finding 1): the trend block was computed every scan
    with zero consumers AND zero persistence — a fully orphaned derivation. Recording it here
    gives the block the same durable-sample role as the DC-2 flow / S1a range-vol summaries:
    its live distribution has to exist on disk before any 03/08 judgment can be built on it.
    A member serialized as ``null`` means that EMA/slope ABSTAINED on this frame (window
    shorter than its period/lookback); the whole value is ``None`` (SQL NULL) only when the
    snapshot derived no trend facts at all.
    """
    if not snapshot.trend_facts:
        return None
    return {
        timeframe.value: {
            "formula_version": facts.formula_version,
            "cutoff_policy": facts.cutoff_policy,
            "ema": {
                str(period): value
                for period, value in zip(facts.ema_periods, facts.ema_values)
            },
            "prior_ema": {
                str(period): value
                for period, value in zip(facts.ema_periods, facts.prior_ema_values)
            },
            "slope_lookback": facts.slope_lookback,
            "slope_atr_per_bar": facts.slope_atr_per_bar,
            "window_bars": len(snapshot.candles.get(timeframe, ())),
            # 정책 S/M/L 빗각. ``slope_*`` 는 M 하나의 거울이므로, 셋을 함께 기록해야 나중에
            # "짧은 지평은 되는데 긴 지평이 안 됐다"를 원장에서 읽을 수 있다. status 는 왜
            # 비었는지를 말한다 — null 만 남기면 부족과 무자료가 구분되지 않는다.
            "horizon_policy_version": facts.horizon_policy_version,
            "angles": {
                reading.role: {
                    "status": reading.status,
                    "seconds": reading.window.seconds,
                    "bars_required": reading.window.bars,
                    "bars_available": reading.window.bars_available,
                    "bars_used": None if reading.angle is None else reading.angle.bars_used,
                    "slope_atr_per_bar": (
                        None if reading.angle is None else reading.angle.slope_atr_per_bar
                    ),
                    "beta_log_per_hour": (
                        None if reading.angle is None else reading.angle.beta_log_per_hour
                    ),
                    "t_stat": None if reading.angle is None else reading.angle.t_stat,
                    "r2": None if reading.angle is None else reading.angle.r2,
                }
                for reading in facts.angles
            },
        }
        for timeframe, facts in sorted(
            snapshot.trend_facts.items(), key=lambda item: item[0].value
        )
    }


def _summarize_kinetics(snapshot: SymbolSnapshot) -> Optional[dict]:
    """The snapshot's per-timeframe U4 kinetics facts as a JSON dict (observation mirror).

    One entry per timeframe the horizon policy covers, quoting :class:`KineticsFacts` VERBATIM via
    its own ``payload()`` — the scan lane summarizes, it never re-derives the derivative math (the
    organ already ran inside ``observe/builder`` over exactly the closed window the snapshot
    exposes plus the point-in-time history the frame could know).

    Why this plane: a change-rate only means something against its own history, and that history
    has to exist on disk before anything can gate on it. This is the only plane that samples every
    configured symbol every tick (~30s, 3-day retention), including symbols the bot looked at and
    moved on from. Additive key — existing readers fetch by explicit column/key.

    A member serialized as ``null`` means that reading ABSTAINED on this frame (the horizon policy
    reaches further back than the fetched window, a source hole, or a baseline below the min-sample
    floor — ``insufficient_history`` names which); the whole value is ``None`` (SQL NULL) only when
    the snapshot derived no kinetics at all, so "abstained" and "not recorded" never collapse.
    """
    if not snapshot.kinetics_facts:
        return None
    return {
        timeframe.value: facts.payload()
        for timeframe, facts in sorted(
            snapshot.kinetics_facts.items(), key=lambda item: item[0].value
        )
    }


def _summarize_obi(snapshot: SymbolSnapshot) -> Optional[dict]:
    """D6 fact verbatim for the unbiased per-symbol depth census."""
    fact = snapshot.orderbook_imbalance
    if fact is None:
        return None
    return {
        "usable": fact.usable,
        "reason": fact.reason,
        "formula_version": fact.formula_version,
        "window_bps": fact.window_bps,
        "bid_notional": fact.bid_notional,
        "ask_notional": fact.ask_notional,
        "imbalance": fact.imbalance,
        "spread_bps": fact.spread_bps,
        "bid_levels": fact.bid_levels,
        "ask_levels": fact.ask_levels,
        "last_update_id": fact.last_update_id,
        "received_at": None if fact.received_at is None else fact.received_at.isoformat(),
        "available_at": fact.available_at.isoformat(),
        "fresh_until": None if fact.fresh_until is None else fact.fresh_until.isoformat(),
        "requested_limit": fact.requested_limit,
        "source": fact.source,
        "bid_band_covered": fact.bid_band_covered,
        "ask_band_covered": fact.ask_band_covered,
    }


def _default_clock() -> Tuple[datetime, float]:
    """Single wall+monotonic clock reading (one instant) for one snapshot."""
    return datetime.now(timezone.utc), time.monotonic()


#: 한 kline 응답이 실어 오는 행의 상한 — 무저장소 REST 경로(폴백)의 한 페이지 크기이지 거래소
#: 상한이 아니다. Binance USD-M ``/fapi/v1/klines`` 의 실제 하드 상한은 **1500** 이고 weight 는
#: limit<100 → 1, 100..499 → 2, 500..1000 → 5, 1001..1500 → 10 이다(공식 문서; astra A6 #6 정정 —
#: 500 은 weight 2 구간의 꼭대기가 아니라 weight 5 구간의 바닥). 캔들 이력 저장소(U9-b1)의
#: ``candle_history.SYNC_MAX_LIMIT=1500`` 은 그 거래소 상한을 쓰고, 여기 500 은 폴백 경로가
#: 한 응답으로 채우는 창(``observe/capture.O5_H1_MIN_HISTORY_BARS`` = 495 + margin) 이다.
#:
#: ⚠️ 이 상한이 **정책이 요구하는 창보다 짧다**(예: 1m 정책 요구 2880 vs 한 응답 500). 그것은
#: REST 한 페이지로는 시간 지평을 채울 수 없다는 사실이지 지평을 줄일 이유가 아니다 — 창 공급은
#: 캔들 이력 저장소(U9-b1)의 일이고, 그때까지 모자란 지평은 각 소비자가
#: ``insufficient_history`` 로 **기록**한다(숨기지 않는다, §3-O⑤). 요구량 자체는
#: :func:`_derive_policy_window_bars` 가 줄이지 않고 그대로 싣는다.
KLINE_RESPONSE_MAX_BARS = 500


def _non_policy_floor_bars(assembly: WeaponAssembly) -> Mapping[Timeframe, int]:
    """정책 밖 소비자가 선언한 TF 별 floor(봉) — 무기 요구 + 이 트리의 고정 suffix 들.

    정책(``observe/horizons``)은 이들을 알지 못한다(계층 역전 방지). 대신 여기서 모아
    :func:`horizons.required_window_bars` 에 넘기므로 max 산술은 여전히 **한 곳**이다.

    The unconditional floors are the windows a NON-weapon consumer owns, each declared by that
    consumer and applied here so the arsenal roster cannot silently starve it: H1 (the O5
    classifier), M1/M15 (the B1 cascade), M3 (manage) and H4 (the V-2 anchor bias).
    """
    per_timeframe: dict[Timeframe, int] = {}
    for spec in assembly.strategy_registry.active_specs:
        for requirement in spec.candle_requirements:
            effective = effective_candle_bars(spec, requirement)
            per_timeframe[requirement.timeframe] = max(
                per_timeframe.get(requirement.timeframe, 0), effective
            )
        for requirement in spec.organ_requirements:
            if requirement.organ is not DerivedOrgan.TREND:
                continue
            periods = tuple(
                int(member.split(":", 1)[1])
                for member in requirement.resolved_members(spec.parameters)
                if member.startswith("ema:")
            )
            if periods:
                per_timeframe[requirement.timeframe] = max(
                    per_timeframe.get(requirement.timeframe, 0),
                    max(ema_lookback(period) for period in periods),
                )
    per_timeframe[Timeframe.H1] = max(
        per_timeframe.get(Timeframe.H1, 0), O5_H1_MIN_HISTORY_BARS
    )
    # B1 cascade floors (퀀트 S2-7): UNCONDITIONAL and in THIS function — frame_id hashes every
    # fetched window, so any second derivation site (a pipeline-level lift, a wiring-conditional
    # branch) splits frame identity between producers. M1 = the judged bar (+margin below);
    # M15 = the pinned ATR window.
    per_timeframe[Timeframe.M1] = max(per_timeframe.get(Timeframe.M1, 0), 3)
    # Manage is a fixed M3 consumer, not a weapon opinion.  A narrowed replay bundle must
    # therefore retain the same management input suffix even when L4 is not selected.
    per_timeframe[Timeframe.M3] = max(
        per_timeframe.get(Timeframe.M3, 0), MANAGE_CANDLE_WINDOW_BARS
    )
    per_timeframe[Timeframe.M15] = max(
        per_timeframe.get(Timeframe.M15, 0), CASCADE_ATR15_WINDOW_BARS
    )
    # V-2 anchor bias (quant audit P13, 2026-09-05): the cross-symbol market view reads the H4 EMA
    # structure, and H4 used to be fetched ONLY because A6_breakdown_short_swing declared it —
    # retiring that one weapon would have left ``resolve_bias`` permanently
    # BIAS_NEUTRAL("anchor_h4_structure_absent") with nothing failing loudly. The demand is
    # declared BY the consumer (``market_view.MARKET_VIEW_H4_MIN_HISTORY_BARS``) and floored here
    # unconditionally, exactly like the O5 H1 floor above.
    per_timeframe[Timeframe.H4] = max(
        per_timeframe.get(Timeframe.H4, 0), MARKET_VIEW_H4_MIN_HISTORY_BARS
    )
    return MappingProxyType(per_timeframe)


def _derive_policy_window_bars(assembly: WeaponAssembly) -> Mapping[Timeframe, int]:
    """이 배치가 **실제로 요구하는** TF 별 종결봉 수(margin 전, 공급 상한과 무관).

    시간 지평 정책 + 표본 기준선 + 위 non-policy floor 를 :func:`horizons.required_window_bars`
    한 곳에서 접는다. 캔들 이력 저장소(U9-b1)가 서빙해야 할 창이 바로 이 값이고,
    :func:`_derive_fetch_limits` 는 여기에 margin 을 더한 뒤 한 REST 응답이 감당하는 만큼만
    자른다 — 잘린 사실은 값이 아니라 각 소비자의 ``insufficient_history`` 로 드러난다.
    """
    floors = _non_policy_floor_bars(assembly)
    return MappingProxyType(
        {
            timeframe: required_window_bars(timeframe, floor_bars=(bars,))
            for timeframe, bars in floors.items()
        }
    )


def _derive_fetch_limits(assembly: WeaponAssembly) -> Mapping[Timeframe, int]:
    """Per-timeframe kline fetch limit derived from the assembled arsenal (layer-clean:
    capture must not know the strategy layer, so the scheduler folds it here and injects
    the result into ``build_symbol_frame``).

    창 요구량은 :func:`_derive_policy_window_bars` 가 **한 함수**에서 접는다(시간 지평 정책 +
    표본 기준선 + 무기/고정 소비자 floor). 여기서는 거기에 아직 닫히지 않은 봉의 여유
    (``CLOSED_BAR_FETCH_MARGIN``)를 더한 뒤 한 REST 응답이 실어 오는 행
    (:data:`KLINE_RESPONSE_MAX_BARS`)까지만 남긴다.

    **상한은 정책 지평 몫에만 걸린다** — 무기·O5·cascade·manage·anchor 가 *선언한* floor 는
    페이지 상한보다 커도 그대로 요청한다. 그렇지 않으면 "요구는 605봉인데 500봉만 받아와
    매 틱 요구사항 게이트에서 조용히 탈락"하는 굶김이 생긴다(§3-O② silent fallback). 즉
    선언된 소비자 요구는 이 슬라이스 이전과 **바이트 단위로 같은 창**을 받고, 시간 지평은
    한 페이지가 허용하는 만큼 얹힌다.

    자르는 것이 지평을 줄이는 것은 아니다 — 요구량은 정책이 그대로 들고 있고, 잘려 짧아진
    창은 소비자가 ``insufficient_history`` 로 기록한다(``TrendFacts.angles``,
    ``BarFlowFacts.lookback``, ``RangeVolFacts.samples``). 창을 실제로 채우는 일은 캔들 이력
    저장소(U9-b1)의 몫이며, 그 저장소가 요청해야 할 값이 :func:`_derive_policy_window_bars` 다.
    """
    declared = _non_policy_floor_bars(assembly)
    required = _derive_policy_window_bars(assembly)
    return MappingProxyType(
        {
            timeframe: max(
                min(bars + CLOSED_BAR_FETCH_MARGIN, KLINE_RESPONSE_MAX_BARS),
                declared[timeframe] + CLOSED_BAR_FETCH_MARGIN,
            )
            for timeframe, bars in required.items()
        }
    )


def _derive_trend_ema_periods(
    assembly: WeaponAssembly,
) -> Mapping[Timeframe, Tuple[int, ...]]:
    """Fold active parameter-bound EMA demand into the shared observation producer."""
    demands: dict[Timeframe, set[int]] = {}
    for spec in assembly.strategy_registry.active_specs:
        for requirement in spec.organ_requirements:
            if requirement.organ is not DerivedOrgan.TREND:
                continue
            periods = demands.setdefault(
                requirement.timeframe, set(DEFAULT_EMA_STACK_PERIODS)
            )
            periods.update(
                int(member.split(":", 1)[1])
                for member in requirement.resolved_members(spec.parameters)
                if member.startswith("ema:")
            )
    return MappingProxyType(
        {timeframe: tuple(sorted(periods)) for timeframe, periods in demands.items()}
    )


class ScanPipeline:
    """Production ``ScanPipelinePort`` implementation."""

    def __init__(
        self,
        *,
        source: BinancePublicRestSource,
        assembly: WeaponAssembly,
        config: RuntimeConfig,
        level_config: Optional[LevelConfig] = None,
        retry_policy: Optional[CooldownRetryPolicy] = None,
        clock: Callable[[], Tuple[datetime, float]] = _default_clock,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_concurrency: int = _DEFAULT_SCAN_CONCURRENCY,
        scenario_store: Optional[SqliteScenarioStore] = None,
        snapshot_registry: Optional[CoherentSnapshotRegistry] = None,
        flow_observation_store: Optional[SqliteFlowObservationStore] = None,
        flow_observation_config: Optional[FlowObservationConfig] = None,
        observation_snapshot_store: Optional[SqliteObservationSnapshotStore] = None,
        observation_snapshot_config: Optional[ObservationSnapshotConfig] = None,
        liquidation_estimate_store: Optional[SqliteLiquidationEstimateStore] = None,
        venue_bracket_reader: Optional[Callable[[str, datetime], object]] = None,
        source_availability_store: Optional[object] = None,
        source_catalog: Optional[BinanceSourceCatalog] = None,
        scan_disposition_store: Optional[SqliteScanDispositionStore] = None,
        capture_manifest: Optional[SqliteCaptureCompletenessManifest] = None,
        target_policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
        # U12b 배선 (app/** 최소 변경 · 사유 1줄): 진입 위치 게이트 정책도 ``target_policy`` 와
        # **같은 자리·같은 방식**으로 주입 가능해야 한다 — 그래야 (a) 임계를 코드 상수가 아니라
        # composition root 가 소유하고 (b) 핀 고정 e2e 픽스처가 자기 주제(청산·관리·기한)를
        # 검증할 때 이 게이트를 **선언적으로** 끌 수 있다(조용한 우회가 아니라 명시 인자).
        structure_policy: StructureLocationPolicy = DEFAULT_STRUCTURE_LOCATION_POLICY,
        ladder_policy: LadderPolicy = DEFAULT_LADDER_POLICY,
        event_window_publisher: Optional[EventWindowPublisher] = None,
        market_context_holder: Optional[LatestMarketContextHolder] = None,
        force_order_collector: Optional["ForceOrderCollector"] = None,
        stop_loss_close_reader: Optional[
            Callable[..., bool]
        ] = None,
        gamma_pin_reader: Optional[
            Callable[[datetime], Mapping[str, GammaPinFact]]
        ] = None,
        macro_relation_reader: Optional[
            Callable[[str, datetime], MacroRelationFact]
        ] = None,
        market_view_holder: Optional[MarketViewHolder] = SHARED_MARKET_VIEW_HOLDER,
        candle_history: Optional[CandleHistoryPort] = None,
    ) -> None:
        if not isinstance(assembly, WeaponAssembly):
            raise TypeError("assembly must be a validated WeaponAssembly")
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        if not isinstance(target_policy, StructuralTargetPolicy):
            raise TypeError("target_policy must be a StructuralTargetPolicy")
        if not isinstance(structure_policy, StructureLocationPolicy):
            raise TypeError("structure_policy must be a StructureLocationPolicy")
        if not isinstance(ladder_policy, LadderPolicy):
            raise TypeError("ladder_policy must be a LadderPolicy")
        self._source = source
        self._source_catalog = source_catalog
        self._assembly = assembly
        self._config = config
        self._target_policy = target_policy
        self._structure_policy = structure_policy
        self._ladder_policy = ladder_policy
        # When present, MATERIALIZED candidates are persisted (I-3b); each per-symbol scan
        # runs in its own executor thread and the store keeps one connection PER THREAD
        # (infra/sqlite_conn), so concurrent symbol writes still serialize on BEGIN IMMEDIATE
        # without sharing a handle.
        self._scenario_store = scenario_store
        # When present, each captured coherent SymbolSnapshot is published to the shared
        # latest-snapshot registry (I-4a) so the scenario-watch tick and the portfolio
        # reducer read one mark source; per-symbol executor threads publish concurrently
        # (the registry is thread-safe). No effect on the ScanReport return contract.
        self._snapshot_registry = snapshot_registry
        # When present, each captured coherent SymbolSnapshot is ALSO appended to the durable
        # flow-observation history (42i-h producer): one point-in-time row at the coherent watermark,
        # feeding the rolling z/percentile/run reader the manage tick consumes. Recording is fail-soft
        # and off the mark-publish critical path (the registry publish above already succeeded).
        self._flow_observation_store = flow_observation_store
        # B1 (2026-07-27): the force-order collector — an observation plane; a dead/absent one
        # degrades the cascade fact to a reasoned abstain inside capture, never a scan failure.
        self._force_order_collector = force_order_collector
        # B7 (Al Brooks second entry): "did a protective-stop LOSS close land for (symbol, side)
        # recently?" — the durable close-reason lineage read (effect_store). Observation tag only:
        # a CANDIDATE that qualifies carries ``second_entry`` in its disposition reasons so the
        # census can measure the cohort's win rate BEFORE any boost is wired (부스트 = 측정 후).
        self._stop_loss_close_reader = stop_loss_close_reader
        # INN-1b-safe gamma lane: the sign-FREE options-pin fact per option-chain currency, read
        # ONCE per tick (the EVENT_WINDOW discipline — one revision per frame, so every symbol of
        # this tick judges the same reading). ``None`` = the plane is not wired on this deploy; the
        # weapon then sees a reasoned abstain rather than a fabricated "no pin" (B1 precedent,
        # observe/conditions.py ``no_feed(collector_unwired)``).
        self._gamma_pin_reader = gamma_pin_reader
        self._macro_relation_reader = macro_relation_reader
        # V-2 cross-symbol lane. The scan tick is the ONLY place in the runtime that sees every
        # configured symbol's coherent frame in one pass, so it is the only place a relative-strength
        # reading can be assembled; the holder publishes it to the 04 admission gate. ``None``
        # disables the lane entirely (the gate then applies no selection and records why).
        self._market_view_holder = market_view_holder
        # U9-b1 durable candle history. When present, capture reads its per-timeframe closed-bar
        # window from THIS store (incremental REST sync only) instead of re-fetching the whole
        # window every tick; ``None`` keeps the pre-U9 direct-REST path byte-identical (replay /
        # direct harnesses). The store is the same file the Desk chart reads, so the engine and the
        # screen quote one cutoff/revision (A1-13).
        self._candle_history = candle_history
        self._flow_observation_config = flow_observation_config or FlowObservationConfig()
        # Last observed value of the collector's monotonic overflow counter, per symbol, so the
        # scan lane reports the DELTA (the news) rather than re-announcing the running total.
        self._liquidation_prints_dropped: dict[str, int] = {}
        scan_interval = float(
            config.numeric_tuning.get(APP_SCAN_INTERVAL_KEY, DEFAULT_SCAN_INTERVAL_SECONDS)
        )
        self._mark_max_age_seconds = mark_max_age_for_scan_cadence(scan_interval)
        # When present, each captured SymbolSnapshot + its level book is ALSO summarized to the
        # durable observation-summary plane (the always-visible observation producer): one row per
        # symbol per tick mirroring what the bot observed (mark, regime + overlays, VPVR levels,
        # health). Recording is fail-soft and off the mark-publish / scenario critical path — an
        # observation-summary write must never abort a scan tick.
        self._observation_snapshot_store = observation_snapshot_store
        self._observation_snapshot_config = (
            observation_snapshot_config or ObservationSnapshotConfig()
        )
        # Last observed (retries, rows_lost) of the observation store's monotonic write-contention
        # counters, so the scan summary reports the DELTA rather than a running total.
        self._observation_write_contention: Tuple[int, int] = (0, 0)
        # Same accounting for the source-EVIDENCE plane, which has three in-process writers (the
        # catalog capture sink, this lane's liquidation-estimate registration and the store's own
        # seal). A lost write there is a delivery receipt that exists nowhere, and it used to leave
        # only a per-symbol WARNING — 실측 2026-09-13: 984 losses in one day (85 of them THIS lane's
        # registrations, e.g. 18:08:32/33Z ETHUSDT + SOLUSDT) and nothing counted a single one.
        self._source_write_contention: Tuple[int, int, int] = (0, 0, 0)
        # U5 assumption-conditional liquidation ESTIMATE plane (observation-only). When present,
        # each coherent frame ALSO produces one sealed price-binned surface built from declared,
        # unverified priors, and a small budgeted lane scores earlier sealed surfaces against the
        # realized force-order prints once their horizon closes. Every piece is fail-soft and
        # strictly downstream of the mark publish: nothing here can abort a scan tick, and nothing
        # here is readable by a decision path (the series is registered ``unusable``).
        self._liquidation_estimate_store = liquidation_estimate_store
        # The SAME per-symbol maintenance bracket the risk lane uses (``ConfigVenueBracketPort``),
        # injected rather than re-tabulated here: a second MMR table would be a second source of
        # truth for the one number that decides WHERE a liquidation price lands. ``None`` (or a
        # symbol the port refuses) means the estimate is REFUSED with a reason, never defaulted.
        self._venue_bracket_reader = venue_bracket_reader
        self._source_availability_store = source_availability_store
        # U10 item 1 — raw REST payload retention. The dial is registered in
        # ``infra/config.NUMERIC_TUNING_KEYS`` and its DEFAULT is owned by the store
        # (``DEFAULT_SOURCE_RAW_RETENTION_DAYS``), the same consumer-owns-the-default convention
        # every other numeric dial follows. The cadence and the per-pass row budget are not dials:
        # they only decide how the SAME removal is spread over time, and an operator has no
        # question to answer about them.
        self._source_raw_retention_days = float(
            config.numeric_tuning.get(
                SOURCE_RAW_RETENTION_DAYS_KEY, DEFAULT_SOURCE_RAW_RETENTION_DAYS
            )
        )
        self._source_raw_prune_min_interval_sec = _SOURCE_RAW_PRUNE_MIN_INTERVAL_SECONDS
        self._source_raw_prune_budget = _SOURCE_RAW_PRUNE_ROW_BUDGET
        # Rolling per-symbol cost of the estimate lane in milliseconds, for the tick-budget audit.
        self._liquidation_estimate_cost_ms: dict = {}
        # When present, EVERY ``strategy x side`` cell of every scanned frame is appended to the
        # durable scan-denominator plane (P2-D0) — candidate/abstain/defer/reject/error with the
        # decision lane's OWN typed reasons. This is the censorship fix: the other durable planes
        # record a cell only if it fired, so any threshold tuned on them was tuned on a sample
        # selected by outcome. Recording is fail-soft and happens AFTER every scan decision is made,
        # so it cannot change one (locked by test).
        self._scan_disposition_store = scan_disposition_store
        # Deployment identity bound into every denominator row. ``RuntimeConfig.digest`` covers
        # neither a weapon's declared surface (parameters / regimes / sides / requirements) nor a
        # code-only redeploy, so a run could otherwise span two different arsenals: the spec digest
        # closes the declared half and the per-process capture session closes the rest.
        self._arsenal_digest = arsenal_digest(assembly.strategy_registry.active_specs)
        self._capture_session_id = new_capture_session_id()
        self._capture_coordinator = (
            None
            if capture_manifest is None
            else CaptureCoordinator(
                capture_manifest,
                runtime_id=self._capture_session_id,
                worker="scan",
            )
        )
        self._capture_worker_sequence = 0
        # The producer's own per-frame cell expectation (NOT derived from the batch it managed to
        # build): compared against what actually reached the plane, this is what makes a missing cell
        # detectable instead of tautologically accounted for.
        self._expected_cells_per_frame = len(
            assembly.strategy_registry.active_specs
        ) * len(SCAN_SIDES)
        # O6 EVENT_WINDOW axis (P2-O6). The publisher is CREDENTIAL-FREE (the FOMC/CPI/NFP schedule
        # is a constant — pure arithmetic, no network, no key), which is why it rides this lane
        # instead of the credentialed macro worker: that worker only exists when a data-vendor key is
        # configured, and its absence is exactly why the scheduled-hazard sizing never fired in live.
        # Publishing at the START of the tick that consumes it also makes the frame and the fact
        # coherent by construction (one revision per frame) with no new cadence/config surface.
        self._event_window_publisher = event_window_publisher
        self._market_context_holder = market_context_holder
        # Telemetry latch for the usable<->unusable transition warning (see _refresh_event_window).
        # Starts True so the FIRST tick of a runtime that cannot produce a reading says so once.
        self._event_window_usable = True
        self._level_config = level_config or LevelConfig()
        self._retry_policy = retry_policy or CooldownRetryPolicy()
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._max_concurrency = max_concurrency
        self._evaluator = StrategyEvaluator(assembly.detectors)
        # Derived once from the assembled arsenal (immutable per pipeline): the per-tick
        # kline window that auto-tracks the active weapons' bar requirements + O5 floor.
        # U9-b1 x U9-b2 seam: when the candle history store serves the windows, the engine asks for
        # the FULL policy requirement (time horizons + sample baselines + declared floors, margin
        # added) — the store's cold sync caps its own REST request (``SYNC_MAX_LIMIT``) and the
        # backfill lane fills the rest, so a short store window is recorded as ``insufficient_history``
        # by each consumer rather than silently narrowed here. Without a store (REST-only path) the
        # request must fit one response, so the page-capped map applies.
        if candle_history is not None:
            self._fetch_limits = MappingProxyType({
                timeframe: bars + CLOSED_BAR_FETCH_MARGIN
                for timeframe, bars in _derive_policy_window_bars(assembly).items()
            })
        else:
            self._fetch_limits = _derive_fetch_limits(assembly)
        self._trend_ema_periods = _derive_trend_ema_periods(assembly)

    def _refresh_event_window(self) -> Optional[EventWindowFact]:
        """Publish + read the tick's EVENT_WINDOW fact (one reading for every symbol of this frame).

        Publishing here rather than in a worker loop is what makes the axis credential-free AND
        frame-coherent: building a publication is pure (no I/O), and the read that follows grades the
        publication this tick just minted, so every symbol of this tick — and the durable observation
        row it produces — carries one revision.

        ONE STORY ON FAULTS: the publisher RECORDS its own failure as a publication
        (``failure_reason``), so the frame's evidence and the entry lane's sizing grade the identical
        ERROR instead of each inventing a status. This method only returns None when the fault is
        upstream of the axis itself (no holder wired, or the clock read failed) — observation must
        never be able to abort a scan tick.
        """
        try:
            now = self._clock()[0]
        except Exception:  # noqa: BLE001 — an observation axis never aborts a scan tick
            logger.debug("event window refresh could not read the clock", exc_info=True)
            return None
        if self._event_window_publisher is not None:
            # ``publish`` is itself fail-soft (it publishes the fault); this guard only covers a
            # broken sink so a holder fault cannot kill the tick.
            try:
                self._event_window_publisher.publish(now)
            except Exception:  # noqa: BLE001
                logger.warning("event window publication sink failed", exc_info=True)
        if self._market_context_holder is None:
            return None
        try:
            fact = self._market_context_holder.latest_event_window(now)
        except Exception:  # noqa: BLE001 — grading is total, but a broken holder must not abort
            logger.warning("event window read failed", exc_info=True)
            return None
        # Transition alert: an axis that WAS usable going unusable is the interesting event (a dead
        # producer, a clock skew, an exhausted schedule). Logging the transition rather than the state
        # keeps a persistent condition from flooding the scan log while still surfacing the moment it
        # happened. Pure telemetry — nothing downstream reads this latch.
        if self._event_window_usable and not fact.usable:
            logger.warning(
                "event window axis degraded: %s (%s) — scheduled-hazard sizing now inert",
                fact.label,
                fact.fallback_reason,
            )
        elif fact.usable and not self._event_window_usable:
            logger.info("event window axis usable again: %s", fact.label)
        self._event_window_usable = fact.usable
        return fact

    def _refresh_gamma_pins(self) -> Mapping[str, GammaPinFact]:
        """This tick's sign-free options-pin fact per currency — one reading for every symbol.

        Total by construction: an unwired reader, a broken clock and a store fault all resolve to a
        REASONED abstain, never to an empty mapping, so a downstream consumer can distinguish
        "nobody looked" from "there is no pin" (§3-O② 조용한 폴백 금지). Never raises — an
        observation axis must not be able to abort a scan tick.
        """
        if self._gamma_pin_reader is None:
            return blind_facts(REASON_UNWIRED)
        try:
            now = self._clock()[0]
        except Exception:  # noqa: BLE001 — an observation axis never aborts a scan tick
            logger.debug("gamma pin refresh could not read the clock", exc_info=True)
            return blind_facts(REASON_CLOCK_FAILED)
        try:
            return self._gamma_pin_reader(now)
        except Exception:  # noqa: BLE001
            logger.warning("gamma pin read failed", exc_info=True)
            return blind_facts(REASON_READ_FAILED)

    def _refresh_macro_alignment(self) -> MacroAlignmentFact:
        """Project one numeric macro frame for this tick; total and reasoned on every failure."""
        if self._market_context_holder is None:
            return macro_abstain(MACRO_REASON_COLLECTOR_UNWIRED)
        try:
            now = self._clock()[0]
        except Exception:  # noqa: BLE001 — an observation axis never aborts a scan tick
            logger.debug("macro alignment refresh could not read the clock", exc_info=True)
            return macro_abstain(MACRO_REASON_CLOCK_UNREADABLE)
        try:
            context = self._market_context_holder.latest_within(
                now, MACRO_ALIGNMENT_MAX_AGE_SECONDS
            )
            if context is None:
                return macro_abstain(MACRO_REASON_CONTEXT_UNAVAILABLE)
            return from_market_context(context)
        except Exception:  # noqa: BLE001 — a broken context/read cannot abort the scan tick
            logger.warning("macro alignment read failed", exc_info=True)
            return macro_abstain(MACRO_REASON_READ_FAILED)

    def _refresh_macro_relations(self) -> Mapping[str, MacroRelationFact]:
        """Read one causal relation fact per symbol before this tick starts capture.

        All symbols share the exact same ``as_of``.  The method runs in the executor because both
        source planes are SQLite; completing it before ``scan_one`` is scheduled guarantees that a
        mark written by this scan tick cannot enter its own relation measurement.
        """
        try:
            as_of = self._clock()[0]
        except Exception:  # noqa: BLE001 — capture will retain its own clock failure semantics
            logger.warning("macro relation refresh could not read the clock", exc_info=True)
            return MappingProxyType({})
        facts = {}
        for symbol in self._config.symbols:
            if self._macro_relation_reader is None:
                facts[symbol] = macro_relation_abstain(
                    symbol, as_of, MACRO_RELATION_STORE_UNWIRED
                )
                continue
            try:
                fact = self._macro_relation_reader(symbol, as_of)
                if not isinstance(fact, MacroRelationFact):
                    raise TypeError("macro relation reader returned a non-fact")
                if fact.symbol != symbol or fact.as_of != as_of:
                    raise ValueError("macro relation reader changed the symbol/as_of contract")
                facts[symbol] = fact
            except Exception:  # noqa: BLE001 — observation failure cannot abort a scan tick
                logger.warning("macro relation read failed for %s", symbol, exc_info=True)
                facts[symbol] = macro_relation_abstain(
                    symbol, as_of, MACRO_RELATION_READ_FAILED
                )
        return MappingProxyType(facts)

    async def run_scan(self, tick: TickContext) -> ScanReport:
        capture_expectations = self._open_capture_expectations(tick)
        semaphore = asyncio.Semaphore(self._max_concurrency)
        # V-1 SHARED TICK COORDINATE. Every other clock in this lane is per-symbol: capture reads
        # ``self._clock()`` again inside ``build_symbol_frame`` for each symbol, so a 6-symbol tick
        # at concurrency 2 stamps ``captured_at`` values seconds-to-tens-of-seconds apart. That is
        # correct for point-in-time accounting and USELESS for any cross-symbol statement — "ETH is
        # stronger than BTC" is only meaningful if both readings belong to the same instant. This one
        # reading is that instant: it is recorded on every observation row of the tick and stamped on
        # the view assembled from them. It is NOT substituted for any per-symbol clock (the frames
        # keep their own capture/watermark coordinates untouched).
        try:
            tick_as_of: Optional[datetime] = self._clock()[0]
        except Exception:  # noqa: BLE001 — a coordinate read must never abort a scan tick
            logger.warning("scan tick clock unreadable — tick coordinate unrecorded", exc_info=True)
            tick_as_of = None
        if tick_as_of is not None:
            await asyncio.get_running_loop().run_in_executor(None, self._advance_evidence_expiry, tick_as_of)
        # The view the 04 gate is selecting on WHILE this tick captures (normally the previous
        # tick's, since this tick's can only exist once every frame does). Read once so every symbol
        # of the tick records the same revision.
        market_view_in_effect = self._latest_market_view()
        event_window = self._refresh_event_window()
        # Graded at TICK START, like the event-window axis: the store read is ceilinged by
        # ``observed_at <= now``, so grading before capture is strictly conservative (it can only
        # withhold a row, never surface one the frame could not have known).
        gamma_pins = self._refresh_gamma_pins()
        macro_alignment = self._refresh_macro_alignment()
        macro_relations = await asyncio.get_running_loop().run_in_executor(
            None, self._refresh_macro_relations
        )

        async def scan_one(
            symbol: str,
        ) -> Tuple[str, Optional[_SymbolScanResult]]:
            async with semaphore:
                # Deadline honored per symbol at its turn (once the semaphore admits it):
                # if the per-tick budget is already spent, skip this and every later symbol
                # rather than overrun into the next tick. Symbols already in flight finish.
                if self._monotonic() >= tick.deadline_monotonic:
                    return symbol, None
                return symbol, await self._scan_symbol(
                    symbol,
                    deadline_monotonic=tick.deadline_monotonic,
                    event_window=event_window,
                    gamma_pin=self._symbol_gamma_pin(symbol, gamma_pins),
                    macro_alignment=macro_alignment,
                    macro_relation=macro_relations.get(symbol),
                    tick_as_of=tick_as_of,
                    market_view=market_view_in_effect,
                )

        # V-1 ANCHOR-FIRST ORDER. The anchor is scanned ALONE and awaited before any peer starts,
        # so BTC's frame is the OLDEST-BOUNDED, not one of six racing under a semaphore that could
        # leave it last. Everything the view says about a peer is stated RELATIVE to the anchor, so
        # an anchor captured after its peers would have the benchmark reading the market later than
        # the things it benchmarks — a small but systematic bias in one direction. Peers keep the
        # existing bounded concurrency; the per-tick GET total is unchanged (only the ordering is).
        ordered_symbols = self._tick_symbol_order()
        results: list = []
        if ordered_symbols:
            results.append(await scan_one(ordered_symbols[0]))
            if len(ordered_symbols) > 1:
                results.extend(
                    await asyncio.gather(
                        *(scan_one(symbol) for symbol in ordered_symbols[1:])
                    )
                )
        market_view_inputs: dict = {}
        outcomes = []
        deadline_skipped = []
        disqualifiers: Counter = Counter()
        materialization_codes: Counter = Counter()
        frames: list = []
        for symbol, result in results:
            if result is None:
                deadline_skipped.append(symbol)
                self._fail_capture_expectation(
                    capture_expectations.get(symbol), "deadline_skip"
                )
                continue
            outcomes.append(result.outcome)
            disqualifiers.update(result.disqualifiers)
            materialization_codes.update(result.materialization_codes)
            frames.append((symbol, result.dispositions))
            if result.market_view_input is not None:
                market_view_inputs[result.market_view_input.symbol] = (
                    result.market_view_input
                )
            if not result.dispositions:
                self._fail_capture_expectation(
                    capture_expectations.get(symbol), "frame_unavailable"
                )
        # Durable denominator write: OUTSIDE the per-symbol deadline gate (a store lock must not cost
        # a symbol its turn) and in the executor (blocking sqlite must not stall the event loop).
        # Deliberately not deadline-gated itself: skipping the write to save milliseconds would
        # manufacture exactly the missing-not-at-random hole this plane exists to remove.
        if self._scan_disposition_store is not None and frames:
            written = await asyncio.get_running_loop().run_in_executor(
                None,
                self._write_dispositions,
                tuple(frames),
                capture_expectations,
            )
            outcomes = [self._with_capture_counts(outcome, written) for outcome in outcomes]
        self._publish_market_view(tick_as_of, market_view_inputs)
        report = ScanReport(
            tick_id=tick.tick_id,
            outcomes=tuple(outcomes),
            top_disqualifiers=tuple(disqualifiers.most_common(_TOP_DISQUALIFIERS)),
            deadline_skipped=tuple(deadline_skipped),
        )
        self._log_scan_summary(report, materialization_codes)
        # Non-critical retention lane, LAST and in the executor: the tick's product already
        # exists, so a slow removal pass can only delay this coroutine's return, never a frame.
        # Budgeted (a row ceiling per pass) and rate-limited inside the store.
        await asyncio.get_running_loop().run_in_executor(None, self._source_store_maintenance)
        return report

    def _source_store_maintenance(self) -> None:
        """The source-evidence store's non-critical tail: finish lost seals, then age out bytes.

        Re-seal FIRST. A revision whose visibility transaction was lost is committed but invisible
        to every reader, and the retention pass selects on visibility — so an unsealed revision is
        also invisible to retention, and sweeping it first is what keeps the two consistent.
        """
        self._reseal_source_revisions()
        self._prune_source_raw_payloads()

    def _reseal_source_revisions(self) -> None:
        """Finish the seal of any revision whose visibility write was lost (fail-soft).

        HF11b (d). Without this, a seal lost to contention is PERMANENT: the estimate lane derives
        ``revision_id`` and ``receipt_id`` from the same ``estimate_digest``, so the next tick
        writes a different row and nothing ever re-delivers the orphan. Sealing late cannot move
        an availability instant earlier — the store stamps the clock at seal time and still
        refuses any stamp preceding the revision's own bound or the newest published instant.
        """
        store = self._source_availability_store
        if store is None:
            return
        try:
            sealed, examined = store.reseal_unsealed()
        except Exception:  # noqa: BLE001 — a maintenance pass never aborts a scan tick
            logger.warning("source revision re-seal pass failed", exc_info=True)
            return
        if sealed:
            logger.info(
                "source re-seal: sealed=%d of %d revisions left invisible by a lost seal",
                sealed, examined,
            )

    def _prune_source_raw_payloads(self) -> None:
        """Remove raw REST payloads past their retention window (fail-soft, off the critical path).

        The evidence that makes a reading point-in-time — the revision, its receipt, its coverage
        and the visibility seal — is NEVER touched. Only ``source_raw.raw_payload`` is emptied, and
        every removal writes a durable receipt naming what/when/why (see
        ``SourceAvailabilityStore.prune_raw_payloads``). 실측 근거: the raw text was ~46% of a
        1.65 GB store after two days and nothing bounded it.
        """
        store = self._source_availability_store
        if store is None:
            return
        try:
            result = store.maybe_prune_raw(
                now_monotonic=self._monotonic(),
                min_interval_seconds=self._source_raw_prune_min_interval_sec,
                retention_days=self._source_raw_retention_days,
                limit=self._source_raw_prune_budget,
            )
        except Exception:  # noqa: BLE001 — a retention pass never aborts a scan tick
            logger.warning("source raw retention pass failed", exc_info=True)
            return
        if result is None or result.removed == 0:
            return
        logger.info(
            "source raw retention: removed=%d bytes=%d cutoff=%s budget_exhausted=%s "
            "(revisions/receipts/visibility untouched)",
            result.removed, result.bytes_removed, result.cutoff.isoformat(),
            result.budget_exhausted,
        )

    def _tick_symbol_order(self) -> Tuple[str, ...]:
        """This tick's capture order: the market-view anchor first, then config order.

        Pure and total. When the anchor is not in the configured universe the order is the
        configured one unchanged — the view then reports ``anchor_frame_missing`` and applies no
        selection, rather than the scan lane inventing a substitute benchmark.
        """
        symbols = tuple(self._config.symbols)
        if ANCHOR_SYMBOL not in symbols:
            return symbols
        return (ANCHOR_SYMBOL,) + tuple(
            symbol for symbol in symbols if symbol != ANCHOR_SYMBOL
        )

    def _latest_market_view(self) -> Optional[MarketView]:
        """The currently published cross-symbol view, or None (never raises)."""
        if self._market_view_holder is None:
            return None
        try:
            return self._market_view_holder.latest()
        except Exception:  # noqa: BLE001 — an observation read never aborts a scan tick
            logger.warning("market view read failed", exc_info=True)
            return None

    def _publish_market_view(
        self,
        tick_as_of: Optional[datetime],
        inputs: Mapping[str, MarketViewInput],
    ) -> None:
        """Assemble and publish this tick's cross-symbol view (fail-soft, end of tick).

        Runs AFTER every symbol has been judged — the view is a statement about the whole book, so
        it cannot exist earlier. It is deliberately published even when its readings are unusable
        (``inputs_active=False`` plus its reasons): the consumer must be able to tell "the readings
        said nothing" from "the readings were never taken", and a silently absent view collapses the
        two (§3-O②). A missing tick coordinate is the one case that skips publication, because a
        view with no instant cannot be aged by its reader.
        """
        holder = self._market_view_holder
        if holder is None:
            return
        if tick_as_of is None:
            logger.warning("market view skipped — the tick coordinate was unreadable")
            return
        try:
            view = build_market_view(
                inputs, tick_as_of=tick_as_of, revision=holder.next_revision()
            )
            holder.publish(view)
            logger.info(
                "market view[%d]: bias=%s active=%s ranks=%s reasons=%s",
                view.revision,
                view.btc_bias,
                view.inputs_active,
                dict(sorted(view.rs_rank.items(), key=lambda item: item[1])),
                list(view.reasons),
            )
        except Exception:  # noqa: BLE001 — an observation lane never aborts a scan tick
            logger.warning("market view assembly failed", exc_info=True)

    @staticmethod
    def _symbol_gamma_pin(
        symbol: str, facts: Mapping[str, GammaPinFact]
    ) -> Optional[GammaPinFact]:
        """This symbol's pin fact, or ``None`` when its underlying has no listed option chain.

        ``None`` is a STRUCTURAL statement (no options market for this perp), not a reading — that
        is why an unwired/failed feed produces an abstaining FACT instead of falling through here.
        """
        currency = currency_for_symbol(symbol)
        if currency is None:
            return None
        return facts.get(currency)

    def _log_scan_summary(self, report: ScanReport, codes: Counter) -> None:
        """One compressed INFO line per scan tick — the funnel and WHY it narrowed.

        Pure observation: it reads the finished report and mutates nothing, so it cannot change a
        single scan decision (locked by test). It exists because the funnel was previously opaque
        from outside the process — "why are there 0 scenarios?" had to be answered by SQLite
        forensics on the durable stores, since a DEFER/REJECT code never left the materializer.
        Codes are bounded to the top ``_TOP_DISQUALIFIERS`` so a pathological tick cannot flood the
        log, and only aggregate counts + code names are emitted (no prices, no credentials, no
        payloads). Any failure is swallowed — telemetry must never abort a scan tick.
        """
        try:
            per_symbol_health = " ".join(
                f"{outcome.symbol}={outcome.data_health or outcome.error or 'unknown'}"
                for outcome in report.outcomes
            )
            # Observation-plane write contention, as a DELTA since the previous summary: a lost
            # row is a symbol frame that exists nowhere else (2026-09-13: 6 lost in 25 min under
            # load), so it is named on the same line the funnel is named on rather than buried in
            # a WARNING nobody greps for. Retries that SUCCEEDED are reported too — they are the
            # early warning that the budget is being spent.
            retries, lost = self._observation_write_contention_delta()
            source_retries, source_lost_queue, source_lost_db = self._source_write_contention_delta()
            logger.info(
                "scan[%s]: symbols=%d health=[%s] opinions(cand=%d abstain=%d) "
                "materialized=%d deferred=%d rejected=%d stored=%d | "
                "materialization=%s | abstain=%s | failed_symbols=%d deadline_skipped=%s "
                "weapon_errors=%d | denominator(expected=%d written=%d failed=%d) | "
                "observation_writes(retried=%d rows_lost=%d) | "
                "source_writes(retried=%d lost_queue=%d lost_db=%d)",
                report.tick_id,
                report.symbols_scanned,
                per_symbol_health,
                report.total_candidates,
                report.total_abstained,
                report.total_materialized,
                report.total_deferred,
                report.total_rejected,
                report.total_stored,
                codes.most_common(_TOP_DISQUALIFIERS),
                list(report.top_disqualifiers),
                report.failed_symbols,
                list(report.deadline_skipped),
                len(report.weapon_errors),
                report.total_disposition_expected,
                report.total_disposition_written,
                report.total_disposition_failed,
                retries,
                lost,
                source_retries,
                source_lost_queue,
                source_lost_db,
            )
        except Exception:  # telemetry must never abort a scan tick
            logger.debug("scan summary logging failed", exc_info=True)

    def _observation_write_contention_delta(self) -> Tuple[int, int]:
        """``(retries, rows_lost)`` since the previous scan summary (0,0 without the store)."""
        store = self._observation_snapshot_store
        if store is None:
            return 0, 0
        retries, lost = store.write_contention()
        previous_retries, previous_lost = self._observation_write_contention
        self._observation_write_contention = (retries, lost)
        return retries - previous_retries, lost - previous_lost

    def _source_write_contention_delta(self) -> Tuple[int, int, int]:
        """``(retries, lost_queue, lost_db)`` on the source-evidence store since the last summary.

        The two loss counts are kept apart on purpose (HF11b (e)): ``lost_queue`` means OUR OWN
        writers were still busy when the budget ran out — a self-inflicted queue, fixed by shorter
        transactions or a larger budget — while ``lost_db`` means another PROCESS held the file,
        which is a different investigation entirely. One combined number made the first look like
        the second. ``retries`` counts only retries that then SUCCEEDED, so it reads as the
        near-miss warning it is rather than double-counting a loss.

        Called directly, with no ``getattr`` fallback: a store that cannot report its contention
        must fail loudly here, not report a reassuring zero (``(0, 0, 0)`` only without a store).
        """
        store = self._source_availability_store
        if store is None:
            return 0, 0, 0
        retries, lost_queue, lost_db = store.write_contention()
        previous = self._source_write_contention
        self._source_write_contention = (retries, lost_queue, lost_db)
        return retries - previous[0], lost_queue - previous[1], lost_db - previous[2]

    async def _scan_symbol(
        self,
        symbol: str,
        *,
        deadline_monotonic: float,
        event_window: Optional[EventWindowFact] = None,
        gamma_pin: Optional[GammaPinFact] = None,
        macro_alignment: Optional[MacroAlignmentFact] = None,
        macro_relation: Optional[MacroRelationFact] = None,
        tick_as_of: Optional[datetime] = None,
        market_view: Optional[MarketView] = None,
    ) -> _SymbolScanResult:
        loop = asyncio.get_running_loop()
        attempt = 1
        while True:
            try:
                return await loop.run_in_executor(
                    None,
                    self._scan_symbol_sync,
                    symbol,
                    event_window,
                    gamma_pin,
                    macro_alignment,
                    macro_relation,
                    tick_as_of,
                    market_view,
                )
            except _FrameFailed as failed:
                # A captured frame that died downstream: same error outcome the bare exception
                # produced (byte-identical string), but the frame's denominator still ships.
                return _SymbolScanResult(
                    self._error_outcome(
                        symbol, f"{type(failed.cause).__name__}: {failed.cause}"
                    ),
                    (),
                    Counter(),
                    failed.dispositions,
                    failed.market_view_input,
                )
            except CooldownRequired as cooldown:
                plan = self._retry_policy.plan(cooldown, attempt=attempt)
                if not plan.should_retry:
                    return _SymbolScanResult(
                        self._error_outcome(
                            symbol, f"cooldown_exhausted:http_{cooldown.status_code}"
                        ),
                        (),
                        Counter(),
                    )
                await self._sleep(plan.wait_seconds)
                attempt += 1
            except TransportNetworkError as exc:
                # CONNECTION failure (no HTTP status — a wire 순단), NOT a cooldown. Retry with a
                # short backoff to absorb a sub-second blip (fapi connection reset) so it does not
                # null this symbol's mark for a whole cadence. STRICTLY budget-bound: isolate the
                # symbol the moment attempts are exhausted OR the next sleep would cross the scan
                # tick deadline — a HARD outage (10s connect timeouts) must never let the retry loop
                # itself overrun the tick budget (the kill-side Fix① is the backstop for a sustained
                # outage; the next 30s cadence retries this symbol fresh either way).
                wait = min(
                    _NETWORK_RETRY_CAP_SECONDS,
                    _NETWORK_RETRY_BASE_SECONDS * 2.0 ** (attempt - 1),
                )
                if (
                    attempt >= _NETWORK_RETRY_MAX_ATTEMPTS
                    or self._monotonic() + wait >= deadline_monotonic
                ):
                    return _SymbolScanResult(
                        self._error_outcome(symbol, f"network_exhausted: {exc.reason}"),
                        (),
                        Counter(),
                    )
                await self._sleep(wait)
                attempt += 1
            except Exception as exc:  # per-symbol isolation — never abort the tick
                return _SymbolScanResult(
                    self._error_outcome(symbol, f"{type(exc).__name__}: {exc}"),
                    (),
                    Counter(),
                )

    def _advance_evidence_expiry(self, decision_at: datetime) -> None:
        """Persist time-caused state changes even if every subsequent GET fails."""
        if self._observation_snapshot_store is None:
            return
        for symbol in self._tick_symbol_order():
            try:
                previous = self._observation_snapshot_store.latest_market_evidence(symbol, as_of=decision_at)
                if previous is None:
                    continue
                state = expire_market_evidence_state(previous, decision_at=decision_at)
                if state.digest != previous.digest:
                    self._observation_snapshot_store.record_market_evidence(state)
                if self._scenario_store is None:
                    continue
                hypotheses = self._scenario_store.read_hypotheses(symbol, as_of=decision_at)
                fresh_refs = set(state.evidence_refs + state.counter_evidence_refs)
                revised = []
                for item in hypotheses:
                    if item.state in {"expired", "invalid", "completed"}:
                        revised.append(item)
                    elif decision_at >= item.expires_at:
                        revised.append(replace(item, state="expired", weight=None, transition_reason="scenario_expired"))
                    elif state.trend_strength is None or not fresh_refs.intersection(item.evidence_refs):
                        revised.append(replace(item, state="watching", weight=None, source_state_digest=state.digest,
                                               transition_reason="support_unavailable"))
                    else:
                        revised.append(item)
                # U6: ``state`` is not the closure. This sweep is the only lane that advances TTL
                # when every capture fails, so it must land the WHOLE terminal contract, not half
                # of it — the same reducer the per-symbol lane reaches via
                # ``update_hypothesis_weights`` -> ``_close_terminal``: terminal ``status``, a
                # stamped ``closed_at``, and a display share recomputed over what is still alive.
                # Before this, an expired hypothesis stayed ``status='active'`` with
                # ``closed_at=None`` and kept its share, so the Desk showed a dead episode as the
                # live top. It only CLOSES and restates the share — promotion needs new evidence,
                # which this lane does not have (churn stays owned by the updater).
                revised = reduce_terminal_hypotheses(tuple(revised), now=decision_at)
                self._scenario_store.record_hypotheses(symbol, revised, as_of=decision_at, previous=hypotheses)
            except Exception:
                logger.warning("evidence expiry advancement failed for %s", symbol, exc_info=True)

    def _scan_symbol_sync(
        self,
        symbol: str,
        event_window: Optional[EventWindowFact] = None,
        gamma_pin: Optional[GammaPinFact] = None,
        macro_alignment: Optional[MacroAlignmentFact] = None,
        macro_relation: Optional[MacroRelationFact] = None,
        tick_as_of: Optional[datetime] = None,
        market_view: Optional[MarketView] = None,
    ) -> _SymbolScanResult:
        snapshot = build_symbol_frame(
            self._source,
            symbol,
            clock=self._clock,
            fetch_limits=self._fetch_limits,
            conditions_dials=self._config.numeric_tuning,
            event_window=event_window,
            force_order_reader=(
                None
                if self._force_order_collector is None
                else self._force_order_collector.read
            ),
            trend_ema_periods=self._trend_ema_periods,
            mark_max_age_seconds=self._mark_max_age_seconds,
            kinetics_history_reader=self._kinetics_history,
            candle_history=self._candle_history,
        )
        if self._source_catalog is not None:
            snapshot = replace(snapshot, source_availability=self._source_catalog.availability_for(
                symbol, decision_at=snapshot.captured_at,
            ))
        previous_evidence = None
        if self._observation_snapshot_store is not None:
            try:
                previous_evidence = self._observation_snapshot_store.latest_market_evidence(
                    symbol, as_of=snapshot.captured_at,
                )
            except Exception:
                logger.warning("market evidence history unavailable for %s", symbol, exc_info=True)
        evidence = build_market_evidence_state(
            snapshot, previous_evidence, decision_at=snapshot.captured_at,
        )
        snapshot = replace(snapshot, market_evidence=evidence)
        if self._observation_snapshot_store is not None:
            try:
                self._observation_snapshot_store.record_market_evidence(evidence)
            except Exception:
                logger.warning("market evidence capture failed for %s", symbol, exc_info=True)
        # Publish the coherent capture before downstream weapon evaluation: the snapshot is
        # the successful product of symbol capture, and a later weapon-loop failure is
        # per-weapon isolated (it never invalidates the mark this snapshot carries).
        if self._snapshot_registry is not None:
            self._snapshot_registry.publish(snapshot)
        if self._flow_observation_store is not None:
            self._record_flow_observation(snapshot)
            self._record_liquidation_prints(snapshot.symbol)
            # Strictly AFTER the prints drain, so this tick's surface and the realized prints it
            # will later be graded against were committed from the same coherent frame.
            self._record_liquidation_estimate(snapshot)
        # V-2 extract, taken the moment a coherent frame exists and BEFORE any downstream lane can
        # fail: the cross-symbol reading belongs to the CAPTURE, not to whether the weapons managed
        # to judge it. Fail-soft — a broken extract costs this symbol its place in the view, never
        # the tick.
        market_view_input: Optional[MarketViewInput] = None
        try:
            market_view_input = build_market_view_input(snapshot)
        except Exception:  # noqa: BLE001 — an observation extract never aborts a scan tick
            logger.warning(
                "market view extract failed for %s", snapshot.symbol, exc_info=True
            )
        evaluated_at = snapshot.captured_at
        # From here on a COHERENT FRAME EXISTS, so its denominator is owed even if the rest of the
        # lane dies: any downstream failure is re-raised as ``_FrameFailed`` carrying one ERROR cell
        # per strategy x side, and the caller turns it into the identical error outcome.
        try:
            judged = self._judge_frame(
                symbol,
                snapshot,
                evaluated_at,
                gamma_pin,
                macro_alignment,
                macro_relation,
                tick_as_of=tick_as_of,
                market_view=market_view,
            )
            return replace(judged, market_view_input=market_view_input)
        except (CooldownRequired, TransportNetworkError):
            raise  # transport verdicts keep their own retry semantics untouched
        except _FrameFailed:
            raise
        except Exception as exc:
            raise _FrameFailed(
                exc, self._frame_error_records(snapshot, exc), market_view_input
            ) from exc

    def _judge_frame(
        self,
        symbol: str,
        snapshot: SymbolSnapshot,
        evaluated_at: datetime,
        gamma_pin: Optional[GammaPinFact] = None,
        macro_alignment: Optional[MacroAlignmentFact] = None,
        macro_relation: Optional[MacroRelationFact] = None,
        *,
        tick_as_of: Optional[datetime] = None,
        market_view: Optional[MarketView] = None,
    ) -> _SymbolScanResult:
        """Levels + weapon loop + this frame's denominator records (no durable disposition write)."""
        try:
            level_book = build_level_book(snapshot, self._level_config)
        except Exception as exc:
            if self._observation_snapshot_store is not None:
                self._record_observation_snapshot(
                    snapshot,
                    None,
                    level_error=exc,
                    tick_as_of=tick_as_of,
                    market_view=market_view,
                )
            raise
        if self._observation_snapshot_store is not None:
            self._record_observation_snapshot(
                snapshot,
                level_book,
                tick_as_of=tick_as_of,
                market_view=market_view,
            )

        candidates = abstained = materialized = deferred = rejected = stored = 0
        disqualifiers: list = []
        weapon_errors: list = []
        # Per-symbol tally of every MaterializationResult.code seen this tick, keyed
        # ``<action>:<code>`` so the scan summary line separates a DEFER (retryable — the setup may
        # still materialize on a later frame) from a REJECT (structurally impossible for this
        # opinion). Observation only; nothing downstream reads it.
        material_codes: Counter = Counter()
        # P2-D0 denominator accumulation: the raw per-cell facts of this frame. Appending to a list
        # cannot raise, so the capture is invisible to the weapon-isolation contract below.
        cell_outcomes: list = []
        for spec in self._assembly.strategy_registry.active_specs:
            # Per-weapon isolation (fail-closed): one weapon's evaluate/materialize
            # exception must not abort the whole symbol — record it and abstain that
            # weapon only, so every other weapon still produces its opinion.
            failure: Optional[BaseException] = None
            unopined = list(SCAN_SIDES)
            try:
                context = DetectionContext(
                    snapshot=snapshot,
                    level_book=level_book,
                    strategy=spec,
                    evaluated_at=evaluated_at,
                    gamma_pin=gamma_pin,
                    macro_alignment=macro_alignment,
                    macro_relation=macro_relation,
                )
                opinions = self._evaluator.evaluate(context, situation_hint=spec.family)
                for opinion in opinions:
                    if opinion.disposition is not OpinionDisposition.CANDIDATE:
                        abstained += 1
                        disqualifiers.extend(opinion.disqualifiers)
                        cell_outcomes.append(
                            _WeaponOutcome(spec=spec, side=opinion.side, opinion=opinion)
                        )
                        # Marked covered ONLY after the cell is appended: clearing it earlier let a
                        # materializer exception leave the side neither recorded nor completed (codex
                        # S1 — the LONG cell vanished while SHORT was reported as the error).
                        if opinion.side in unopined:
                            unopined.remove(opinion.side)
                        continue
                    candidates += 1
                    result = materialize_scenario(
                        opinion,
                        level_book,
                        snapshot,
                        self._assembly.blueprint_registry,
                        target_policy=self._target_policy,
                        structure_policy=self._structure_policy,
                        ladder_policy=self._ladder_policy,
                        # R-1: a PASSIVE_OBSERVE weapon's opinion is recorded but never becomes a
                        # scenario (``REJECT:passive_observe``). This keyword is the only thing that
                        # keeps the demotion from being fail-open — do not drop it.
                        strategy_state=spec.state,
                    )
                    material_codes[f"{result.action.value}:{result.code}"] += 1
                    cell_outcomes.append(
                        _WeaponOutcome(
                            spec=spec,
                            side=opinion.side,
                            opinion=opinion,
                            materialization=result,
                        )
                    )
                    if opinion.side in unopined:
                        unopined.remove(opinion.side)
                    if result.action is MaterializationAction.MATERIALIZED:
                        materialized += 1
                        # Persist the candidate on the durable scenario lane (I-3b, 04-6 dedup
                        # 2026-08-05). ``stored`` = 원장에 새 row 가 실린 경우만(INSERTED |
                        # SUPERSEDED — 교체도 새 row 삽입이다). REPLAY_NOOP(같은 기하 생존) /
                        # SKIPPED_PROGRESS(진행 보존)는 저장이 아니므로 세지 않는다.
                        if self._scenario_store is not None:
                            disposition = self._scenario_store.write_candidate(
                                result.candidate
                            )
                            if disposition in (WRITE_INSERTED, WRITE_SUPERSEDED):
                                stored += 1
                    elif result.action is MaterializationAction.DEFER:
                        deferred += 1
                    else:
                        rejected += 1
            except Exception as exc:
                failure = exc
                weapon_errors.append(
                    (spec.strategy_id, f"{type(exc).__name__}: {exc}")
                )
                # The isolation site is the ONLY place this failure is observable — the outcome
                # counters cannot represent it. Log it here so a silently-abstaining weapon is
                # diagnosable without attaching a debugger to the live process.
                logger.warning(
                    "weapon %s failed on %s (isolated — this weapon abstains this tick)",
                    spec.strategy_id,
                    symbol,
                    exc_info=True,
                )
            # Denominator completion (never a hole): a side the weapon produced no opinion for is
            # recorded as an ERROR cell — with the isolated exception when there was one, and
            # otherwise with ``opinion_not_produced`` (the evaluator returned fewer opinions than
            # sides). Either way the frame carries one disposition for EVERY cell.
            for side in unopined:
                cell_outcomes.append(_WeaponOutcome(spec=spec, side=side, error=failure))

        if snapshot.market_evidence is not None and self._scenario_store is not None:
            try:
                previous_hypotheses = self._scenario_store.read_hypotheses(symbol, as_of=evaluated_at)
                hypotheses = build_hypothesis_set(
                    snapshot.market_evidence,
                    tuple(item.opinion for item in cell_outcomes
                          if item.opinion is not None and item.spec.state.may_materialize),
                    previous=previous_hypotheses, decision_at=evaluated_at,
                )
                # U6: membership/TTL/episode identity are decided above; BELIEF is updated here.
                # The durable set is ADVANCED (bounded log-score, deduped evidence lineage,
                # elapsed-time decay, dwell/margin hysteresis) instead of rebuilt from this tick,
                # so re-polling the same closed bar every 45 s cannot re-confirm anything. These
                # numbers are observation only — they are not an order gate and not probabilities.
                hypotheses = update_hypothesis_weights(
                    hypotheses,
                    snapshot.market_evidence,
                    now=evaluated_at,
                    closed_bar_event_ids=snapshot_closed_bar_event_ids(snapshot),
                )
                self._scenario_store.record_hypotheses(
                    symbol, hypotheses, as_of=evaluated_at, previous=previous_hypotheses,
                )
            except Exception:
                logger.warning("scenario hypothesis capture failed for %s", symbol, exc_info=True)

        dispositions = (
            ()
            if self._scan_disposition_store is None
            else self._disposition_records(snapshot, tuple(cell_outcomes))
        )

        outcome = SymbolScanOutcome(
            symbol=symbol,
            frame_id=snapshot.frame_id,
            # The DIAGNOSIS, not just the verdict: an unusable symbol names the offending
            # field and why (future_skew / age / absent / non-finite) so the scan log line
            # alone identifies a clock problem vs a dead feed. Healthy renders as plain
            # "healthy", so the common case is unchanged.
            data_health=describe_data_health(
                snapshot.data_health, snapshot.fields, now=snapshot.coherent_watermark
            ),
            candidate_opinions=candidates,
            abstained_opinions=abstained,
            materialized=materialized,
            deferred=deferred,
            rejected=rejected,
            stored=stored,
            error=None,
            weapon_errors=tuple(weapon_errors),
        )
        return _SymbolScanResult(
            outcome, tuple(disqualifiers), material_codes, dispositions
        )

    def _disposition_records(
        self,
        snapshot: SymbolSnapshot,
        outcomes: Tuple[_WeaponOutcome, ...],
    ) -> Tuple[ScanDispositionRecord, ...]:
        """Build this frame's ``strategy x side`` denominator records (pure, per-cell fail-soft).

        Each cell's disposition and reasons are the decision lane's own values — the opinion's
        ``disqualifiers``, the materializer's ``code``, or the isolated exception's type
        (:func:`classify_reasons` only sorts them into the five-way axis and the full list is stored
        beside it).

        Construction is guarded PER CELL: one malformed cell must cost one cell, not the frame's
        other 35 (quant S1). A dropped cell is not hidden either — the store compares what arrived
        against the producer's ``expected`` count, so the shortfall surfaces as ``missing``.
        """
        # One digest per frame, not per cell: ``RuntimeConfig.digest`` re-serializes + hashes on every
        # read, and a frame's cells are all bound to the same config by construction.
        config_digest = self._config.digest
        # ``available_at`` = when this disposition was actually KNOWN. Read AFTER the weapon loop, so
        # it is never stamped earlier than the work that produced it (quant S1: ``captured_at`` would
        # claim knowledge at capture time, which is early in the PIT-unsafe direction).
        known_at, _ = self._clock()
        if known_at < snapshot.captured_at:
            # A non-monotonic wall clock must not produce an impossible record; the capture instant is
            # the latest defensible lower bound and keeps the clock order valid.
            known_at = snapshot.captured_at
        records = []
        for outcome in outcomes:
            try:
                records.append(
                    self._disposition_record(
                        snapshot, known_at, outcome, config_digest
                    )
                )
            except Exception:  # one bad cell must not censor the frame's other cells
                logger.warning(
                    "scan-disposition record build failed for %s/%s/%s",
                    snapshot.symbol,
                    outcome.spec.strategy_id,
                    outcome.side.value,
                    exc_info=True,
                )
        return tuple(records)

    def _frame_error_records(
        self, snapshot: SymbolSnapshot, cause: BaseException
    ) -> Tuple[ScanDispositionRecord, ...]:
        """One ERROR cell per ``strategy x side`` for a frame that died after capture.

        The frame existed, so every cell it owed is recorded with the frame-level fault instead of
        the whole symbol silently leaving the denominator (codex S1).
        """
        outcomes = tuple(
            _WeaponOutcome(spec=spec, side=side, error=cause, frame_level=True)
            for spec in self._assembly.strategy_registry.active_specs
            for side in SCAN_SIDES
        )
        return self._disposition_records(snapshot, outcomes)

    def _write_dispositions(
        self,
        frames: Tuple[Tuple[str, Tuple[ScanDispositionRecord, ...]], ...],
        capture_expectations: Mapping[str, CaptureExpectation],
    ) -> Mapping[str, Optional[ScanDispositionWriteResult]]:
        """Persist every scanned frame's denominator (fail-soft per symbol, off the deadline path).

        Runs in the executor after all symbols finished, so a store lock can never cost a symbol its
        turn in the tick. A symbol whose write raised maps to ``None`` = nothing reached the plane,
        which the report then publishes as ``disposition_failed`` rather than swallowing.
        """
        store = self._scan_disposition_store
        results: dict = {}
        if store is None:
            return results
        for symbol, records in frames:
            if not records:
                results[symbol] = None
                continue
            try:
                expectation = capture_expectations.get(symbol)
                if expectation is None:
                    # Preserve the established store Protocol for direct/mocked assemblies that do
                    # not wire the manifest plane.
                    results[symbol] = store.record_frame(
                        records, expected=self._expected_cells_per_frame
                    )
                else:
                    results[symbol] = store.record_frame(
                        records,
                        expected=self._expected_cells_per_frame,
                        capture_expectation=expectation,
                    )
                if expectation is not None and self._capture_coordinator is not None:
                    receipt = store.capture_receipt(expectation.attempt_id)
                    if receipt is None:
                        raise RuntimeError("source transaction committed without capture receipt")
                    try:
                        self._capture_coordinator.reconcile(receipt)
                    except Exception:  # source receipt stays durable for restart reconciliation
                        logger.warning(
                            "scan capture reconciliation failed for %s", symbol, exc_info=True
                        )
            except Exception:  # never let an evidence append abort a scan tick
                results[symbol] = None
                expectation = capture_expectations.get(symbol)
                if expectation is not None and self._capture_coordinator is not None:
                    try:
                        receipt = store.capture_receipt(expectation.attempt_id)
                        if receipt is not None:
                            self._capture_coordinator.reconcile(receipt)
                        else:
                            self._capture_coordinator.fail(
                                expectation.attempt_id,
                                error_stage="source_write",
                                recorded_at=max(self._clock()[0], expectation.opened_at),
                            )
                    except Exception:
                        logger.warning(
                            "scan capture failure accounting failed for %s",
                            symbol,
                            exc_info=True,
                        )
                logger.warning(
                    "scan-disposition record failed for %s", symbol, exc_info=True
                )
        return results

    def _open_capture_expectations(
        self, tick: TickContext
    ) -> Mapping[str, CaptureExpectation]:
        coordinator = self._capture_coordinator
        store = self._scan_disposition_store
        if coordinator is None or store is None:
            return {}
        try:
            opened_at = self._clock()[0]
        except Exception:
            logger.warning("scan capture expectation clock failed", exc_info=True)
            return {}
        self._capture_worker_sequence += 1
        sequence = self._capture_worker_sequence
        settle_after = opened_at + timedelta(seconds=120)
        expectations = {}
        for symbol in self._config.symbols:
            expected_digest = hashlib.sha256(
                json.dumps(
                    {
                        "arsenal_digest": self._arsenal_digest,
                        "config_digest": self._config.digest,
                        "expected": self._expected_cells_per_frame,
                        "symbol": symbol,
                        "tick_id": tick.tick_id,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            try:
                expectations[symbol] = coordinator.begin(
                    tick_id=tick.tick_id,
                    plane=CapturePlane.SCAN_DISPOSITION,
                    source_store=store.capture_source_store,
                    scope_key=symbol,
                    expected=self._expected_cells_per_frame,
                    expected_digest=expected_digest,
                    opened_at=opened_at,
                    settle_after=settle_after,
                    worker_sequence=sequence,
                )
            except Exception:
                logger.warning(
                    "scan capture expectation failed for %s", symbol, exc_info=True
                )
        return expectations

    def _fail_capture_expectation(
        self, expectation: Optional[CaptureExpectation], error_stage: str
    ) -> None:
        if expectation is None or self._capture_coordinator is None:
            return
        try:
            recorded_at = max(self._clock()[0], expectation.opened_at)
            self._capture_coordinator.fail(
                expectation.attempt_id,
                error_stage=error_stage,
                recorded_at=recorded_at,
            )
        except Exception:
            logger.warning(
                "scan capture terminal accounting failed for %s",
                expectation.scope_key,
                exc_info=True,
            )

    def _with_capture_counts(
        self,
        outcome: SymbolScanOutcome,
        written: Mapping[str, Optional[ScanDispositionWriteResult]],
    ) -> SymbolScanOutcome:
        """Publish the denominator's completeness counts on the symbol's outcome (MNAR instrument).

        ``expected`` is the producer's cell count, ``written`` the cells that produced a new durable
        observation, ``failed`` the cells the plane never accepted (build failures, conflicts, or a
        whole-frame write fault). A replay contributes to none of the three — it is neither a new
        observation nor a loss — so ``expected - written - failed`` is the replayed remainder.
        """
        if outcome.symbol not in written:
            return outcome
        result = written[outcome.symbol]
        expected = self._expected_cells_per_frame
        if result is None:
            failed = expected
            wrote = 0
        else:
            expected = result.expected
            wrote = result.written
            failed = result.missing + result.conflict
        if failed:
            logger.warning(
                "scan-disposition capture incomplete for %s: expected=%d written=%d failed=%d",
                outcome.symbol,
                expected,
                wrote,
                failed,
            )
        return replace(
            outcome,
            disposition_expected=expected,
            disposition_written=wrote,
            disposition_failed=failed,
        )

    def _second_entry(self, snapshot, outcome, candidate) -> bool:
        """B7: a same-direction CANDIDATE within 10 thesis-TF bars of a stopped-out LOSS close.

        Al Brooks' second entry (aibrain traders_classic): the first attempt's stop-run traps the
        early entrants; the second same-direction attempt within a short window measures better.
        The lookback is 10 bars of the CANDIDATE's own thesis timeframe (스펙 "10봉 이내" literal);
        the failure signal is the durable ``protective_stop`` + ``net_r < 0`` close lineage.
        Fail-soft observation: a reader fault tags nothing and never disturbs the scan.
        """
        reader = self._stop_loss_close_reader
        if reader is None:
            return False
        spec = getattr(candidate, "charter_spec", None)
        timeframe = getattr(spec, "thesis_timeframe", None)
        if not timeframe:
            # 안전 F6 (측정 편향 방지): a spec-less candidate (mixed-TF entry / unknown label /
            # no birth ATR) still has its OWN trigger timeframe on leg1 — the same source the
            # materializer uses. Without this, exactly the thin-data cohort systematically
            # escaped tagging and the census measured a biased population.
            legs = getattr(candidate, "legs", ()) or ()
            for leg in legs:
                trigger = getattr(leg, "trigger", None)
                timeframe = getattr(trigger, "timeframe", None)
                if timeframe:
                    break
        if not timeframe:
            return False
        try:
            seconds = timeframe_seconds(Timeframe(timeframe))
            as_of = snapshot.captured_at
            since = as_of - timedelta(seconds=10 * seconds)
            return bool(
                reader(
                    snapshot.symbol,
                    outcome.side.value,
                    since=since,
                    as_of=as_of,
                )
            )
        except Exception:  # noqa: BLE001 — an observation tag never disturbs the scan
            logger.debug("second-entry read failed (fail-soft)", exc_info=True)
            return False

    @staticmethod
    def _abstention_detail(
        snapshot: SymbolSnapshot,
        spec,
        opinion,
        reasons: Tuple[str, ...],
    ) -> Mapping[str, str]:
        """The particulars behind a bare abstention code — values this frame ALREADY produced.

        The reason codes name a class ("regime not allowed", "required evidence missing") but not the
        instance, and a 24h live read of ``scan_dispositions.sqlite3`` (2026-09-03) found
        ``first_detail_json`` NULL on 100% of the rows carrying the three dominant abstention codes:
        the plane recorded THAT the arsenal stood down and nothing about what it was waiting for, so
        no threshold could be tuned from it without re-deriving the frame that is already gone.

        Nothing is computed that the decision lane did not already decide. The regime pair is the
        exact comparison ``strategy/requirements.py`` made (snapshot regime vs the spec's declared
        set) and the missing-group set is the exact expression ``strategy/confluence.py`` evaluated
        (``spec.required_evidence - opinion.group_scores``); both are re-read from the same objects,
        never re-judged. A key is emitted ONLY when its own reason code fired, so a cell's detail
        stays as small as the cell's own finding (the store caps each value at 240 chars).
        """
        detail: dict = {}
        if "regime_not_allowed" in reasons:
            detail["observed_regime"] = snapshot.market_conditions.primary_regime.value
            detail["allowed_regimes"] = ",".join(
                sorted(regime.value for regime in spec.allowed_regimes)
            )
        if "missing_required_evidence" in reasons:
            scored = {group for group in opinion.group_scores}
            detail["missing_evidence_groups"] = ",".join(
                sorted(group.value for group in spec.required_evidence - scored)
            )
        return detail

    def _disposition_record(
        self,
        snapshot: SymbolSnapshot,
        known_at: datetime,
        outcome: _WeaponOutcome,
        config_digest: str,
    ) -> ScanDispositionRecord:
        """One raw cell outcome -> one typed :class:`ScanDispositionRecord` (pure)."""
        spec = outcome.spec
        opinion = outcome.opinion
        result = outcome.materialization
        detail: dict = {}
        if opinion is None:
            # No opinion exists for this cell: an isolated weapon failure, a frame that died after
            # capture, or an evaluator that returned fewer opinions than sides. All are ERROR — the
            # cell was never judged. ``frame_error`` is kept distinct from ``weapon_error`` because
            # one names a fault of this weapon and the other a fault of the whole frame.
            disposition = ScanDisposition.ERROR
            if outcome.error is None:
                reason = OPINION_NOT_PRODUCED_REASON
            else:
                prefix = (
                    FRAME_ERROR_REASON_PREFIX
                    if outcome.frame_level
                    else WEAPON_ERROR_REASON_PREFIX
                )
                reason = f"{prefix}{type(outcome.error).__name__}"
                detail["message"] = str(outcome.error)
            reasons = (reason,)
            fired = False
            opinion_id = scenario_id = input_digest = None
            detections = 0
            group_scores: Mapping[str, float] = {}
        else:
            fired = opinion.disposition is OpinionDisposition.CANDIDATE
            opinion_id = opinion.opinion_id
            detections = len(opinion.detections)
            group_scores = {
                group.value: score for group, score in opinion.group_scores.items()
            }
            scenario_id = input_digest = None
            if result is None:
                # An ABSTAINED opinion never reaches materialization: its own typed disqualifiers
                # are the reason set, and the axis is derived from them.
                disposition, reason = classify_reasons(opinion.disqualifiers or (opinion.reason,))
                reasons = tuple(opinion.disqualifiers) or (opinion.reason,)
                detail.update(self._abstention_detail(snapshot, spec, opinion, reasons))
            else:
                disposition = disposition_for_materialization(result.action)
                reason = result.code
                reasons = (result.code,)
                if result.candidate is not None:
                    scenario_id = result.candidate.scenario_id
                    input_digest = result.candidate.input_digest
                    if self._second_entry(snapshot, outcome, result.candidate):
                        reasons = reasons + ("second_entry",)
        return ScanDispositionRecord(
            symbol=snapshot.symbol,
            frame_id=snapshot.frame_id,
            strategy_id=spec.strategy_id,
            side=outcome.side,
            style=spec.style,
            regime=snapshot.market_conditions.primary_regime.value,
            disposition=disposition,
            reason=reason,
            reasons=reasons,
            # The three point-in-time clocks: the market instant the frame is coherent at, the
            # capture instant, and the instant this disposition was actually known (read after the
            # weapon loop — never stamped before the work that produced it).
            event_time=snapshot.coherent_watermark,
            observed_at=snapshot.captured_at,
            available_at=known_at,
            config_digest=config_digest,
            code_digest=CLASSIFIER_CODE_DIGEST,
            arsenal_digest=self._arsenal_digest,
            capture_session_id=self._capture_session_id,
            opinion_fired=fired,
            opinion_id=opinion_id,
            scenario_id=scenario_id,
            input_digest=input_digest,
            detection_count=detections,
            group_scores=group_scores,
            detail=detail,
            # Near-miss census (2026-09-06): which guard stopped each non-firing detector THIS frame
            # — counted per run by the store, so a threshold can be read from the census.
            near_miss={} if opinion is None else dict(opinion.detector_abstentions),
            # Threshold margin census (2026-09-07): for the subset of those guards that compared a
            # value against a dial, HOW FAR the frame was from it — binned by the store, so
            # "relaxing this dial by x% admits n frames" is read from the ledger, never guessed.
            near_miss_margin=(
                {} if opinion is None else dict(opinion.detector_abstention_margins)
            ),
        )

    def _record_flow_observation(self, snapshot: SymbolSnapshot) -> None:
        """Append this snapshot's flow fields to the durable history (fail-soft, off critical path).

        Records one point-in-time row keyed at the coherent watermark (idempotent on
        ``(symbol, observed_at)``), extracting only VALID finite fields — a tick with no VALID flow
        field is skipped rather than storing an all-null row. Retention prunes the rolling-window
        floor at most once per configured interval. Any store error is logged and swallowed: a
        history append must never abort a scan whose coherent mark is already published.
        """
        store = self._flow_observation_store
        if store is None:
            return
        try:
            mark_value, _ = _valid_field(snapshot, MARK_FIELD)
            oi_value, oi_event_time = _valid_field(snapshot, _OI_FIELD)
            taker_value, taker_event_time = _valid_field(snapshot, _TAKER_FIELD)
            funding_value, funding_event_time = _valid_field(snapshot, FUNDING_FIELD)
            if (
                mark_value is None
                and oi_value is None
                and taker_value is None
                and funding_value is None
            ):
                return
            store.record(
                snapshot.symbol,
                snapshot.coherent_watermark,
                open_interest=oi_value,
                open_interest_event_time=oi_event_time,
                mark_price=mark_value,
                taker_ratio=taker_value,
                taker_event_time=taker_event_time,
                funding_rate=funding_value,
                funding_event_time=funding_event_time,
                # Commit/receipt clock, distinct from the market watermark.  A row written after a
                # decision instant must never be backdated into that decision's PIT window.
                available_at=self._clock()[0],
            )
            config = self._flow_observation_config
            store.maybe_prune(
                snapshot.coherent_watermark
                - timedelta(seconds=config.retention_window_sec),
                now_monotonic=self._monotonic(),
                min_interval_seconds=config.prune_min_interval_sec,
            )
        except Exception:  # never let a history write abort the scan tick
            logger.warning(
                "flow-observation record failed for %s", snapshot.symbol, exc_info=True
            )

    def _kinetics_history(
        self, symbol: str, decision_at: datetime
    ) -> Mapping[str, Sequence[Tuple[float, Optional[float]]]]:
        """Point-in-time tick history for the U4 change-rate organ (fail-soft, read-only).

        Two durable planes, both already written by this lane, both cut at ``decision_at``:

        * ``flow_observations`` — OI, the ESTIMATED funding snapshot and the taker ratio, each
          deduplicated by its OWN source event time (the 8h settlement grid the factor reader uses
          would erase the intra-window drift a velocity is meant to measure, so the estimate reads
          through :meth:`funding_snapshot_samples` instead);
        * ``observation_snapshots`` — the OBI and basis series, which have no flow column but are
          recorded per tick as ``obi_json`` / ``mark_price`` + ``index_price``. They were the two
          series with a level and no history anywhere, and the data existed the whole time.

        The window is the widest normalization span the horizon policy declares, CAPPED at
        :data:`_KINETICS_HISTORY_MAX_WINDOW_SECONDS` — see that constant for the measurement behind
        the cap and why a shortfall stays visible rather than silent. Any store error costs the
        frame its change-rates (an abstaining reading with its reason), never its mark.
        """
        declared = max(KINETICS_Z_WINDOW_SECONDS.values(), default=0)
        if declared <= 0:
            return {}
        window = min(float(declared), _KINETICS_HISTORY_MAX_WINDOW_SECONDS)
        since = decision_at - timedelta(seconds=window)
        series: dict = {}
        store = self._flow_observation_store
        if store is not None:
            try:
                flow = store.read_window_snapshot(
                    symbol,
                    oi_since=since,
                    taker_since=since,
                    funding_since=since,
                    as_of=decision_at,
                )
                series["open_interest"] = flow.oi
                series["taker_ratio"] = flow.taker
                series["funding_estimated"] = tuple(
                    store.funding_snapshot_samples(symbol, since, decision_at)
                )
            except Exception:  # noqa: BLE001 — an observation read never aborts a scan tick
                logger.warning("kinetics flow history unavailable for %s", symbol, exc_info=True)
        snapshots = self._observation_snapshot_store
        if snapshots is not None:
            try:
                obi, basis = [], []
                for observed_at, mark, index, imbalance in snapshots.kinetics_samples(
                    symbol, since=since, as_of=decision_at
                ):
                    if imbalance is not None:
                        obi.append((observed_at, imbalance))
                    if mark is not None and index is not None and index > 0:
                        # The SAME basis definition the source catalog registers as
                        # ``basis_fraction`` — one formula, never a second drifting copy.
                        basis.append((observed_at, (mark - index) / index))
                series["orderbook_imbalance"] = tuple(obi)
                series["basis"] = tuple(basis)
            except Exception:  # noqa: BLE001
                logger.warning("kinetics observation history unavailable for %s", symbol, exc_info=True)
        return series

    def _record_liquidation_prints(self, symbol: str) -> None:
        """Drain this symbol's staged force-liquidation prints into the durable plane (fail-soft).

        The collector folds prints into 1-minute notional buckets it keeps for 30 minutes, which is
        enough to JUDGE a cascade and nothing at all to STUDY one — where the liquidations sat in
        price died with the process. Writing them HERE (rather than inside the WS ingest) keeps
        sqlite off the collector thread: a blocked write there would stall the cascade classifier's
        live input, which IS on a protective path.

        ``available_at`` is this lane's own clock — the instant the rows became durably knowable —
        so a later point-in-time read can never see a print the decision instant could not have.

        The handoff is peek-then-release (A3 #5): the batch stays staged in the collector until the
        store confirms it, so a locked database costs one tick of latency instead of the evidence.
        The collector's overflow counter is read on the same pass — an evidence loss nothing looks
        at is a silent one.
        """
        collector = self._force_order_collector
        store = self._flow_observation_store
        if collector is None or store is None:
            return
        peek = getattr(collector, "pending_prints", None)
        release = getattr(collector, "release_prints", None)
        if not callable(peek) or not callable(release):
            return
        self._report_dropped_prints(collector, symbol)
        try:
            prints = peek(symbol)
            if not prints:
                return
            store.record_liquidation_prints(prints, available_at=self._clock()[0])
            release(symbol, len(prints))
        except Exception:  # never let an evidence write abort the scan tick
            logger.warning(
                "liquidation print record failed for %s — batch retained for the next tick",
                symbol,
                exc_info=True,
            )

    def _report_dropped_prints(self, collector, symbol: str) -> None:
        """Log every INCREASE in the collector's overflow counter (operational consumer).

        The counter is monotonic, so the delta is the news: prints evicted because the queue filled
        before this lane drained it are missing evidence, and the only honest place to say so is a
        line an operator can see. Fail-soft — a diagnostic must never abort a scan tick.
        """
        counter = getattr(collector, "dropped_print_count", None)
        if not callable(counter):
            return
        try:
            dropped = int(counter(symbol))
        except Exception:  # noqa: BLE001 — a diagnostic read never aborts a scan tick
            logger.warning("liquidation drop counter unreadable for %s", symbol, exc_info=True)
            return
        previous = self._liquidation_prints_dropped.get(symbol, 0)
        if dropped > previous:
            logger.warning(
                "liquidation prints dropped symbol=%s new=%d total=%d — the staging queue "
                "filled before the durable write; that evidence is gone",
                symbol,
                dropped - previous,
                dropped,
            )
        self._liquidation_prints_dropped[symbol] = dropped

    # -- U5 assumption-conditional liquidation estimate (observation-only) ----

    def _maintenance_bracket_table(
        self, symbol: str, now: datetime
    ) -> Optional[MaintenanceBracketTable]:
        """One symbol's declared maintenance ladder, taken from the runtime's ONE bracket port.

        The port serves a single FLAT tier (``app/venue_bracket`` documents why: the real
        per-notional ladder is behind a signed endpoint), so the table built here has one tier and
        the bracket iteration converges in a single pass. That is not a shortcut — it is the shape
        of the only maintenance data this runtime actually has, declared as such in
        ``basis`` so a reader never mistakes a flat rate for Binance's real ladder.
        """
        reader = self._venue_bracket_reader
        if reader is None:
            return None
        bracket = reader(symbol, now)
        rate = getattr(bracket, "maintenance_margin_rate", None)
        cap = getattr(bracket, "max_notional", None)
        if rate is None or cap is None:
            return None
        return MaintenanceBracketTable(
            symbol=symbol,
            version=str(getattr(bracket, "version", "unversioned")),
            # Provenance of the numbers, verbatim from the port's own documented origin.
            source=(
                "app/venue_bracket.ConfigVenueBracketPort "
                "(V2 demo-fapi measured MMR table; leverageBracket is a SIGNED endpoint "
                "so no public per-tier ladder exists — R1 §1.4)"
            ),
            effective_date=str(getattr(bracket, "as_of", now)),
            basis="unverified_flat_single_tier_not_the_venue_ladder",
            tiers=(
                MaintenanceBracketTier(
                    max_notional=float(cap),
                    maintenance_margin_rate=float(rate),
                    maintenance_amount=float(getattr(bracket, "maintenance_amount", 0.0)),
                ),
            ),
        )

    def _liquidation_estimate_identity(
        self, symbol: str, estimate: LiquidationEstimate
    ) -> SourceMetricIdentity:
        """The series identity. ``provider='auto_trade'`` is the anti-confusion guarantee.

        A vendor heatmap lands under ``provider='coinglass'`` with
        ``metric='liquidation_heatmap_model1'``; this one is a different provider AND a different
        metric AND a different evidence kind, so no join, chart legend or catalog scan can fold
        our own priors into somebody else's published model.

        The definition digest hashes the POLICY half of the assumptions only
        (:func:`estimate_definition_payload`). Hashing the whole payload minted a brand new series
        every tick (A6 #7) because it carried this observation's sample counts, ATR, bin width and
        the bracket port's ``as_of`` — the Desk enumerates every identity, so the churn showed up
        as work that only ever grew. The per-observation metadata is still stored verbatim on the
        surface and on the series revision; it just no longer decides what SERIES this is.
        """
        asset = symbol[:-4] if symbol.endswith("USDT") and len(symbol) > 4 else symbol
        return SourceMetricIdentity(
            provider=LIQUIDATION_ESTIMATE_PROVIDER,
            metric=LIQUIDATION_ESTIMATE_METRIC,
            asset=asset,
            chain=None,
            venue=estimate.venue,
            population=f"assumption_conditional_hypothetical_positions:{symbol}",
            population_version=leverage_prior_for(symbol).version,
            period="scan_tick",
            query_definition_digest=hashlib.sha256(
                json.dumps(estimate_definition_payload(estimate.assumptions),
                           sort_keys=True, separators=(",", ":"),
                           allow_nan=False).encode("utf-8")
            ).hexdigest(),
            unit=LIQUIDATION_ESTIMATE_UNIT,
            method_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
        )

    #: How many cells the summary enumerates before it collapses to counts. The top-k exists so a
    #: reader can sanity-check WHERE the mass sits without the series becoming a second grid.
    _LIQUIDATION_SUMMARY_TOP_CELLS = 5

    @classmethod
    def _liquidation_estimate_summary(cls, estimate: LiquidationEstimate) -> Optional[dict]:
        """Cell count, total notional, top-k cells and the ``estimate_id`` — never the full grid.

        ``None`` for a refusal (no cells), matching the previous ``heatmap_value() if cells``
        contract: an absent surface stays absent rather than becoming an empty-but-present one.
        """
        if not estimate.cells:
            return None
        ranked = sorted(estimate.cells, key=lambda cell: cell.expected_notional, reverse=True)
        return {
            "estimate_id": estimate.estimate_digest,
            "grid_storage": "liquidation_estimates.sqlite3:liquidation_estimates_v1",
            "decision_at": estimate.decision_at.timestamp(),
            "cell_count": len(estimate.cells),
            "total_expected_notional": float(
                sum(cell.expected_notional for cell in estimate.cells)
            ),
            "price_bin_low": float(min(cell.price_bin_low for cell in estimate.cells)),
            "price_bin_high": float(max(cell.price_bin_high for cell in estimate.cells)),
            "top_cells": [
                {
                    "side": cell.side,
                    "price_bin_low": float(cell.price_bin_low),
                    "price_bin_high": float(cell.price_bin_high),
                    "expected_notional": float(cell.expected_notional),
                }
                for cell in ranked[: cls._LIQUIDATION_SUMMARY_TOP_CELLS]
            ],
        }

    def _register_liquidation_estimate_series(
        self, estimate: LiquidationEstimate, *, available_at: datetime
    ) -> None:
        """Publish the surface as a first-class source series so the Desk can read it by identity.

        ``computation_admissibility='unusable'`` is the lock that makes "observation-only" a
        property of the DATA rather than a promise in a comment: ``eligible_for_decision`` refuses
        an ``estimate`` kind outright, so no decision path can consume this however it is wired.
        """
        store = self._source_availability_store
        if store is None:
            return
        identity = self._liquidation_estimate_identity(estimate.symbol, estimate)
        # U10 item 2 — SINGLE STORAGE OF THE GRID. This series used to carry the whole binned
        # surface twice: once as ``value`` (``heatmap_value()``) and once again as the raw payload
        # (``estimate.payload()`` = every cell). Both landed in an append-only evidence store at
        # scan cadence, and the pair measured 26~30 MB/h — the second-largest producer in a file
        # that reached 1.5 GB in two days (2026-09-13). ``liquidation_estimates.sqlite3`` already
        # owns the cells (sealed, append-only, with the evaluation lane reading them back), so the
        # series now carries a SUMMARY that names the surface instead of copying it: the Desk reads
        # the grid by ``estimate_id`` from the store that owns it. Nothing decides on either copy
        # (``computation_admissibility='unusable'``), so this removes duplication, not evidence.
        value = self._liquidation_estimate_summary(estimate)
        domain = {
            "basis": "assumption_conditional_estimate_summary",
            "cell_unit": LIQUIDATION_ESTIMATE_UNIT,
            "status": estimate.status,
            "reason": estimate.reason,
            "assumption_count": _assumption_count(estimate.assumptions),
            "not_a_liquidation_ledger": True,
            "realized_comparison_denominator_is_sampled": True,
            # The join key to the grid's SSOT. A reader that needs cells goes THERE.
            "grid_storage": "liquidation_estimates.sqlite3:liquidation_estimates_v1",
            "estimate_id": estimate.estimate_digest,
        }
        # The raw payload is the summary itself, not the cells: a raw copy of the grid would be
        # the very duplicate this change removes.
        raw_payload = json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        domain_digest = hashlib.sha256(
            json.dumps(domain, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        ).hexdigest()
        availability = SourceAvailability(
            identity=identity,
            observation_key=estimate.estimate_digest,
            evidence_kind=LIQUIDATION_ESTIMATE_EVIDENCE_KIND,
            measurement_start=None,
            measurement_end=estimate.decision_at,
            model_issued_at=estimate.decision_at,
            forecast_target_start=None,
            forecast_target_end=None,
            computed_at=estimate.decision_at,
            published_at=None,
            received_at=estimate.decision_at,
            available_at=available_at,
            revision_id=estimate.estimate_digest,
            supersedes_revision_id=None,
            revision_order=None,
            receipt_id=estimate.estimate_digest,
            raw_digest=hashlib.sha256(raw_payload).hexdigest(),
            status="current" if estimate.status == ESTIMATE_STATUS_ESTIMATED else "missing",
            coverage_basis=str(domain["basis"]),
            coverage_domain_digest=domain_digest,
            coverage_numerator=len(estimate.cells),
            coverage_denominator=None,
            exhaustive=False,
            proxy_definition_digest=None,
            computation_admissibility="unusable",
            admissibility_reason="assumption_conditional_estimate_observation_only",
        )
        # BACKGROUND budget (HF11b (a)): this lane already runs outside the per-symbol deadline
        # (``_record_liquidation_estimate`` is fail-soft and its cost is measured separately), so
        # it can afford to out-wait a contended fsync rather than lose the registration. The lane
        # budget belongs to the capture sink, which is inline on the reducer ticks; this is not.
        store.append(
            availability, raw_payload=raw_payload, value=value, coverage_domain=domain,
            deadline=WriteDeadline(BACKGROUND_WRITE_BUDGET),
        )

    def _record_liquidation_estimate(self, snapshot: SymbolSnapshot) -> None:
        """Build + seal ONE surface for this frame, then spend a small budget on evaluations.

        Fail-soft in full: an estimate is an observation, and no failure inside it may cost the
        tick a frame. The per-symbol wall cost is recorded so the tick-budget claim in the slice
        report is a measurement rather than an assertion.
        """
        store = self._liquidation_estimate_store
        flow_store = self._flow_observation_store
        if store is None or flow_store is None:
            return
        started = time.perf_counter()
        symbol = snapshot.symbol
        try:
            decision_at = snapshot.captured_at
            available_at = self._clock()[0]
            table = self._maintenance_bracket_table(symbol, decision_at)
            window = DEFAULT_LIQUIDATION_ESTIMATE_POLICY.attribution_window_seconds
            samples = flow_store.oi_price_samples(
                symbol, decision_at - timedelta(seconds=window), decision_at
            )
            mark_field = snapshot.fields.get(MARK_FIELD)
            mark = None
            if mark_field is not None and isinstance(mark_field.value, (int, float)):
                mark = float(mark_field.value)
            hourly = snapshot.candles.get(Timeframe.H1, ())
            # Realized prints over the SAME attribution window, bounded by the knowledge clock so
            # a row committed after this instant is invisible. They are what lets the estimator
            # spend R1 §1.6's consumption rule on the production path (A6 #2) instead of drawing
            # clusters the market has already emptied at full size.
            realized = flow_store.liquidation_prints(
                symbol,
                since=decision_at - timedelta(seconds=window),
                until=decision_at,
                decision_at=available_at,
            )
            estimate = estimate_liquidation_distribution(
                symbol=symbol,
                decision_at=decision_at,
                mark=mark,
                oi_mark_samples=samples,
                candles=snapshot.candles.get(Timeframe.M5, ()) or hourly,
                atr_1h=warmed_wilder_atr(hourly, TREND_ATR_PERIOD),
                bracket_table=table,
                available_at=available_at,
                liquidation_prints=realized,
            )
            store.record(estimate, available_at=available_at)
            try:
                self._register_liquidation_estimate_series(estimate, available_at=available_at)
            except Exception:  # noqa: BLE001 — a catalog append never aborts a scan tick
                logger.warning(
                    "liquidation estimate series registration failed for %s", symbol, exc_info=True
                )
            self._evaluate_due_liquidation_estimates(available_at)
        except Exception:  # noqa: BLE001 — an observation write never aborts a scan tick
            logger.warning("liquidation estimate failed for %s", symbol, exc_info=True)
        finally:
            self._liquidation_estimate_cost_ms[symbol] = (time.perf_counter() - started) * 1000.0

    def _evaluate_due_liquidation_estimates(self, now: datetime) -> int:
        """Retire sealed surfaces whose horizon closed, inside one wall-clock budget.

        Two point-in-time gates, neither of them a caller convention:

        * ``due_evaluations`` only returns a surface whose ``decision_at + horizon <= now`` and
          whose own row was sealed visible by ``now``;
        * the print read is ``liquidation_prints(..., decision_at=now)``, so a print row committed
          after this instant is invisible however old its event is.

        Together they mean a score can never be computed from a print the evaluation instant could
        not have known, nor before the window it grades has finished.

        Draining is paged and time-boxed rather than capped at a fixed count (A6 #4), and a score
        that keeps failing is TERMINATED durably after ``_EVALUATION_MAX_ATTEMPTS`` (A6 #3): a
        deterministic failure used to be retried forever, and because ``due_evaluations`` orders
        oldest-first it held the whole page hostage while newer surfaces were never even looked at.
        """
        store = self._liquidation_estimate_store
        flow_store = self._flow_observation_store
        if store is None or flow_store is None:
            return 0
        started = time.perf_counter()
        written = 0
        seen: set = set()
        while len(seen) < _LIQUIDATION_EVALUATION_MAX_PER_TURN:
            due = store.due_evaluations(
                now=now,
                horizons_seconds=DEFAULT_EVALUATION_HORIZONS_SECONDS,
                limit=_LIQUIDATION_EVALUATION_PAGE,
            )
            fresh = [
                item for item in due
                if (item["estimate_id"], item["horizon_seconds"]) not in seen
            ]
            if not fresh:
                # Either the queue is empty or every remaining row is one this turn already
                # attempted (it is below the retry cap, so it is still due) — either way there is
                # no progress left to make now.
                break
            for item in fresh:
                # BEFORE, not after (A6b #8). Checking the budget only once a score had already
                # run meant the lane always spent one more evaluation than it was allowed to —
                # astra burned 5 s inside the due query and the lane still went on to run a full
                # scoring pass before noticing. The budget bounds what the tick is ABOUT to do.
                if (
                    (time.perf_counter() - started) * 1000.0
                    >= _LIQUIDATION_EVALUATION_TIME_BUDGET_MS
                    or len(seen) >= _LIQUIDATION_EVALUATION_MAX_PER_TURN
                ):
                    return written
                seen.add((item["estimate_id"], item["horizon_seconds"]))
                if self._score_one_liquidation_estimate(store, flow_store, item, now):
                    written += 1
        return written

    def _score_one_liquidation_estimate(self, store, flow_store, item: dict, now: datetime) -> bool:
        """Score one ``(estimate, horizon)``; return True when a new score was written.

        Fail-soft with a DURABLE terminus: a failure is recorded against the pair so the retry
        cap can retire it, because a failure that leaves no trace is a failure that repeats for
        the life of the row.
        """
        try:
            cells = store.cells(item["estimate_id"])
            if not cells:
                store.record_evaluation_failure(
                    item["estimate_id"], int(item["horizon_seconds"]),
                    reason="sealed_surface_carries_no_cells", at=now,
                )
                return False
            decision_at = item["decision_at"]
            horizon = int(item["horizon_seconds"])
            horizon_end = decision_at + timedelta(seconds=horizon)
            prints = flow_store.liquidation_prints(
                item["symbol"],
                # STRICTLY after the decision instant: a print stamped exactly at decision_at
                # describes the moment the surface was built, not what happened next. The store
                # rounds ``since`` UP to the next whole millisecond, so this offset survives the
                # millisecond grid the print plane stores its event clock on.
                since=decision_at + timedelta(microseconds=1),
                until=horizon_end,
                decision_at=now,
            )
            rehydrated = LiquidationEstimate(
                symbol=item["symbol"],
                venue=cells[0].venue,
                decision_at=decision_at,
                mark=item["mark"],
                cells=cells,
                assumptions={"rehydrated_for_evaluation": True},
                policy_version=LIQUIDATION_ESTIMATE_POLICY_VERSION,
                status=ESTIMATE_STATUS_ESTIMATED,
                reason="rehydrated_for_evaluation",
            )
            evaluation = evaluate_liquidation_estimate(
                rehydrated, prints, horizon_seconds=horizon, evaluated_at=now,
                # The ATR the surface was BUILT with, carried out of the sealed row. Dropping it
                # (A6 #8) left ``price_err_atr_median`` permanently None — a metric that exists,
                # is stored, is read, and never once carried a number.
                atr_1h=item.get("atr_1h"),
            )
            # The rehydrated surface is only a carrier for the cells; the score must be filed
            # against the SEALED row's own identity, never a digest recomputed from a partial
            # reconstruction.
            evaluation = replace(evaluation, estimate_digest=item["estimate_id"])
            return bool(store.record_evaluation(evaluation))
        except Exception as error:  # noqa: BLE001 — one bad score never stops the lane or the tick
            logger.warning(
                "liquidation estimate evaluation failed for %s", item.get("symbol"), exc_info=True
            )
            try:
                store.record_evaluation_failure(
                    item["estimate_id"], int(item["horizon_seconds"]),
                    reason=f"{type(error).__name__}: {error}", at=now,
                )
            except Exception:  # noqa: BLE001 — the bookkeeping write never aborts a scan tick
                logger.warning(
                    "liquidation estimate failure bookkeeping failed for %s",
                    item.get("symbol"), exc_info=True,
                )
            return False

    def _record_observation_snapshot(
        self,
        snapshot: SymbolSnapshot,
        level_book: Optional[LevelBook],
        *,
        level_error: Optional[BaseException] = None,
        tick_as_of: Optional[datetime] = None,
        market_view: Optional[MarketView] = None,
    ) -> None:
        """Append this snapshot's observation summary to the durable plane (fail-soft, off crit path).

        Records each frame at the coherent watermark (idempotent on symbol/watermark/frame),
        mirroring ONLY values the bot already computed: the mark (nullable — a non-VALID mark still
        gets a row so the plane is never blank for a degraded symbol), the ``MarketConditionSet``
        regime / overlays / evidence VERBATIM (the evidence strings already carry ADX / Hurst / ATR%
        percentile — no re-derivation), the VPVR level book summarized to the nearest structure, the
        DC-2 per-timeframe order-flow facts (taker imbalance / delta z / CVD 빗각 / price-vs-CVD
        rank gap) the snapshot derived — the durable sample the unmeasured flow distribution needs —
        and the S1a per-timeframe OHLC range-volatility facts (GK / RS width + the GK percentile), the
        same durable-sample role for the unmeasured volatility distribution, and the DC-4
        per-timeframe trend facts (EMA stack + ATR-normalized slope) — same durable-sample role,
        wired 2026-08-04 to close the computed-but-never-persisted orphan.
        Retention prunes the rolling floor at most once per configured interval. Any store error is
        logged and swallowed: an observation-summary append must never abort a scan tick.
        """
        store = self._observation_snapshot_store
        if store is None:
            return
        try:
            mark_value, _ = _valid_field(snapshot, MARK_FIELD)
            index_value, _ = _valid_field(snapshot, INDEX_PRICE_FIELD)
            conditions = snapshot.market_conditions
            overlays = ",".join(sorted(overlay.value for overlay in conditions.overlays))
            bar_flow = _summarize_bar_flow(snapshot)
            range_vol = _summarize_range_vol(snapshot)
            trend = _summarize_trend(snapshot)
            kinetics = _summarize_kinetics(snapshot)
            obi = _summarize_obi(snapshot)
            store.record(
                snapshot.symbol,
                snapshot.coherent_watermark,
                captured_at=snapshot.captured_at,
                frame_id=snapshot.frame_id,
                mark_price=mark_value,
                data_health=describe_data_health(
                    snapshot.data_health, snapshot.fields, now=snapshot.coherent_watermark
                ),
                regime=conditions.primary_regime.value,
                overlays=overlays,
                condition_evidence=json.dumps(list(conditions.evidence)),
                condition_revision=conditions.revision,
                condition_witnesses_json=conditions.witnesses_json(),
                level_book_quality=(
                    level_book.quality.value if level_book is not None else "unusable"
                ),
                levels_json=json.dumps(
                    _summarize_levels(level_book, mark_value)
                    if level_book is not None
                    # No book = nothing was observed, so this branch publishes no partition at all
                    # — including the U14 ``near_levels`` keys. ``error`` is what a reader must look
                    # at FIRST: an absent partition here means "the book failed", not "그 프레임엔
                    # 없었다" and not "이 행은 U14 이전이다" (``crypto_reader._obs_near_levels`` and
                    # ``desk_data._near_levels_kr`` both order their checks that way).
                    else {
                        "mark_price": mark_value,
                        "supports": [],
                        "resistances": [],
                        "nodes": [],
                        "structure_abstained_timeframes": [],
                        "error": (
                            "level_build_failed"
                            if level_error is None
                            else f"level_build_failed:{type(level_error).__name__}"
                        ),
                    }
                ),
                bar_flow_json=None if bar_flow is None else json.dumps(bar_flow),
                range_vol_json=None if range_vol is None else json.dumps(range_vol),
                trend_json=None if trend is None else json.dumps(trend),
                kinetics_json=None if kinetics is None else json.dumps(kinetics),
                index_price=index_value,
                obi_json=None if obi is None else json.dumps(obi),
                # V-1/V-2: the tick this row belongs to, and the cross-symbol view that was in
                # effect while it was captured. Both are pure coordinates — nothing in this lane
                # judges on them; they exist so a later reader can group a tick's rows and see
                # which universe rule (or which reasoned absence of one) the book was under.
                tick_as_of=tick_as_of,
                market_view_json=(
                    None if market_view is None else json.dumps(market_view.payload())
                ),
            )
            config = self._observation_snapshot_config
            store.maybe_prune(
                snapshot.coherent_watermark
                - timedelta(seconds=config.retention_window_sec),
                now_monotonic=self._monotonic(),
                min_interval_seconds=config.prune_min_interval_sec,
            )
        except Exception:  # never let an observation-summary write abort the scan tick
            logger.warning(
                "observation-snapshot record failed for %s", snapshot.symbol, exc_info=True
            )

    @staticmethod
    def _error_outcome(symbol: str, error: str) -> SymbolScanOutcome:
        return SymbolScanOutcome(
            symbol=symbol,
            frame_id=None,
            data_health=None,
            candidate_opinions=0,
            abstained_opinions=0,
            materialized=0,
            deferred=0,
            rejected=0,
            error=error,
        )


__all__ = ["SCAN_SIDES", "ScanPipeline"]
