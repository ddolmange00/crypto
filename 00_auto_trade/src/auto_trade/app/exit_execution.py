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
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping, Optional, Protocol, Tuple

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
from auto_trade.observe.capture import FUNDING_FIELD, MARK_FIELD
from auto_trade.observe.models import SymbolSnapshot, Timeframe
from auto_trade.observe.quality import FieldQuality

logger = logging.getLogger(__name__)

_EFFECT_OUTBOX_KEY = "effect-outbox"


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


@dataclass(frozen=True)
class ExitExecutionReport:
    """Structured result of one exit execution tick (all counts non-negative)."""

    open_positions: int
    closed: int
    position_errors: Tuple[Tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.open_positions < 0 or self.closed < 0:
            raise ValueError("exit execution tick counts must be non-negative")


class ExitExecutionPipeline:
    """Concrete exit execution tick — assembles the protective-close lane from injected parts."""

    def __init__(
        self,
        *,
        effect_store: SqliteEffectStore,
        snapshot_source: SnapshotSource,
        lease_store: ExitLeaseStore,
        lease_owner_id: str,
        candle_timeframe: Timeframe = Timeframe.M3,
        protection_expiry: timedelta = timedelta(minutes=5),
        lease_ttl: timedelta = timedelta(seconds=60),
        taker_fee_rate: float,
        latency_adverse_move_bps: float,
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
        self._snapshot_source = snapshot_source
        self._lease_store = lease_store
        self._lease_owner_id = lease_owner_id.strip()
        self._candle_timeframe = candle_timeframe
        self._protection_expiry = protection_expiry
        self._lease_ttl = lease_ttl
        # B4 S2-1: protective closes pay the same taker economics every aggressive lane pays
        # (bootstrap injects the config-resolved values — one fee/λ source for every fill).
        self._taker_fee_rate = taker_fee_rate
        self._latency_adverse_move_bps = latency_adverse_move_bps

    def run_once(self, now: datetime) -> ExitExecutionReport:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")

        positions = self._effect_store.read_open_protective_positions()
        if not positions:
            return ExitExecutionReport(open_positions=0, closed=0)

        # One lease (one fencing token) for every batch this tick records. Acquired only when
        # there is a position to close, matching the entry lane's per-tick fence acquisition.
        snapshots = self._snapshot_source.latest()
        lease = self._lease_store.acquire(
            _EFFECT_OUTBOX_KEY, self._lease_owner_id, now, self._lease_ttl
        )

        closed = 0
        errors: list[Tuple[str, str]] = []
        for position in positions:
            try:
                if self._close_if_triggered(position, snapshots, lease):
                    closed += 1
            except Exception as exc:  # per-position isolation — never abort the tick
                errors.append(
                    (position.entry_client_order_id, f"{type(exc).__name__}: {exc}")
                )

        return ExitExecutionReport(
            open_positions=len(positions),
            closed=closed,
            position_errors=tuple(errors),
        )

    def _close_if_triggered(
        self,
        position: OpenProtectedPosition,
        snapshots: Mapping[str, SymbolSnapshot],
        lease: OwnerLease,
    ) -> bool:
        snapshot = snapshots.get(position.symbol)
        if snapshot is None:
            # No coherent mark for this symbol this tick — cannot simulate a close; the
            # bracket stays armed and is retried when a snapshot is present.
            return False
        candles = self._unprocessed_protective_candles(snapshot, position)
        if not candles:
            # No closed candle at the exit timeframe yet (e.g. a warming series) — nothing to
            # simulate against; retried next tick when a bar has closed.
            return False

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
            )
            if not events:
                # No trigger on this bar (price did not cross either leg, or the bar predates
                # the bracket activation): try the next closed bar; the bracket stays armed.
                continue
            # The FIRST (chronologically earliest) bar to trigger settles the position — a
            # later bar's recovery cannot un-do a loss the market already printed, so a
            # single-``series[-1]`` read would optimistically miss a middle-bar stop under a
            # recovered latest bar. X4b output is a COMPLETE protective bracket batch (one
            # FILLED close + its OCO siblings CANCELED, all sharing this one market fact).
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
            self._effect_store.record_execution_batch(events, lease)
            return True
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
        mark = self._valid_field_value(snapshot, MARK_FIELD, positive=True)
        funding_rate = self._valid_field_value(snapshot, FUNDING_FIELD, positive=False)
        if mark is None or funding_rate is None:
            return
        close_observed_at = max(event.observed_at for event in events)
        if not (
            self._field_observed_by(snapshot, MARK_FIELD, close_observed_at)
            and self._field_observed_by(snapshot, FUNDING_FIELD, close_observed_at)
        ):
            logger.info(
                "exit funding catch-up skipped (mark/rate observed after close) position=%s",
                self._position_id(position),
            )
            return
        try:
            self._effect_store.accrue_position_funding(
                self._position_id(position),
                mark=mark,
                funding_rate=funding_rate,
                now=close_observed_at,
            )
        except Exception:  # pragma: no cover - defensive; accrual never blocks a close
            logger.exception(
                "exit funding catch-up failed position=%s",
                position.entry_client_order_id,
            )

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
    "SnapshotSource",
]
