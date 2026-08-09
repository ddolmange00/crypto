"""Exit execution tick — the risk-reducing protective-close lane (slice 41).

One tick reads every open shadow position that still carries a live protective bracket, runs
each bracket against every unprocessed closed M3 candle (in chronological order, stopping at the
first bar that settles the position) through the X4b public-book trigger simulator, and records
a triggered close whole (assembly only — this module invents no fill economics of its own):

    read_open_protective_positions   (10 effect store — parent entry projection + live bracket,
                                        gated on a LIVE shadow_account_positions row)
      -> reconstruct ApprovedOrder    (07 build_protective_order from durable facts; the
         bracket + snapshot             ProtectivePositionSnapshot + one PublicCandle per closed
                                        bar of the registry's latest SymbolSnapshot M3 series)
      -> simulate_protective_triggers  (X4b deterministic contract-price close: STOP keeps the
                                        through price; TP clamps to the trigger — windfall-free)
      -> record_execution_batch        (the whole bracket batch — one FILLED close + its OCO
                                        siblings CANCELED — so the batch completeness contract
                                        holds and the ledger auto-settles net_r)

Why this lane exists (bias fix): before it, an open position could only be settled by the
entry lane's STOP, so the shadow ledger — and the calibration cell statistics folded from it —
only ever observed LOSING exits. The entry lane now also arms a take-profit leg, and this tick
closes whichever leg the market fact triggers, so a WINNING exit (net_r>0) is recorded too. A
closed position is what feeds calibration, so this tick is the Stage-4 (net-R / payoff) premise.

Safety invariants (non-negotiable):
  * No real orders / no signing. Every close is a deterministic public-book candle simulation;
    the candle comes from a public unauthenticated GET snapshot. Nothing here can place an
    order on a real venue.
  * Protective (risk-REDUCING) lane — 구조확정2: a close never asks 06 and the kill gate never
    blocks it (record_execution_batch gates only ENTRY/ADD fills for the claim->fill kill
    TOCTOU; a PROTECT fill is the risk-reduction carve-out). The stop level is never widened
    here (SL no-retreat): this tick only simulates a fill against the ARMED bracket, it never
    re-derives or moves a protective price.
  * Per-position isolation (fail-closed, mirrors the entry/scan/watch ticks): one position's
    exception is recorded and skipped; its bracket stays armed and is retried next tick.
  * Candle replay is harmless: within one snapshot a triggered close's event ids are
    deterministic in the candle's source_id, so re-simulating the same snapshot bar before the
    batch committed replays as a byte-identical no-op (record_execution_batch dedups by event
    id). Across ticks a bar settles a position at most once: once the close committed the
    position's shadow_account_positions row is gone, so read_open_protective_positions excludes
    it (it is never re-simulated), and even a fresh-snapshot re-close attempt fails closed on
    the already-settled position (the reduce path rejects a close with no open position). A bar
    not yet closed within the snapshot's coherent watermark is rejected by PublicCandle
    construction (no lookahead).

Gap back-fill (2026-07-27 근본수정). The snapshot's M3 series is a BOUNDED kline window, so an
observation gap longer than that window used to drop the middle bars from evaluation for good: the
window's own first bar had already opened past the stop, and the bar model then filled the close at
that gap-through OPEN. Measured that day on three positions (BTC/XRP/DOGE), all settled on the SAME
resumed 08:18 UTC bar at 0.20~0.32% WORSE than the resting stop, while the bars that really crossed
(06:33/07:09/07:33) opened above it — i.e. a real exchange would have filled AT the stop. The bar
model was never the defect; the bar SUPPLY was. So this lane now carries a durable per-position
evaluation watermark and, whenever the window starts past it, re-fetches the missing closed bars
(public GET) and feeds them to the SAME simulator ahead of the window. If those bars cannot be
proven complete, the lane DEFERS instead of evaluating the window — THIS lane's gap-through fill
path is removed structurally, not merely made less likely.

  * Only the PROTECTIVE lane back-fills. The entry and manage lanes deliberately do not, and that
    asymmetry is the real-exchange equivalence: while the operator is offline the only thing that
    exists at the venue is the RESTING protective bracket, so realizing its fills against the bars
    that actually printed is recovering a market fact. An entry or a manage decision, by contrast,
    only ever happens while the bot is alive — back-filling those would invent decisions that were
    never taken.
  * No lookahead is introduced: a back-filled bar is a CLOSED past bar, it is replayed only against
    a bracket that was already armed before it opened (the simulator's per-leg activation gate), and
    every fill is stamped at that bar's own close_time (an OCO sibling's CANCEL is clamped to its
    own leg clock — bookkeeping, not a market fact).
  * I/O is bounded to ONE public GET per position per tick: a hole is consumed in grid-contiguous
    chunks of at most ``_MAX_BACKFILL_BARS_PER_TICK`` bars, each judged and then committed to the
    watermark, so an arbitrarily long outage catches up across ticks instead of fanning out into a
    paged fetch storm inside the 4s reducer-serialized tick budget. A failed/incomplete fetch backs
    off (``_BACKFILL_RETRY_DELAY``, or the venue's own Retry-After on 429/418) instead of re-firing
    every tick.
  * The manage-side gap guard EXISTS since 2026-08-05 (T4 투어 codex S1-2 봉합 + grok REFUTE
    확장): every live-position supersede path (manage ``_rearm``, the partial residual re-arm,
    and ``_boot_arm_stop``) DEFERS while this lane still owes an unconsumed hole
    (``_protective_eval_gap_exists`` — watermark lag, or leg-activation age when no watermark row
    ever committed), and only when a live old STOP leg exists (an orphan with nothing to cancel
    arms immediately — deferral there would only extend the unprotected window). The old stop
    therefore keeps BOTH roles — protection and the gap bars' judge — until the hole is consumed
    here. Residual: the full-flatten cleanup supersede runs after the position row is gone
    (nothing left to judge), and the close-price equivalence of "gap pierced the stop vs flatten
    at now" remains the exit-before-manage ordering's known drift.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping, Optional, Protocol, Tuple

from auto_trade.app.execution_capture import ExecutionCapture

from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.execute.models import (
    ApprovedOrder,
    ManagementApproval,
    OrderAction,
    PositionRef,
    build_protective_order,
)
from auto_trade.execute.shadow import (
    ProtectivePositionSnapshot,
    PublicCandle,
    simulate_protective_triggers,
)
from auto_trade.infra.effect_store import (
    OpenProtectedPosition,
    ProtectiveLegFacts,
    SqliteEffectStore,
)
from auto_trade.infra.ownership import OwnerLease
from auto_trade.learn.capture_completeness import SqliteCaptureCompletenessManifest
from auto_trade.observe.capture import FUNDING_FIELD, MARK_FIELD
from auto_trade.observe.sources.base import CooldownRequired
from auto_trade.observe.models import (
    CandleBar,
    SymbolSnapshot,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.observe.quality import FieldQuality

logger = logging.getLogger(__name__)

_EFFECT_OUTBOX_KEY = "effect-outbox"
# One venue klines page (the documented 1000-row response cap) per position per tick. Structural
# I/O bound, not a tuning dial: the exit tick is reducer-serialized under a 4s budget, so a hole is
# consumed in single-GET chunks committed to the watermark — 1000 M3 bars ≈ 50h of outage per tick —
# instead of a multi-page fetch storm inside the tick. Longer holes catch up across ticks.
_MAX_BACKFILL_BARS_PER_TICK = 1000
# Back-off after a failed/incomplete back-fill. Basis: the venue-degraded state that produces a
# fetch failure is the same state that produced the gap (2026-07-21 fapi TLS-stall class) — retrying
# at the raw 5s tick cadence would burn ~1 GET/s per stuck position against a possibly-throttled
# endpoint for zero information gain. A 429/418 overrides this with the venue's own Retry-After.
_BACKFILL_RETRY_DELAY = timedelta(seconds=60)


class ExitLeaseStore(Protocol):
    def acquire(
        self,
        aggregate_key: str,
        owner_id: str,
        now: datetime,
        ttl: timedelta,
    ) -> OwnerLease: ...


class SnapshotSource(Protocol):
    """The scan-published latest-per-symbol snapshot registry (CoherentSnapshotRegistry)."""

    def latest(self) -> Mapping[str, SymbolSnapshot]: ...


class ProtectiveBackfillSource(Protocol):
    """Historical closed bars for the gap back-fill: ``[start_open, end_open)`` at one timeframe.

    Read-only public market data (the composition root binds it to the same allowlisted Binance
    public GET source the capture lane uses). It must fail loudly rather than return a partial or
    fabricated series — this lane treats an incomplete range as "cannot prove the gap" and defers.
    """

    def closed_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start_open: datetime,
        end_open: datetime,
    ) -> Tuple[CandleBar, ...]: ...


@dataclass(frozen=True)
class ExitExecutionReport:
    """Structured result of one exit execution tick (all counts non-negative).

    ``deferred`` counts positions whose gap could not be proven this tick (fetch failed /
    incomplete coverage / back-off) — the close is postponed, not errored. Surfaced so a
    persistently deferring position is operator-visible instead of a silent warning stream.
    """

    open_positions: int
    closed: int
    position_errors: Tuple[Tuple[str, str], ...] = ()
    deferred: int = 0

    def __post_init__(self) -> None:
        if self.open_positions < 0 or self.closed < 0 or self.deferred < 0:
            raise ValueError("exit execution tick counts must be non-negative")


class ExitExecutionPipeline:
    """Concrete exit execution tick — assembles the protective-close lane from injected parts."""

    def __init__(
        self,
        *,
        effect_store: SqliteEffectStore,
        snapshot_source: SnapshotSource,
        lease_store: ExitLeaseStore,
        backfill_source: ProtectiveBackfillSource,
        lease_owner_id: str,
        candle_timeframe: Timeframe = Timeframe.M3,
        protection_expiry: timedelta = timedelta(minutes=5),
        lease_ttl: timedelta = timedelta(seconds=60),
        taker_fee_rate: float,
        latency_adverse_move_bps: float,
        capture_manifest: Optional[SqliteCaptureCompletenessManifest] = None,
    ) -> None:
        if not lease_owner_id.strip():
            raise ValueError("lease_owner_id must be non-empty")
        # Execution economics are venue/config truths, not this module's to invent — required
        # injections validated at CONSTRUCTION (safety S2-1: a bad value must fail the boot wiring
        # loudly, not per-candle inside the simulator where per-position isolation swallows it and
        # every protective close silently stalls forever). Mirrors EntryExecutionPipeline.
        if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
            raise ValueError("taker_fee_rate must be in [0, 1)")
        if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
            raise ValueError("latency_adverse_move_bps must be finite and non-negative")
        for name, value in (
            ("protection_expiry", protection_expiry),
            ("lease_ttl", lease_ttl),
        ):
            if value.total_seconds() <= 0:
                raise ValueError(f"{name} must be positive")
        self._effect_store = effect_store
        self._execution_capture = ExecutionCapture(
            capture_manifest,
            source_path=(effect_store.capture_source_path if capture_manifest is not None else ""),
            source_store=(effect_store.capture_source_store if capture_manifest is not None else ""),
            worker="exit-execution",
            filled_quantity_reader=lambda client_order_id: effect_store.read_projection(
                client_order_id
            ).cumulative_filled_quantity,
            fill_event_exists_reader=effect_store.has_shadow_fill_event,
        )
        self._snapshot_source = snapshot_source
        self._lease_store = lease_store
        # REQUIRED (no default): a missing back-fill source must fail the boot wiring loudly. A
        # ``None`` fallback would silently restore the gap-through fill this lane exists to remove.
        self._backfill_source = backfill_source
        self._lease_owner_id = lease_owner_id.strip()
        self._candle_timeframe = candle_timeframe
        self._candle_interval = timedelta(seconds=timeframe_seconds(candle_timeframe))
        self._protection_expiry = protection_expiry
        self._lease_ttl = lease_ttl
        # B4 S2-1: protective closes pay the same taker economics every aggressive lane pays
        # (bootstrap injects the config-resolved values — one fee/λ source for every fill).
        self._taker_fee_rate = taker_fee_rate
        self._latency_adverse_move_bps = latency_adverse_move_bps
        # Per-position back-fill retry gate (in-memory: a restart retrying immediately is fine —
        # the gate only exists to stop a 5s-cadence fetch burn against a degraded endpoint).
        self._backfill_retry_at: dict[str, datetime] = {}

    def _record_execution_batch(self, events, lease, **kwargs):
        normalized = tuple(events)
        capture = self._execution_capture.begin(normalized)
        try:
            result = self._effect_store.record_execution_batch(
                normalized,
                lease,
                capture_expectations=capture.intents,
                **kwargs,
            )
        except Exception:
            self._execution_capture.fail(capture, stage="exit_execution_source_write_failed")
            raise
        self._execution_capture.reconcile(capture)
        return result

    def run_once(self, now: datetime) -> ExitExecutionReport:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")

        positions = self._effect_store.read_open_protective_positions()
        if not positions:
            self._backfill_retry_at.clear()
            return ExitExecutionReport(open_positions=0, closed=0)

        # One lease (one fencing token) for every batch this tick records. Acquired only when
        # there is a position to close, matching the entry lane's per-tick fence acquisition.
        snapshots = self._snapshot_source.latest()
        lease = self._lease_store.acquire(
            _EFFECT_OUTBOX_KEY, self._lease_owner_id, now, self._lease_ttl
        )

        # Drop retry-gate entries for positions that no longer exist (closed elsewhere) so the
        # dict tracks the open set, never history.
        open_ids = {self._position_id(position) for position in positions}
        for stale in set(self._backfill_retry_at) - open_ids:
            del self._backfill_retry_at[stale]

        closed = 0
        deferred = 0
        errors: list[Tuple[str, str]] = []
        for position in positions:
            try:
                outcome = self._close_if_triggered(position, snapshots, lease, now)
                if outcome is True:
                    closed += 1
                elif outcome is None:
                    deferred += 1
            except Exception as exc:  # per-position isolation — never abort the tick
                errors.append(
                    (position.entry_client_order_id, f"{type(exc).__name__}: {exc}")
                )

        return ExitExecutionReport(
            open_positions=len(positions),
            closed=closed,
            position_errors=tuple(errors),
            deferred=deferred,
        )

    def _close_if_triggered(
        self,
        position: OpenProtectedPosition,
        snapshots: Mapping[str, SymbolSnapshot],
        lease: OwnerLease,
        now: datetime,
    ) -> bool | None:
        """True = closed this tick; False = judged, no trigger; None = gap unproven, DEFERRED."""
        snapshot = snapshots.get(position.symbol)
        if snapshot is None:
            # No coherent mark for this symbol this tick — cannot simulate a close; the
            # bracket stays armed and is retried when a snapshot is present.
            return False
        window = self._unprocessed_protective_candles(snapshot, position)
        if not window:
            # No closed candle at the exit timeframe yet (e.g. a warming series) — nothing to
            # simulate against; retried next tick when a bar has closed.
            return False
        candles = self._with_gap_backfill(snapshot, position, window, now)
        if candles is None:
            # The bars between the last evaluated bar and this window could not be proven complete
            # (fetch failed / short range / non-contiguous / backing off). Evaluating the window
            # anyway is exactly the 2026-07-27 defect — the window's first bar has already gapped
            # through the stop and would fill at its OPEN. Defer: the bracket stays armed.
            return None

        orders = tuple(
            self._reconstruct_protective_order(position, leg)
            for leg in position.protective_legs
        )
        projections = tuple(leg.projection for leg in position.protective_legs)
        # F1 (slice 42h keystone): a closePosition protective fill closes the CURRENT open
        # quantity (real-exchange semantics), not the entry-filled snapshot. After an 08 manage
        # partial reduce the open is the residual, so a stop/TP that fired against the full entry
        # size would trip the effect store's close-position full-equality guard and become
        # un-closeable. ``open_quantity`` is the live ``shadow_account_positions`` value.
        position_snapshot = ProtectivePositionSnapshot(
            scenario_id=position.scenario_id,
            leg_id=position.leg_id,
            symbol=position.symbol,
            side=position.position_side,
            quantity=position.open_quantity,
        )
        for candle in candles:
            events = simulate_protective_triggers(
                orders,
                candle,
                projections=projections,
                position=position_snapshot,
                taker_fee_rate=self._taker_fee_rate,
                latency_adverse_move_bps=self._latency_adverse_move_bps,
                available_at=now,
            )
            if not events:
                # No trigger on this bar (price did not cross either leg, or the bar predates
                # the bracket activation): try the next closed bar; the bracket stays armed.
                continue
            # The FIRST (chronologically earliest) bar to trigger settles the position — a
            # later bar's recovery cannot un-do a loss the market already printed, so a
            # single-``series[-1]`` read would optimistically miss a middle-bar stop under a
            # recovered latest bar. X4b output is a COMPLETE protective bracket batch (one
            # FILLED close at this bar's market fact + its OCO siblings CANCELED at/after it —
            # a re-armed sibling's cancel carries its own later clock, never an earlier one).
            # Record it whole so the batch completeness contract (effect_store :2233-2357) is
            # satisfied in one transaction and the ledger auto-settles the close: the FILLED leg
            # books realized pnl + net_r (a TP fill is net_r>0, a stop fill net_r<0), and the
            # next calibration refresh folds that closed observation into the cell statistics.
            # Stop after the close — the position is now terminal.
            #
            # F: perpetual-funding FINAL catch-up BEFORE the close retires the position. The exit
            # worker and the manage worker run on independent loops, so a funding boundary crossed
            # just before this close may not have been accrued by a manage tick yet. Once
            # record_execution_batch deletes the position row the accrual no-ops forever (no row) and
            # that boundary's funding is lost from net_pnl. Settle any boundary <= the close instant
            # here first (idempotent per boundary — a boundary the manage tick already settled is a
            # no-op). mark/rate come from THIS coherent snapshot; a missing/invalid value defers (the
            # same honest under-count as the manage-tick accrual limitation).
            self._catch_up_funding_before_close(position, snapshot, events)
            self._record_execution_batch(
                events,
                lease,
                funding_schedule=snapshot.funding_schedule,
                funding_schedule_checked=True,
            )
            return True
        # Every bar in this run was judged and none triggered — that judgment is the durable fact
        # the next tick resumes from, so a bar can never fall out of the window unevaluated (the
        # gap the back-fill above exists to close). Advancing only on a NO-trigger run is what keeps
        # the watermark honest: a triggering run retires the position instead (its row, and this
        # watermark with it, are deleted in the closing transaction).
        self._effect_store.advance_protective_eval_watermark(
            self._position_id(position),
            self._candle_timeframe.value,
            candles[-1].candle.close_time,
        )
        return False

    def _catch_up_funding_before_close(self, position, snapshot, events) -> None:
        """Settle any unaccrued funding boundary <= the close instant before the position is retired.

        S0 no-lookahead provenance gate: the mark/rate this catch-up settles with must have been
        OBSERVED (market ``event_time``) no later than the close instant. The exit lane replays a PAST
        protective candle, so the coherent snapshot carrying the current mark/rate is normally observed
        AFTER that backdated close; settling a boundary with such a post-close mark and stamping it at
        the close would fold FUTURE market information into the close's net-R (the mirror of the close-
        attribution ``observed_at <= close`` partition on the read side). When the mark/rate is observed
        after the close, SKIP — an honest under-count. The manage worker (whose accrual stamps a point-
        in-time mark at its own tick) is the primary settler; this catch-up only fires when it can do so
        without lookahead (e.g. a close whose candle closed at the snapshot's own observation instant).
        """
        exact_funding = tuple(
            fact
            for fact in snapshot.funding_settlements
            if position.first_fill_at is not None
            and fact.settlement_at >= position.first_fill_at
        )
        if not exact_funding:
            return
        # The close instant is the FILLED leg's market fact. An OCO sibling's CANCEL may carry a
        # LATER clamped instant (its own re-arm clock — per-leg monotonicity under backdated bars),
        # so a max over the whole batch would drift the funding boundary past the actual close.
        filled_times = [
            event.observed_at
            for event in events
            if event.status is ExecutionStatus.FILLED
        ]
        if not filled_times:
            # A REJECTED-only batch (no close is happening) settles nothing.
            return
        close_observed_at = max(filled_times)
        funding_capture = self._execution_capture.begin_funding(
            self._position_id(position),
            exact_funding,
            as_of=close_observed_at,
        )
        try:
            self._effect_store.accrue_exact_position_funding(
                self._position_id(position),
                settlements=exact_funding,
                now=close_observed_at,
                capture_expectations=funding_capture.intents,
            )
        except Exception:  # pragma: no cover - defensive; accrual never blocks a close
            self._execution_capture.fail(
                funding_capture, stage="exit_funding_source_write_failed"
            )
            logger.exception(
                "exit funding catch-up failed position=%s",
                position.entry_client_order_id,
            )
        else:
            self._execution_capture.reconcile(funding_capture)

    @staticmethod
    def _position_id(position: OpenProtectedPosition) -> str:
        return (
            f"{position.scenario_id}:{position.leg_id}:{position.symbol}:"
            f"{position.position_side.value}"
        )

    @staticmethod
    def _field_observed_by(
        snapshot: SymbolSnapshot, name: str, deadline: datetime
    ) -> bool:
        """True when ``name``'s market observation instant (``event_time``) is at/before ``deadline``.

        Used by the funding catch-up's no-lookahead gate: a mark/rate whose market fact time is after
        the close instant is FUTURE information relative to the (backdated) close. A missing field or a
        field without an ``event_time`` (UNKNOWN_TIME) cannot prove point-in-time availability, so it
        fails closed (no settlement) rather than fabricating a pre-close provenance.
        """
        observed = snapshot.fields.get(name)
        if observed is None:
            return False
        event_time = observed.meta.event_time
        return event_time is not None and event_time <= deadline

    @staticmethod
    def _valid_field_value(
        snapshot: SymbolSnapshot, name: str, *, positive: bool
    ) -> Optional[float]:
        """A finite VALID snapshot field value (``positive`` requires > 0, e.g. a mark), or None.

        Mirrors the manage tick's field gate: a STALE/MISSING field (absent or non-VALID grade) or a
        non-finite value -> None so the funding catch-up defers rather than fabricating a settlement.
        """
        observed = snapshot.fields.get(name)
        if observed is None or observed.meta.quality is not FieldQuality.VALID:
            return None
        value = observed.value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or (positive and value <= 0)
        ):
            return None
        return float(value)

    def _unprocessed_protective_candles(
        self, snapshot: SymbolSnapshot, position: OpenProtectedPosition
    ) -> Tuple[PublicCandle, ...]:
        series = snapshot.candles.get(self._candle_timeframe)
        if not series:
            return ()
        # A candle that OPENED before the bracket was armed cannot trigger it (the simulator
        # skips it as pre-activation), so start from the first bar live for at least one leg.
        # Bars are ascending by open_time and already truncated to the coherent watermark
        # (PublicCandle re-validates close_time <= watermark, so a lookahead bar can never reach
        # the simulator). The whole in-window run from that point is re-scanned each tick — a
        # bounded kline window, and the caller stops at the first bar that closes the position —
        # so a multi-bar gap has every closed bar applied IN ORDER (fixing the single-latest-bar
        # optimistic bias). Re-application across ticks is harmless: a closed position is
        # excluded by ``read_open_protective_positions`` and the reduce path fails closed on an
        # already-settled position, so a bar can settle a position at most once.
        activations = tuple(
            leg.projection.last_observed_at for leg in position.protective_legs
        )
        earliest = min((value for value in activations if value is not None), default=None)
        candles: list[PublicCandle] = []
        for candle in series:
            if earliest is not None and candle.open_time < earliest:
                continue
            candles.append(
                PublicCandle(
                    symbol=snapshot.symbol,
                    source_frame_id=(
                        f"exit:{self._candle_timeframe.value}:{snapshot.frame_id}"
                    ),
                    candle=candle,
                    coherent_watermark=snapshot.coherent_watermark,
                    source_sequence=1,
                )
            )
        return tuple(candles)

    def _resume_from(
        self, position: OpenProtectedPosition, position_id: str
    ) -> Optional[datetime]:
        """The instant this position's bracket is already judged up to (evaluation resume point).

        The durable watermark when it exists and is NEWER than the bracket activation; otherwise the
        earliest leg activation (nothing before it can trigger anything). A watermark stored under a
        DIFFERENT timeframe describes another bar cadence, so it cannot bound this one's bars — it is
        ignored (loudly) and the activation is used, which over-covers rather than skips.
        """
        activations = tuple(
            leg.projection.last_observed_at for leg in position.protective_legs
        )
        earliest = min((value for value in activations if value is not None), default=None)
        stored = self._effect_store.read_protective_eval_watermark(position_id)
        if stored is None:
            return earliest
        cadence, evaluated_through = stored
        if cadence != self._candle_timeframe.value:
            logger.warning(
                "exit evaluation watermark ignored (timeframe changed %s -> %s) position=%s",
                cadence,
                self._candle_timeframe.value,
                position_id,
            )
            return earliest
        if earliest is None or evaluated_through > earliest:
            return evaluated_through
        return earliest

    def _with_gap_backfill(
        self,
        snapshot: SymbolSnapshot,
        position: OpenProtectedPosition,
        window: Tuple[PublicCandle, ...],
        now: datetime,
    ) -> Optional[Tuple[PublicCandle, ...]]:
        """The chronological bar run to judge this tick, gap-aware.

        Steady state (nothing missing — the watermark already reaches the window): the window is
        returned unchanged, no fetch happens, and this lane's behaviour is bit-for-bit what it was.
        A hole is consumed in grid-contiguous chunks of at most ``_MAX_BACKFILL_BARS_PER_TICK``
        bars (ONE public GET per position per tick — the 4s reducer-serialized tick budget must not
        inherit a paged fetch storm): a partial chunk is returned ALONE (the window is withheld
        until the hole is fully proven), so a no-trigger run advances the watermark to the chunk's
        end and the next tick resumes there. Returns ``None`` when the hole exists but cannot be
        proven this tick (fetch failure / incomplete coverage / retry back-off) — the caller then
        DEFERS rather than evaluate a window whose first bar has already gapped through the bracket.
        """
        position_id = self._position_id(position)
        resume_from = self._resume_from(position, position_id)
        if resume_from is None:
            # No leg carries an activation instant: the simulator itself fails closed on that
            # (a bracket with no proven arm time cannot be triggered), so there is no window of
            # responsibility to back-fill here.
            return window
        first_open = window[0].candle.open_time
        # Whole bars strictly missing between the resume point and the window. The count is taken
        # on the WINDOW's own grid (multiples of the interval back from its first bar), so the
        # back-fill can only ever be contiguous with it, and a resume point that falls INSIDE a bar
        # (an activation mid-bar) does not manufacture a pre-activation bar the simulator would
        # skip anyway.
        missing = (first_open - resume_from) // self._candle_interval
        if missing <= 0:
            self._backfill_retry_at.pop(position_id, None)
            return window
        retry_at = self._backfill_retry_at.get(position_id)
        if retry_at is not None and now < retry_at:
            # Inside the back-off window after a failed/throttled attempt — defer without a fetch.
            return None
        chunk = min(missing, _MAX_BACKFILL_BARS_PER_TICK)
        gap_start = first_open - missing * self._candle_interval
        chunk_end = gap_start + chunk * self._candle_interval
        try:
            bars = self._backfill_source.closed_candles(
                position.symbol, self._candle_timeframe, gap_start, chunk_end
            )
        except CooldownRequired as exc:
            # The venue's own throttle verdict (429/418) outranks the local retry delay — honoring
            # it here keeps this lane from burning the shared per-IP budget the scan lane lives on.
            wait = max(
                _BACKFILL_RETRY_DELAY.total_seconds(),
                float(exc.retry_after_seconds or 0.0),
            )
            self._backfill_retry_at[position_id] = now + timedelta(seconds=wait)
            logger.warning(
                "exit gap back-fill throttled position=%s tf=%s gap=[%s, %s) retry_in=%.0fs",
                position_id,
                self._candle_timeframe.value,
                gap_start.isoformat(),
                chunk_end.isoformat(),
                wait,
            )
            return None
        except Exception as exc:  # public GET boundary — a fetch failure defers, never fabricates
            self._backfill_retry_at[position_id] = now + _BACKFILL_RETRY_DELAY
            logger.warning(
                "exit gap back-fill failed position=%s tf=%s gap=[%s, %s) — deferring close: %s: %s",
                position_id,
                self._candle_timeframe.value,
                gap_start.isoformat(),
                chunk_end.isoformat(),
                type(exc).__name__,
                exc,
            )
            return None
        if not self._covers_gap(bars, gap_start, chunk):
            self._backfill_retry_at[position_id] = now + _BACKFILL_RETRY_DELAY
            logger.warning(
                "exit gap back-fill incomplete position=%s tf=%s gap=[%s, %s) expected=%d got=%d "
                "— deferring close",
                position_id,
                self._candle_timeframe.value,
                gap_start.isoformat(),
                chunk_end.isoformat(),
                chunk,
                len(bars),
            )
            return None
        self._backfill_retry_at.pop(position_id, None)
        logger.info(
            "exit gap back-filled position=%s tf=%s bars=%d gap=[%s, %s) remaining=%d",
            position_id,
            self._candle_timeframe.value,
            len(bars),
            gap_start.isoformat(),
            chunk_end.isoformat(),
            missing - chunk,
        )
        backfilled = tuple(
            PublicCandle(
                symbol=snapshot.symbol,
                source_frame_id=(
                    f"exit-backfill:{self._candle_timeframe.value}:{snapshot.frame_id}"
                ),
                candle=bar,
                coherent_watermark=snapshot.coherent_watermark,
                source_sequence=1,
            )
            for bar in bars
        )
        if chunk < missing:
            # Partial catch-up: judge ONLY the proven chunk. Withholding the window keeps the
            # first-crossing invariant — a window bar must never be judged while unproven bars
            # still precede it. A no-trigger run advances the watermark to the chunk end, so the
            # next tick fetches the next chunk (bounded, monotone progress).
            return backfilled
        return backfilled + window

    def _covers_gap(
        self, bars: Tuple[CandleBar, ...], gap_start: datetime, missing: int
    ) -> bool:
        """True only when ``bars`` is EXACTLY the contiguous run of ``missing`` bars from ``gap_start``.

        Coverage is checked per bar (position on the grid + full cadence length), not by endpoints:
        a series that is short, over-long, mis-aligned, or holed in the middle would replay a
        partial market and let the window's gap-through open settle the position — the defect.
        """
        if len(bars) != missing:
            return False
        for index, bar in enumerate(bars):
            expected_open = gap_start + index * self._candle_interval
            if (
                bar.open_time != expected_open
                or bar.close_time != expected_open + self._candle_interval
            ):
                return False
        return True

    def _reconstruct_protective_order(
        self,
        position: OpenProtectedPosition,
        leg: ProtectiveLegFacts,
    ) -> ApprovedOrder:
        # Rebuild the exact ApprovedOrder that armed THIS leg, from durable facts only. The
        # reference/quantity come from the leg's OWN parent projection (== placement): an entry stop
        # rebuilds against the entry projection, and — after an 08 ADD — an ADD-parented stop rebuilds
        # against the ADD projection (its own quantity/reference/parent identity), never the entry's.
        # For an ENTRY-only position the parent projection IS the entry projection (byte-identical to
        # the prior single-parent rebuild). The management-approval window is anchored to that
        # parent's durable fill instant so the rebuild is deterministic. The digest is self-consistent
        # (ApprovedOrder validates it); it is never compared to a stored value — the batch matches by
        # client_order_id/durable facts, so a valid rebuild with the stored client_order_id + prices +
        # kind + working_type is all the simulator/ledger need. The protective LEVELS are OWNED
        # upstream (invalidation / payoff); this lane only reads them (§3-J), never re-derives them.
        parent_projection = leg.parent_projection
        order_base = parent_projection.last_observed_at
        if order_base is None:
            raise RuntimeError("open protected position must carry a fill observation time")
        approval = ManagementApproval(
            management_approval_id=f"mgmt-{leg.client_order_id}",
            position_ref=PositionRef(
                scenario_id=position.scenario_id,
                leg_id=position.leg_id,
                symbol=position.symbol,
                side=position.position_side,
            ),
            action=OrderAction.PROTECT,
            quantity=None,
            close_position=True,
            stop_price=leg.stop_price,
            take_profit_price=leg.take_profit_price,
            issued_at=order_base,
            expires_at=order_base + self._protection_expiry,
        )
        return build_protective_order(
            approval,
            parent_projection,
            client_order_id=leg.client_order_id,
            working_type=leg.working_type,
            # The stop being reconstructed is a DURABLE, already-validated protective level; its
            # loss-side was checked against the MARK at arm time. A management tighten can legitimately
            # sit ABOVE a leg's own fill (a profit-lock, or a blended-breakeven over an average-down
            # ADD's dip fill), so re-checking against the stale fill here would wrongly reject a valid
            # bracket and block the close (S1: 평단↓ ADD). Skip the redundant fill-based re-check.
            validate_protective_side=False,
        )


__all__ = [
    "ExitExecutionPipeline",
    "ExitExecutionReport",
    "ExitLeaseStore",
    "ProtectiveBackfillSource",
    "SnapshotSource",
]
