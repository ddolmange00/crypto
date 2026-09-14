"""Atomic reservation, approval, and effect-outbox persistence."""

from __future__ import annotations

import sqlite3
import json
import hashlib
import logging
import math
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Callable, Optional, Sequence

from auto_trade.execution_costs import PassiveEntrySample, RoundTripCostRates
from auto_trade.execution.approval import (
    ApprovalConflict,
    ApprovalContext,
)
from auto_trade.execution.models import (
    ApprovedOrder,
    CampaignDispatchRef,
    OrderAction,
    OrderKind,
    WorkingType,
    legacy_contract_payload_digest,
    pre_source_management_payload_digest,
    pre_source_management_intent_digest,
)
from auto_trade.execution.lifecycle import (
    _TERMINAL,
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    ProtectionEvent,
    ProtectionEventKind,
    apply_execution_event,
    apply_protection_event,
)
from auto_trade.execution.protection import (
    protection_consumed_from_fill,
    protection_lost_from_cancellation,
)
from auto_trade.execution.queue_model import PassiveTapeState, advance_passive_fill
from auto_trade.execution.passive_measurement import (
    PassiveMeasurementExpectation, PassiveMeasurementSpec,
)
from auto_trade.execution.shadow import ShadowBook
from auto_trade.storage.kill import AuthorityVersionSnapshot, AuthorityVersionStore
from auto_trade.storage.capture_receipts import (
    CapturePlane,
    CaptureReceipt,
    CaptureReceiptIntent,
    install_capture_receipt_schema,
    record_capture_receipt,
    read_capture_receipt_in_transaction,
)
from auto_trade.storage.ownership import OwnerLease, OwnershipConflict
from auto_trade.storage.sqlite_conn import SqliteConnectionPool
from auto_trade.storage.visibility_clock import attest_visibility_clock
from auto_trade.storage.passive_measurement_store import encode_measurement_spec, decode_measurement_spec
from auto_trade.storage.exposure_targets import bind_order_target, order_target_denial
from auto_trade.storage.trade_campaign_ledger import (
    bind_campaign_order, bind_layer_close, campaign_projection, install_campaign_schema,
    record_layer_fill, record_campaign_funding, record_campaign_cash_event, seal_campaign_visibility,
    read_campaign_capacity, bind_campaign_cost, campaign_order_budget_denial,
    campaign_dispatch_ref_required, validate_campaign_dispatch_ref, campaign_dispatch_denial,
    decode_campaign_dispatch_ref, _management_json,
)
from auto_trade.setup.models import InventoryLayerRef, TradeCampaignSpec
# S7: the SignalFlow plane's row + aggregate VALUE types. Same direction as the ``execute`` /
# ``scenario`` / ``risk`` imports above — this store persists upper layers' frozen records and owns no
# vocabulary of its own for them (``manage`` imports nothing from ``infra``, so the direction is
# one-way by construction).
from auto_trade.position.signal_flow import SignalArrival, SignalFlowCensus
from auto_trade.position.secondary import SecondaryRelation
from auto_trade.market_data.models import (
    FundingScheduleFact,
    FundingSettlementFact,
    PublicAggregateTrade,
)
from auto_trade.risk.models import ReservationState, RiskReservation
from auto_trade.risk.units import fill_risk_drift
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

logger = logging.getLogger(__name__)

# Binance USD-M funding settlement interval (8h) — aligned to 00:00/08:00/16:00 UTC (epoch 0 is UTC
# midnight). Mirrors ``infra.flow_observations._FUNDING_SETTLEMENT_GRID_SECONDS`` (the flow-history
# grid); both are the same fixed exchange constant, so a position's settlement boundaries are the
# integer multiples of this interval. A physical constant, not a tunable dial.
_FUNDING_SETTLEMENT_GRID_SECONDS = 28800

# Operator-facing day boundary (대표님이 폰에서 읽는 "오늘"은 KST). Used ONLY by the post-commit
# observation decoration below — no durable value, accounting rule, or learning input keys off it.
_KST = timezone(timedelta(hours=9))
# Bounded row budget for that decoration's day scan: a fixed ceiling keeps the read O(1) in ledger
# size. Far above a realistic single-day fill count, so the day total is complete in practice.
_DAILY_PNL_SCAN_LIMIT = 5000


class EffectState(str, Enum):
    READY = "ready"
    CLAIMED = "claimed"
    DENIED = "denied"
    UNKNOWN_RECONCILE = "unknown_reconcile"
    TERMINAL = "terminal"


class PassiveConflictResolutionAction(str, Enum):
    """Operator dispositions for a fail-closed passive tape conflict."""

    RECOVER = "recover"
    ABANDON = "abandon"


@dataclass(frozen=True)
class PassiveConflictResolutionRequest:
    command_id: str
    client_order_id: str
    action: PassiveConflictResolutionAction
    expected_version: int
    expected_coverage_state: str
    requested_at: datetime
    operator_id: str
    reason: str
    ack_unknown_fills: bool = False


@dataclass(frozen=True)
class PassiveConflictResolutionOutcome:
    command_id: str
    client_order_id: str
    action: PassiveConflictResolutionAction
    result: str
    prior_version: int
    resulting_version: int
    proof_digest: str | None
    applied_at: datetime
    detail: str


@dataclass(frozen=True)
class PassiveRecoveryProof:
    command_id: str
    state: PassiveTapeState
    coverage_as_of: datetime
    proof_digest: str
    proven_through_aggregate_id: int
    terminal_reason: str | None = None
    aggregates: tuple[PublicAggregateTrade, ...] = ()


def passive_recovery_proof_digest(
    *,
    client_order_id: str,
    base_version: int,
    base_coverage_state: str,
    target_aggregate_id: int,
    aggregates: Sequence[PublicAggregateTrade],
) -> str:
    payload = {
        "client_order_id": client_order_id,
        "base_version": base_version,
        "base_coverage_state": base_coverage_state,
        "target": target_aggregate_id,
        "aggregates": [
            {
                "symbol": item.symbol,
                "aggregate_id": item.aggregate_id,
                "first_trade_id": item.first_trade_id,
                "last_trade_id": item.last_trade_id,
                "event_time": item.event_time.astimezone(timezone.utc).isoformat(),
                "price": item.price,
                "quantity": item.quantity,
                "buyer_is_maker": item.buyer_is_maker,
                **({"normal_quantity": item.normal_quantity}
                   if item.normal_quantity is not None else {}),
                **({"reception_basis": item.reception_basis}
                   if item.reception_basis != "request_response" else {}),
            }
            for item in aggregates
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class PassiveOrderRow:
    """``passive_order_projections`` 한 행의 typed 뷰 (maker 캠페인 슬라이스 C).

    ``state`` 는 X7 incremental reducer 가 그대로 이어받는 순수 tape 상태 —
    row ↔ :class:`~auto_trade.execution.queue_model.PassiveTapeState` 왕복이 무손실이라
    crash-restart 후에도 같은 cursor 에서 전진한다."""

    client_order_id: str
    symbol: str
    side: Side
    requested_quantity: float
    limit_price: float
    accepted_at: datetime
    deadline: datetime
    book_frame_id: str
    queue_ahead_quantity: float
    state: PassiveTapeState
    coverage_as_of: datetime
    working: bool
    terminal_reason: str | None
    version: int
    #: tape 무결성 상태(슬라이스 E) — ``"ok"`` 또는 ``"conflict:<사유>"``. conflict = 설계 §②
    #: UNKNOWN_DATA(gap·page 실패·24h 초과 복구): 이 주문의 fill/expire/cancel 을 추정하지
    #: 않고 동결하며, 같은 심볼의 **신규 risk-increase claim 이 거부**된다(claim 게이트).
    coverage_state: str = "ok"
    conflict_kind: str | None = None
    conflict_expected_aggregate_id: int | None = None
    conflict_observed_aggregate_id: int | None = None
    conflict_target_aggregate_id: int | None = None
    cancel_requested_at: datetime | None = None
    cancel_reason: str | None = None
    #: Immutable acceptance budget in quote price distance per unit. Legacy/unmeasured/p=1 = None.
    wait_loss_budget_quote: float | None = None


#: Effect-outbox states that PROVE an order was actually CLAIMED at the venue (as opposed to merely
#: prepared). ``READY`` = prepared but never claimed; ``DENIED`` = refused outright. Both are explicitly
#: NOT proof. Named once because two independent consumers ask the same question — "did this effect
#: really happen?" — and a divergent inline predicate in either place is the §3-J dualization this
#: constant exists to prevent (P2-M6: the entry-side ``has_durable_entry_effect`` and the manage-side
#: causation check).
CLAIMED_OR_BEYOND_STATES: tuple = (
    EffectState.CLAIMED,
    EffectState.UNKNOWN_RECONCILE,
    EffectState.TERMINAL,
)


class ReleasedReservationConflict(RuntimeError):
    """A fill arrived for a reservation whose cap was already released.

    Cap truth outranks progress: recording the fill would create real exposure
    that no cap formula counts anymore, so the whole transaction fails closed.
    """


class KillReTripConflict(RuntimeError):
    """The entry authority kill epoch advanced between claim and the entry fill.

    정책3 (kill blocks every new entry — no exception) outranks a fill that races
    the kill: the claim CAS verified an epoch, but the durable authority epoch
    (monotonic — advanced by every trip, and never rewound by a clear) differs at
    fill time, so a kill was tripped (or tripped then cleared) in the claim->fill
    window. Recording the fill would open a shadow position the kill forbids, so the
    whole record_execution transaction fails closed — the entry is not opened and the
    reservation is left for the reapers (no position, no leaked cap).
    """


class EntrySetupTerminalConflict(RuntimeError):
    """An ENTRY setup became zero-exposure terminal before a new effect became economic.

    The watcher and order lane share one SQLite authority.  Claim, passive acceptance, and
    taker fill therefore re-read the owning leg inside their writer transaction instead of
    trusting a pre-transaction ``read_leg`` result.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ReservationCapExceeded(ApprovalConflict):
    """A reservation cap (group / portfolio / cluster risk or margin) is full.

    This is capacity contention, not an integrity abort: the caller may resolve
    it as a soft risk denial (reservation_contention) rather than a durable
    payload-integrity conflict. It subclasses ApprovalConflict so existing
    catchers still treat an exhausted book as a conflict, while callers that
    need to separate contention from integrity aborts can catch this type
    (07 plan I3d — replaces entry_service substring sniffing).
    """


@dataclass(frozen=True)
class EffectOutcome:
    acquired: bool
    state: EffectState
    reason: str


@dataclass(frozen=True)
class ShadowOpenPosition:
    position_id: str
    symbol: str
    side: Side
    quantity: float
    average_entry_price: float


@dataclass(frozen=True)
class ShadowAccountState:
    seed_equity: float
    cash_balance: float
    realized_pnl: float
    fees_paid: float
    funding_pnl: float
    equity_peak: float
    peak_sanity_max: float
    peak_guard_reason: str
    utc_day: str | None
    daily_start_equity: float | None
    open_positions: tuple[ShadowOpenPosition, ...]


@dataclass(frozen=True)
class ShadowFillRecord:
    event_id: str
    client_order_id: str
    position_id: str
    action: OrderAction
    side: Side
    strategy_id: str | None
    regime: str | None
    position_side: Side | None
    style: str | None
    correlation_cluster: str | None
    quantity: float
    price: float
    realized_pnl: float
    fee_quote: float
    initial_risk_cash: float
    allocated_entry_fee_quote: float
    net_pnl: float | None
    net_r: float | None
    observed_at: datetime
    available_at: datetime | None = None
    # Liquidity role and the fill-model's own fee. fee_quote (above) is the fee
    # actually accounted; simulated_fee_quote is what the maker/taker fill model
    # reported, kept distinct so a divergence (fee dualization) is auditable.
    # Legacy rows and events without simulated economics leave both NULL.
    liquidity_role: str | None = None
    simulated_fee_quote: float | None = None
    allocated_funding_quote: float = 0.0
    fill_risk_drift: float | None = None
    slippage_bps: float | None = None
    source_frame_id: str | None = None
    book_observed_at: datetime | None = None
    book_available_at: datetime | None = None
    benchmark_price: float | None = None
    book_digest: str | None = None
    economics_digest: str | None = None
    # False means an expected venue settlement was not yet available when the exit was written.
    # Learning/review consumers must wait for the exact-rate reconciliation revision.
    funding_complete: bool = False
    #: B7+B3-①: WHY the close-side fill exists (order-facts lineage). None = entry/add or legacy.
    close_reason: str | None = None


@dataclass(frozen=True)
class CashPathRead:
    """Frozen observation inputs at a knowledge cut, never a continuous market path."""

    observations: tuple[dict, ...] = ()
    settlements: tuple[dict, ...] = ()
    funding_schedule: dict | None = None


def cash_path_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RecordedFill:
    """A just-committed shadow fill, emitted to an optional post-commit observer.

    This is a NEUTRAL notification-agnostic payload (the store owns no notification concept):
    it carries exactly the immutable facts a downstream observer needs to describe one fill —
    ``symbol`` / ``order_kind`` (STOP vs TAKE_PROFIT distinguishes an SL from a TP close) /
    ``is_close`` (a REDUCE/PROTECT risk-reduction vs an ENTRY/ADD open) / ``is_full_close`` (the
    position row was retired) and the ledger-computed ``net_pnl`` / ``net_r`` (None for an open,
    or a legacy/incomplete-risk close). Built inside ``_record_shadow_fill`` from local facts and
    fired only AFTER the enclosing transaction COMMITs, so an observer can never see (or affect)
    an uncommitted or rolled-back fill.
    """

    event_id: str
    client_order_id: str
    position_id: str
    symbol: str
    action: OrderAction
    position_side: Side
    order_kind: OrderKind
    quantity: float
    price: float
    realized_pnl: float
    net_pnl: float | None
    net_r: float | None
    is_close: bool
    is_full_close: bool
    scenario_id: str
    strategy_id: str | None
    observed_at: datetime
    # ── OPTIONAL decision-context facts (all default None = "unavailable", never fabricated) ──
    # Durable facts already committed alongside the fill, surfaced so an observer can describe the
    # position WITHOUT re-querying the store. Every one is Optional and defaults to None: a legacy
    # caller (or a row whose fact is genuinely absent) keeps the previous payload byte-identically,
    # and a consumer MUST omit the corresponding line rather than invent a value.
    #   * stop_price / take_profit_price / leverage — the ENTRY-side plan (execution_order_facts).
    #   * initial_risk_cash — THIS fill's share of the strategy's 1R risk, in quote currency (USDT).
    #     Entry/add fills only; the R denominator an operator reads risk against.
    #   * average_entry_price / opened_at — the position's pre-fill average entry and its first-fill
    #     instant. Close fills only (an open has no prior position to describe).
    #   * daily_realized_pnl — running net P&L over the KST day containing this fill, computed
    #     POST-COMMIT off the write path (close fills only; None when the read failed).
    stop_price: float | None = None
    take_profit_price: float | None = None
    leverage: int | None = None
    initial_risk_cash: float | None = None
    average_entry_price: float | None = None
    opened_at: datetime | None = None
    daily_realized_pnl: float | None = None


@dataclass(frozen=True)
class BindingTelemetryRecord:
    cell_key: CellKey
    decision: str
    reasons: tuple[str, ...]
    arming_state: str
    observed_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.cell_key, CellKey):
            raise ValueError("cell_key must be a CellKey")
        decision = self.decision.strip()
        if decision not in {"approve", "deny"}:
            raise ValueError("decision must be approve or deny")
        reasons = tuple(reason.strip() for reason in self.reasons if reason.strip())
        if not reasons:
            raise ValueError("binding telemetry requires reasons")
        arming_state = self.arming_state.strip()
        if not arming_state:
            raise ValueError("arming_state must be non-empty")
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "reasons", reasons)
        object.__setattr__(self, "arming_state", arming_state)


@dataclass(frozen=True)
class ProtectiveLegFacts:
    """Durable facts of one active protective leg (STOP or TP) — exit-tick material."""

    client_order_id: str
    order_kind: OrderKind
    stop_price: float | None
    take_profit_price: float | None
    working_type: WorkingType
    projection: ExecutionProjection
    # The projection of THIS leg's parent order (the ENTRY order, or — after an 08 ADD — the ADD
    # order that armed this leg). The exit lane reconstructs the protective ApprovedOrder from its
    # OWN parent (build_protective_order reads the parent's quantity/reference/identity), so an
    # ADD-parented stop rebuilds against the ADD projection, not the ENTRY. For an ENTRY-parented
    # leg this is the entry projection (byte-identical to the prior single-parent reconstruction).
    parent_projection: ExecutionProjection


# Fixed kind -> position-row column table for durable position markers (42i-a). A generic marker
# keeps the execution recorder free of any single consumer's concept. Two kinds today: the TP1-banked
# timestamp marker (``tp1_consumed``) and the TP1 durable runner-floor numeric marker
# (``tp1_residual_floor``, #6). The mechanism is not TP1-specific.
_POSITION_MARKER_COLUMNS = {
    "tp1_consumed": "tp1_consumed_at",
    "tp1_residual_floor": "tp1_residual_floor",
    # S1 per-position management charter: the resolved charter document and its sha256. Two kinds
    # (one column each) rather than one kind writing two columns, so the recorder keeps knowing
    # nothing about a marker's meaning — computing the digest here would be exactly that knowledge.
    "charter": "charter_json",
    "charter_digest": "charter_digest",
}
# Kinds that store a NUMERIC value (via ``PositionMarker.value``) instead of the ``at`` timestamp.
_NUMERIC_MARKER_KINDS = frozenset({"tp1_residual_floor"})
# Kinds that store a TEXT value (via ``PositionMarker.text``) instead of the ``at`` timestamp.
_TEXT_MARKER_KINDS = frozenset({"charter", "charter_digest"})


@dataclass(frozen=True)
class PositionMarker:
    """A durable position-state marker committed in the SAME transaction as its causing fill (42i-a).

    ``kind`` selects the target column via :data:`_POSITION_MARKER_COLUMNS`; the store stamps it with
    COALESCE so a re-run keeps the FIRST value written (first-write-wins). A timestamp kind
    (``tp1_consumed``) stores ``at``; a NUMERIC kind (``tp1_residual_floor``, in
    :data:`_NUMERIC_MARKER_KINDS`) stores ``value``; a TEXT kind (``charter`` / ``charter_digest``, in
    :data:`_TEXT_MARKER_KINDS`) stores ``text`` (``at`` is still carried for the crash-window doc but
    ignored for the column). Committing the marker WITH its fill (a ``record_execution_batch``
    keyword, not a separate commit) closes the crash window where a fill lands but its marker does
    not. The recorder never learns the marker's meaning (kept generic).

    First-write-wins is also what makes the charter IMMUTABLE by MECHANISM rather than by convention:
    a crash-retry of the same entry fill re-presents the same marker and the stored value never moves.
    """

    position_id: str
    kind: str
    at: datetime
    value: Optional[float] = None
    text: Optional[str] = None

    def __post_init__(self) -> None:
        position_id = self.position_id.strip()
        if not position_id:
            raise ValueError("position marker requires a position_id")
        if self.kind not in _POSITION_MARKER_COLUMNS:
            raise ValueError(f"unknown position marker kind: {self.kind}")
        if self.at.tzinfo is None or self.at.utcoffset() is None:
            raise ValueError("position marker at must be timezone-aware")
        if self.kind in _NUMERIC_MARKER_KINDS:
            if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
                raise ValueError(
                    f"numeric position marker {self.kind} requires a numeric value"
                )
            if not math.isfinite(self.value) or self.value < 0:
                raise ValueError(
                    f"numeric position marker {self.kind} must be finite and non-negative"
                )
            object.__setattr__(self, "value", float(self.value))
        elif self.value is not None:
            raise ValueError(f"position marker {self.kind} does not accept a value")
        if self.kind in _TEXT_MARKER_KINDS:
            if not isinstance(self.text, str) or not self.text.strip():
                raise ValueError(
                    f"text position marker {self.kind} requires a non-empty text"
                )
        elif self.text is not None:
            raise ValueError(f"position marker {self.kind} does not accept text")
        object.__setattr__(self, "position_id", position_id)


# ---------------------------------------------------------------- pending exit (M10 / I10a)
#
# The DECLARED legal ``(effect state, projection status)`` schema for a risk-reducing REDUCE effect
# that has not settled, and how a restart disposes of each cell. Explicit table (not derived
# branching) so "which pending states are legal" is one auditable declaration the restart matrix
# generates from.
#
# TRIAGE OF A CELL THAT IS NOT IN THIS TABLE (the read must be honest about which of the two it is):
#   * a DECLARED-SETTLED cell (:data:`_SETTLED_EXIT_STATES` / a terminal projection status) = a normal,
#     expected non-pending state -> no record, silently;
#   * anything else = this table has drifted from the enums (a new EffectState / ExecutionStatus).
#     That is a schema gap, not a pending state, so the read treats it as NOT pending (never invents
#     an in-flight exit) but logs it LOUDLY — a silent fall-through would hide the drift for as long
#     as the new state exists. It does not raise: a schema gap must not abort a protective tick.
#
# Scope (S2-f, deliberate and NOT yet a general "is an exit in flight" oracle): manage-issued
# ``OrderAction.REDUCE`` effects ONLY.
#   * ``PROTECT`` is excluded because an armed stop/TP rests in ``NEW`` for the whole life of the
#     position, so counting it would pin every protected position at EXIT_PENDING forever;
#   * consequently a TRIGGERED resting STOP/TP (a bracket-driven exit) is structurally INVISIBLE
#     here. Harmless in today's shadow venue — the shadow fill is synchronous inside the manage tick,
#     so no bracket exit is ever "in flight" across ticks — but a future resting/venue adapter MUST
#     revisit this schema before treating this read as the exit-in-flight authority.
#   * ENTRY/ADD are risk INCREASES with their own resume gate (``resume_entry_or_abandon``).
PENDING_EXIT_PREPARED = "exit_prepared"
PENDING_EXIT_CLAIMED_UNFILLED = "exit_claimed_unfilled"
PENDING_EXIT_RESTING = "exit_resting"
PENDING_EXIT_UNKNOWN = "exit_unknown"
# A partial fill was RECORDED and no order rests (the shadow venue fills synchronously — the unfilled
# remainder was never working), so the episode is SETTLED-partial: provenance worth journaling, but
# NOT in-flight (marking it in-flight would freeze the lifecycle at EXIT_PENDING for the rest of the
# position's life while the manage lane keeps managing the residual normally).
PENDING_EXIT_PARTIALLY_SETTLED = "exit_partially_settled"
# No pending REDUCE effect for this position — set by the consumer, never returned by
# :meth:`SqliteEffectStore.read_pending_exit_effect` (which returns ``None`` instead).
#
# SINGLE AXIS (S3-a): every value in this vocabulary describes the PENDING-EFFECT axis and nothing
# else. The orthogonal UNKNOWN_RECONCILE axis (``count_unknown_orders_for_position`` — action-agnostic)
# is reported by the lifecycle state itself, never folded in here: mixing them let one axis's value
# overwrite the other's and could contradict ``lifecycle_after``.
PENDING_EXIT_NONE = "no_pending"

_PENDING_EXIT_SCHEMA: dict[tuple[EffectState, ExecutionStatus], tuple[str, bool]] = {
    # (outbox state, projection status) -> (resume disposition, in_flight)
    (EffectState.READY, ExecutionStatus.PREPARED): (PENDING_EXIT_PREPARED, True),
    (EffectState.READY, ExecutionStatus.NEW): (PENDING_EXIT_RESTING, True),
    (EffectState.READY, ExecutionStatus.UNKNOWN): (PENDING_EXIT_UNKNOWN, True),
    (EffectState.READY, ExecutionStatus.PARTIALLY_FILLED): (
        PENDING_EXIT_PARTIALLY_SETTLED,
        False,
    ),
    (EffectState.CLAIMED, ExecutionStatus.PREPARED): (
        PENDING_EXIT_CLAIMED_UNFILLED,
        True,
    ),
    (EffectState.CLAIMED, ExecutionStatus.NEW): (PENDING_EXIT_RESTING, True),
    (EffectState.CLAIMED, ExecutionStatus.UNKNOWN): (PENDING_EXIT_UNKNOWN, True),
    (EffectState.CLAIMED, ExecutionStatus.PARTIALLY_FILLED): (
        PENDING_EXIT_PARTIALLY_SETTLED,
        False,
    ),
    (EffectState.UNKNOWN_RECONCILE, ExecutionStatus.PREPARED): (
        PENDING_EXIT_UNKNOWN,
        True,
    ),
    (EffectState.UNKNOWN_RECONCILE, ExecutionStatus.NEW): (PENDING_EXIT_UNKNOWN, True),
    (EffectState.UNKNOWN_RECONCILE, ExecutionStatus.UNKNOWN): (
        PENDING_EXIT_UNKNOWN,
        True,
    ),
    (EffectState.UNKNOWN_RECONCILE, ExecutionStatus.PARTIALLY_FILLED): (
        PENDING_EXIT_UNKNOWN,
        True,
    ),
    # DENIED / TERMINAL outbox rows and every TERMINAL projection status
    # (FILLED/CANCELED/REJECTED/EXPIRED) are deliberately ABSENT: nothing is pending there.
}

# The outbox states whose ABSENCE from the schema above is DECLARED, not drift: a denied claim never
# became in-flight and a terminalized row is done. Together with the terminal projection statuses
# these enumerate every legitimate "not pending" cell, so anything outside both sets is schema drift.
_SETTLED_EXIT_STATES = frozenset({EffectState.DENIED, EffectState.TERMINAL})


def position_identity(
    scenario_id: str, leg_id: str, symbol: str, position_side: str
) -> str:
    """The durable position id: ``scenario:leg:symbol:position_side`` (ONE dialect).

    Every position-scoped durable key (``shadow_account_positions.position_id``, the marker target,
    the manage/exit lane's row lookups) is this string, and it was spelled out by hand at each site.
    One function so a new consumer cannot invent a fourth spelling.
    """
    return f"{scenario_id}:{leg_id}:{symbol}:{position_side}"


def _aware_utc(value: "str | None") -> "datetime | None":
    """Parse a durable ISO instant into an AWARE UTC datetime (``None`` passes through).

    Every writer in this store persists an aware UTC instant, but a legacy / out-of-band row can hold
    a naive string. A naive value must never escape into a consumer: ``now - since`` with a naive
    operand raises ``TypeError``, and in the manage tick that fault would abort the WHOLE position tick
    — skipping the kill exit and the protective lane with it (measured on a hand-written naive row).
    So a naive string is interpreted in UTC (this store's own write convention, stated here rather
    than assumed silently) and an unparseable one degrades to ``None`` = unknown age, which every
    consumer must already treat as "freshness unprovable".
    """
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        logger.warning("pending-exit instant is unparseable (treated as unknown): %r", value)
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        logger.warning(
            "pending-exit instant is naive (interpreted as UTC — this store writes aware UTC): %r",
            value,
        )
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _epoch_seconds(value: datetime) -> float:
    """An aware instant as REAL epoch seconds (UTC) — the SignalFlow plane's clock dialect.

    That plane stores numbers rather than ISO text so its window filter and its reaper are SQL range
    predicates (see the table's DDL comment). Aware-only by contract: a naive instant has no epoch
    without inventing a zone, and the arrivals it would produce feed a point-in-time census.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("instant must be timezone-aware")
    return value.timestamp()


def _newest_first_key(value: "datetime | None") -> float:
    """Sort key ordering instants NEWEST-first (negated epoch seconds); ``None`` -> 0.0.

    Homogeneous float (never a str/float mix) so the sort can never raise on a tie between a row with
    a known instant and one without.
    """
    return 0.0 if value is None else -value.timestamp()


@dataclass(frozen=True)
class PendingExitEffect:
    """One durable, not-yet-settled risk-reducing REDUCE effect for a position (M10 provenance).

    ``disposition`` / ``in_flight`` come from :data:`_PENDING_EXIT_SCHEMA` (the declared legal
    pending-state schema). ``filled_quantity`` is the projection's recorded cumulative fill.

    ``since`` is the last DURABLE instant this pending effect was observed at: the projection's
    ``last_observed_at`` (set by every recorded execution event), falling back to the outbox
    ``claimed_at`` (recorded for EVERY successful claim since M10 — see :meth:`SqliteEffectStore.claim`;
    that is what gives a claimed-but-unfilled REDUCE a measurable age instead of an indistinguishable
    "working now vs orphaned days ago"). It stays ``None`` for a PREPARED-but-never-claimed row
    (``prepare_management`` persists no timestamp) and for rows claimed before M10 — reported as
    unknown (0-A) rather than back-filled from a wall clock.

    CONSUMER CONTRACT for ``since is None``: unknown age means freshness is UNPROVABLE, so a consumer
    must NOT suppress anything on it. Suppressing an exit on an ageless in-flight row would seal
    exits for the life of an orphaned effect, which is strictly worse than the duplicate it prevents.
    """

    client_order_id: str
    action: str
    effect_state: EffectState
    projection_status: ExecutionStatus
    disposition: str
    in_flight: bool
    filled_quantity: float
    since: Optional[datetime] = None


def _fold_effect_transition_states(transition_rows):
    """Fold already PIT-filtered, ordinal-ordered receipts for read consumers."""
    groups = {}
    for transition in transition_rows:
        groups.setdefault((transition["client_order_id"], transition["entity_kind"]), []).append(transition)
    states, invalid = {}, set()
    for key, group in groups.items():
        client_order_id, _ = key
        if any(item["transition_ordinal"] is None for item in group) or len({item["entity_id"] for item in group}) != 1:
            invalid.add(client_order_id)
            continue
        prior, prior_ordinal = None, 0
        for item in group:
            ordinal = int(item["transition_ordinal"])
            if ordinal <= prior_ordinal or item["from_state"] != prior:
                invalid.add(client_order_id)
                break
            prior, prior_ordinal = item["to_state"], ordinal
        else:
            states[key] = str(prior)
    return states, invalid


@dataclass(frozen=True)
class ExecutionTraceV1:
    """One read-transaction projection of an order's execution lineage.

    ``state_clock_quality`` is deliberately ``current_state_only`` until approvals/outbox/projection
    carry complete transition clocks.  Consumers must not use those mutable states as historical
    point-in-time truth; fill rows remain individually bounded by ``as_of``.
    """

    client_order_id: str
    source_decision_id: Optional[str]
    source_intent_id: Optional[str]
    source_intent_digest: Optional[str]
    source_approval_id: Optional[str]
    source_reservation_id: Optional[str]
    actual_approval_id: Optional[str]
    actual_reservation_id: Optional[str]
    parent_client_order_id: Optional[str]
    action: OrderAction
    order_kind: OrderKind
    approval_state: Optional[str]
    effect_id: Optional[str]
    effect_state: Optional[str]
    projection_status: Optional[str]
    position_id: str
    position_open: bool
    fill_event_ids: tuple[str, ...]
    fill_economics_refs: tuple[tuple[str, str, bool], ...] = ()
    approved_at: Optional[datetime] = None
    prepared_at: Optional[datetime] = None
    reference_price: Optional[float] = None
    feasibility_digest: Optional[str] = None
    requested_quantity: float = 0.0
    cumulative_filled_quantity: float = 0.0
    active_protection_quantities: tuple[tuple[str, float], ...] = ()
    state_clock_quality: str = "current_state_only"
    schema_version: int = 1
    campaign_dispatch_ref: Optional[CampaignDispatchRef] = None


@dataclass(frozen=True)
class EffectTransitionV1:
    """Append-only state transition with separate event/availability/write clocks."""

    transition_id: str
    entity_kind: str
    entity_id: str
    client_order_id: str
    from_state: Optional[str]
    to_state: str
    source_event_id: str
    source_digest: str
    event_observed_at: datetime
    available_at: datetime
    written_at: datetime
    visible_at: Optional[datetime] = None
    transition_ordinal: Optional[int] = None
    schema_version: int = 1


@dataclass(frozen=True)
class PostRiskDispositionV1:
    """Durable 07 refusal after a 06 ALLOWED verdict but before effect prepare."""

    decision_id: str
    intent_id: str
    intent_digest: str
    approval_id: str
    reservation_id: str
    action: OrderAction
    reason: str
    available_at: datetime

    @property
    def semantic_digest(self) -> str:
        payload = {
            "decision_id": self.decision_id,
            "intent_id": self.intent_id,
            "intent_digest": self.intent_digest,
            "approval_id": self.approval_id,
            "reservation_id": self.reservation_id,
            "action": self.action.value,
            "reason": self.reason,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


@dataclass(frozen=True)
class OpenProtectedPosition:
    """An open shadow position plus its live protective bracket (exit-tick material).

    The app-layer adapter rebuilds the ApprovedOrder bracket and the
    ProtectivePositionSnapshot from these durable facts; the store returns facts only.

    ``open_quantity`` / ``average_entry_price`` are the CURRENT live position row values
    (``shadow_account_positions`` — reflect prior partial reduces), and ``entry_leverage`` is the
    isolated leverage the durable entry facts recorded. The 08 manage frame assembly (slice 42h)
    reads these to derive the isolated projected-liquidation guard (margin = open_quantity ·
    average_entry_price / entry_leverage). Exposed read-only; no write path added.

    42i-a R/MFE material: ``position_version`` is the durable mutation counter the stop CAS /
    06 stale gate compare against (a fill advances it, so a stale manage decision is rejected);
    ``peak_favorable_price`` is the running high-water mark (LONG max / SHORT min) for the
    max-favorable-R the lifecycle reducer consumes; ``tp1_consumed`` is the idempotent
    TP1-banked marker that suppresses a repeated partial. ``initial_risk_cash`` /
    ``initial_quantity`` are the ORIGINAL entry order fact's immutable risk + requested quantity
    (their ratio is the per-unit stop distance = the quantity-independent favorable-R denominator,
    joined here rather than duplicated on the position row). ``first_fill_at`` is the earliest
    ENTRY-fill observation for this position (the true position-open instant, distinct from the
    entry projection's LAST observation which a multi-fill entry drifts later — the time-budget
    deadline anchors here). All four Optionals are ``None`` when unavailable (legacy rows / missing
    facts) — the consumer then abstains conservatively.

    ``birth_regime`` is the market regime string bound at OPEN — the entry order's
    ``CellKey.regime`` (``entry/watcher`` stamps it from ``snapshot.market_conditions.primary_regime
    .value``, the SAME taxonomy the manage tick reads as ``current_regime``), joined from the
    immutable entry order fact (no new stamp / no position-row write). ``None`` for a legacy /
    pre-CellKey entry — the REGIME_TRANSITION soft fact then abstains (판정 불가).
    """

    entry_client_order_id: str
    entry_projection: ExecutionProjection
    scenario_id: str
    leg_id: str
    symbol: str
    position_side: Side
    open_quantity: float
    average_entry_price: float
    entry_leverage: int
    position_version: int
    peak_favorable_price: float | None
    tp1_consumed: bool
    initial_risk_cash: float | None
    initial_quantity: float | None
    first_fill_at: datetime | None
    protective_legs: tuple[ProtectiveLegFacts, ...]
    # Aggregated protection credit = SUM of protected_quantity over this position's ENTRY + ADD
    # order projections (the SAME credit ``current_open_protection_debt_quantity`` sums, :280-291).
    # For an ENTRY-only position this equals the entry projection's own protected_quantity (the
    # value the manage frame used before this field existed — byte-identical); after an 08 ADD it is
    # entry_qty + add_qty so the whole blended position reads as protected (no false PROTECTION_DEBT).
    # REQUIRED (no default, batch-2 S2): the reader always computes it; a default 0.0 would let a
    # hand-built fixture silently read as fully unprotected (a fake PROTECTION_DEBT).
    protected_quantity: float
    birth_regime: str | None = None
    # The remaining two BIRTH attribution axes from the same immutable entry order fact (HF-2 5b).
    # Sourced here — not from the live scenario row — because that row is reaper-eligible and its
    # disappearance used to erase a closed position's attribution cell. ``None`` on a legacy entry.
    birth_strategy_id: str | None = None
    birth_style: str | None = None
    # #6 TP1 durable runner-floor: the open quantity a TP1 partial episode must RETAIN (open at the
    # first TP1 fire minus the target). ``None`` until the first TP1 partial pins it; the manage tick
    # then caps every TP1 retry so cumulative reduction can never push open below this floor (no
    # over-close past the target). Read-only durable scalar; no write path added here.
    tp1_residual_floor: float | None = None
    # S1 management charter: the immutable per-position threshold document stamped at the entry fill,
    # plus its sha256. ``None`` = no charter (a legacy row, a weapon with no declared thesis, or an
    # uncomputable birth ATR) -> the manage lane reads the global book values, i.e. current behaviour.
    charter_json: str | None = None
    charter_digest: str | None = None


def current_open_protection_debt_quantity(
    connection: sqlite3.Connection,
    *,
    forced_unprotected_position_ids: frozenset[str] = frozenset(),
) -> float:
    """Return uncovered current open quantity from one shared debt formula."""

    open_rows = connection.execute(
        "SELECT position_id, quantity FROM shadow_account_positions"
    ).fetchall()
    credit_rows = connection.execute(
        """
        SELECT f.scenario_id, f.leg_id, f.symbol, f.position_side,
               SUM(p.protected_quantity) AS protected_quantity
        FROM execution_order_facts f
        JOIN effect_outbox o ON o.client_order_id = f.client_order_id
        JOIN execution_projections p ON p.client_order_id = f.client_order_id
        WHERE o.action IN (?, ?)
        GROUP BY f.scenario_id, f.leg_id, f.symbol, f.position_side
        """,
        (OrderAction.ENTRY.value, OrderAction.ADD.value),
    ).fetchall()
    credited_by_position: dict[str, float] = {}
    for row in credit_rows:
        position_id = (
            f"{row['scenario_id']}:{row['leg_id']}:{row['symbol']}:"
            f"{row['position_side']}"
        )
        protected = float(row["protected_quantity"])
        if not math.isfinite(protected) or protected < 0:
            raise ValueError("credited protection quantity must be finite and non-negative")
        credited_by_position[position_id] = protected

    total = 0.0
    for row in open_rows:
        position_id = str(row["position_id"])
        open_quantity = float(row["quantity"])
        if not math.isfinite(open_quantity) or open_quantity <= 0:
            raise ValueError("open position quantity must be finite and positive")
        credited = credited_by_position.get(position_id, 0.0)
        effective_protected = (
            0.0
            if position_id in forced_unprotected_position_ids
            else min(open_quantity, credited)
        )
        uncovered = open_quantity - effective_protected
        if math.isclose(uncovered, 0.0, rel_tol=1e-12, abs_tol=1e-12):
            uncovered = 0.0
        total += max(0.0, uncovered)
    if not math.isfinite(total):
        raise ValueError("protection debt must be finite")
    return total


# The write path (risk/engine.py:329-335) caps a reservation's expiry at now+5s, so a
# reservation's true lifetime is at most 5s. created_at is NOT persisted (prepare stores only
# expires_at) and is not consumed by any reservation consumer (heat/dedup/snapshot read
# state/symbol/cluster/risk_cash/margin/ids only); it is reconstructed as expires_at minus
# this bound so the reconstructed value is <= the true created_at and strictly < expires_at
# (the only ordering the RiskReservation invariant checks).
_RECONSTRUCTED_RESERVATION_LIFETIME = timedelta(seconds=5)


class SqliteEffectStore:
    def __init__(
        self,
        path: str | Path,
        *,
        shadow_seed_equity: float = 10_000.0,
        # Mirrors app.fees.DEFAULT_TAKER_FEE_RATE (Binance USDⓈ-M VIP0 taker 0.05%); the two
        # independent fallbacks must agree or a resolver-priced fill and a feeless event's ledger
        # recompute diverge (locked by tests/auto_trade/app/test_fees.py).
        shadow_fee_rate: float = 0.0005,
        shadow_peak_sanity_max: float = 0.25,
        fill_observer: Optional[Callable[["RecordedFill"], None]] = None,
        knowledge_clock: Optional[Callable[[], datetime]] = None,
        initialize: bool = True,
        read_only: bool = False,
    ) -> None:
        if initialize and read_only:
            raise ValueError("read_only effect store cannot initialize schema")
        self._path = str(path)
        self._read_only = read_only
        self._shadow_seed_equity = self._positive_config(
            shadow_seed_equity, "shadow_seed_equity"
        )
        self._shadow_fee_rate = self._fraction_config(
            shadow_fee_rate, "shadow_fee_rate", allow_zero=True
        )
        self._shadow_peak_sanity_max = self._fraction_config(
            shadow_peak_sanity_max, "shadow_peak_sanity_max", allow_zero=False
        )
        # Optional observation-only seam: fired post-commit for every recorded ExecutionEvent
        # fill (entry/add/reduce/protect-close). None by default -> byte-identical behavior; the
        # runtime wires a fail-soft Telegram notifier here (never on the durable write path).
        self._fill_observer: Optional[Callable[["RecordedFill"], None]] = fill_observer
        self._knowledge_clock = knowledge_clock or (lambda: datetime.now(timezone.utc))
        # One reusable connection per thread behind ``_connect()`` (call sites unchanged):
        # every store method used to pay a fresh connect+close, ~11 of the ~30 per replay tick.
        self._pool = SqliteConnectionPool(
            f"file:{Path(self._path).resolve()}?mode=ro" if read_only else self._path,
            timeout=10,
            uri=read_only,
            name="effect_store",
        )
        if initialize:
            self._initialize()

    def set_fill_observer(
        self, observer: Optional[Callable[["RecordedFill"], None]]
    ) -> None:
        """Attach (or clear) the post-commit fill observer — assembly-time wiring only.

        Set once at composition (bootstrap) before the supervised loops start; the effect
        writers are reducer-serialized single-threaded thereafter.
        """
        self._fill_observer = observer

    def _emit_recorded_fills(self, staged: "list[dict]") -> None:
        """Build the RecordedFill payload and fire the observer — fully OFF the write path.

        Called AFTER COMMIT and OUTSIDE the write transaction's try/except. The payload (including
        the ``Side`` / ``OrderKind`` parsing) is built HERE, not inside ``_record_shadow_fill``, so
        no notification-construction step can ever sit on the durable-write abort path (§3-J: the
        write transaction never depends on a notification concern). Every step is isolated — a bad
        payload or a slow observer is swallowed; the durable state is already committed.
        """
        observer = self._fill_observer
        if observer is None or not staged:
            return
        # Running KST-day realized P&L — read ONCE per batch, post-commit, on its own read-only
        # connection (never the write path). Only closes carry it (an open realizes nothing).
        daily_realized_pnl: float | None = None
        closing = [raw for raw in staged if raw.get("is_close")]
        if closing:
            daily_realized_pnl = self._daily_realized_pnl(closing[-1]["observed_at"])
        for raw in staged:
            try:
                observer(
                    RecordedFill(
                        stop_price=raw.get("stop_price"),
                        take_profit_price=raw.get("take_profit_price"),
                        leverage=raw.get("leverage"),
                        initial_risk_cash=raw.get("initial_risk_cash"),
                        average_entry_price=raw.get("average_entry_price"),
                        opened_at=raw.get("opened_at"),
                        daily_realized_pnl=(
                            daily_realized_pnl if raw.get("is_close") else None
                        ),
                        event_id=raw["event_id"],
                        client_order_id=raw["client_order_id"],
                        position_id=raw["position_id"],
                        symbol=raw["symbol"],
                        action=raw["action"],
                        position_side=Side(raw["position_side"]),
                        order_kind=OrderKind(raw["order_kind"]),
                        quantity=raw["quantity"],
                        price=raw["price"],
                        realized_pnl=raw["realized_pnl"],
                        net_pnl=raw["net_pnl"],
                        net_r=raw["net_r"],
                        is_close=raw["is_close"],
                        is_full_close=raw["is_full_close"],
                        scenario_id=raw["scenario_id"],
                        strategy_id=raw["strategy_id"],
                        observed_at=raw["observed_at"],
                    )
                )
            except Exception:  # noqa: BLE001 — observation must never break the record path
                logger.debug("fill observer swallowed", exc_info=True)

    def _daily_realized_pnl(self, as_of: datetime) -> float | None:
        """Sum net_pnl over the KST calendar day containing ``as_of`` (None when unreadable).

        Observation-only and fully post-commit. Rows are filtered by comparing PARSED instants (not
        ISO strings — a string compare across differing UTC offsets is wrong), over a bounded recent
        window so the scan can never grow with ledger size. Any fault returns None and the consumer
        omits the line rather than showing a wrong number.
        """
        try:
            reference = as_of
            if reference.tzinfo is None or reference.utcoffset() is None:
                reference = reference.replace(tzinfo=timezone.utc)
            day_start = reference.astimezone(_KST).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT net_pnl, observed_at FROM shadow_account_fills "
                    "WHERE net_pnl IS NOT NULL ORDER BY rowid DESC LIMIT ?",
                    (_DAILY_PNL_SCAN_LIMIT,),
                ).fetchall()
            total = 0.0
            for row in rows:
                stamp = datetime.fromisoformat(str(row["observed_at"]))
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                if stamp < day_start:
                    continue
                value = float(row["net_pnl"])
                if math.isfinite(value):
                    total += value
            return total if math.isfinite(total) else None
        except Exception:  # noqa: BLE001 — a decoration read must never surface
            logger.debug("daily realized pnl read degraded", exc_info=True)
            return None

    def _connect(self) -> sqlite3.Connection:
        return self._pool.connect()

    def close(self) -> None:
        """Close the pooled connections this store opened (teardown; safe to repeat)."""

        self._pool.close()

    def authority_store(self) -> AuthorityVersionStore:
        """Return the authority store bound to this effect store's SQLite file."""

        return AuthorityVersionStore(self._path)

    def _initialize(self) -> None:
        with self._connect() as connection:
            # WAL conversion needs a moment of exclusive access; a concurrent
            # initializer holding a transaction returns SQLITE_BUSY without
            # honoring the busy handler, so retry briefly before failing loud.
            for attempt in range(3):
                try:
                    connection.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            # LIVE-PAPER ONLY: shadow account state and fills are operational
            # execution truth, not replay/learning inputs. Any future reuse must
            # first filter every folded fact to observed_at <= coherent watermark.
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS risk_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    group_id TEXT NOT NULL,
                    group_risk_cap_cash REAL NOT NULL,
                    portfolio_risk_cap_cash REAL NOT NULL,
                    cluster_risk_cap_cash REAL NOT NULL,
                    portfolio_margin_cap_cash REAL NOT NULL,
                    intent_id TEXT NOT NULL,
                    intent_payload_digest TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    correlation_cluster TEXT NOT NULL,
                    risk_cash REAL NOT NULL,
                    notional REAL NOT NULL,
                    initial_margin REAL NOT NULL,
                    state TEXT NOT NULL,
                    expires_at TEXT,
                    residual_risk_cash REAL,
                    residual_notional REAL,
                    residual_initial_margin REAL,
                    allocation_version TEXT
                );
                CREATE TABLE IF NOT EXISTS effect_approvals (
                    approval_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL UNIQUE,
                    payload_digest TEXT NOT NULL,
                    reservation_id TEXT UNIQUE,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    FOREIGN KEY (reservation_id) REFERENCES risk_reservations(reservation_id)
                );
                CREATE TABLE IF NOT EXISTS effect_outbox (
                    effect_id TEXT PRIMARY KEY,
                    approval_id TEXT NOT NULL UNIQUE,
                    client_order_id TEXT NOT NULL UNIQUE,
                    payload_digest TEXT NOT NULL,
                    state TEXT NOT NULL,
                    owner_fencing_token INTEGER,
                    claimed_at TEXT,
                    action TEXT,
                    reason TEXT NOT NULL,
                    kill_epoch INTEGER,
                    FOREIGN KEY (approval_id) REFERENCES effect_approvals(approval_id)
                );
                CREATE TABLE IF NOT EXISTS execution_projections (
                    client_order_id TEXT PRIMARY KEY,
                    requested_quantity REAL NOT NULL,
                    exchange_order_id TEXT,
                    status TEXT NOT NULL,
                    cumulative_filled_quantity REAL NOT NULL,
                    average_fill_price REAL,
                    protected_quantity REAL NOT NULL,
                    last_source_sequence INTEGER NOT NULL,
                    execution_event_digests TEXT NOT NULL,
                    protection_event_digests TEXT NOT NULL,
                    active_protection_quantities TEXT NOT NULL,
                    retired_protection_ids TEXT NOT NULL,
                    close_position INTEGER NOT NULL,
                    last_observed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS execution_events (
                    event_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    event_digest TEXT NOT NULL,
                    event_kind TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS effect_transitions_v1 (
                    transition_id TEXT PRIMARY KEY,
                    entity_kind TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    client_order_id TEXT NOT NULL,
                    from_state TEXT,
                    to_state TEXT NOT NULL,
                    source_event_id TEXT NOT NULL,
                    source_digest TEXT NOT NULL,
                    event_observed_at REAL NOT NULL,
                    available_at REAL NOT NULL,
                    written_at REAL NOT NULL,
                    visible_at REAL,
                    transition_ordinal INTEGER,
                    schema_version INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_effect_transitions_cut
                    ON effect_transitions_v1 (available_at, written_at, client_order_id);
                -- The sealing sweep probes ``visible_at IS NULL`` on every write (and on the crash
                -- fallback read). These three tables are append-only with no prune path, so without a
                -- PARTIAL index that predicate degrades into a full scan that grows forever — the same
                -- O(rows)-per-tick class the 2026-07-25 scenario_store stall came from. Partial on the
                -- NULL set only, so in steady state (write-time sealing keeps it near-empty) the index
                -- costs almost nothing and the sweep becomes a probe instead of a scan.
                CREATE INDEX IF NOT EXISTS idx_effect_transitions_unsealed
                    ON effect_transitions_v1 (visible_at) WHERE visible_at IS NULL;
                CREATE TABLE IF NOT EXISTS execution_order_facts (
                    client_order_id TEXT PRIMARY KEY,
                    scenario_id TEXT NOT NULL,
                    leg_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    position_side TEXT NOT NULL,
                    strategy_id TEXT,
                    regime TEXT,
                    style TEXT,
                    leverage INTEGER NOT NULL,
                    order_kind TEXT NOT NULL,
                    stop_price REAL,
                    take_profit_price REAL,
                    correlation_cluster TEXT,
                    working_type TEXT NOT NULL DEFAULT 'CONTRACT_PRICE',
                    order_quantity REAL NOT NULL DEFAULT 0,
                    initial_risk_cash REAL NOT NULL DEFAULT 0,
                    parent_client_order_id TEXT,
                    planned_add_leg_id TEXT
                ,
                    close_reason TEXT,
                    source_decision_id TEXT,
                    source_intent_id TEXT,
                    source_intent_digest TEXT,
                    source_approval_id TEXT,
                    source_reservation_id TEXT,
                    approved_at TEXT,
                    prepared_at TEXT,
                    reference_price REAL,
                    feasibility_digest TEXT,
                    allocation_version TEXT,
                    distribution_digest TEXT,
                    execution_cost_basis TEXT,
                    campaign_dispatch_ref_json TEXT
                );
                CREATE TABLE IF NOT EXISTS passive_measurement_enrollments_v1 (
                    observation_id TEXT PRIMARY KEY,
                    context_key TEXT NOT NULL,
                    spec_json TEXT NOT NULL,
                    available_at REAL NOT NULL,
                    written_at REAL NOT NULL,
                    visible_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_passive_enrollment_context
                    ON passive_measurement_enrollments_v1 (context_key, observation_id);
                CREATE INDEX IF NOT EXISTS idx_passive_enrollment_unsealed
                    ON passive_measurement_enrollments_v1 (visible_at) WHERE visible_at IS NULL;
                CREATE TABLE IF NOT EXISTS post_risk_dispositions (
                    semantic_digest TEXT PRIMARY KEY,
                    decision_id TEXT NOT NULL,
                    intent_id TEXT NOT NULL,
                    intent_digest TEXT NOT NULL,
                    approval_id TEXT NOT NULL,
                    reservation_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    available_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_account_state (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    seed_equity REAL NOT NULL,
                    cash_balance REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    fees_paid REAL NOT NULL,
                    funding_pnl REAL NOT NULL,
                    equity_peak REAL NOT NULL,
                    peak_sanity_max REAL NOT NULL,
                    peak_guard_reason TEXT NOT NULL,
                    utc_day TEXT,
                    daily_start_equity REAL,
                    last_equity REAL,
                    last_reduced_at TEXT
                );
                CREATE TABLE IF NOT EXISTS shadow_account_positions (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    average_entry_price REAL NOT NULL,
                    position_version INTEGER NOT NULL DEFAULT 0,
                    peak_favorable_price REAL,
                    tp1_consumed_at TEXT,
                    tp1_residual_floor REAL,
                    charter_json TEXT,
                    charter_digest TEXT,
                    conformance_trough REAL
                );
                CREATE TABLE IF NOT EXISTS shadow_account_fills (
                    event_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    position_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    price REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    fee_quote REAL NOT NULL,
                    initial_risk_cash REAL NOT NULL,
                    allocated_entry_fee_quote REAL NOT NULL,
                    net_pnl REAL,
                    net_r REAL,
                    observed_at TEXT NOT NULL,
                    available_at TEXT,
                    liquidity_role TEXT,
                    simulated_fee_quote REAL,
                    allocated_funding_quote REAL NOT NULL DEFAULT 0,
                    close_reason TEXT,
                    fill_risk_drift REAL
                    ,slippage_bps REAL
                    ,source_frame_id TEXT
                    ,book_observed_at TEXT
                    ,book_available_at TEXT
                    ,benchmark_price REAL
                    ,book_digest TEXT
                    ,book_best_bid REAL
                    ,book_best_ask REAL
                    ,economics_digest TEXT
                    ,funding_complete INTEGER NOT NULL DEFAULT 0
                    ,base_allocated_funding_quote REAL
                    ,base_net_pnl REAL
                    ,base_net_r REAL
                    ,base_economics_digest TEXT
                    ,base_funding_complete INTEGER
                    ,visible_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_shadow_fills_unsealed
                    ON shadow_account_fills (visible_at) WHERE visible_at IS NULL;
                -- S12: ``passive_entry_execution_samples`` 가 종결 maker 주문마다 같은
                -- client_order_id 의 taker 폴백 체결을 찾는다. 이 인덱스가 없으면 그 조인이
                -- 행마다 전체 체결 원장을 훑어 P x F 가 되고, 그것을 **진입 tick 마다** 한다
                -- (원장은 계속 자란다 = 시간이 갈수록 느려지는 결정 경로). ``client_order_id``
                -- 는 최초 CREATE TABLE 부터 있던 컬럼이라 마이그레이션 순서 의존이 없다
                -- (close_reason 인덱스가 부팅사고를 낸 그 함정과 다르다).
                CREATE INDEX IF NOT EXISTS idx_shadow_fills_client_order
                    ON shadow_account_fills (client_order_id, liquidity_role, observed_at);
                CREATE TABLE IF NOT EXISTS binding_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cell_key TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reasons TEXT NOT NULL,
                    arming_state TEXT NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS binding_telemetry_effects (
                    approval_id TEXT PRIMARY KEY,
                    telemetry_id INTEGER NOT NULL UNIQUE,
                    FOREIGN KEY(telemetry_id) REFERENCES binding_telemetry(id)
                );
                -- Funding settlement accrual (paper-shadow perpetual funding, Slice-5). ``accrual``
                -- holds ONE baseline grid per open position (the 8h-settlement window it was first
                -- observed in — boundaries at or before it are never charged, so a position opened
                -- mid-window is not back-billed for a settlement it may have opened after / that
                -- predates this feature). ``settlements`` is the per-boundary idempotent ledger:
                -- PRIMARY KEY(position_id, settlement_grid) makes a re-observed boundary an
                -- INSERT-OR-IGNORE no-op (crash-safe), and SUM(funding_amount) per position is the
                -- signed funding folded into the closing fill's net_pnl.
                CREATE TABLE IF NOT EXISTS shadow_funding_accrual (
                    position_id TEXT PRIMARY KEY,
                    baseline_grid INTEGER NOT NULL,
                    established_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_funding_settlements (
                    position_id TEXT NOT NULL,
                    settlement_grid INTEGER NOT NULL,
                    funding_amount REAL NOT NULL,
                    mark REAL NOT NULL,
                    funding_rate REAL NOT NULL,
                    observed_at TEXT NOT NULL,
                    settlement_at TEXT,
                    available_at TEXT,
                    written_at TEXT,
                    source_digest TEXT,
                    visible_at REAL,
                    PRIMARY KEY (position_id, settlement_grid)
                );
                CREATE TABLE IF NOT EXISTS position_cash_observations_v1 (
                    observation_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    attempted_at REAL NOT NULL,
                    available_at REAL NOT NULL,
                    written_at REAL NOT NULL,
                    visible_at REAL,
                    payload_json TEXT NOT NULL,
                    payload_digest TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cash_observation_position
                    ON position_cash_observations_v1(position_id, attempted_at);
                CREATE INDEX IF NOT EXISTS idx_cash_observation_unsealed
                    ON position_cash_observations_v1(visible_at) WHERE visible_at IS NULL;
                CREATE INDEX IF NOT EXISTS idx_cash_source_fills
                    ON shadow_account_fills(position_id, observed_at);
                CREATE INDEX IF NOT EXISTS idx_cash_source_orders
                    ON execution_order_facts(scenario_id, leg_id, symbol, position_side);
                CREATE INDEX IF NOT EXISTS idx_cash_source_effects
                    ON effect_transitions_v1(client_order_id, event_observed_at);
                CREATE TABLE IF NOT EXISTS shadow_funding_coverage_v1 (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    interval_hours INTEGER NOT NULL,
                    anchor_settlement_at TEXT NOT NULL,
                    schedule_digest TEXT NOT NULL,
                    schedule_available_at TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    checked_through TEXT NOT NULL,
                    expected_grids_json TEXT NOT NULL,
                    complete INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    visible_at REAL
                );
                CREATE TABLE IF NOT EXISTS shadow_fill_economics_revisions_v1 (
                    revision_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    position_id TEXT NOT NULL,
                    prior_economics_digest TEXT,
                    economics_digest TEXT NOT NULL,
                    allocated_funding_quote REAL NOT NULL,
                    net_pnl REAL,
                    net_r REAL,
                    funding_complete INTEGER NOT NULL,
                    source_settlement_digest TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    written_at TEXT NOT NULL,
                    visible_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_fill_economics_revisions_unsealed
                    ON shadow_fill_economics_revisions_v1 (visible_at) WHERE visible_at IS NULL;
                -- S7 SignalFlow arrivals (설계 §5.2-5): the fresh scenarios that arrived while a
                -- position was open. ONE row per (position, scenario evidence); the PK is the dedup.
                -- Read by NOTHING on a decision path in this slice — the census below feeds the
                -- decision journal only (S8 is the consumer).
                --
                -- 🔴 BOUNDED BY THREE RULES, all in this file (§8.3-5 — this is the highest row-rate
                -- table in the tree and an unbounded observation plane is what stalled the bot on
                -- 2026-07-25): (1) ``expires_at`` is ALWAYS finite (available_at + the position's
                -- charter window) and ``reap_signal_arrivals`` deletes past it in ONE indexed SQL
                -- statement; (2) the same reaper drops rows whose position is no longer open;
                -- (3) the full-close path deletes the position's rows in the SAME transaction as its
                -- position row (``record_execution``), exactly like the funding ledger.
                --
                -- Clocks are REAL epoch seconds (UTC), not ISO text, because the window filter and
                -- the reaper MUST be expressible as SQL range predicates — the alternative (parsing
                -- rows in Python inside a write lock) is the measured root cause of the
                -- ``scenario_store`` stall. Same convention as ``infra/flow_observations``.
                CREATE TABLE IF NOT EXISTS position_signal_arrivals (
                    position_id TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    scenario_id TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    observed_at REAL NOT NULL,
                    available_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    regime TEXT,
                    PRIMARY KEY (position_id, evidence_digest)
                );
                CREATE INDEX IF NOT EXISTS idx_signal_arrivals_window
                    ON position_signal_arrivals (position_id, available_at);
                CREATE INDEX IF NOT EXISTS idx_signal_arrivals_expiry
                    ON position_signal_arrivals (expires_at);
                -- Exit-lane protective evaluation watermark (2026-07-27 gap-through fix). ONE row
                -- per open position: ``evaluated_through`` is the close_time of the last CLOSED bar
                -- the position's protective bracket was run against WITHOUT a trigger, at
                -- ``timeframe``. The exit lane resumes from it, so an observation gap longer than
                -- the snapshot's bounded kline window is back-filled instead of silently skipped —
                -- the measured defect: three protective stops filled at the resumed bar's
                -- gap-through OPEN (0.20~0.32% worse than the resting stop) because the bars that
                -- really crossed the stop had already fallen out of the window.
                --
                -- Bounded exactly like the funding ledger: the row is deleted in the SAME
                -- transaction as the position row on a full close, so the table grows with the OPEN
                -- position set, never with history (the 2026-07-25 accumulation class).
                CREATE TABLE IF NOT EXISTS protective_eval_watermarks (
                    position_id TEXT PRIMARY KEY,
                    timeframe TEXT NOT NULL,
                    evaluated_through TEXT NOT NULL
                );
                -- maker 캠페인 슬라이스 C (2026-08-05, 설계 SSOT = 01_flow_V3/07_execute/
                -- MAKER_WIRING_DESIGN.md §③): resting maker 진입의 tape-누적 상태.
                -- execution_projections(체결 사실 축)와 별개인 이유 — queue cursor·acceptance
                -- book·잔여 큐는 어떤 기존 축에도 없고, 체결 사실은 계속 execution_events/
                -- projections 가 소유한다(이중화 금지: 이 테이블은 큐 상태만).
                CREATE TABLE IF NOT EXISTS passive_order_projections (
                    client_order_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    requested_quantity REAL NOT NULL,
                    limit_price REAL NOT NULL,
                    accepted_at TEXT NOT NULL,
                    deadline TEXT NOT NULL,
                    book_frame_id TEXT NOT NULL,
                    queue_ahead_quantity REAL NOT NULL,
                    effective_queue_remaining REAL NOT NULL,
                    cumulative_filled_quantity REAL NOT NULL,
                    worst_markout_bps REAL,
                    last_aggregate_id INTEGER,
                    last_event_time TEXT,
                    coverage_as_of TEXT NOT NULL,
                    working INTEGER NOT NULL,
                    terminal_reason TEXT,
                    terminal_available_at TEXT,
                    terminal_visible_at REAL,
                    version INTEGER NOT NULL,
                    coverage_state TEXT NOT NULL DEFAULT 'ok',
                    conflict_kind TEXT,
                    conflict_expected_aggregate_id INTEGER,
                    conflict_observed_aggregate_id INTEGER,
                    conflict_target_aggregate_id INTEGER,
                    cancel_requested_at TEXT,
                    cancel_reason TEXT,
                    wait_loss_budget_quote REAL
                );
                -- Operator requests are immutable commands. Runtime lanes apply them only while
                -- holding the normal effect-outbox fence; the outcome is committed with the
                -- economic mutation, never inferred from a staged request.
                CREATE TABLE IF NOT EXISTS passive_conflict_resolution_requests (
                    command_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    expected_version INTEGER NOT NULL,
                    expected_coverage_state TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    operator_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    ack_unknown_fills INTEGER NOT NULL DEFAULT 0,
                    payload_digest TEXT NOT NULL,
                    proof_state_json TEXT,
                    proof_coverage_as_of TEXT,
                    proof_digest TEXT,
                    proof_aggregates_json TEXT,
                    proof_proven_through_aggregate_id INTEGER,
                    proof_terminal_reason TEXT,
                    state TEXT NOT NULL DEFAULT 'pending'
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_passive_pending_resolution
                ON passive_conflict_resolution_requests(client_order_id)
                WHERE state = 'pending';
                CREATE TABLE IF NOT EXISTS passive_conflict_resolution_outcomes (
                    command_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    result TEXT NOT NULL,
                    prior_version INTEGER NOT NULL,
                    resulting_version INTEGER NOT NULL,
                    proof_digest TEXT,
                    applied_at TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    owner_fencing_token INTEGER NOT NULL
                );
                """
            )
            install_capture_receipt_schema(connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                reservation_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(risk_reservations)"
                    )
                }
                if "expires_at" not in reservation_columns:
                    # Existing rows intentionally remain NULL: historical
                    # reservations have no trustworthy expiry evidence.
                    connection.execute(
                        "ALTER TABLE risk_reservations ADD COLUMN expires_at TEXT"
                    )
                if "residual_risk_cash" not in reservation_columns:
                    # maker E (C2): PARTIALLY_CONSUMED 의 잔여 cap 회계 3축. NULL = 전액
                    # (RESERVED 등 비-partial 상태의 기존/신규 행 전부) — cap SUM 은
                    # COALESCE(residual_*, 전액) 을 집계하므로 기존 거동 byte-identical.
                    for residual_column in (
                        "residual_risk_cash",
                        "residual_notional",
                        "residual_initial_margin",
                    ):
                        connection.execute(
                            "ALTER TABLE risk_reservations "
                            f"ADD COLUMN {residual_column} REAL"
                        )
                columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(effect_outbox)"
                    )
                }
                if "claimed_at" not in columns:
                    connection.execute(
                        "ALTER TABLE effect_outbox ADD COLUMN claimed_at TEXT"
                    )
                if "action" not in columns:
                    connection.execute(
                        "ALTER TABLE effect_outbox ADD COLUMN action TEXT"
                    )
                projection_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(execution_projections)"
                    )
                }
                if "active_protection_quantities" not in projection_columns:
                    connection.execute(
                        "ALTER TABLE execution_projections "
                        "ADD COLUMN active_protection_quantities TEXT NOT NULL DEFAULT '[]'"
                    )
                    # The old scalar does not identify which stop is still active.
                    # Treat ambiguous migrated protection as lost until re-armed.
                    connection.execute(
                        "UPDATE execution_projections SET protected_quantity = 0 "
                        "WHERE protected_quantity > 0"
                    )
                if "retired_protection_ids" not in projection_columns:
                    connection.execute(
                        "ALTER TABLE execution_projections "
                        "ADD COLUMN retired_protection_ids TEXT NOT NULL DEFAULT '[]'"
                    )
                if "close_position" not in projection_columns:
                    connection.execute(
                        "ALTER TABLE execution_projections "
                        "ADD COLUMN close_position INTEGER NOT NULL DEFAULT 0"
                    )
                    connection.execute(
                        """
                        UPDATE execution_projections
                        SET close_position = 1
                        WHERE client_order_id IN (
                            SELECT client_order_id FROM effect_outbox
                            WHERE action = ?
                        )
                        """,
                        (OrderAction.PROTECT.value,),
                    )
                if "last_observed_at" not in projection_columns:
                    connection.execute(
                        "ALTER TABLE execution_projections ADD COLUMN last_observed_at TEXT"
                    )
                passive_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(passive_order_projections)"
                    )
                }
                if "coverage_state" not in passive_columns:
                    # maker E: tape 무결성 상태 축. C1 이 만든 기존 테이블은 conflict 개념이
                    # 없었으므로 'ok' 백필이 정확하다(과거 행은 전부 정상 tape 로 전진했다).
                    connection.execute(
                        "ALTER TABLE passive_order_projections "
                        "ADD COLUMN coverage_state TEXT NOT NULL DEFAULT 'ok'"
                    )
                for column, sql_type in (
                    ("conflict_kind", "TEXT"),
                    ("conflict_expected_aggregate_id", "INTEGER"),
                    ("conflict_observed_aggregate_id", "INTEGER"),
                    ("conflict_target_aggregate_id", "INTEGER"),
                    ("cancel_requested_at", "TEXT"),
                    ("cancel_reason", "TEXT"),
                    ("terminal_available_at", "TEXT"),
                    ("terminal_visible_at", "REAL"),
                    ("wait_loss_budget_quote", "REAL"),
                ):
                    if column not in passive_columns:
                        connection.execute(
                            f"ALTER TABLE passive_order_projections ADD COLUMN {column} {sql_type}"
                        )
                request_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(passive_conflict_resolution_requests)"
                    )
                }
                if "ack_unknown_fills" not in request_columns:
                    connection.execute(
                        "ALTER TABLE passive_conflict_resolution_requests "
                        "ADD COLUMN ack_unknown_fills INTEGER NOT NULL DEFAULT 0"
                    )
                if "proof_aggregates_json" not in request_columns:
                    connection.execute(
                        "ALTER TABLE passive_conflict_resolution_requests "
                        "ADD COLUMN proof_aggregates_json TEXT"
                    )
                fact_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(execution_order_facts)"
                    )
                }
                if "working_type" not in fact_columns:
                    connection.execute(
                        "ALTER TABLE execution_order_facts ADD COLUMN working_type TEXT "
                        "NOT NULL DEFAULT 'CONTRACT_PRICE'"
                    )
                if "order_quantity" not in fact_columns:
                    connection.execute(
                        "ALTER TABLE execution_order_facts ADD COLUMN order_quantity REAL"
                    )
                    # This backfill belongs to the order_quantity COLUMN CREATION only (grok
                    # REFUTE S1 봉합: an edit had displaced it into the close_reason guard, which
                    # would have rewritten EVERY row from projections on the new column's first
                    # boot — and failed the boot outright on an orphan facts row).
                    connection.execute(
                        """
                        UPDATE execution_order_facts
                        SET order_quantity = (
                            SELECT requested_quantity FROM execution_projections p
                            WHERE p.client_order_id = execution_order_facts.client_order_id
                        )
                        """
                    )
                if "close_reason" not in fact_columns:
                    # B7+B3-① (2026-07-27): WHY a close-side order exists — durable lineage the
                    # calibration cohort (system-event exclusion) and the second-entry read consume.
                    connection.execute(
                        "ALTER TABLE execution_order_facts ADD COLUMN close_reason TEXT"
                    )
                if "initial_risk_cash" not in fact_columns:
                    connection.execute(
                        "ALTER TABLE execution_order_facts ADD COLUMN initial_risk_cash REAL"
                    )
                if "parent_client_order_id" not in fact_columns:
                    connection.execute(
                        "ALTER TABLE execution_order_facts "
                        "ADD COLUMN parent_client_order_id TEXT"
                    )
                if "planned_add_leg_id" not in fact_columns:
                    # Durable per-rung consumption key (42i-g batch-2, S1-2): the SCENARIO planned
                    # add-leg id an 08 ADD order consumes. Legacy/ENTRY rows stay NULL. Append-only;
                    # no CAS/idempotency contract touched.
                    connection.execute(
                        "ALTER TABLE execution_order_facts "
                        "ADD COLUMN planned_add_leg_id TEXT"
                    )
                for name in ("strategy_id", "regime", "style"):
                    if name not in fact_columns:
                        # Legacy rows remain NULL: reconstructing a historical
                        # regime/style now would violate point-in-time binding.
                        connection.execute(
                            f"ALTER TABLE execution_order_facts ADD COLUMN {name} TEXT"
                        )
                for name, sql_type in (
                    ("campaign_dispatch_ref_json", "TEXT"),
                    ("source_decision_id", "TEXT"),
                    ("source_intent_id", "TEXT"),
                    ("source_intent_digest", "TEXT"),
                    ("source_approval_id", "TEXT"),
                    ("source_reservation_id", "TEXT"),
                    ("approved_at", "TEXT"),
                    ("prepared_at", "TEXT"),
                    ("reference_price", "REAL"),
                    ("feasibility_digest", "TEXT"),
                    # S07 (R4 §2-c): the joint allocation an ENTRY/ADD order was approved under, so
                    # the FILL-time re-check can compare it against the allocation current at that
                    # moment (the in-memory approval is not reconstructable after a crash-resume —
                    # same constraint as ``read_approved_stop_price``). Legacy rows stay NULL, which
                    # the reader reports as "no binding recorded", never as "verified".
                    ("allocation_version", "TEXT"),
                    ("distribution_digest", "TEXT"),
                    # S12: 이 주문이 maker/taker 중 어느 쪽으로 갔는지 **그리고 왜**(항별 수치와
                    # 미측정 표기). 05 총비용 비교의 산출을 그대로 찍어 census 가 "어떤 시장
                    # 상태에서 어느 경로가 이겼나"를 SQL 로 셀 수 있게 한다. 관측 전용이라 어떤
                    # digest 에도 들어가지 않고(=저장 digest 전부 byte-identical) 재현 비교에도
                    # 쓰이지 않는다 — 같은 주문을 재생해도 그때의 북은 다른 값이기 때문이다.
                    # 레거시/비교 없이 끝난 주문(하드 거절·관리 주문)은 NULL 로 남는다.
                    ("execution_cost_basis", "TEXT"),
                ):
                    if name not in fact_columns:
                        connection.execute(
                            f"ALTER TABLE execution_order_facts ADD COLUMN {name} {sql_type}"
                        )
                reservation_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(risk_reservations)")
                }
                if "allocation_version" not in reservation_columns:
                    # S07: the allocation a reservation was solved inside — RECORDED ONLY (the cap
                    # re-application in ``prepare`` stays the pre-S07 unscoped MIN; see the note
                    # there on why scoping it would loosen a hard safety line). Legacy rows stay
                    # NULL, which reads as "solved outside an allocation context".
                    connection.execute(
                        "ALTER TABLE risk_reservations ADD COLUMN allocation_version TEXT"
                    )
                outbox_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(effect_outbox)")
                }
                if "kill_epoch" not in outbox_columns:
                    # Durable claim-time kill epoch: the entry-authority epoch the claim
                    # CAS verified equal (monotonic — a trip always advances it). The fill
                    # transaction (record_execution) re-reads the live authority and aborts
                    # if the epoch advanced in the claim->fill window, closing the kill
                    # TOCTOU. Legacy rows stay NULL (their entry already resolved).
                    connection.execute(
                        "ALTER TABLE effect_outbox ADD COLUMN kill_epoch INTEGER"
                    )
                fill_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(shadow_account_fills)"
                    )
                }
                for name, declaration in (
                    ("initial_risk_cash", "REAL NOT NULL DEFAULT 0"),
                    ("allocated_entry_fee_quote", "REAL NOT NULL DEFAULT 0"),
                    ("net_pnl", "REAL"),
                    ("net_r", "REAL"),
                    ("liquidity_role", "TEXT"),
                    ("simulated_fee_quote", "REAL"),
                    # Slice-5 funding: the signed perpetual funding allocated to THIS closing fill
                    # (0 for entry/add and for legacy rows — funding never accrued for them).
                    ("allocated_funding_quote", "REAL NOT NULL DEFAULT 0"),
                    # B7+B3-①: the close-side lineage copied from the order facts at fill time.
                    ("close_reason", "TEXT"),
                    # 2026-07-28 진입 리스크-드리프트 계측: realized/budgeted per-unit entry risk for a
                    # risk-INCREASING fill (NULL on close-side rows and wherever the approval row
                    # carries no usable stop — a NULL means "not measurable", never "1.0").
                    ("fill_risk_drift", "REAL"),
                    # Physical/source knowledge clock. Legacy NULL rows remain distinguishable and
                    # cannot be promoted to point-in-time evidence by inventing a backfill clock.
                    ("available_at", "TEXT"),
                    ("slippage_bps", "REAL"),
                    ("source_frame_id", "TEXT"),
                    ("book_observed_at", "TEXT"),
                    ("book_available_at", "TEXT"),
                    ("benchmark_price", "REAL"),
                    ("book_digest", "TEXT"),
                    # E-6 (2026-09-03): top-of-book of the executing book. NULL on legacy rows
                    # and on every non-taker fill — a NULL means "not recorded", never "no
                    # spread". Observation metadata only: deliberately absent from
                    # ``economics_digest`` so two fills with identical economics keep one digest.
                    ("book_best_bid", "REAL"),
                    ("book_best_ask", "REAL"),
                    ("economics_digest", "TEXT"),
                    ("funding_complete", "INTEGER NOT NULL DEFAULT 0"),
                    # Immutable birth economics.  The compatibility projection above may advance
                    # after a late exact funding settlement, but PIT readers must still be able to
                    # reconstruct what was knowable before that revision became available.
                    ("base_allocated_funding_quote", "REAL"),
                    ("base_net_pnl", "REAL"),
                    ("base_net_r", "REAL"),
                    ("base_economics_digest", "TEXT"),
                    ("base_funding_complete", "INTEGER"),
                    ("visible_at", "REAL"),
                ):
                    if name not in fill_columns:
                        connection.execute(
                            f"ALTER TABLE shadow_account_fills ADD COLUMN {name} {declaration}"
                        )
                connection.execute(
                    "UPDATE shadow_account_fills SET "
                    "base_allocated_funding_quote = allocated_funding_quote, "
                    "base_net_pnl = net_pnl, base_net_r = net_r, "
                    "base_economics_digest = economics_digest, "
                    "base_funding_complete = funding_complete "
                    "WHERE base_allocated_funding_quote IS NULL "
                    "OR base_economics_digest IS NULL OR base_funding_complete IS NULL"
                )
                # Legacy/unchecked close rows have no defensible exact-funding coverage proof.
                # Keep them readable, but never promote them as complete merely because the old
                # schema defaulted this bit to one.  A checked close always writes a completed
                # funding window in the same transaction, including the legitimate zero-boundary
                # case.
                connection.execute(
                    "UPDATE shadow_account_fills SET funding_complete = 0, "
                    "base_funding_complete = 0 "
                    "WHERE action IN (?, ?) AND NOT EXISTS ("
                    "SELECT 1 FROM shadow_funding_coverage_v1 w "
                    "WHERE w.position_id = shadow_account_fills.position_id "
                    "AND w.complete = 1)",
                    (OrderAction.REDUCE.value, OrderAction.PROTECT.value),
                )
                # 2026-07-27 라이브 부팅사고 봉합: this index MUST be created AFTER the
                # close_reason column migration above. It originally lived in _initialize's
                # CREATE-TABLE script, which is a no-op on a pre-lineage LIVE database — the
                # index then referenced a column that did not exist yet and the store (and the
                # whole bot) died at boot. Fresh databases (= every test fixture) got the column
                # inside CREATE TABLE, which is exactly why the suite never saw it.
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_shadow_fills_close_reason "
                    "ON shadow_account_fills (close_reason, observed_at)"
                )
                funding_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(shadow_funding_settlements)"
                    )
                }
                for name in ("settlement_at", "available_at", "written_at", "source_digest"):
                    if name not in funding_columns:
                        connection.execute(
                            f"ALTER TABLE shadow_funding_settlements ADD COLUMN {name} TEXT"
                        )
                for table in ("shadow_funding_settlements", "shadow_funding_coverage_v1"):
                    columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                    if "visible_at" not in columns:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN visible_at REAL")
                    connection.execute(
                        f"CREATE INDEX IF NOT EXISTS idx_{table}_unsealed "
                        f"ON {table}(visible_at) WHERE visible_at IS NULL"
                    )
                connection.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_shadow_funding_exact_source "
                    "ON shadow_funding_settlements(position_id, source_digest) "
                    "WHERE source_digest IS NOT NULL"
                )
                transition_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(effect_transitions_v1)"
                    )
                }
                if "transition_ordinal" not in transition_columns:
                    connection.execute(
                        "ALTER TABLE effect_transitions_v1 ADD COLUMN transition_ordinal INTEGER"
                    )
                if "visible_at" not in transition_columns:
                    connection.execute(
                        "ALTER TABLE effect_transitions_v1 ADD COLUMN visible_at REAL"
                    )
                revision_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(shadow_fill_economics_revisions_v1)"
                    )
                }
                if "visible_at" not in revision_columns:
                    connection.execute(
                        "ALTER TABLE shadow_fill_economics_revisions_v1 "
                        "ADD COLUMN visible_at REAL"
                    )
                connection.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_effect_transition_ordinal "
                    "ON effect_transitions_v1(client_order_id, transition_ordinal) "
                    "WHERE transition_ordinal IS NOT NULL"
                )
                shadow_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(shadow_account_state)"
                    )
                }
                if "last_equity" not in shadow_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_state ADD COLUMN last_equity REAL"
                    )
                if "last_reduced_at" not in shadow_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_state ADD COLUMN last_reduced_at TEXT"
                    )
                if "peak_sanity_max" not in shadow_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_state ADD COLUMN peak_sanity_max REAL"
                    )
                    connection.execute(
                        "UPDATE shadow_account_state SET peak_sanity_max = ? "
                        "WHERE peak_sanity_max IS NULL",
                        (self._shadow_peak_sanity_max,),
                    )
                # 42i-a R/MFE ledger: durable per-position tracking material. Legacy rows keep the
                # conservative defaults — version 0 (a pre-CAS position, matched only by a fresh v0
                # frame), NULL peak (the lifecycle reducer abstains on an unknown high), NULL
                # tp1_consumed_at (TP1 may still fire, the prior behavior — never a false suppress).
                position_columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(shadow_account_positions)"
                    )
                }
                if "position_version" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions "
                        "ADD COLUMN position_version INTEGER NOT NULL DEFAULT 0"
                    )
                if "peak_favorable_price" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions "
                        "ADD COLUMN peak_favorable_price REAL"
                    )
                if "tp1_consumed_at" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions "
                        "ADD COLUMN tp1_consumed_at TEXT"
                    )
                # #6 TP1 durable target floor: the open quantity a TP1 partial must RETAIN (the
                # runner). NULL until the FIRST TP1 partial pins it (first-write-wins), so a legacy
                # row / a position that never TP1-partialed reads None and the cap is inert.
                if "tp1_residual_floor" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions "
                        "ADD COLUMN tp1_residual_floor REAL"
                    )
                # S1 per-position management charter (설계 §4.4). Deliberately on the POSITION row and
                # not on ``scenarios``: that table is reaper-eligible, and a reaped row already takes
                # ``exit_policy``/``invalidation``/TP1/deadlines down with it — the same trap that made
                # a closed position's birth cell unjoinable (0/108) until the axes were stamped at
                # decision time. A legacy row keeps NULL = "no charter", which every consumer must read
                # as "use the global book value"; that fallback path is the same code path as the
                # identity-normalizer degenerate check, so it is exercised by construction.
                if "charter_json" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions ADD COLUMN charter_json TEXT"
                    )
                # S9 outlook conformance trough (설계 §6.3): monotone-MIN extremum, NULL until the
                # first composed fold. Same row as the peak it twins (position-scoped observation).
                if "conformance_trough" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions ADD COLUMN conformance_trough REAL"
                    )
                arrival_columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(position_signal_arrivals)"
                    )
                }
                # S8 잔여 봉합: the regime the arrival was recorded under — aligns the census
                # numerator's conditioning with the λ̂ expectation's (검수 S2 axis mismatch).
                # Legacy rows stay NULL; a regime-conditioned census excludes them.
                if arrival_columns and "regime" not in arrival_columns:
                    connection.execute(
                        "ALTER TABLE position_signal_arrivals ADD COLUMN regime TEXT"
                    )
                if "charter_digest" not in position_columns:
                    connection.execute(
                        "ALTER TABLE shadow_account_positions ADD COLUMN charter_digest TEXT"
                    )
                approval_columns = {
                    row["name"]: row
                    for row in connection.execute(
                        "PRAGMA table_info(effect_approvals)"
                    )
                }
                if approval_columns["reservation_id"]["notnull"]:
                    # Legacy schema pinned reservation_id NOT NULL; the management
                    # lane stores NULL, and SQLite cannot drop the constraint in
                    # place — rebuild the table. The drop/rename requires FK
                    # enforcement off; pin it rather than rely on the default.
                    connection.execute("PRAGMA foreign_keys=OFF")
                    connection.execute(
                        """
                        CREATE TABLE effect_approvals_migrated (
                            approval_id TEXT PRIMARY KEY,
                            client_order_id TEXT NOT NULL UNIQUE,
                            payload_digest TEXT NOT NULL,
                            reservation_id TEXT UNIQUE,
                            state TEXT NOT NULL,
                            reason TEXT NOT NULL,
                            FOREIGN KEY (reservation_id) REFERENCES risk_reservations(reservation_id)
                        )
                        """
                    )
                    connection.execute(
                        """
                        INSERT INTO effect_approvals_migrated (
                            approval_id, client_order_id, payload_digest,
                            reservation_id, state, reason
                        )
                        SELECT approval_id, client_order_id, payload_digest,
                               reservation_id, state, reason
                        FROM effect_approvals
                        """
                    )
                    connection.execute("DROP TABLE effect_approvals")
                    connection.execute(
                        "ALTER TABLE effect_approvals_migrated RENAME TO effect_approvals"
                    )
                # A legacy reservation-bound effect can only be risk-increasing.
                # ENTRY and ADD share all three current action consumers, so ENTRY
                # is a lossless conservative backfill for rows created before the
                # action column existed. Reservation-free management rows remain
                # unknown until their ApprovedOrder replays or claims them.
                connection.execute(
                    """
                    UPDATE effect_outbox
                    SET action = ?
                    WHERE action IS NULL
                      AND approval_id IN (
                          SELECT approval_id FROM effect_approvals
                          WHERE reservation_id IS NOT NULL
                      )
                    """,
                    (OrderAction.ENTRY.value,),
                )
                # I3b-a convergence: durable rows written before the atomic
                # DENIED-release / terminal-transition wiring must converge to
                # the states the live path now guarantees. Every rule is
                # guarded on RESERVED, so reruns are idempotent no-ops and
                # management approvals (NULL reservation_id) are never touched.
                connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE state = ?
                      AND reservation_id IN (
                          SELECT a.reservation_id
                          FROM effect_approvals a
                          JOIN effect_outbox o ON o.approval_id = a.approval_id
                          WHERE a.reservation_id IS NOT NULL
                            AND o.state = ?
                      )
                    """,
                    (
                        ReservationState.RELEASED.value,
                        ReservationState.RESERVED.value,
                        EffectState.DENIED.value,
                    ),
                )
                connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE state = ?
                      AND reservation_id IN (
                          SELECT a.reservation_id
                          FROM effect_approvals a
                          JOIN execution_projections p
                            ON p.client_order_id = a.client_order_id
                          WHERE a.reservation_id IS NOT NULL
                            AND p.status = ?
                      )
                    """,
                    (
                        ReservationState.CONSUMED.value,
                        ReservationState.RESERVED.value,
                        ExecutionStatus.FILLED.value,
                    ),
                )
                connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE state = ?
                      AND reservation_id IN (
                          SELECT a.reservation_id
                          FROM effect_approvals a
                          JOIN execution_projections p
                            ON p.client_order_id = a.client_order_id
                          WHERE a.reservation_id IS NOT NULL
                            AND p.status IN (?, ?, ?)
                            AND p.cumulative_filled_quantity = 0
                      )
                    """,
                    (
                        ReservationState.RELEASE_PENDING.value,
                        ReservationState.RESERVED.value,
                        ExecutionStatus.CANCELED.value,
                        ExecutionStatus.REJECTED.value,
                        ExecutionStatus.EXPIRED.value,
                    ),
                )
                # M10 (2026-07-26) per-position lookup index. ``execution_order_facts`` and
                # ``effect_outbox`` are append-only and grow without bound, and the per-position reads
                # (``read_pending_exit_effect`` on EVERY manage tick, ``count_unknown_orders_for_position``,
                # ``read_position_funded_orders``, ``filled_add_rung_ids``) all filter on this exact
                # 4-tuple. Without the index each is an O(rows) scan per position per tick — the same
                # class of degradation that stalled the bot through scenario_store on 2026-07-25. Pure
                # additive DDL: no row is rewritten and no query semantics change.
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_order_facts_position
                        ON execution_order_facts (
                            scenario_id, leg_id, symbol, position_side
                        )
                    """
                )
                AuthorityVersionStore.initialize_schema(connection)
                install_campaign_schema(connection)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO shadow_account_state (
                        singleton_id, seed_equity, cash_balance, realized_pnl,
                        fees_paid, funding_pnl, equity_peak, peak_sanity_max,
                        peak_guard_reason, utc_day, daily_start_equity
                    ) VALUES (1, ?, ?, 0, 0, 0, ?, ?, '', NULL, NULL)
                    """,
                    (
                        self._shadow_seed_equity,
                        self._shadow_seed_equity,
                        self._shadow_seed_equity,
                        self._shadow_peak_sanity_max,
                    ),
                )
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _active_reservation_filter() -> tuple[str, str]:
        return (ReservationState.RELEASED.value, ReservationState.CONSUMED.value)

    def reap_expired_reservations(self, now: datetime) -> int:
        """Release expired reservations for entries that can no longer fill.

        Two disjoint leak classes, both keyed on the reservation's own ``expires_at``
        (the frame-independent bound set at prepare = min(intent, edge, feasibility,
        bracket, now+5s), so an expired reservation means the entry window has lapsed):

          * READY (never claimed) — a crash landed between the prepare and claim commits
            (the DEFERRED outcome), leaving a prepared-but-unclaimed reservation. Its
            order clock is unreproducible, so it can never be claimed; released here.
          * CLAIMED (claimed but never filled) — a crash landed between the claim commit
            and the fill. If downtime outran the intent TTL, ``reap_intents`` pruned the
            intent, so no later tick can resume the fill; the RESERVED cap would leak
            forever. A resume of an expired reservation is a *late* fill (forbidden), so
            releasing here is correct and the resume gate (``resume_entry_or_abandon``)
            abandons any still-live intent whose reservation was released. A filled entry
            already drove its reservation to CONSUMED, so only unfilled claims are RESERVED.

        A durable passive order is excluded from both classes while its outbox is CLAIMED.
        Its public tape can contain an historical fill that has not yet reached the economic
        projection, especially while coverage is conflicted. Expiry is not evidence of zero
        fill there; releasing the cap would both permit risk reuse and make a later verified
        fill unrecordable. The passive settlement/resolution path owns the eventual
        RELEASED/CONSUMED transition.

        The RESERVED -> RELEASED transition is guarded (idempotent no double release).
        """

        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            candidates = connection.execute(
                """
                SELECT r.reservation_id, r.expires_at, a.client_order_id
                FROM risk_reservations r
                JOIN effect_approvals a
                  ON a.reservation_id = r.reservation_id
                JOIN effect_outbox o
                  ON o.approval_id = a.approval_id
                WHERE r.state = ?
                  AND r.expires_at IS NOT NULL
                  AND o.state IN (?, ?)
                  AND NOT EXISTS (
                      SELECT 1 FROM passive_order_projections pp
                      WHERE pp.client_order_id = a.client_order_id
                  )
                """,
                (
                    ReservationState.RESERVED.value,
                    EffectState.READY.value,
                    EffectState.CLAIMED.value,
                ),
            ).fetchall()
            expired_rows = []
            for row in candidates:
                expires_at = datetime.fromisoformat(row["expires_at"])
                if expires_at.tzinfo is None or expires_at.utcoffset() is None:
                    raise ValueError("stored reservation expiry must be timezone-aware")
                if expires_at < now:
                    expired_rows.append(row)
            released = 0
            for row in expired_rows:
                updated = connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE reservation_id = ? AND state = ?
                    """,
                    (
                        ReservationState.RELEASED.value,
                        row["reservation_id"],
                        ReservationState.RESERVED.value,
                    ),
                ).rowcount
                if updated == 1:
                    self._append_operational_transition(
                        connection,
                        entity_kind="reservation",
                        entity_id=row["reservation_id"],
                        client_order_id=row["client_order_id"],
                        from_state=ReservationState.RESERVED.value,
                        to_state=ReservationState.RELEASED.value,
                        reason="reservation_expired",
                        available_at=now,
                    )
                released += updated
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "reap_expired_reservations")
            return released
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    # -- maker 캠페인 슬라이스 C: durable passive(maker) 주문 projection ----------------------
    # 설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §③. 이 store 는 큐 상태의
    # 진실만 소유한다 — 체결 사실(delta fill)은 소비자(슬라이스 E)가 기존 record_execution
    # 계약으로 execution_events/projections 에 기록한다(사실 축 이중화 금지).

    def accept_passive_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: Side,
        requested_quantity: float,
        limit_price: float,
        accepted_at: datetime,
        deadline: datetime,
        book_frame_id: str,
        state: "PassiveTapeState",
        wait_loss_budget_quote: float | None = None,
    ) -> bool:
        """Resting maker 진입의 durable accept — 멱등(같은 payload 재시도 = no-op False).

        같은 ``client_order_id`` 에 **다른** payload 는 crash-replay 분기라 ValueError
        (outbox 의 payload_digest 충돌 계약과 같은 도리). 숫자형 wait 예산도 수락 payload 의
        일부이며, None(legacy/미측정/p=1)을 0 이나 현재 통계로 백필하지 않는다. 최초 삽입만 True."""
        client_order_id = client_order_id.strip()
        if not client_order_id:
            raise ValueError("client_order_id must be non-empty")
        if not isinstance(side, Side):
            raise ValueError("side must be a Side")
        if not math.isfinite(requested_quantity) or requested_quantity <= 0:
            raise ValueError("requested_quantity must be finite and positive")
        if not math.isfinite(limit_price) or limit_price <= 0:
            raise ValueError("limit_price must be finite and positive")
        if wait_loss_budget_quote is not None and (
            isinstance(wait_loss_budget_quote, bool)
            or not isinstance(wait_loss_budget_quote, (int, float))
            or not math.isfinite(wait_loss_budget_quote)
            or wait_loss_budget_quote < 0
        ):
            raise ValueError("wait_loss_budget_quote must be finite and non-negative")
        for name, value in (("accepted_at", accepted_at), ("deadline", deadline)):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")
        if deadline <= accepted_at:
            raise ValueError("deadline must follow accepted_at")
        book_frame_id = book_frame_id.strip()
        if not book_frame_id:
            raise ValueError("book_frame_id must be non-empty")
        if state.filled_quantity != 0.0 or state.last_aggregate_id is not None:
            raise ValueError("accept requires a fresh (pre-tape) passive state")
        values = (
            client_order_id,
            symbol.strip().upper(),
            side.value,
            requested_quantity,
            limit_price,
            accepted_at.astimezone(timezone.utc).isoformat(),
            deadline.astimezone(timezone.utc).isoformat(),
            book_frame_id,
            state.effective_queue_remaining,
            state.effective_queue_remaining,
            0.0,
            None,
            None,
            None,
            accepted_at.astimezone(timezone.utc).isoformat(),
            1,
            None,
            0,
            wait_loss_budget_quote,
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM passive_order_projections WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
            if existing is not None:
                same = (
                    existing["symbol"] == values[1]
                    and existing["side"] == values[2]
                    and float(existing["requested_quantity"]) == values[3]
                    and float(existing["limit_price"]) == values[4]
                    and existing["accepted_at"] == values[5]
                    and existing["deadline"] == values[6]
                    and existing["book_frame_id"] == values[7]
                    and existing["wait_loss_budget_quote"] == wait_loss_budget_quote
                )
                connection.execute("COMMIT")
                if not same:
                    raise ValueError(
                        "passive accept replay diverges from the stored acceptance "
                        f"for {client_order_id}"
                    )
                return False
            setup_reason = self._entry_setup_terminal_reason_for_client_order(
                connection, client_order_id, decision_as_of=accepted_at
            )
            if setup_reason is not None:
                raise EntrySetupTerminalConflict(setup_reason)
            authority = AuthorityVersionStore.read_from_connection(connection)
            campaign_reason = self._campaign_dispatch_denial(connection, client_order_id) or order_target_denial(connection,
                client_order_id=client_order_id, decision_at=accepted_at) or campaign_order_budget_denial(connection,
                client_order_id=client_order_id, as_of=accepted_at,
                portfolio_version=authority.portfolio_version)
            if campaign_reason is not None:
                raise ApprovalConflict(campaign_reason)
            connection.execute(
                """
                INSERT INTO passive_order_projections (
                    client_order_id, symbol, side, requested_quantity, limit_price,
                    accepted_at, deadline, book_frame_id,
                    queue_ahead_quantity, effective_queue_remaining,
                    cumulative_filled_quantity, worst_markout_bps,
                    last_aggregate_id, last_event_time, coverage_as_of,
                    working, terminal_reason, version, wait_loss_budget_quote
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _passive_row(row) -> "PassiveOrderRow":
        return PassiveOrderRow(
            client_order_id=row["client_order_id"],
            symbol=row["symbol"],
            side=Side(row["side"]),
            requested_quantity=float(row["requested_quantity"]),
            limit_price=float(row["limit_price"]),
            accepted_at=datetime.fromisoformat(row["accepted_at"]),
            deadline=datetime.fromisoformat(row["deadline"]),
            book_frame_id=row["book_frame_id"],
            queue_ahead_quantity=float(row["queue_ahead_quantity"]),
            state=PassiveTapeState(
                effective_queue_remaining=float(row["effective_queue_remaining"]),
                filled_quantity=float(row["cumulative_filled_quantity"]),
                worst_markout_bps=(
                    None
                    if row["worst_markout_bps"] is None
                    else float(row["worst_markout_bps"])
                ),
                last_aggregate_id=row["last_aggregate_id"],
                last_event_time=(
                    None
                    if row["last_event_time"] is None
                    else datetime.fromisoformat(row["last_event_time"])
                ),
            ),
            coverage_as_of=datetime.fromisoformat(row["coverage_as_of"]),
            working=bool(row["working"]),
            terminal_reason=row["terminal_reason"],
            version=int(row["version"]),
            coverage_state=row["coverage_state"],
            conflict_kind=row["conflict_kind"],
            conflict_expected_aggregate_id=row["conflict_expected_aggregate_id"],
            conflict_observed_aggregate_id=row["conflict_observed_aggregate_id"],
            conflict_target_aggregate_id=row["conflict_target_aggregate_id"],
            cancel_requested_at=(
                None
                if row["cancel_requested_at"] is None
                else datetime.fromisoformat(row["cancel_requested_at"])
            ),
            cancel_reason=row["cancel_reason"],
            wait_loss_budget_quote=(
                None
                if "wait_loss_budget_quote" not in row.keys() or row["wait_loss_budget_quote"] is None
                else float(row["wait_loss_budget_quote"])
            ),
        )

    def read_passive_order(self, client_order_id: str) -> "PassiveOrderRow | None":
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM passive_order_projections WHERE client_order_id = ?",
                (client_order_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return self._passive_row(row)

    def passive_entry_execution_samples(
        self, symbol: str, *, as_of: datetime
    ) -> tuple[PassiveEntrySample, ...]:
        """종결된 maker 진입 주문의 **원장 사실**(S12 총비용 비교의 유일한 maker 항 원천).

        한 행 = 종결(``working=0``)된 passive 주문 하나. 체결분은 그 행 자신이 갖고 있고
        (``cumulative_filled_quantity`` · ``worst_markout_bps``), 만료 뒤 taker 로 넘어간
        폴백 체결가는 **같은 client_order_id 의 taker 체결**에서 온다(폴백은 새 주문을 만들지
        않는다 — 같은 logical plan). 그 둘의 조인이 곧 "기다려서 얼마를 아꼈고 얼마를 잃었나"다.

        🔴 PIT: 결정 입력이므로 지식 시계를 **양쪽 다** 자른다 — passive 행은
        ``coverage_as_of <= as_of``와 종결 상태를 기록한 ``terminal_available_at <= as_of``를
        함께 확인한다. 과거 tape를 늦게 받은 사실을 coverage 시각으로 소급하지 않는다.
        폴백 체결은 ``observed_at``과 ``available_at`` 모두 잘라낸다. 알려진 종결 기록시각이
        없는 legacy 행·복구 중인 행·불완전 tape를 포기한 행은 비용 표본으로 사용하지 않는다.

        추정·평균·하한은 여기 없다(순수 소비자 = ``learn.effective_n.passive_fill_statistics``).
        """
        normalized = symbol.strip().upper()
        if not normalized:
            raise ValueError("symbol must be non-empty")
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        cut = as_of.astimezone(timezone.utc).isoformat()

        def utc_instant(value: str | None) -> str | None:
            # Fill writers may preserve an aware non-UTC offset. SQLite text order is not
            # instant order; julianday also rounds sub-millisecond boundaries. Preserve exact
            # Python datetime precision and leave unknown/naive knowledge unavailable.
            if value is None:
                return None
            try:
                instant = datetime.fromisoformat(value)
            except (TypeError, ValueError):
                return None
            if instant.tzinfo is None or instant.utcoffset() is None:
                return None
            return instant.astimezone(timezone.utc).isoformat()

        with self._connect() as connection:
            connection.create_function("passive_utc_instant", 1, utc_instant, deterministic=True)
            self._seal_effect_transition_visibility(connection)
            rows = connection.execute(
                """
                SELECT p.client_order_id AS client_order_id,
                       p.side AS side,
                       p.requested_quantity AS requested_quantity,
                       p.cumulative_filled_quantity AS filled_quantity,
                       p.limit_price AS limit_price,
                       p.worst_markout_bps AS worst_markout_bps,
                       (
                           SELECT f.price FROM shadow_account_fills f
                           WHERE f.client_order_id = p.client_order_id
                             AND f.liquidity_role = 'taker'
                             AND passive_utc_instant(f.available_at) <= ?
                             AND passive_utc_instant(f.observed_at) <= ?
                             AND f.visible_at IS NOT NULL AND f.visible_at <= ?
                           ORDER BY passive_utc_instant(f.observed_at) ASC, f.event_id ASC
                           LIMIT 1
                       ) AS fallback_taker_price
                FROM passive_order_projections p
                WHERE p.symbol = ? AND p.working = 0 AND p.coverage_state = 'ok'
                  AND passive_utc_instant(p.coverage_as_of) <= ?
                  AND passive_utc_instant(p.terminal_available_at) <= ?
                  AND p.terminal_visible_at IS NOT NULL AND p.terminal_visible_at <= ?
                ORDER BY p.accepted_at ASC, p.client_order_id ASC
                """,
                (cut, cut, as_of.timestamp(), normalized, cut, cut, as_of.timestamp()),
            ).fetchall()
        return tuple(
            PassiveEntrySample(
                client_order_id=row["client_order_id"],
                side=Side(row["side"]),
                requested_quantity=float(row["requested_quantity"]),
                filled_quantity=float(row["filled_quantity"]),
                limit_price=float(row["limit_price"]),
                worst_markout_bps=(
                    None
                    if row["worst_markout_bps"] is None
                    else float(row["worst_markout_bps"])
                ),
                fallback_taker_price=(
                    None
                    if row["fallback_taker_price"] is None
                    else float(row["fallback_taker_price"])
                ),
            )
            for row in rows
        )

    def _passive_terminal_knowledge_at(self, connection: sqlite3.Connection) -> str:
        instant = self._source_write_clock(connection)
        return instant.astimezone(timezone.utc).isoformat()

    def working_passive_orders(self) -> tuple["PassiveOrderRow", ...]:
        """collector 의 전진 대상 전수 — working=1 인 passive 주문 행 (accept 순서 안정 정렬)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM passive_order_projections WHERE working = 1 "
                "ORDER BY accepted_at, client_order_id"
            ).fetchall()
        return tuple(self._passive_row(row) for row in rows)

    def mark_passive_coverage_conflict(
        self,
        client_order_id: str,
        *,
        detail: str,
        expected_version: int,
        conflict_kind: str = "integrity",
        expected_aggregate_id: int | None = None,
        observed_aggregate_id: int | None = None,
        target_aggregate_id: int | None = None,
    ) -> bool:
        """tape 무결성 위반(UNKNOWN_DATA)의 durable 동결 — CAS, working 은 유지한다.

        설계 §② 6·7: gap·page 실패·24h 초과 복구는 정상 빈 데이터가 아니다 — 이 주문의
        fill/expire/cancel 을 **추정하지 않으며**(terminal 화 금지), 같은 심볼의 신규
        risk-increase claim 은 ``claim`` 의 durable 게이트가 거부한다. 해소는 자동이 아니라
        운영 판단(수동 kill-exit/조사)이다 — 침묵 복구가 없는 것이 계약이다."""
        detail = detail.strip() or "unspecified"
        conflict_kind = conflict_kind.strip() or "integrity"
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE passive_order_projections SET
                    coverage_state = ?,
                    conflict_kind = ?,
                    conflict_expected_aggregate_id = ?,
                    conflict_observed_aggregate_id = ?,
                    conflict_target_aggregate_id = ?,
                    version = version + 1
                WHERE client_order_id = ? AND version = ? AND working = 1
                """,
                (
                    f"conflict:{detail}",
                    conflict_kind,
                    expected_aggregate_id,
                    observed_aggregate_id,
                    target_aggregate_id,
                    client_order_id.strip(),
                    expected_version,
                ),
            ).rowcount
            connection.execute("COMMIT")
            return updated == 1
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def passive_tape_conflict_symbols(self) -> frozenset[str]:
        """coverage conflict 로 동결된 working maker 가 있는 심볼 — 신규 risk-increase 차단 축."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT symbol FROM passive_order_projections "
                "WHERE coverage_state LIKE 'conflict:%' "
                "OR coverage_state LIKE 'recovering:%'"
            ).fetchall()
        return frozenset(row["symbol"] for row in rows)

    @staticmethod
    def _passive_resolution_payload_digest(
        request: PassiveConflictResolutionRequest,
    ) -> str:
        payload = {
            "action": request.action.value,
            "client_order_id": request.client_order_id.strip(),
            "command_id": request.command_id.strip(),
            "expected_coverage_state": request.expected_coverage_state,
            "expected_version": request.expected_version,
            "operator_id": request.operator_id.strip(),
            "reason": request.reason.strip(),
            "ack_unknown_fills": request.ack_unknown_fills,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def stage_passive_conflict_resolution(
        self, request: PassiveConflictResolutionRequest
    ) -> bool:
        """Stage one immutable operator command without mutating economic state.

        The exact command replay is a no-op. Reusing a command id with another payload, or
        staging a second pending disposition for one order, fails loud. Applying the command
        belongs to a runtime lane holding the normal ``effect-outbox`` fence.
        """
        if not isinstance(request.action, PassiveConflictResolutionAction):
            raise ValueError("action must be a PassiveConflictResolutionAction")
        if request.requested_at.tzinfo is None or request.requested_at.utcoffset() is None:
            raise ValueError("requested_at must be timezone-aware")
        if request.expected_version < 0:
            raise ValueError("expected_version must be non-negative")
        for name, value in (
            ("command_id", request.command_id),
            ("client_order_id", request.client_order_id),
            ("expected_coverage_state", request.expected_coverage_state),
            ("operator_id", request.operator_id),
            ("reason", request.reason),
        ):
            if not value.strip():
                raise ValueError(f"{name} must be non-empty")
        if not request.expected_coverage_state.startswith("conflict:"):
            raise ValueError("expected_coverage_state must be a conflict state")
        if (
            request.action is PassiveConflictResolutionAction.ABANDON
            and not request.ack_unknown_fills
        ):
            raise ValueError("abandon requires durable acknowledgement of unknown fills")
        if (
            request.action is PassiveConflictResolutionAction.RECOVER
            and request.ack_unknown_fills
        ):
            raise ValueError("recover must not acknowledge abandonment of unknown fills")
        digest = self._passive_resolution_payload_digest(request)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT payload_digest FROM passive_conflict_resolution_requests "
                "WHERE command_id = ?",
                (request.command_id.strip(),),
            ).fetchone()
            if existing is not None:
                connection.execute("COMMIT")
                if existing["payload_digest"] != digest:
                    raise ValueError("resolution command replay payload diverges")
                return False
            row = connection.execute(
                "SELECT version, coverage_state, working, conflict_target_aggregate_id "
                "FROM passive_order_projections "
                "WHERE client_order_id = ?",
                (request.client_order_id.strip(),),
            ).fetchone()
            if row is None:
                raise ValueError("passive order does not exist")
            if not row["working"] or not row["coverage_state"].startswith("conflict:"):
                raise ValueError("passive order is not a working coverage conflict")
            if (
                int(row["version"]) != request.expected_version
                or row["coverage_state"] != request.expected_coverage_state
            ):
                raise ValueError("passive conflict snapshot is stale")
            if (
                request.action is PassiveConflictResolutionAction.RECOVER
                and row["conflict_target_aggregate_id"] is None
            ):
                raise ValueError(
                    "verified recovery is unavailable: conflict has no stored aggregate target"
                )
            connection.execute(
                """
                INSERT INTO passive_conflict_resolution_requests (
                    command_id, client_order_id, action, expected_version,
                    expected_coverage_state, requested_at, operator_id, reason,
                    ack_unknown_fills, payload_digest, state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    request.command_id.strip(),
                    request.client_order_id.strip(),
                    request.action.value,
                    request.expected_version,
                    request.expected_coverage_state,
                    request.requested_at.astimezone(timezone.utc).isoformat(),
                    request.operator_id.strip(),
                    request.reason.strip(),
                    int(request.ack_unknown_fills),
                    digest,
                ),
            )
            connection.execute("COMMIT")
            return True
        except sqlite3.IntegrityError as exc:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise ValueError("another passive resolution is already pending") from exc
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _passive_resolution_request(row) -> PassiveConflictResolutionRequest:
        return PassiveConflictResolutionRequest(
            command_id=row["command_id"],
            client_order_id=row["client_order_id"],
            action=PassiveConflictResolutionAction(row["action"]),
            expected_version=int(row["expected_version"]),
            expected_coverage_state=row["expected_coverage_state"],
            requested_at=datetime.fromisoformat(row["requested_at"]),
            operator_id=row["operator_id"],
            reason=row["reason"],
            ack_unknown_fills=bool(row["ack_unknown_fills"]),
        )

    def pending_passive_conflict_resolution(
        self, client_order_id: str
    ) -> PassiveConflictResolutionRequest | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM passive_conflict_resolution_requests "
                "WHERE client_order_id = ? AND state = 'pending'",
                (client_order_id.strip(),),
            ).fetchone()
        return None if row is None else self._passive_resolution_request(row)

    def passive_conflict_resolution_request(
        self, command_id: str
    ) -> PassiveConflictResolutionRequest | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM passive_conflict_resolution_requests WHERE command_id = ?",
                (command_id.strip(),),
            ).fetchone()
        return None if row is None else self._passive_resolution_request(row)

    def cancel_pending_passive_conflict_resolution(
        self,
        command_id: str,
        *,
        operator_id: str,
        reason: str,
        canceled_at: datetime,
    ) -> bool:
        """Cancel an unapplied command so the operator can choose another disposition."""
        if canceled_at.tzinfo is None or canceled_at.utcoffset() is None:
            raise ValueError("canceled_at must be timezone-aware")
        operator_id = operator_id.strip()
        reason = reason.strip()
        if not operator_id or not reason:
            raise ValueError("operator_id and reason must be non-empty")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            outcome = connection.execute(
                "SELECT result FROM passive_conflict_resolution_outcomes WHERE command_id = ?",
                (command_id.strip(),),
            ).fetchone()
            if outcome is not None:
                connection.execute("COMMIT")
                if outcome["result"] != "canceled":
                    raise ValueError("an applied resolution cannot be canceled")
                return False
            row = connection.execute(
                """
                SELECT rr.*, pp.version, pp.coverage_state
                FROM passive_conflict_resolution_requests rr
                JOIN passive_order_projections pp USING (client_order_id)
                WHERE rr.command_id = ?
                """,
                (command_id.strip(),),
            ).fetchone()
            if row is None or row["state"] != "pending":
                raise ValueError("pending passive resolution request does not exist")
            if (
                int(row["version"]) != int(row["expected_version"])
                or row["coverage_state"] != row["expected_coverage_state"]
            ):
                raise ValueError("resolution has begun and can no longer be canceled")
            if row["proof_digest"] is not None:
                raise ValueError(
                    "verified recovery proof must be economically applied before disposition changes"
                )
            connection.execute(
                "UPDATE passive_conflict_resolution_requests SET state = 'canceled' "
                "WHERE command_id = ? AND state = 'pending'",
                (command_id.strip(),),
            )
            connection.execute(
                """
                INSERT INTO passive_conflict_resolution_outcomes VALUES
                (?, ?, ?, 'canceled', ?, ?, ?, ?, ?, 0)
                """,
                (
                    command_id.strip(), row["client_order_id"], row["action"],
                    int(row["version"]), int(row["version"]), row["proof_digest"],
                    canceled_at.astimezone(timezone.utc).isoformat(),
                    f"canceled_by:{operator_id}:{reason}",
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def passive_conflicts(self) -> tuple[PassiveOrderRow, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM passive_order_projections "
                "WHERE coverage_state LIKE 'conflict:%' "
                "   OR coverage_state LIKE 'recovering:%' "
                "ORDER BY accepted_at, client_order_id"
            ).fetchall()
        return tuple(self._passive_row(row) for row in rows)

    def supersede_passive_recovery_with_conflict(
        self,
        command_id: str,
        *,
        detail: str,
        expected_version: int,
        conflict_kind: str,
        expected_aggregate_id: int | None,
        observed_aggregate_id: int | None,
        target_aggregate_id: int | None,
        observed_at: datetime,
    ) -> bool:
        """Atomically retire a proof-bearing recovery when its continuation finds a new gap.

        The old proof remains immutable audit evidence, but it no longer owns the live conflict.
        The passive row returns to an explicit conflict snapshot so an operator can stage a fresh
        RECOVER/ABANDON command instead of being trapped behind an un-cancelable old request.
        """
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT rr.*, pp.version, pp.coverage_state, pp.client_order_id "
                "FROM passive_conflict_resolution_requests rr "
                "JOIN passive_order_projections pp USING (client_order_id) "
                "WHERE rr.command_id = ?",
                (command_id.strip(),),
            ).fetchone()
            expected_state = f"recovering:{command_id.strip()}"
            if (
                row is None
                or row["state"] != "pending"
                or row["action"] != PassiveConflictResolutionAction.RECOVER.value
                or row["proof_digest"] is None
                or row["coverage_state"] != expected_state
                or int(row["version"]) != expected_version
            ):
                connection.execute("COMMIT")
                return False
            conflict_state = f"conflict:{detail[:200]}"
            next_version = expected_version + 1
            updated = connection.execute(
                "UPDATE passive_order_projections SET coverage_state = ?, "
                "conflict_kind = ?, conflict_expected_aggregate_id = ?, "
                "conflict_observed_aggregate_id = ?, conflict_target_aggregate_id = ?, "
                "version = ? WHERE client_order_id = ? AND version = ? "
                "AND coverage_state = ? AND working = 1",
                (
                    conflict_state,
                    conflict_kind,
                    expected_aggregate_id,
                    observed_aggregate_id,
                    target_aggregate_id,
                    next_version,
                    row["client_order_id"],
                    expected_version,
                    expected_state,
                ),
            ).rowcount
            if updated != 1:
                connection.execute("ROLLBACK")
                return False
            request_updated = connection.execute(
                "UPDATE passive_conflict_resolution_requests SET state = 'superseded' "
                "WHERE command_id = ? AND state = 'pending'",
                (command_id.strip(),),
            ).rowcount
            if request_updated != 1:
                raise RuntimeError("follow-up conflict lost recovery request CAS")
            connection.execute(
                "INSERT INTO passive_conflict_resolution_outcomes VALUES "
                "(?, ?, ?, 'superseded', ?, ?, ?, ?, ?, 0)",
                (
                    command_id.strip(),
                    row["client_order_id"],
                    row["action"],
                    expected_version,
                    next_version,
                    row["proof_digest"],
                    observed_at.astimezone(timezone.utc).isoformat(),
                    f"superseded_by_followup_conflict:{detail[:200]}",
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def passive_conflict_resolution_outcome(
        self, command_id: str
    ) -> PassiveConflictResolutionOutcome | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM passive_conflict_resolution_outcomes WHERE command_id = ?",
                (command_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return PassiveConflictResolutionOutcome(
            command_id=row["command_id"],
            client_order_id=row["client_order_id"],
            action=PassiveConflictResolutionAction(row["action"]),
            result=row["result"],
            prior_version=int(row["prior_version"]),
            resulting_version=int(row["resulting_version"]),
            proof_digest=row["proof_digest"],
            applied_at=datetime.fromisoformat(row["applied_at"]),
            detail=row["detail"],
        )

    def record_passive_recovery_proof(self, proof: PassiveRecoveryProof) -> bool:
        """Attach runtime-produced public-tape proof to an immutable RECOVER command.

        This does not alter the passive/economic rows. The entry lane later applies the proof
        while holding its ordinary effect fence. Exact proof replay is a no-op; a different
        proof for the same command is rejected rather than silently replacing evidence.
        """
        if proof.coverage_as_of.tzinfo is None or proof.coverage_as_of.utcoffset() is None:
            raise ValueError("proof coverage_as_of must be timezone-aware")
        if not proof.proof_digest.strip():
            raise ValueError("proof_digest must be non-empty")
        if not proof.aggregates:
            raise ValueError("recovery proof must carry the contiguous aggregate evidence")
        state_json = json.dumps(
            {
                "effective_queue_remaining": proof.state.effective_queue_remaining,
                "filled_quantity": proof.state.filled_quantity,
                "worst_markout_bps": proof.state.worst_markout_bps,
                "last_aggregate_id": proof.state.last_aggregate_id,
                "last_event_time": None if proof.state.last_event_time is None else proof.state.last_event_time.astimezone(timezone.utc).isoformat(),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        aggregates_json = json.dumps(
            [
                {
                    "symbol": item.symbol,
                    "aggregate_id": item.aggregate_id,
                    "first_trade_id": item.first_trade_id,
                    "last_trade_id": item.last_trade_id,
                    "price": item.price,
                    "quantity": item.quantity,
                    "event_time": item.event_time.astimezone(timezone.utc).isoformat(),
                    "buyer_is_maker": item.buyer_is_maker,
                    **({"normal_quantity": item.normal_quantity}
                       if item.normal_quantity is not None else {}),
                    **({"reception_basis": item.reception_basis}
                       if item.reception_basis != "request_response" else {}),
                }
                for item in proof.aggregates
            ],
            sort_keys=True,
            separators=(",", ":"),
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT rr.*, pp.symbol, pp.side, pp.requested_quantity, pp.limit_price,
                       pp.accepted_at, pp.deadline, pp.effective_queue_remaining,
                       pp.cumulative_filled_quantity, pp.worst_markout_bps,
                       pp.last_aggregate_id, pp.last_event_time,
                       pp.coverage_as_of AS passive_coverage_as_of,
                       pp.version AS passive_version,
                       pp.coverage_state AS passive_coverage_state,
                       pp.conflict_target_aggregate_id
                FROM passive_conflict_resolution_requests rr
                JOIN passive_order_projections pp USING (client_order_id)
                WHERE rr.command_id = ?
                """,
                (proof.command_id.strip(),),
            ).fetchone()
            if row is None or row["state"] != "pending" or row["action"] != PassiveConflictResolutionAction.RECOVER.value:
                raise ValueError("pending passive recovery request does not exist")
            existing = row["proof_digest"]
            if existing is not None:
                connection.execute("COMMIT")
                if (
                    existing != proof.proof_digest.strip()
                    or row["proof_state_json"] != state_json
                    or row["proof_aggregates_json"] != aggregates_json
                    or int(row["proof_proven_through_aggregate_id"])
                    != proof.proven_through_aggregate_id
                ):
                    raise ValueError("recovery proof replay diverges")
                return False
            if (
                int(row["passive_version"]) != int(row["expected_version"])
                or row["passive_coverage_state"] != row["expected_coverage_state"]
            ):
                raise ValueError("passive conflict snapshot is stale")
            target = row["conflict_target_aggregate_id"]
            if target is None:
                raise ValueError("recovery target is unavailable")
            base_state = PassiveTapeState(
                effective_queue_remaining=float(row["effective_queue_remaining"]),
                filled_quantity=float(row["cumulative_filled_quantity"]),
                worst_markout_bps=None if row["worst_markout_bps"] is None else float(row["worst_markout_bps"]),
                last_aggregate_id=row["last_aggregate_id"],
                last_event_time=None if row["last_event_time"] is None else datetime.fromisoformat(row["last_event_time"]),
            )
            replay = advance_passive_fill(
                symbol=row["symbol"],
                side=Side(row["side"]),
                requested_quantity=float(row["requested_quantity"]),
                limit_price=float(row["limit_price"]),
                state=base_state,
                aggregates=proof.aggregates,
                accepted_at=datetime.fromisoformat(row["accepted_at"]),
                deadline=datetime.fromisoformat(row["deadline"]),
                as_of=proof.coverage_as_of,
            )
            expected_terminal = None if replay.outcome is None else replay.outcome.value
            expected_digest = passive_recovery_proof_digest(
                client_order_id=row["client_order_id"],
                base_version=int(row["passive_version"]),
                base_coverage_state=row["passive_coverage_state"],
                target_aggregate_id=int(target),
                aggregates=proof.aggregates,
            )
            if (
                replay.state != proof.state
                or expected_terminal != proof.terminal_reason
                or proof.proven_through_aggregate_id != proof.state.last_aggregate_id
                or proof.proven_through_aggregate_id < int(target)
                or proof.proof_digest != expected_digest
            ):
                raise ValueError("recovery proof is not a complete reducer replay")
            connection.execute(
                """
                UPDATE passive_conflict_resolution_requests SET
                    proof_state_json = ?, proof_coverage_as_of = ?, proof_digest = ?,
                    proof_aggregates_json = ?, proof_proven_through_aggregate_id = ?,
                    proof_terminal_reason = ?
                WHERE command_id = ? AND state = 'pending' AND proof_digest IS NULL
                """,
                (
                    state_json,
                    proof.coverage_as_of.astimezone(timezone.utc).isoformat(),
                    proof.proof_digest.strip(),
                    aggregates_json,
                    proof.proven_through_aggregate_id,
                    proof.terminal_reason,
                    proof.command_id.strip(),
                ),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def passive_recovery_proof(self, command_id: str) -> PassiveRecoveryProof | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM passive_conflict_resolution_requests WHERE command_id = ? "
                "AND state = 'pending' AND action = ? AND proof_digest IS NOT NULL",
                (command_id.strip(), PassiveConflictResolutionAction.RECOVER.value),
            ).fetchone()
        if row is None:
            return None
        return self._passive_recovery_proof_from_row(row)

    def passive_recovery_proof_audit(
        self, command_id: str
    ) -> PassiveRecoveryProof | None:
        """Read immutable recovery proof evidence regardless of request terminal state."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM passive_conflict_resolution_requests WHERE command_id = ? "
                "AND action = ? AND proof_digest IS NOT NULL",
                (command_id.strip(), PassiveConflictResolutionAction.RECOVER.value),
            ).fetchone()
        return None if row is None else self._passive_recovery_proof_from_row(row)

    @staticmethod
    def _passive_recovery_proof_from_row(row) -> PassiveRecoveryProof:
        raw = json.loads(row["proof_state_json"])
        raw_aggregates = json.loads(row["proof_aggregates_json"])
        return PassiveRecoveryProof(
            command_id=row["command_id"],
            state=PassiveTapeState(
                effective_queue_remaining=float(raw["effective_queue_remaining"]),
                filled_quantity=float(raw["filled_quantity"]),
                worst_markout_bps=None if raw["worst_markout_bps"] is None else float(raw["worst_markout_bps"]),
                last_aggregate_id=raw["last_aggregate_id"],
                last_event_time=None if raw["last_event_time"] is None else datetime.fromisoformat(raw["last_event_time"]),
            ),
            coverage_as_of=datetime.fromisoformat(row["proof_coverage_as_of"]),
            proof_digest=row["proof_digest"],
            proven_through_aggregate_id=int(row["proof_proven_through_aggregate_id"]),
            terminal_reason=row["proof_terminal_reason"],
            aggregates=tuple(
                PublicAggregateTrade(
                    symbol=item["symbol"],
                    aggregate_id=int(item["aggregate_id"]),
                    first_trade_id=int(item["first_trade_id"]),
                    last_trade_id=int(item["last_trade_id"]),
                    price=float(item["price"]),
                    quantity=float(item["quantity"]),
                    event_time=datetime.fromisoformat(item["event_time"]),
                    buyer_is_maker=bool(item["buyer_is_maker"]),
                    normal_quantity=item.get("normal_quantity"),
                    reception_basis=item.get("reception_basis", "request_response"),
                )
                for item in raw_aggregates
            ),
        )

    def apply_passive_conflict_recovery(
        self,
        command_id: str,
        *,
        state: PassiveTapeState,
        coverage_as_of: datetime,
        lease: OwnerLease,
        proof_digest: str,
        proven_through_aggregate_id: int,
        applied_at: datetime,
        terminal_reason: str | None = None,
    ) -> bool:
        """Apply stored proof into a still-blocked ``recovering`` state.

        This transaction deliberately does *not* clear coverage or write an APPLIED outcome.
        The entry lane must first reconcile any recovered fill and arm protection; only
        :meth:`finalize_passive_conflict_recovery` removes the same-symbol block.
        """
        if coverage_as_of.tzinfo is None or coverage_as_of.utcoffset() is None:
            raise ValueError("coverage_as_of must be timezone-aware")
        if applied_at.tzinfo is None or applied_at.utcoffset() is None:
            raise ValueError("applied_at must be timezone-aware")
        if not proof_digest.strip():
            raise ValueError("proof_digest must be non-empty")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, applied_at)
            row = connection.execute(
                """
                SELECT r.*, pp.*
                FROM passive_conflict_resolution_requests r
                JOIN passive_order_projections pp USING (client_order_id)
                WHERE r.command_id = ?
                """,
                (command_id.strip(),),
            ).fetchone()
            if row is None or row["state"] != "pending":
                raise ValueError("pending passive recovery request does not exist")
            if PassiveConflictResolutionAction(row["action"]) is not PassiveConflictResolutionAction.RECOVER:
                raise ValueError("resolution request is not recover")
            prior_version = int(row["version"])
            recovering_state = f"recovering:{command_id.strip()}"
            already_recovering = row["coverage_state"] == recovering_state
            if not already_recovering and (
                not row["working"]
                or prior_version != int(row["expected_version"])
                or row["coverage_state"] != row["expected_coverage_state"]
            ):
                raise ValueError("passive conflict snapshot is stale")
            if row["proof_digest"] is None:
                raise ValueError("recovery request has no stored proof")
            stored_raw = json.loads(row["proof_state_json"])
            stored_state = PassiveTapeState(
                effective_queue_remaining=float(stored_raw["effective_queue_remaining"]),
                filled_quantity=float(stored_raw["filled_quantity"]),
                worst_markout_bps=None if stored_raw["worst_markout_bps"] is None else float(stored_raw["worst_markout_bps"]),
                last_aggregate_id=stored_raw["last_aggregate_id"],
                last_event_time=None if stored_raw["last_event_time"] is None else datetime.fromisoformat(stored_raw["last_event_time"]),
            )
            if (
                state != stored_state
                or coverage_as_of != datetime.fromisoformat(row["proof_coverage_as_of"])
                or proof_digest.strip() != row["proof_digest"]
                or proven_through_aggregate_id
                != int(row["proof_proven_through_aggregate_id"])
                or terminal_reason != row["proof_terminal_reason"]
            ):
                raise ValueError("recovery apply diverges from the stored proof")
            if already_recovering:
                connection.execute("COMMIT")
                return False
            target = row["conflict_target_aggregate_id"]
            if target is None or proven_through_aggregate_id < int(target):
                raise ValueError("recovery proof does not cover the observed conflict target")
            if state.last_aggregate_id is None or state.last_aggregate_id < proven_through_aggregate_id:
                raise ValueError("recovered state does not reach the proof boundary")
            if state.filled_quantity < float(row["cumulative_filled_quantity"]):
                raise ValueError("passive fill quantity cannot regress")
            if coverage_as_of.astimezone(timezone.utc).isoformat() < row["coverage_as_of"]:
                raise ValueError("passive coverage watermark cannot regress")
            next_version = prior_version + 1
            finalized = connection.execute(
                """
                UPDATE passive_order_projections SET
                    effective_queue_remaining = ?, cumulative_filled_quantity = ?,
                    worst_markout_bps = ?, last_aggregate_id = ?, last_event_time = ?,
                    coverage_as_of = ?, working = 1, terminal_reason = NULL,
                    coverage_state = ?, version = ?
                WHERE client_order_id = ? AND version = ?
                """,
                (
                    state.effective_queue_remaining,
                    state.filled_quantity,
                    state.worst_markout_bps,
                    state.last_aggregate_id,
                    None if state.last_event_time is None else state.last_event_time.astimezone(timezone.utc).isoformat(),
                    coverage_as_of.astimezone(timezone.utc).isoformat(),
                    recovering_state,
                    next_version,
                    row["client_order_id"],
                    prior_version,
                ),
            ).rowcount
            if finalized != 1:
                raise ApprovalConflict("passive recovery finalize CAS lost")
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def finalize_passive_conflict_recovery(
        self, command_id: str, *, lease: OwnerLease, now: datetime
    ) -> bool:
        """Clear a recovered conflict only after fill/protection economic convergence."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, now)
            if connection.execute(
                "SELECT 1 FROM passive_conflict_resolution_outcomes WHERE command_id = ?",
                (command_id.strip(),),
            ).fetchone() is not None:
                connection.execute("COMMIT")
                return False
            row = connection.execute(
                """
                SELECT rr.*, pp.version, pp.coverage_state, pp.working,
                       pp.terminal_reason AS passive_terminal_reason,
                       pp.cumulative_filled_quantity AS tape_fill,
                       p.status AS projection_status,
                       p.cumulative_filled_quantity AS projection_fill,
                       p.protected_quantity, p.active_protection_quantities,
                       r.state AS reservation_state, o.state AS outbox_state,
                       o.reason AS outbox_reason, i.state AS intent_state
                FROM passive_conflict_resolution_requests rr
                JOIN passive_order_projections pp USING (client_order_id)
                JOIN execution_projections p USING (client_order_id)
                JOIN effect_approvals a USING (client_order_id)
                JOIN effect_outbox o USING (client_order_id)
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                LEFT JOIN intents i ON i.intent_id = r.intent_id
                WHERE rr.command_id = ?
                """,
                (command_id.strip(),),
            ).fetchone()
            if row is None or row["state"] != "pending":
                raise ValueError("pending passive recovery request does not exist")
            expected_recovering = f"recovering:{command_id.strip()}"
            if row["coverage_state"] != expected_recovering:
                raise ValueError("passive recovery is not awaiting economic convergence")
            tape_fill = float(row["tape_fill"])
            projection_fill = float(row["projection_fill"])
            terminal_recovery = row["proof_terminal_reason"] is not None
            rejection_reason = row["outbox_reason"] or ""
            authority_rejected = (
                rejection_reason.startswith("recovered_fill_rejected:")
                and not bool(row["working"])
                and row["passive_terminal_reason"]
                == f"canceled:{rejection_reason}"
                and row["intent_state"] in (None, "consumed")
            )
            if authority_rejected:
                status = ExecutionStatus(row["projection_status"])
                if status is ExecutionStatus.CANCELED:
                    terminal_economics = (
                        row["reservation_state"] == ReservationState.RELEASED.value
                        and row["outbox_state"] == EffectState.DENIED.value
                    )
                elif status is ExecutionStatus.PARTIALLY_FILLED:
                    terminal_economics = (
                        row["reservation_state"] == ReservationState.CONSUMED.value
                        and row["outbox_state"] == EffectState.TERMINAL.value
                    )
                else:
                    terminal_economics = False
                fills_converged = (
                    terminal_economics and projection_fill <= tape_fill + 1e-9
                )
            else:
                fills_converged = (
                    projection_fill + 1e-9 >= tape_fill
                    if terminal_recovery
                    else math.isclose(
                        tape_fill, projection_fill, rel_tol=0.0, abs_tol=1e-9
                    )
                )
            if not fills_converged:
                raise ApprovalConflict("recovered passive fill has not reached the execution projection")
            if projection_fill > 0.0:
                active_protection = sum(
                    float(item[1]) for item in json.loads(row["active_protection_quantities"])
                )
                if (
                    float(row["protected_quantity"]) + 1e-9 < projection_fill
                    or active_protection + 1e-9 < projection_fill
                ):
                    raise ApprovalConflict("recovered passive fill is not fully protected")
            prior_version = int(row["expected_version"])
            next_version = int(row["version"]) + 1
            passive_updated = connection.execute(
                """
                UPDATE passive_order_projections SET
                    coverage_state = 'ok', conflict_kind = NULL,
                    conflict_expected_aggregate_id = NULL,
                    conflict_observed_aggregate_id = NULL,
                    conflict_target_aggregate_id = NULL,
                    working = ?, terminal_reason = ?, terminal_available_at = ?,
                    terminal_visible_at = NULL, version = ?
                WHERE client_order_id = ? AND version = ? AND coverage_state = ?
                """,
                (
                    0 if terminal_recovery or authority_rejected else 1,
                    (
                        row["passive_terminal_reason"]
                        if authority_rejected
                        else row["proof_terminal_reason"]
                    ),
                    self._passive_terminal_knowledge_at(connection)
                    if terminal_recovery or authority_rejected else None,
                    next_version, row["client_order_id"], int(row["version"]),
                    expected_recovering,
                ),
            ).rowcount
            if passive_updated != 1:
                raise ApprovalConflict("passive recovery outcome CAS lost")
            connection.execute(
                "UPDATE passive_conflict_resolution_requests SET state = 'applied' "
                "WHERE command_id = ? AND state = 'pending'",
                (command_id.strip(),),
            )
            connection.execute(
                """
                INSERT INTO passive_conflict_resolution_outcomes VALUES
                (?, ?, ?, 'applied', ?, ?, ?, ?, ?, ?)
                """,
                (
                    command_id.strip(), row["client_order_id"], row["action"],
                    prior_version, next_version, row["proof_digest"],
                    now.astimezone(timezone.utc).isoformat(),
                    (
                        "contiguous_public_tape_recovered_with_authority_rejected_fill"
                        if authority_rejected
                        else "contiguous_public_tape_recovered_and_economically_converged"
                    ),
                    lease.fencing_token,
                ),
            )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "finalize_passive_conflict_recovery")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def passive_recoveries_ready_to_finalize(self) -> tuple[str, ...]:
        """Return crash-resumable recoveries whose economic consumers already converged."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT rr.command_id, rr.proof_terminal_reason, pp.working,
                       pp.terminal_reason AS passive_terminal_reason,
                       pp.cumulative_filled_quantity AS tape_fill,
                       p.status AS projection_status,
                       p.cumulative_filled_quantity AS projection_fill,
                       p.protected_quantity, p.active_protection_quantities,
                       r.state AS reservation_state, o.state AS outbox_state,
                       o.reason AS outbox_reason,
                       i.state AS intent_state
                FROM passive_conflict_resolution_requests rr
                JOIN passive_order_projections pp USING (client_order_id)
                JOIN execution_projections p USING (client_order_id)
                JOIN effect_approvals a USING (client_order_id)
                JOIN effect_outbox o USING (client_order_id)
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                LEFT JOIN intents i ON i.intent_id = r.intent_id
                WHERE rr.state = 'pending' AND rr.action = ?
                  AND pp.coverage_state = 'recovering:' || rr.command_id
                ORDER BY rr.requested_at, rr.command_id
                """,
                (PassiveConflictResolutionAction.RECOVER.value,),
            ).fetchall()
        ready: list[str] = []
        for row in rows:
            tape_fill = float(row["tape_fill"])
            projection_fill = float(row["projection_fill"])
            rejection_reason = row["outbox_reason"] or ""
            authority_rejected = (
                rejection_reason.startswith("recovered_fill_rejected:")
                and not bool(row["working"])
                and row["passive_terminal_reason"]
                == f"canceled:{rejection_reason}"
            )
            terminal = row["proof_terminal_reason"] is not None or authority_rejected
            if terminal:
                # CONSUMED intents are intentionally ephemeral and may already have been
                # reaped after terminal settlement. READY still means the normal economic
                # lane has not finished; NULL is acceptable only because the reservation,
                # outbox, execution projection and protection checks below independently
                # prove terminal convergence.
                if row["intent_state"] not in (None, "consumed"):
                    continue
                status = ExecutionStatus(row["projection_status"])
                if status is ExecutionStatus.CANCELED:
                    if (
                        row["reservation_state"] != ReservationState.RELEASED.value
                        or row["outbox_state"] != EffectState.DENIED.value
                    ):
                        continue
                elif status is ExecutionStatus.PARTIALLY_FILLED:
                    if (
                        row["reservation_state"] != ReservationState.CONSUMED.value
                        or row["outbox_state"] != EffectState.TERMINAL.value
                    ):
                        continue
                elif status is ExecutionStatus.FILLED:
                    if (
                        authority_rejected
                        or row["reservation_state"] != ReservationState.CONSUMED.value
                    ):
                        continue
                else:
                    continue
                if authority_rejected:
                    if projection_fill > tape_fill + 1e-9:
                        continue
                elif projection_fill + 1e-9 < tape_fill:
                    continue
            elif not math.isclose(
                tape_fill, projection_fill, rel_tol=0.0, abs_tol=1e-9
            ):
                continue
            if projection_fill > 0.0:
                active = sum(
                    float(item[1])
                    for item in json.loads(row["active_protection_quantities"])
                )
                if (
                    float(row["protected_quantity"]) + 1e-9 < projection_fill
                    or active + 1e-9 < projection_fill
                ):
                    continue
            ready.append(row["command_id"])
        return tuple(ready)

    def mark_passive_recovery_terminal(
        self, command_id: str, *, lease: OwnerLease, now: datetime
    ) -> bool:
        """Expose a proof-derived terminal to the normal settlement path while blocked."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, now)
            row = connection.execute(
                """
                SELECT rr.client_order_id, rr.proof_terminal_reason, pp.version,
                       pp.coverage_state, pp.working, pp.terminal_reason
                FROM passive_conflict_resolution_requests rr
                JOIN passive_order_projections pp USING (client_order_id)
                WHERE rr.command_id = ? AND rr.state = 'pending'
                """,
                (command_id.strip(),),
            ).fetchone()
            if row is None or row["proof_terminal_reason"] is None:
                raise ValueError("recovery command has no terminal proof")
            expected_state = f"recovering:{command_id.strip()}"
            if row["coverage_state"] != expected_state:
                raise ValueError("terminal recovery is not in recovering state")
            if not row["working"]:
                connection.execute("COMMIT")
                if row["terminal_reason"] != row["proof_terminal_reason"]:
                    raise ValueError("terminal recovery replay diverges")
                return False
            updated = connection.execute(
                """
                UPDATE passive_order_projections SET working = 0, terminal_reason = ?,
                    version = version + 1
                WHERE client_order_id = ? AND version = ? AND working = 1
                  AND coverage_state = ?
                """,
                (
                    row["proof_terminal_reason"], row["client_order_id"],
                    int(row["version"]), expected_state,
                ),
            ).rowcount
            if updated != 1:
                raise ApprovalConflict("terminal recovery CAS lost")
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def apply_passive_conflict_abandon(
        self,
        command_id: str,
        *,
        lease: OwnerLease,
        now: datetime,
        cancel_event: ExecutionEvent | None = None,
    ) -> bool:
        """Atomically abandon only the unknown residual while preserving known fills.

        Zero fill is sealed as CANCELED/DENIED/RELEASED. A known partial/full fill is
        accepted only after the execution projection has caught up and active protection
        covers the complete known quantity; the position, fills, fees and STOPs are untouched.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, now)
            if connection.execute(
                "SELECT 1 FROM passive_conflict_resolution_outcomes WHERE command_id = ?",
                (command_id.strip(),),
            ).fetchone() is not None:
                connection.execute("COMMIT")
                return False
            row = connection.execute(
                """
                SELECT rr.command_id, rr.client_order_id, rr.action,
                       rr.expected_version, rr.expected_coverage_state,
                       rr.ack_unknown_fills, rr.state AS request_state,
                       pp.version, pp.coverage_state, pp.working,
                       pp.cumulative_filled_quantity AS tape_fill,
                       p.status AS projection_status,
                       p.cumulative_filled_quantity AS projection_fill,
                       p.protected_quantity, p.active_protection_quantities,
                       a.approval_id, a.reservation_id, a.state AS approval_state,
                       o.state AS outbox_state, o.action AS outbox_action,
                       r.state AS reservation_state, r.intent_id
                FROM passive_conflict_resolution_requests rr
                JOIN passive_order_projections pp USING (client_order_id)
                JOIN execution_projections p USING (client_order_id)
                JOIN effect_approvals a USING (client_order_id)
                JOIN effect_outbox o USING (client_order_id)
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                WHERE rr.command_id = ?
                """,
                (command_id.strip(),),
            ).fetchone()
            if row is None or row["request_state"] != "pending":
                raise ValueError("pending passive abandon request does not exist")
            if PassiveConflictResolutionAction(row["action"]) is not PassiveConflictResolutionAction.ABANDON:
                raise ValueError("resolution request is not abandon")
            if not bool(row["ack_unknown_fills"]):
                raise ApprovalConflict("passive abandon lacks durable unknown-fill acknowledgement")
            prior_version = int(row["version"])
            if (
                not row["working"]
                or prior_version != int(row["expected_version"])
                or row["coverage_state"] != row["expected_coverage_state"]
            ):
                raise ValueError("passive conflict snapshot is stale")
            tape_fill = float(row["tape_fill"])
            projection_fill = float(row["projection_fill"])
            if not math.isclose(tape_fill, projection_fill, rel_tol=0.0, abs_tol=1e-9):
                raise ApprovalConflict("known passive fill has not reached the execution projection")
            if row["outbox_action"] not in (OrderAction.ENTRY.value, OrderAction.ADD.value):
                raise ApprovalConflict("passive abandon requires an ENTRY or ADD effect")
            if (
                EffectState(row["outbox_state"]) is not EffectState.CLAIMED
                or EffectState(row["approval_state"]) is not EffectState.CLAIMED
            ):
                raise ApprovalConflict("passive abandon requires a live CLAIMED effect")
            request_reason = connection.execute(
                "SELECT reason FROM passive_conflict_resolution_requests WHERE command_id = ?",
                (command_id.strip(),),
            ).fetchone()["reason"]
            reason = f"abandoned:{request_reason}"
            if tape_fill == 0.0:
                if cancel_event is None or cancel_event.status is not ExecutionStatus.CANCELED:
                    raise ApprovalConflict("zero-fill passive abandon requires a CANCELED event")
                if (
                    cancel_event.client_order_id != row["client_order_id"]
                    or cancel_event.cumulative_filled_quantity != 0.0
                    or cancel_event.observed_at != now
                ):
                    raise ApprovalConflict("zero-fill cancel event does not match the resolution")
                if ExecutionStatus(row["projection_status"]) is not ExecutionStatus.NEW:
                    raise ApprovalConflict("zero-fill passive abandon requires a NEW projection")
                if row["reservation_state"] not in (
                    ReservationState.RESERVED.value,
                    ReservationState.RELEASE_PENDING.value,
                    ReservationState.RELEASED.value,
                ):
                    raise ApprovalConflict("zero-fill passive reservation is not releasable")
                self._record_lifecycle_event_in_transaction(
                    connection, cancel_event, protection=False
                )
                reservation_target = ReservationState.RELEASED.value
                outbox_target = EffectState.DENIED.value
                approval_target = EffectState.DENIED.value
            else:
                status = ExecutionStatus(row["projection_status"])
                if status not in (ExecutionStatus.PARTIALLY_FILLED, ExecutionStatus.FILLED):
                    raise ApprovalConflict("known fill must be PARTIALLY_FILLED or FILLED")
                expected_reservation = (
                    ReservationState.PARTIALLY_CONSUMED.value
                    if status is ExecutionStatus.PARTIALLY_FILLED
                    else ReservationState.CONSUMED.value
                )
                if row["reservation_state"] != expected_reservation:
                    raise ApprovalConflict(
                        "known passive fill reservation does not match its projection"
                    )
                active_protection = sum(
                    float(item[1]) for item in json.loads(row["active_protection_quantities"])
                )
                if (
                    float(row["protected_quantity"]) + 1e-9 < tape_fill
                    or active_protection + 1e-9 < tape_fill
                ):
                    raise ApprovalConflict("known passive fill is not fully protected")
                reservation_target = ReservationState.CONSUMED.value
                outbox_target = EffectState.TERMINAL.value
                approval_target = EffectState.TERMINAL.value

            next_version = prior_version + 1
            updated = connection.execute(
                """
                UPDATE passive_order_projections SET
                    working = 0, terminal_reason = ?, coverage_state = ?,
                    conflict_kind = NULL, conflict_expected_aggregate_id = NULL,
                    conflict_observed_aggregate_id = NULL,
                    conflict_target_aggregate_id = NULL, version = ?
                WHERE client_order_id = ? AND version = ? AND working = 1
                """,
                (
                    reason,
                    f"resolved:abandon:{command_id.strip()}",
                    next_version,
                    row["client_order_id"],
                    prior_version,
                ),
            ).rowcount
            if updated != 1:
                raise ApprovalConflict("passive abandon CAS lost")
            outbox_changed = connection.execute(
                "UPDATE effect_outbox SET state = ?, reason = ? WHERE approval_id = ?",
                (outbox_target, reason, row["approval_id"]),
            ).rowcount
            if outbox_changed != 1:
                raise ApprovalConflict("passive conflict outbox CAS lost")
            approval_changed = connection.execute(
                "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                (approval_target, reason, row["approval_id"]),
            ).rowcount
            if approval_changed != 1:
                raise ApprovalConflict("passive conflict approval CAS lost")
            reservation_from = None
            if row["reservation_id"] is not None:
                current_reservation = connection.execute(
                    "SELECT state FROM risk_reservations WHERE reservation_id = ?",
                    (row["reservation_id"],),
                ).fetchone()
                reservation_from = (
                    None if current_reservation is None else current_reservation["state"]
                )
                reservation_changed = connection.execute(
                    """
                    UPDATE risk_reservations SET state = ?, residual_risk_cash = NULL,
                        residual_notional = NULL, residual_initial_margin = NULL
                    WHERE reservation_id = ? AND state != ?
                    """,
                    (reservation_target, row["reservation_id"], reservation_target),
                ).rowcount == 1
            else:
                reservation_changed = False
            for entity_kind, entity_id in (
                ("approval", row["approval_id"]),
                ("effect", f"effect:{row['approval_id']}"),
            ):
                self._append_operational_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=row["client_order_id"],
                    from_state=EffectState.CLAIMED.value,
                    to_state=outbox_target,
                    reason=reason,
                    available_at=now,
                )
            if reservation_changed and reservation_from is not None:
                self._append_operational_transition(
                    connection,
                    entity_kind="reservation",
                    entity_id=row["reservation_id"],
                    client_order_id=row["client_order_id"],
                    from_state=reservation_from,
                    to_state=reservation_target,
                    reason=reason,
                    available_at=now,
                )
            # scenario intents share runtime.sqlite3 with effects. Keeping this transition in
            # the same transaction prevents a crash from leaving a terminal economic effect
            # paired with a READY intent that can be re-driven.
            if row["intent_id"] is None:
                raise ApprovalConflict("passive abandon has no durable intent identity")
            if tape_fill == 0.0:
                # Zero exposure must close the scenario lifecycle together with the economic
                # rows. Local imports avoid making the two infrastructure modules initialize
                # each other while keeping this one SQLite transaction.
                from auto_trade.entry.lifecycle import EntryEvent, EntryEventType, reduce_leg
                from auto_trade.storage.scenario_store import (
                    deserialize_intent,
                    deserialize_runtime,
                    serialize_runtime,
                )

                intent_row = connection.execute(
                    "SELECT intent_json FROM intents WHERE intent_id = ? AND state = 'ready'",
                    (row["intent_id"],),
                ).fetchone()
                if intent_row is not None:
                    intent = deserialize_intent(intent_row["intent_json"])
                    leg_row = connection.execute(
                        "SELECT runtime_json, revision FROM scenario_legs "
                        "WHERE scenario_id = ? AND leg_id = ?",
                        (intent.scenario_id, intent.leg_id),
                    ).fetchone()
                    if leg_row is not None:
                        runtime = deserialize_runtime(leg_row["runtime_json"])
                        revision = int(leg_row["revision"])
                        denied = reduce_leg(
                            runtime,
                            EntryEvent(
                                event_id=f"passive-abandon:{command_id.strip()}",
                                scenario_id=intent.scenario_id,
                                leg_id=intent.leg_id,
                                kind=EntryEventType.RISK_DENIED,
                                revision=revision + 1,
                                occurred_at=now,
                            ),
                        )
                        leg_updated = connection.execute(
                            "UPDATE scenario_legs SET runtime_json = ?, revision = ? "
                            "WHERE scenario_id = ? AND leg_id = ? AND revision = ?",
                            (
                                serialize_runtime(denied),
                                denied.revision,
                                intent.scenario_id,
                                intent.leg_id,
                                revision,
                            ),
                        ).rowcount
                        if leg_updated != 1:
                            raise RuntimeError("passive abandon lost owning-leg CAS")
            consumed = connection.execute(
                "UPDATE intents SET state = 'consumed' WHERE intent_id = ? AND state = 'ready'",
                (row["intent_id"],),
            ).rowcount
            if consumed not in (0, 1):
                raise RuntimeError("passive abandon consumed an invalid number of intents")
            connection.execute(
                "UPDATE passive_conflict_resolution_requests SET state = 'applied' "
                "WHERE command_id = ? AND state = 'pending'",
                (command_id.strip(),),
            )
            connection.execute(
                """
                INSERT INTO passive_conflict_resolution_outcomes VALUES
                (?, ?, ?, 'applied', ?, ?, NULL, ?, ?, ?)
                """,
                (
                    command_id.strip(), row["client_order_id"], row["action"],
                    prior_version, next_version,
                    now.astimezone(timezone.utc).isoformat(), reason,
                    lease.fencing_token,
                ),
            )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "apply_passive_conflict_abandon")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def working_passive_symbols(self) -> frozenset[str]:
        """tape collector 의 poll 대상 — working maker 가 있는 심볼만 (설계 §② 수집 방식)."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT symbol FROM passive_order_projections WHERE working = 1"
            ).fetchall()
        return frozenset(row["symbol"] for row in rows)

    def advance_passive_order(
        self,
        client_order_id: str,
        *,
        state: "PassiveTapeState",
        coverage_as_of: datetime,
        expected_version: int,
        terminal_reason: str | None = None,
    ) -> bool:
        """tape 전진 결과의 CAS 반영 — 단조 가드(체결 역행·cursor 역행·coverage 역행 거부).

        ``terminal_reason`` 이 있으면 working→0 로 닫는다(filled/expired/canceled:<사유>/
        fallback). CAS 불일치(동시 writer)는 False — 호출측이 재읽기 후 재시도."""
        if coverage_as_of.tzinfo is None or coverage_as_of.utcoffset() is None:
            raise ValueError("coverage_as_of must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM passive_order_projections WHERE client_order_id = ?",
                (client_order_id.strip(),),
            ).fetchone()
            if existing is None:
                connection.execute("COMMIT")
                raise ValueError(f"no passive order accepted for {client_order_id}")
            if not existing["working"]:
                connection.execute("COMMIT")
                raise ValueError("passive order is already terminal — no further advance")
            if state.filled_quantity < float(existing["cumulative_filled_quantity"]):
                connection.execute("COMMIT")
                raise ValueError("passive fill quantity cannot regress")
            if (
                existing["last_aggregate_id"] is not None
                and state.last_aggregate_id is not None
                and state.last_aggregate_id < existing["last_aggregate_id"]
            ):
                connection.execute("COMMIT")
                raise ValueError("passive tape cursor cannot regress")
            if coverage_as_of.astimezone(timezone.utc).isoformat() < existing["coverage_as_of"]:
                connection.execute("COMMIT")
                raise ValueError("passive coverage watermark cannot regress")
            updated = connection.execute(
                """
                UPDATE passive_order_projections SET
                    effective_queue_remaining = ?,
                    cumulative_filled_quantity = ?,
                    worst_markout_bps = ?,
                    last_aggregate_id = ?,
                    last_event_time = ?,
                    coverage_as_of = ?,
                    working = ?,
                    terminal_reason = ?,
                    terminal_available_at = ?,
                    terminal_visible_at = NULL,
                    version = version + 1
                WHERE client_order_id = ? AND version = ?
                """,
                (
                    state.effective_queue_remaining,
                    state.filled_quantity,
                    state.worst_markout_bps,
                    state.last_aggregate_id,
                    (
                        None
                        if state.last_event_time is None
                        else state.last_event_time.astimezone(timezone.utc).isoformat()
                    ),
                    coverage_as_of.astimezone(timezone.utc).isoformat(),
                    0 if terminal_reason is not None else 1,
                    terminal_reason,
                    self._passive_terminal_knowledge_at(connection) if terminal_reason is not None else None,
                    client_order_id.strip(),
                    expected_version,
                ),
            ).rowcount
            connection.execute("COMMIT")
            if updated and terminal_reason is not None:
                self._seal_after_commit(connection, "advance_passive_order")
            return updated == 1
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def cancel_passive_order(
        self,
        client_order_id: str,
        *,
        reason: str,
        expected_version: int,
        requested_at: datetime,
    ) -> bool:
        """Request/finalize a maker cancel only after tape covers the request instant.

        First call durably latches ``requested_at`` and leaves ``working=1`` so the independent
        collector keeps polling. A later call can close the row only when ``coverage_as_of`` is at
        or beyond that latched instant. This removes the 5s entry / 10s collector race that could
        otherwise censor a fill occurring after the last poll but before cancellation.
        """
        reason = reason.strip()
        if not reason:
            raise ValueError("cancel reason must be non-empty")
        if requested_at.tzinfo is None or requested_at.utcoffset() is None:
            raise ValueError("requested_at must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM passive_order_projections WHERE client_order_id = ?",
                (client_order_id.strip(),),
            ).fetchone()
            if row is None:
                connection.execute("COMMIT")
                raise ValueError(f"no passive order accepted for {client_order_id}")
            if not row["working"] or int(row["version"]) != expected_version:
                connection.execute("COMMIT")
                return False
            latched_at = (
                datetime.fromisoformat(row["cancel_requested_at"])
                if row["cancel_requested_at"] is not None
                else requested_at
            )
            latched_reason = row["cancel_reason"] or reason
            if row["cancel_requested_at"] is None:
                current_coverage = datetime.fromisoformat(row["coverage_as_of"])
                if current_coverage < latched_at:
                    connection.execute(
                        "UPDATE passive_order_projections SET cancel_requested_at = ?, "
                        "cancel_reason = ?, version = version + 1 "
                        "WHERE client_order_id = ? AND version = ? AND working = 1 "
                        "AND cancel_requested_at IS NULL",
                        (
                            latched_at.astimezone(timezone.utc).isoformat(),
                            latched_reason,
                            client_order_id.strip(),
                            expected_version,
                        ),
                    )
                    # The request remains executable residual until tape covers
                    # its cutoff. Its publication is nevertheless a new fact:
                    # exposure/controller reads must not see the latch before
                    # the source COMMIT, or after an unsealed recovery.
                    self._append_operational_transition(
                        connection, entity_kind="passive_cancel", entity_id=client_order_id.strip(),
                        client_order_id=client_order_id.strip(), from_state=None,
                        to_state="requested", reason=latched_reason, available_at=latched_at,
                    )
                    connection.execute("COMMIT")
                    self._seal_after_commit(connection, "cancel_passive_request")
                    return False
            coverage_as_of = datetime.fromisoformat(row["coverage_as_of"])
            if coverage_as_of < latched_at:
                connection.execute("COMMIT")
                return False
            updated = connection.execute(
                """
                UPDATE passive_order_projections SET
                    working = 0,
                    terminal_reason = ?,
                    terminal_available_at = ?,
                    version = version + 1
                WHERE client_order_id = ? AND version = ? AND working = 1
                """,
                (
                    f"canceled:{latched_reason}",
                    self._passive_terminal_knowledge_at(connection),
                    client_order_id.strip(),
                    expected_version,
                ),
            ).rowcount
            connection.execute("COMMIT")
            if updated:
                self._seal_after_commit(connection, "cancel_passive_order")
            return updated == 1
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    # -- S7 SignalFlow arrivals ---------------------------------------------------------------

    def record_signal_arrivals(self, arrivals: Sequence[SignalArrival]) -> int:
        """Persist this tick's signal arrivals; return how many rows were NEW (§5.2).

        ``INSERT OR IGNORE`` on ``(position_id, evidence_digest)`` — the dedup SSOT, so a candidate the
        scenario store keeps re-presenting on every manage tick costs one row for its whole life.

        A second, CHEAPER filter runs first: an arrival whose availability precedes the position's
        LAST RECORDED availability is skipped without an insert attempt. Without it every tick would
        re-attempt one insert per in-window candidate (measured 2026-07-27: 1,060 live scenarios, a
        manage tick every 5s), i.e. thousands of ignored statements per tick holding the write lock of
        the DB the protective lane depends on. With it the steady-state write set is the scan's NEW
        candidates only. The comparison is ``>=``, not ``>``: several candidates share one scan's
        availability instant, so a strict test would drop a sibling first seen on a later tick.

        THE ONE THING THIS FILTER GIVES UP, stated rather than hidden: a candidate that is OLDER than the
        frontier and reaches the manage lane for the first time (the scenario store presented it late) is
        never back-filled. Everything else it skips is already stored (the PK would have ignored it). The
        plane is an observation sink whose consumer is a WINDOW aggregate, so a missed late row understates
        a count by one — the conservative direction — and it buys the removal of thousands of ignored
        statements per tick from the DB the protective lane writes to.

        Fail-loud (a caller that must not be disturbed by a sink fault wraps it) and one transaction,
        so a crash leaves either all of this tick's arrivals or none.
        """
        if not arrivals:
            return 0
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                watermarks: dict[str, float] = {}
                inserted = 0
                for arrival in arrivals:
                    position_id = arrival.position_id
                    if position_id not in watermarks:
                        row = connection.execute(
                            "SELECT MAX(available_at) AS latest "
                            "FROM position_signal_arrivals WHERE position_id = ?",
                            (position_id,),
                        ).fetchone()
                        latest = None if row is None else row["latest"]
                        watermarks[position_id] = (
                            -math.inf if latest is None else float(latest)
                        )
                    available_at = _epoch_seconds(arrival.available_at)
                    if available_at < watermarks[position_id]:
                        continue
                    inserted += connection.execute(
                        """
                        INSERT OR IGNORE INTO position_signal_arrivals (
                            position_id, evidence_digest, scenario_id, strategy_id, symbol,
                            side, relation, observed_at, available_at, expires_at, regime
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            position_id,
                            arrival.evidence_digest,
                            arrival.scenario_id,
                            arrival.strategy_id,
                            arrival.symbol,
                            arrival.side.value,
                            arrival.relation.value,
                            _epoch_seconds(arrival.observed_at),
                            available_at,
                            _epoch_seconds(arrival.expires_at),
                            arrival.regime,
                        ),
                    ).rowcount
                connection.execute("COMMIT")
                return inserted
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    def signal_flow_census(
        self,
        position_id: str,
        *,
        as_of: datetime,
        window_seconds: float,
        regime: Optional[str] = None,
    ) -> SignalFlowCensus:
        """This position's arrival flow over ``[as_of - window, as_of]`` (one SQL aggregate).

        POINT-IN-TIME: the upper bound is the frame watermark, so an arrival that became available
        AFTER the frame — recorded, because it is a real observation — cannot enter the frame it
        postdates (the same rule ``manage/secondary.py:293-294`` applies to the elected read).

        Aggregated IN SQLITE (``COUNT`` / ``COUNT(DISTINCT strategy_id)`` grouped by relation) rather
        than by reading rows into Python: the window can legitimately hold thousands of rows for a
        20-hour swing horizon, and a per-row Python loop is what turned a large observation table into
        a stall on 2026-07-25.
        """
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        if not math.isfinite(window_seconds) or window_seconds <= 0:
            raise ValueError("window_seconds must be finite and positive")
        upper = _epoch_seconds(as_of)
        lower = upper - float(window_seconds)
        # S8 잔여 봉합 (regime axis): with ``regime`` given, count only arrivals RECORDED UNDER
        # that regime — the numerator then shares the λ̂ expectation's conditioning cell
        # (symbol, side, regime) instead of counting a whole mixed-regime window against one
        # regime's base rate. Legacy NULL-regime rows are excluded by the equality (pre-slice
        # rows are unlabelled; counting them would re-open the mismatch); ``regime=None`` keeps
        # the unconditioned read.
        predicate = "" if regime is None else "  AND regime = ?\n"
        parameters = (
            (position_id, upper, lower)
            if regime is None
            else (position_id, upper, lower, regime)
        )
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT relation,
                       COUNT(*) AS arrivals,
                       COUNT(DISTINCT strategy_id) AS weapons
                FROM position_signal_arrivals
                WHERE position_id = ?
                  AND available_at <= ?
                  AND available_at >= ?
                """
                + predicate
                + "GROUP BY relation",
                parameters,
            ).fetchall()
        unlabeled = 0
        if regime is not None:
            with self._connect() as connection:
                row = connection.execute(
                    """
                    SELECT COUNT(*) AS unlabeled FROM position_signal_arrivals
                    WHERE position_id = ? AND available_at <= ? AND available_at >= ?
                      AND regime IS NULL
                    """,
                    (position_id, upper, lower),
                ).fetchone()
                unlabeled = int(row["unlabeled"])
        totals = {
            row["relation"]: (int(row["arrivals"]), int(row["weapons"])) for row in rows
        }
        same = totals.get(SecondaryRelation.SAME.value, (0, 0))
        opposite = totals.get(SecondaryRelation.OPPOSITE.value, (0, 0))
        return SignalFlowCensus(
            as_of=as_of,
            window_seconds=float(window_seconds),
            same_count=same[0],
            same_weapons=same[1],
            opposite_count=opposite[0],
            opposite_weapons=opposite[1],
            unlabeled_count=unlabeled,
        )

    def reap_signal_arrivals(self, now: datetime) -> int:
        """Bound the SignalFlow plane — the co-shipped reaper (§8.3-5). Returns rows deleted.

        Two disjoint rules, both pure SQL over an index (no Python row loop inside the write lock):

        * **Window expiry** — ``expires_at <= now``. Every row carries a FINITE expiry (its arrival
          instant plus the position's charter window), so unlike the ``scenarios`` plane there is no
          no-clock-expiry cohort this reaper cannot reach.
        * **Closed / unknown position** — rows whose ``position_id`` has no live position row. The
          full-close path already deletes them inside the fill transaction; this is the backstop for
          the crash window between the two, and it is what makes the table's size bounded by the OPEN
          position set rather than by history.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                deleted = connection.execute(
                    "DELETE FROM position_signal_arrivals WHERE expires_at <= ?",
                    (_epoch_seconds(now),),
                ).rowcount
                deleted += connection.execute(
                    """
                    DELETE FROM position_signal_arrivals
                    WHERE position_id NOT IN (
                        SELECT position_id FROM shadow_account_positions
                    )
                    """
                ).rowcount
                connection.execute("COMMIT")
                return deleted
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    def _ensure_passive_measurement_enrollment(
        self, connection: sqlite3.Connection, observation_id: str,
        spec: PassiveMeasurementSpec | None, *, replay: bool = False,
    ) -> None:
        """Write only in the original approval transaction; never backfill a new book."""
        existing = connection.execute(
            "SELECT spec_json FROM passive_measurement_enrollments_v1 WHERE observation_id=?",
            (observation_id,),
        ).fetchone()
        if spec is None:
            return
        encoded = encode_measurement_spec(spec)
        if existing is not None:
            if existing["spec_json"] != encoded:
                raise ApprovalConflict("passive measurement enrollment is immutable")
            return
        if replay:
            raise ApprovalConflict("cannot reconstruct a missing original measurement enrollment")
        written_at = self._source_write_clock(connection)
        if written_at.tzinfo is None or written_at.utcoffset() is None:
            raise ValueError("measurement enrollment clock must be timezone-aware")
        connection.execute(
            "INSERT INTO passive_measurement_enrollments_v1 "
            "(observation_id, context_key, spec_json, available_at, written_at) VALUES (?, ?, ?, ?, ?)",
            (observation_id, spec.context_key, encoded, spec.accepted_at.timestamp(),
             max(written_at, spec.accepted_at).timestamp()),
        )

    def passive_measurement_expectations(
        self, context_key: str, as_of: datetime,
    ) -> tuple[PassiveMeasurementExpectation, ...]:
        """Reconcile the measurement denominator against committed approvals.

        Modern rows preserve the exact spec, even if delivery never happened.
        Old cost-context facts prove candidate identities, but cannot invent a
        lost book/deadline. The measurement reader resolves those identities from
        original roots or returns explicit missing evidence. Unsealed mature
        enrollment is unavailable evidence, never an empty successful cohort.
        """
        if not isinstance(context_key, str) or not context_key.strip():
            raise ValueError("measurement context must be nonempty")
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("measurement cutoff must be timezone-aware")
        cutoff = as_of.timestamp()
        token = ",passive_cost_context=" + hashlib.sha256(context_key.encode()).hexdigest() + ","
        connection = self._connect()
        try:
            self._seal_effect_transition_visibility(connection)
            rows = connection.execute(
                "SELECT observation_id, spec_json, available_at, written_at, visible_at "
                "FROM passive_measurement_enrollments_v1 WHERE context_key=? ORDER BY observation_id",
                (context_key,),
            ).fetchall()
            result = []
            for row in rows:
                spec = decode_measurement_spec(row["spec_json"])
                if (spec.observation_id, spec.context_key) != (row["observation_id"], context_key):
                    raise ValueError("measurement enrollment identity conflict")
                if spec.deadline > as_of:
                    continue
                clocks = [row[name] for name in ("available_at", "written_at", "visible_at")]
                if any(type(v) not in (float, int) or not math.isfinite(v)
                       or v < spec.accepted_at.timestamp() for v in clocks) or clocks != sorted(clocks):
                    raise ValueError("mature measurement enrollment visibility is unverified")
                if max(clocks) > cutoff:
                    # Confirmed future birth cannot censor an earlier cohort.
                    continue
                result.append(PassiveMeasurementExpectation(spec.observation_id, spec))
            legacy = connection.execute(
                "SELECT f.client_order_id, f.prepared_at, f.execution_cost_basis, "
                "f.symbol, f.position_side, f.order_quantity, "
                "t.available_at, t.written_at, t.visible_at "
                "FROM execution_order_facts f "
                "JOIN effect_outbox o ON o.client_order_id=f.client_order_id AND o.action='entry' "
                "LEFT JOIN passive_measurement_enrollments_v1 e ON e.observation_id=f.client_order_id "
                "LEFT JOIN effect_transitions_v1 t ON t.client_order_id=f.client_order_id "
                "AND t.entity_kind='execution_projection' AND t.from_state IS NULL AND t.to_state='prepared' "
                "WHERE e.observation_id IS NULL AND instr(',' || f.execution_cost_basis || ',', ?) > 0 "
                "ORDER BY f.client_order_id",
                (token,),
            ).fetchall()
            for row in legacy:
                prepared = datetime.fromisoformat(row["prepared_at"])
                if prepared.tzinfo is None or prepared.utcoffset() is None:
                    raise ValueError("legacy measurement preparation clock is unverified")
                if prepared > as_of:
                    continue
                clocks = [row[name] for name in ("available_at", "written_at", "visible_at")]
                if any(type(v) not in (float, int) or not math.isfinite(v)
                       or v < prepared.timestamp() for v in clocks) or clocks != sorted(clocks):
                    raise ValueError("legacy measurement enrollment visibility is unverified")
                if max(clocks) > cutoff:
                    continue
                contexts = [part for part in row["execution_cost_basis"].split(",")
                            if part.startswith("passive_cost_context=")]
                if contexts != [token.strip(",")]:
                    raise ValueError("legacy measurement context tokens conflict")
                quantity = row["order_quantity"]
                if type(quantity) not in (float, int) or not math.isfinite(quantity) or quantity <= 0:
                    raise ValueError("legacy measurement approved quantity is unverified")
                result.append(PassiveMeasurementExpectation(
                    row["client_order_id"], None, row["symbol"], Side(row["position_side"]), quantity,
                ))
            return tuple(result)
        finally:
            connection.close()

    def _campaign_ref_for_prepare(self, connection, order, ref, *, planned_add_leg_id=None):
        if ref is not None and type(ref) is not CampaignDispatchRef:
            raise ApprovalConflict("campaign_dispatch_ref_invalid")
        encoded = None if ref is None else _management_json(ref)
        old = connection.execute("SELECT campaign_dispatch_ref_json FROM execution_order_facts WHERE client_order_id=?",
                                 (order.client_order_id,)).fetchone()
        if old is not None:
            if encoded is not None and encoded != old[0]:
                raise ApprovalConflict("campaign_dispatch_ref_immutable")
            decode_campaign_dispatch_ref(old[0])
            return old[0]  # Replay preserves first-write truth, including legacy NULL.
        if ref is None:
            if campaign_dispatch_ref_required(connection, order, planned_add_leg_id=planned_add_leg_id):
                raise ApprovalConflict("campaign_dispatch_ref_required")
            return None
        validate_campaign_dispatch_ref(connection, ref, order=order, planned_add_leg_id=planned_add_leg_id,
            as_of=self._knowledge_clock())
        return encoded

    @staticmethod
    def _write_campaign_dispatch_ref(connection, client_order_id, encoded):
        if encoded is not None:
            changed = connection.execute("UPDATE execution_order_facts SET campaign_dispatch_ref_json=? "
                "WHERE client_order_id=? AND campaign_dispatch_ref_json IS NULL", (encoded, client_order_id)).rowcount
            if changed != 1:
                raise ApprovalConflict("campaign_dispatch_ref_immutable")

    def _campaign_dispatch_denial(self, connection, client_order_id):
        ref = connection.execute("SELECT campaign_dispatch_ref_json FROM execution_order_facts WHERE client_order_id=?",
                                 (client_order_id,)).fetchone()
        if ref is None or ref[0] is None:
            return None
        return campaign_dispatch_denial(connection, client_order_id=client_order_id, as_of=self._knowledge_clock())

    def prepare(
        self,
        order: ApprovedOrder,
        reservation: RiskReservation,
        *,
        fail_after_statement: int | None = None,
        planned_add_leg_id: str | None = None,
        passive_measurement_spec: PassiveMeasurementSpec | None = None,
        campaign_spec: TradeCampaignSpec | None = None,
        inventory_layer: InventoryLayerRef | None = None,
        campaign_cost_rates: RoundTripCostRates | None = None,
        campaign_unpaid_entry_book_quote: float | None = None,
        campaign_dispatch_ref: CampaignDispatchRef | None = None,
    ) -> EffectOutcome:
        if order.action not in (OrderAction.ENTRY, OrderAction.ADD):
            raise ValueError(
                "prepare accepts only risk-increasing orders; use prepare_management"
            )
        # Durable per-rung consumption key for an 08 ADD (batch-2 S1-2): recorded on the order facts
        # at prepare so the rung's consumption survives independent of the (non-atomic) scenario mark.
        # REQUIRED for an ADD (batch-3 MINOR): a None key would leave the rung's consumption blank, so
        # a filled ADD would never register in ``filled_add_rung_ids`` -> the SAME rung could re-fire =
        # a double-ADD hole. An ENTRY (or any non-ADD) must NOT carry a rung key.
        if order.action is OrderAction.ADD:
            if planned_add_leg_id is None:
                raise ValueError("an ADD order requires a planned_add_leg_id (rung consumption key)")
        elif planned_add_leg_id is not None:
            raise ValueError("planned_add_leg_id is only valid for an ADD order")
        binding_telemetry = BindingTelemetryRecord(
            cell_key=order.cell_key,
            decision="approve",
            reasons=order.constraint_bindings,
            arming_state=order.arming_state,
            observed_at=order.approved_at,
        )
        self._validate_binding(order, reservation)
        if (campaign_cost_rates is None) != (campaign_unpaid_entry_book_quote is None):
            raise ApprovalConflict("campaign cost policy and book quote must be supplied together")
        if passive_measurement_spec is not None:
            spec = passive_measurement_spec
            if (
                type(spec) is not PassiveMeasurementSpec or order.action is not OrderAction.ENTRY
                or (spec.observation_id, spec.symbol, spec.side, spec.requested_quantity)
                != (order.client_order_id, order.symbol, self._position_side(order), order.quantity)
                or spec.accepted_at < order.approved_at
            ):
                raise ApprovalConflict("passive measurement does not bind the approved entry")
            contexts = [part for part in order.execution_cost_basis.split(",")
                        if part.startswith("passive_cost_context=")]
            expected_context = "passive_cost_context=" + hashlib.sha256(spec.context_key.encode()).hexdigest()
            if contexts and contexts != [expected_context]:
                raise ApprovalConflict("passive measurement differs from the approved cost context")
        connection = self._connect()
        statements = 0
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            dispatch_json = self._campaign_ref_for_prepare(connection, order, campaign_dispatch_ref,
                planned_add_leg_id=planned_add_leg_id)
            row = connection.execute(
                """
                SELECT a.*, o.state AS outbox_state, o.action AS outbox_action,
                       o.payload_digest AS outbox_payload_digest
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                WHERE a.approval_id = ? OR a.client_order_id = ?
                """,
                (order.approval_id, order.client_order_id),
            ).fetchone()
            if row is not None:
                if (
                    row["approval_id"] != order.approval_id
                    or row["client_order_id"] != order.client_order_id
                    or row["payload_digest"] != order.payload_digest
                    or row["reservation_id"] != reservation.reservation_id
                    or row["outbox_action"] not in (None, order.action.value)
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                if row["outbox_action"] is None:
                    connection.execute(
                        "UPDATE effect_outbox SET action = ? WHERE approval_id = ?",
                        (order.action.value, order.approval_id),
                    )
                self._ensure_order_facts(
                    connection,
                    order,
                    correlation_cluster=reservation.correlation_cluster,
                    planned_add_leg_id=planned_add_leg_id,
                )
                self._append_effect_binding_telemetry(
                    connection,
                    approval_id=order.approval_id,
                    record=binding_telemetry,
                )
                self._ensure_passive_measurement_enrollment(
                    connection, order.client_order_id, passive_measurement_spec, replay=True,
                )
                campaign_binding = connection.execute(
                    "SELECT 1 FROM campaign_order_bindings_v1 WHERE client_order_id = ?",
                    (order.client_order_id,),
                ).fetchone()
                if campaign_binding:
                    bind_campaign_order(connection, order, reservation,
                        position_id=self._position_id(order), planned_add_leg_id=planned_add_leg_id,
                        written_at=max(self._knowledge_clock(), order.approved_at),
                        spec=campaign_spec, layer=inventory_layer)
                elif campaign_spec is not None or inventory_layer is not None:
                    raise ApprovalConflict("legacy order campaign attribution requires migration evidence")
                if campaign_cost_rates is not None:
                    bind_campaign_cost(connection, order, rates=campaign_cost_rates,
                        unpaid_entry_book_quote=campaign_unpaid_entry_book_quote,
                        written_at=max(self._knowledge_clock(), order.approved_at))
                connection.execute("COMMIT")
                self._seal_after_commit(connection, "prepare_replay")
                return EffectOutcome(False, EffectState(row["outbox_state"]), "replay")

            if order.action is OrderAction.ENTRY:
                from auto_trade.storage.scenario_store import entry_declaration_denial

                declaration_reason = entry_declaration_denial(
                    connection, order.scenario_id, decision_as_of=order.approved_at
                )
                if declaration_reason is not None:
                    raise EntrySetupTerminalConflict(declaration_reason)

            if campaign_cost_rates is not None:
                from auto_trade.storage.exposure_targets import _assert_runtime_visible
                _assert_runtime_visible(connection, max(self._knowledge_clock(), order.approved_at))

            bind_order_target(connection, order,
                decision_at=max(self._knowledge_clock(), order.approved_at), replay=True)

            existing_reservation = connection.execute(
                "SELECT * FROM risk_reservations WHERE reservation_id = ?",
                (reservation.reservation_id,),
            ).fetchone()
            if existing_reservation is not None:
                raise ApprovalConflict("reservation is already bound to another effect")

            # S07 검수 반영 (quant #3·#4 / safety F5·F9): 예약 cap 재적용은 **구판 unscoped MIN**
            # 그대로다. S07 초안은 이 MIN 을 ``allocation_version`` 으로 스코프해 "래칫 해소"를
            # 주장했으나, 그것은 **하드 안전선의 완화**다 — 새 배분이 발행될 때마다 옛 예약의
            # 캡이 비교 대상에서 빠져 승인 가능한 위험이 커질 수 있고, 배분 벡터가 예약 캡을
            # 대체할 수 있다는 근거는 실측되지 않았다(그 재설계는 S15 소관). ``allocation_version``
            # 은 **기록만** 한다(아래 INSERT) — 판정에는 닿지 않는다.
            group_row = connection.execute(
                """
                SELECT COALESCE(SUM(COALESCE(residual_risk_cash, risk_cash)), 0)
                           AS reserved_risk_cash,
                       MIN(group_risk_cap_cash) AS existing_group_cap
                FROM risk_reservations
                WHERE group_id = ? AND state NOT IN (?, ?)
                """,
                (
                    reservation.group_id,
                    ReservationState.RELEASED.value,
                    ReservationState.CONSUMED.value,
                ),
            ).fetchone()
            existing_group_cap = group_row["existing_group_cap"]
            effective_group_cap = reservation.group_risk_cap_cash
            if existing_group_cap is not None:
                effective_group_cap = min(
                    effective_group_cap, float(existing_group_cap)
                )
            projected_group_risk = (
                float(group_row["reserved_risk_cash"]) + reservation.risk_cash
            )
            if projected_group_risk > effective_group_cap + 1e-9:
                raise ReservationCapExceeded("reservation group risk cap exceeded")

            inactive = self._active_reservation_filter()
            portfolio_row = connection.execute(
                """
                SELECT COALESCE(SUM(COALESCE(residual_risk_cash, risk_cash)), 0)
                           AS reserved_risk_cash,
                       MIN(portfolio_risk_cap_cash) AS existing_risk_cap,
                       MIN(portfolio_margin_cap_cash) AS existing_margin_cap,
                       COALESCE(SUM(COALESCE(residual_initial_margin, initial_margin)), 0)
                           AS reserved_margin_cash
                FROM risk_reservations
                WHERE state NOT IN (?, ?)
                """,
                inactive,
            ).fetchone()
            effective_portfolio_cap = reservation.portfolio_risk_cap_cash
            if portfolio_row["existing_risk_cap"] is not None:
                effective_portfolio_cap = min(
                    effective_portfolio_cap,
                    float(portfolio_row["existing_risk_cap"]),
                )
            if (
                float(portfolio_row["reserved_risk_cash"]) + reservation.risk_cash
                > effective_portfolio_cap + 1e-9
            ):
                raise ReservationCapExceeded("reservation portfolio risk cap exceeded")
            effective_margin_cap = reservation.portfolio_margin_cap_cash
            if portfolio_row["existing_margin_cap"] is not None:
                effective_margin_cap = min(
                    effective_margin_cap,
                    float(portfolio_row["existing_margin_cap"]),
                )
            if (
                float(portfolio_row["reserved_margin_cash"])
                + reservation.initial_margin
                > effective_margin_cap + 1e-9
            ):
                raise ReservationCapExceeded("reservation portfolio margin cap exceeded")

            cluster_row = connection.execute(
                """
                SELECT COALESCE(SUM(COALESCE(residual_risk_cash, risk_cash)), 0)
                           AS reserved_risk_cash,
                       MIN(cluster_risk_cap_cash) AS existing_cluster_cap
                FROM risk_reservations
                WHERE correlation_cluster = ? AND state NOT IN (?, ?)
                """,
                (reservation.correlation_cluster, *inactive),
            ).fetchone()
            effective_cluster_cap = reservation.cluster_risk_cap_cash
            if cluster_row["existing_cluster_cap"] is not None:
                effective_cluster_cap = min(
                    effective_cluster_cap,
                    float(cluster_row["existing_cluster_cap"]),
                )
            if (
                float(cluster_row["reserved_risk_cash"]) + reservation.risk_cash
                > effective_cluster_cap + 1e-9
            ):
                raise ReservationCapExceeded("reservation cluster risk cap exceeded")

            connection.execute(
                """
                INSERT INTO risk_reservations (
                    reservation_id, version, group_id, group_risk_cap_cash,
                    portfolio_risk_cap_cash, cluster_risk_cap_cash,
                    portfolio_margin_cap_cash, intent_id, intent_payload_digest,
                    symbol, side, correlation_cluster, risk_cash, notional,
                    initial_margin, state, expires_at, allocation_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reservation.reservation_id,
                    reservation.version,
                    reservation.group_id,
                    reservation.group_risk_cap_cash,
                    reservation.portfolio_risk_cap_cash,
                    reservation.cluster_risk_cap_cash,
                    reservation.portfolio_margin_cap_cash,
                    reservation.intent_id,
                    reservation.intent_payload_digest,
                    reservation.symbol,
                    reservation.side.value,
                    reservation.correlation_cluster,
                    reservation.risk_cash,
                    reservation.notional,
                    reservation.initial_margin,
                    reservation.state.value,
                    reservation.expires_at.isoformat(),
                    reservation.allocation_version or None,
                ),
            )
            self._ensure_order_facts(
                connection,
                order,
                correlation_cluster=reservation.correlation_cluster,
                planned_add_leg_id=planned_add_leg_id,
            )
            self._write_campaign_dispatch_ref(connection, order.client_order_id, dispatch_json)
            self._ensure_passive_measurement_enrollment(
                connection, order.client_order_id, passive_measurement_spec,
            )
            bind_campaign_order(connection, order, reservation,
                position_id=self._position_id(order), planned_add_leg_id=planned_add_leg_id,
                written_at=max(self._knowledge_clock(), order.approved_at),
                spec=campaign_spec, layer=inventory_layer)
            if campaign_cost_rates is not None:
                bind_campaign_cost(connection, order, rates=campaign_cost_rates,
                    unpaid_entry_book_quote=campaign_unpaid_entry_book_quote,
                    written_at=max(self._knowledge_clock(), order.approved_at))
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            connection.execute(
                "INSERT INTO effect_approvals VALUES (?, ?, ?, ?, ?, ?)",
                (
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    reservation.reservation_id,
                    EffectState.READY.value,
                    "ready",
                ),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            connection.execute(
                """
                INSERT INTO effect_outbox (
                    effect_id, approval_id, client_order_id, payload_digest,
                    state, owner_fencing_token, claimed_at, action, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"effect:{order.approval_id}",
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    EffectState.READY.value,
                    None,
                    None,
                    order.action.value,
                    "ready",
                ),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            projection = ExecutionProjection.new(
                order.client_order_id,
                requested_quantity=order.quantity,
                close_position=order.close_position,
            )
            connection.execute(
                """
                INSERT INTO execution_projections (
                    client_order_id, requested_quantity, exchange_order_id, status,
                    cumulative_filled_quantity, average_fill_price,
                    protected_quantity, last_source_sequence,
                    execution_event_digests, protection_event_digests,
                    active_protection_quantities, retired_protection_ids,
                    close_position, last_observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._projection_values(projection),
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            self._append_effect_binding_telemetry(
                connection,
                approval_id=order.approval_id,
                record=binding_telemetry,
            )
            statements += 1
            self._inject_failure(statements, fail_after_statement)
            prepared_row = connection.execute(
                "SELECT prepared_at FROM execution_order_facts WHERE client_order_id = ?",
                (order.client_order_id,),
            ).fetchone()
            prepared_at = datetime.fromisoformat(prepared_row["prepared_at"])
            campaign_reason = campaign_order_budget_denial(connection,
                client_order_id=order.client_order_id,
                as_of=max(self._knowledge_clock(), order.approved_at),
                portfolio_version=order.portfolio_version, preparing=True)
            if campaign_reason is not None:
                raise ReservationCapExceeded(campaign_reason)
            for entity_kind, entity_id, to_state in (
                ("approval", order.approval_id, EffectState.READY.value),
                ("effect", f"effect:{order.approval_id}", EffectState.READY.value),
                ("reservation", reservation.reservation_id, ReservationState.RESERVED.value),
                ("execution_projection", order.client_order_id, ExecutionStatus.PREPARED.value),
            ):
                self._append_effect_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=order.client_order_id,
                    from_state=None,
                    to_state=to_state,
                    source_event_id=f"prepare:{order.approval_id}",
                    source_digest=order.payload_digest,
                    event_observed_at=order.approved_at,
                    available_at=prepared_at,
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "prepare")
            return EffectOutcome(True, EffectState.READY, "prepared")
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def prepare_management(self, order: ApprovedOrder, *, selected_layer_id: str | None = None,
                           campaign_dispatch_ref: CampaignDispatchRef | None = None) -> EffectOutcome:
        if order.action not in (OrderAction.PROTECT, OrderAction.REDUCE):
            raise ValueError("management prepare requires PROTECT or REDUCE action")
        connection = self._connect()
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            dispatch_json = self._campaign_ref_for_prepare(connection, order, campaign_dispatch_ref)
            row = connection.execute(
                """
                SELECT a.*, o.state AS outbox_state, o.action AS outbox_action,
                       o.payload_digest AS outbox_payload_digest
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                WHERE a.approval_id = ? OR a.client_order_id = ?
                """,
                (order.approval_id, order.client_order_id),
            ).fetchone()
            if row is not None:
                stored_digests = {
                    row["payload_digest"],
                    row["outbox_payload_digest"],
                }
                allowed_digests = ({order.payload_digest},)
                legacy_digest = None
                if order.working_type is WorkingType.CONTRACT_PRICE:
                    legacy_digest = legacy_contract_payload_digest(order)
                    allowed_digests += ({legacy_digest},)
                pre_source_digest = pre_source_management_payload_digest(order)
                allowed_digests += ({pre_source_digest},)
                if order.working_type is WorkingType.CONTRACT_PRICE:
                    allowed_digests += ({
                        pre_source_management_payload_digest(order, legacy_compat=True)
                    },)
                if (
                    row["approval_id"] != order.approval_id
                    or row["client_order_id"] != order.client_order_id
                    or row["reservation_id"] is not None
                    or row["outbox_action"] not in (None, order.action.value)
                    or stored_digests not in allowed_digests
                ):
                    raise ApprovalConflict("approval or client order payload conflict")
                if stored_digests != {order.payload_digest}:
                    legacy_parent = connection.execute(
                        "SELECT parent_client_order_id FROM execution_order_facts "
                        "WHERE client_order_id = ?",
                        (order.client_order_id,),
                    ).fetchone()
                    if (
                        legacy_parent is None
                        or legacy_parent["parent_client_order_id"] is None
                        or legacy_parent["parent_client_order_id"]
                        != order.parent_client_order_id
                    ):
                        raise ApprovalConflict(
                            "legacy management parent binding is unavailable"
                        )
                    connection.execute(
                        "UPDATE effect_approvals SET payload_digest = ? WHERE approval_id = ?",
                        (order.payload_digest, order.approval_id),
                    )
                    connection.execute(
                        "UPDATE effect_outbox SET payload_digest = ? WHERE approval_id = ?",
                        (order.payload_digest, order.approval_id),
                    )
                    # The durable close-layer selection binds the SAME payload identity as the
                    # two rows above (``bind_layer_close`` refuses a selection whose digest no
                    # longer matches its order). A pre-source/legacy upgrade that rewrote only
                    # the approval+outbox would strand this row on the retired digest and make
                    # every later replay of this client_order_id an unrecoverable
                    # "close layer selection conflict" — carry the upgrade to all three.
                    connection.execute(
                        "UPDATE layer_close_selections_v1 SET payload_digest = ? "
                        "WHERE client_order_id = ?",
                        (order.payload_digest, order.client_order_id),
                    )
                if row["outbox_action"] is None:
                    connection.execute(
                        "UPDATE effect_outbox SET action = ? WHERE approval_id = ?",
                        (order.action.value, order.approval_id),
                    )
                self._ensure_order_facts(connection, order, correlation_cluster=None)
                bind_layer_close(connection, order, position_id=self._position_id(order),
                    selected_layer_id=selected_layer_id,
                    written_at=max(self._knowledge_clock(), order.approved_at), replay=True)
                connection.execute(
                    "UPDATE execution_projections SET close_position = ? "
                    "WHERE client_order_id = ?",
                    (int(order.close_position), order.client_order_id),
                )
                connection.execute("COMMIT")
                return EffectOutcome(False, EffectState(row["outbox_state"]), "replay")

            connection.execute(
                """
                INSERT INTO effect_approvals (
                    approval_id, client_order_id, payload_digest,
                    reservation_id, state, reason
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    None,
                    EffectState.READY.value,
                    "ready",
                ),
            )
            connection.execute(
                """
                INSERT INTO effect_outbox (
                    effect_id, approval_id, client_order_id, payload_digest,
                    state, owner_fencing_token, claimed_at, action, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"effect:{order.approval_id}",
                    order.approval_id,
                    order.client_order_id,
                    order.payload_digest,
                    EffectState.READY.value,
                    None,
                    None,
                    order.action.value,
                    "ready",
                ),
            )
            self._ensure_order_facts(connection, order, correlation_cluster=None)
            self._write_campaign_dispatch_ref(connection, order.client_order_id, dispatch_json)
            bind_layer_close(connection, order, position_id=self._position_id(order),
                selected_layer_id=selected_layer_id,
                written_at=max(self._knowledge_clock(), order.approved_at), replay=False)
            projection = ExecutionProjection.new(
                order.client_order_id,
                requested_quantity=order.quantity,
                close_position=order.close_position,
            )
            connection.execute(
                """
                INSERT INTO execution_projections (
                    client_order_id, requested_quantity, exchange_order_id, status,
                    cumulative_filled_quantity, average_fill_price,
                    protected_quantity, last_source_sequence,
                    execution_event_digests, protection_event_digests,
                    active_protection_quantities, retired_protection_ids,
                    close_position, last_observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._projection_values(projection),
            )
            prepared_row = connection.execute(
                "SELECT prepared_at FROM execution_order_facts WHERE client_order_id = ?",
                (order.client_order_id,),
            ).fetchone()
            prepared_at = datetime.fromisoformat(prepared_row["prepared_at"])
            for entity_kind, entity_id, to_state in (
                ("approval", order.approval_id, EffectState.READY.value),
                ("effect", f"effect:{order.approval_id}", EffectState.READY.value),
                ("execution_projection", order.client_order_id, ExecutionStatus.PREPARED.value),
            ):
                self._append_effect_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=order.client_order_id,
                    from_state=None,
                    to_state=to_state,
                    source_event_id=f"prepare:{order.approval_id}",
                    source_digest=order.payload_digest,
                    event_observed_at=order.approved_at,
                    available_at=prepared_at,
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "prepare_management")
            return EffectOutcome(True, EffectState.READY, "prepared")
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def claim(
        self,
        order: ApprovedOrder,
        context: ApprovalContext,
        lease: OwnerLease,
    ) -> EffectOutcome:
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
                (lease.aggregate_key,),
            ).fetchone()
            if (
                owner is None
                or owner["owner_id"] != lease.owner_id
                or int(owner["fencing_token"]) != lease.fencing_token
                or datetime.fromisoformat(owner["expires_at"]) < context.now
            ):
                raise OwnershipConflict("stale fencing token")

            row = connection.execute(
                """
                SELECT a.*, o.state AS outbox_state, o.action AS outbox_action,
                       r.version AS durable_reservation_version,
                       r.state AS durable_reservation_state
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                WHERE a.approval_id = ?
                """,
                (order.approval_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("effect was not prepared")
            if (
                row["client_order_id"] != order.client_order_id
                or row["payload_digest"] != order.payload_digest
                or row["outbox_action"] not in (None, order.action.value)
            ):
                raise ApprovalConflict("approval payload conflict")
            if order.action in (OrderAction.ENTRY, OrderAction.ADD) and (
                row["durable_reservation_version"] is None
                or row["durable_reservation_state"] is None
            ):
                raise ApprovalConflict("effect was not prepared")
            state = EffectState(row["outbox_state"])
            if state is not EffectState.READY:
                connection.execute("COMMIT")
                return EffectOutcome(False, state, "already_claimed")

            authority = AuthorityVersionStore.read_from_connection(connection)
            reason = self._durable_denial_reason(order, context.now, row, authority)
            if reason is None:
                reason = self._campaign_dispatch_denial(connection, order.client_order_id)
            if reason is None and order.action in (OrderAction.ENTRY, OrderAction.ADD):
                reason = order_target_denial(connection,
                    client_order_id=order.client_order_id, decision_at=context.now) or campaign_order_budget_denial(connection,
                    client_order_id=order.client_order_id, as_of=context.now,
                    portfolio_version=authority.portfolio_version)
            if reason is None and order.action in (OrderAction.ENTRY, OrderAction.ADD):
                # maker E (설계 §② 7): coverage conflict(UNKNOWN_DATA)로 동결된 working
                # maker 가 같은 심볼에 있으면 그 심볼의 실제 체결 노출량을 증명할 수 없다 —
                # 신규 same-symbol risk increase 는 여기(모든 risk-increase 의 단일 durable
                # 관문)서 거부한다. 리스크-감소(REDUCE/PROTECT)는 대상 아님(구조확정 2).
                tape_conflict = connection.execute(
                    "SELECT 1 FROM passive_order_projections "
                    "WHERE symbol = ? AND (coverage_state LIKE 'conflict:%' "
                    "OR coverage_state LIKE 'recovering:%') LIMIT 1",
                    (order.symbol,),
                ).fetchone()
                if tape_conflict is not None:
                    reason = "passive_tape_unknown"
            if reason is None and order.action is OrderAction.ENTRY:
                reason = self._entry_setup_terminal_reason(
                    connection, order.scenario_id, order.leg_id, decision_as_of=context.now
                )
            if reason is None and order.action is OrderAction.REDUCE:
                # 설계패스 장치 ② (slice 42h): a management REDUCE (partial reduce or
                # full-flatten close_position) may never claim more quantity than the
                # position currently has open. Re-read inside the claim transaction so a
                # snapshot drift — a prior partial reduce, or the exit lane's own protective
                # close settling the position first under the shared reducer serialization —
                # is rejected here rather than recording a double-close.
                reason = self._reduce_residual_denial(connection, order)
            next_state = EffectState.DENIED if reason else EffectState.CLAIMED
            next_reason = reason or "claimed"
            updated = connection.execute(
                """
                UPDATE effect_outbox
                SET state = ?, owner_fencing_token = ?, claimed_at = ?,
                    action = COALESCE(action, ?), reason = ?, kill_epoch = ?
                WHERE approval_id = ? AND state = ?
                """,
                (
                    next_state.value,
                    lease.fencing_token,
                    # The claim instant, recorded for every action whose IN-FLIGHT AGE is consumed:
                    # ENTRY/ADD (the resume gate) and — added by M10 — REDUCE. Without it a
                    # claimed-but-unfilled REDUCE is ageless, so "working right now" and "orphaned days
                    # ago" are indistinguishable and any duplicate-exit guard keyed on it would seal
                    # exits forever (worse than the duplicate it prevents). Safe for the claim-rate kill
                    # metrics: ``_count_claims_since`` filters on ONE explicit action (ENTRY or ADD, one
                    # axis each), so the NULL was a redundant second guard, not the guard.
                    # PROTECT stays NULL on purpose: a resting protective order rests indefinitely by
                    # design, so a "claim age" carries no meaning for it (and nothing reads one).
                    # A DENIED claim records nothing — it never became in-flight.
                    (
                        context.now.isoformat()
                        if reason is None
                        and order.action
                        in (OrderAction.ENTRY, OrderAction.ADD, OrderAction.REDUCE)
                        else None
                    ),
                    order.action.value,
                    next_reason,
                    # Durable claim-time kill epoch (== the authority epoch this CAS just
                    # verified equal). The fill transaction compares the live epoch against
                    # it and aborts on any advance, closing the kill claim->fill TOCTOU.
                    order.kill_epoch,
                    order.approval_id,
                    EffectState.READY.value,
                ),
            ).rowcount
            if updated != 1:
                raise RuntimeError("effect outbox CAS did not update exactly one row")
            approval_updated = connection.execute(
                "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                (next_state.value, next_reason, order.approval_id),
            ).rowcount
            if approval_updated != 1:
                raise RuntimeError("effect approval CAS did not update exactly one row")
            reservation_released = False
            if reason is not None and row["reservation_id"] is not None:
                reservation_released = connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE reservation_id = ? AND state = ?
                    """,
                    (
                        ReservationState.RELEASED.value,
                        row["reservation_id"],
                        ReservationState.RESERVED.value,
                    ),
                ).rowcount == 1
            # 구조확정 5: every deny is durable telemetry, not only an outbox reason — so
            # the learning loop observes every entry deny by reading binding_telemetry
            # alone (prepare records approve/soft-deny telemetry; this covers the durable
            # authority deny that only surfaces at claim). Cell-keyed entries only; a
            # management order (cell_key is None) carries no learning cell to attribute.
            if reason is not None and order.cell_key is not None:
                self._append_binding_telemetry(
                    connection,
                    BindingTelemetryRecord(
                        cell_key=order.cell_key,
                        decision="deny",
                        reasons=(reason,),
                        arming_state=order.arming_state,
                        observed_at=context.now,
                    ),
                )
            for entity_kind, entity_id in (
                ("approval", order.approval_id),
                ("effect", f"effect:{order.approval_id}"),
            ):
                self._append_effect_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=order.client_order_id,
                    from_state=EffectState.READY.value,
                    to_state=next_state.value,
                    source_event_id=f"claim:{order.approval_id}:{next_state.value}",
                    source_digest=order.payload_digest,
                    event_observed_at=context.now,
                    available_at=context.now,
                )
            if reservation_released:
                self._append_effect_transition(
                    connection,
                    entity_kind="reservation",
                    entity_id=row["reservation_id"],
                    client_order_id=order.client_order_id,
                    from_state=ReservationState.RESERVED.value,
                    to_state=ReservationState.RELEASED.value,
                    source_event_id=f"claim:{order.approval_id}:{next_state.value}",
                    source_digest=order.payload_digest,
                    event_observed_at=context.now,
                    available_at=context.now,
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "claim")
            return EffectOutcome(reason is None, next_state, next_reason)
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def resume_entry_or_abandon(
        self,
        client_order_id: str,
        now: datetime,
        lease: OwnerLease,
        *,
        forced_reason: str | None = None,
    ) -> str | None:
        """Durable abandon gate for an unfilled READY/CLAIMED risk-increasing effect.

        A crash between the claim commit and the entry fill leaves a CLAIMED effect that a
        later tick resumes at the fill (driven off the durable projection, since the rebuilt
        order's clock no longer matches for a re-``claim``). But a resume fill is a *fresh*
        public-book simulation, not an in-flight order, so the durable authority must be
        re-read before it: 정책3 (kill blocks every new entry — no exception) outranks
        구조확정2's risk-reduction carve-out, which applies only to protection/exit paths.

        Returns the durable deny reason (and denies the outbox + releases the reservation in
        one transaction) when the risk increase can no longer legitimately fill:

          * ``kill_entries`` — the kill was tripped during downtime.
          * ``reservation_released`` — the reservation is no longer RESERVED.
          * ``reservation_expiry_missing`` / ``reservation_expired`` — the risk increase cannot
            prove a live bounded capacity approval at ``now``; this gate owns the check even when
            the periodic reaper has not run.
          * ``forced_reason`` — the caller's post-intent execution check rejected the risk
            increase. This explicit veto may also seal an unclaimed READY prepare; without it,
            READY remains owned by the reservation/intent TTL reapers.

        Returns ``None`` when the risk increase may still fill (CLAIMED, reservation live,
        no kill), or when READY has no explicit forced veto. Idempotent (guarded RESERVED ->
        RELEASED, READY|CLAIMED -> DENIED CAS), fenced by the effect-outbox lease like ``claim``.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if forced_reason is not None:
            forced_reason = forced_reason.strip()
            if not forced_reason:
                raise ValueError("forced_reason must be non-empty when provided")
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
                (lease.aggregate_key,),
            ).fetchone()
            if (
                owner is None
                or owner["owner_id"] != lease.owner_id
                or int(owner["fencing_token"]) != lease.fencing_token
                or datetime.fromisoformat(owner["expires_at"]) < now
            ):
                raise OwnershipConflict("stale fencing token")
            row = connection.execute(
                """
                SELECT a.approval_id, a.reservation_id,
                       o.state AS outbox_state,
                       o.action AS outbox_action,
                       o.kill_epoch AS approved_kill_epoch,
                       r.state AS reservation_state,
                       r.expires_at AS reservation_expires_at,
                       p.status AS projection_status,
                       p.cumulative_filled_quantity AS cumulative_filled_quantity,
                       bt.cell_key AS binding_cell_key,
                       bt.arming_state AS binding_arming_state
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                JOIN execution_projections p ON p.client_order_id = a.client_order_id
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                LEFT JOIN binding_telemetry_effects bte ON bte.approval_id = a.approval_id
                LEFT JOIN binding_telemetry bt ON bt.id = bte.telemetry_id
                WHERE a.client_order_id = ?
                """,
                (client_order_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("effect was not prepared")
            outbox_state = EffectState(row["outbox_state"])
            if outbox_state not in (EffectState.READY, EffectState.CLAIMED):
                # Any terminal disposition is already converged.
                connection.execute("COMMIT")
                return None
            if outbox_state is EffectState.READY and forced_reason is None:
                # An unclaimed prepare is not a resume. It may only be sealed by an explicit
                # post-intent execution veto (e.g. invalidation); otherwise its TTL reaper owns it.
                connection.execute("COMMIT")
                return None
            if row["outbox_action"] not in (
                OrderAction.ENTRY.value,
                OrderAction.ADD.value,
            ):
                raise ApprovalConflict(
                    "resume_entry_or_abandon requires a risk-increasing effect"
                )
            if (
                ExecutionStatus(row["projection_status"])
                is not ExecutionStatus.PREPARED
                or float(row["cumulative_filled_quantity"]) != 0.0
            ):
                # The outbox deliberately remains CLAIMED after record_execution, so the
                # outbox state alone is not proof that abandoning is safe. Never rewrite an
                # already-filled economic effect to DENIED or release its consumed risk cap.
                raise ApprovalConflict("entry is no longer claimed and unfilled")
            if connection.execute(
                "SELECT 1 FROM passive_order_projections WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone() is not None:
                # Acceptance may commit before its deterministic NEW event. PREPARED alone
                # cannot prove zero exposure: the collector can already owe historical fills.
                raise ApprovalConflict("accepted passive entry requires reconciliation before abandonment")
            authority = AuthorityVersionStore.read_from_connection(connection)
            reservation_active = (
                row["reservation_state"] == ReservationState.RESERVED.value
            )
            reservation_expires_at = (
                None
                if row["reservation_expires_at"] is None
                else datetime.fromisoformat(row["reservation_expires_at"])
            )
            approved_kill_epoch = row["approved_kill_epoch"]
            if authority.kill_entries:
                reason = "kill_entries"
            elif (
                approved_kill_epoch is not None
                and authority.kill_epoch != approved_kill_epoch
            ):
                # A kill tripped (advancing the monotonic epoch) then cleared during the
                # downtime — kill_entries reads clear now, but the epoch drift proves an
                # entry-kill fired in the claim->resume window (정책3). Abandon rather than
                # resume-fill (also the record_execution guard's belt-and-suspenders).
                reason = "kill_epoch_changed"
            elif not reservation_active:
                reason = "reservation_released"
            elif reservation_expires_at is None:
                # A risk-increasing effect without a bounded reservation cannot prove that
                # its capacity approval is still live. Fail closed and durably release it.
                reason = "reservation_expiry_missing"
            elif reservation_expires_at < now:
                # Do not depend on the periodic reaper having run before a fill. The book's
                # honest receive time is the commit authority, so a RESERVED row can still be
                # too old to consume.
                reason = "reservation_expired"
            elif forced_reason is not None:
                reason = forced_reason
            else:
                reason = self._campaign_dispatch_denial(connection, client_order_id) or order_target_denial(connection,
                    client_order_id=client_order_id, decision_at=now) or campaign_order_budget_denial(connection,
                    client_order_id=client_order_id, as_of=now,
                    portfolio_version=authority.portfolio_version)
                if reason is None:
                    connection.execute("COMMIT")
                    return None
            outbox_updated = connection.execute(
                """
                UPDATE effect_outbox
                SET state = ?, reason = ?
                WHERE approval_id = ? AND state = ?
                """,
                (
                    EffectState.DENIED.value,
                    reason,
                    row["approval_id"],
                    outbox_state.value,
                ),
            ).rowcount
            if outbox_updated != 1:
                raise ApprovalConflict("resume abandon outbox CAS lost")
            approval_updated = connection.execute(
                "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                (EffectState.DENIED.value, reason, row["approval_id"]),
            ).rowcount
            if approval_updated != 1:
                raise ApprovalConflict("resume abandon approval CAS lost")
            reservation_released = False
            if reservation_active and row["reservation_id"] is not None:
                reservation_released = connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE reservation_id = ? AND state = ?
                    """,
                    (
                        ReservationState.RELEASED.value,
                        row["reservation_id"],
                        ReservationState.RESERVED.value,
                    ),
                ).rowcount == 1
            for entity_kind, entity_id in (
                ("approval", row["approval_id"]),
                ("effect", f"effect:{row['approval_id']}"),
            ):
                self._append_operational_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=client_order_id,
                    from_state=outbox_state.value,
                    to_state=EffectState.DENIED.value,
                    reason=reason,
                    available_at=now,
                )
            if reservation_released:
                self._append_operational_transition(
                    connection,
                    entity_kind="reservation",
                    entity_id=row["reservation_id"],
                    client_order_id=client_order_id,
                    from_state=ReservationState.RESERVED.value,
                    to_state=ReservationState.RELEASED.value,
                    reason=reason,
                    available_at=now,
                )
            if row["binding_cell_key"] is not None:
                raw_key = json.loads(row["binding_cell_key"])
                self._append_binding_telemetry(
                    connection,
                    BindingTelemetryRecord(
                        cell_key=CellKey(
                            strategy_id=raw_key["strategy_id"],
                            regime=raw_key["regime"],
                            side=Side(raw_key["side"]),
                            style=raw_key["style"],
                        ),
                        decision="deny",
                        reasons=(reason,),
                        arming_state=row["binding_arming_state"],
                        observed_at=now,
                    ),
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "resume_entry_or_abandon")
            return reason
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reverify_working_entry(self, client_order_id: str, now: datetime) -> str | None:
        """working(NEW/PARTIALLY_FILLED) passive 진입의 read-only durable 재검증 (maker E).

        ``resume_entry_or_abandon`` 의 판정축(라이브 authority·claim-시점 epoch·reservation
        상태/만료)을 그대로 재사용하되 **무변이**다 — working maker 는 zero-fill 과 partial
        의 종결 경로가 달라(전자=전체 release, 후자=residual 만 settle) 판정과 집행을 분리
        해야 한다. 사유 반환 시 집행(취소·release·settle)은 호출측(entry lane drive)이
        각 국면의 전용 API 로 수행한다.

        reservation 은 RESERVED **또는 PARTIALLY_CONSUMED** 를 live 로 본다(C2 — partial
        working 의 잔여 cap 이 그 상태로 산다).
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                """
                SELECT o.state AS outbox_state, o.action AS outbox_action,
                       o.kill_epoch AS approved_kill_epoch,
                       r.state AS reservation_state,
                       r.expires_at AS reservation_expires_at
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                WHERE a.client_order_id = ?
                """,
                (client_order_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("effect was not prepared")
            if EffectState(row["outbox_state"]) is not EffectState.CLAIMED:
                raise ApprovalConflict("working entry requires a live CLAIMED outbox")
            if row["outbox_action"] not in (
                OrderAction.ENTRY.value,
                OrderAction.ADD.value,
            ):
                raise ApprovalConflict("reverify requires a risk-increasing effect")
            authority = AuthorityVersionStore.read_from_connection(connection)
            declaration_reason = None
            if row["outbox_action"] == OrderAction.ENTRY.value:
                declaration_reason = self._entry_setup_terminal_reason_for_client_order(
                    connection, client_order_id, decision_as_of=now
                )
            campaign_reason = order_target_denial(connection,
                client_order_id=client_order_id, decision_at=now) or campaign_order_budget_denial(connection,
                client_order_id=client_order_id, as_of=now,
                portfolio_version=authority.portfolio_version)
            connection.execute("COMMIT")
        reservation_live = row["reservation_state"] in (
            ReservationState.RESERVED.value,
            ReservationState.PARTIALLY_CONSUMED.value,
        )
        reservation_expires_at = (
            None
            if row["reservation_expires_at"] is None
            else datetime.fromisoformat(row["reservation_expires_at"])
        )
        approved_kill_epoch = row["approved_kill_epoch"]
        if authority.kill_entries:
            return "kill_entries"
        if (
            approved_kill_epoch is not None
            and authority.kill_epoch != approved_kill_epoch
        ):
            return "kill_epoch_changed"
        if not reservation_live:
            return "reservation_released"
        if reservation_expires_at is None:
            return "reservation_expiry_missing"
        if reservation_expires_at < now:
            return "reservation_expired"
        return declaration_reason or campaign_reason

    def abandon_working_passive_entry(
        self,
        cancel_event: ExecutionEvent,
        now: datetime,
        lease: OwnerLease,
        *,
        reason: str,
    ) -> ExecutionProjection:
        """zero-fill working(NEW) passive 진입의 원자 종결 (maker E — 설계 §③ kill/invalidation).

        한 트랜잭션에서: NEW→CANCELED 실행 이벤트 기록(→ 예약 전이 기계가 cum==0 terminal
        을 RELEASE_PENDING 으로) → outbox CLAIMED→DENIED → 예약 →RELEASED → deny 텔레메트리.
        ``resume_entry_or_abandon`` 이 NEW 를 hard-raise 하는 것(경제 효과 보호)과 달리 이
        API 는 **cum==0 인 NEW 만** 받는다 — partial 은 position 이 실존하므로 여기로 오면
        ApprovalConflict(잔여는 ``settle_passive_residual``)."""
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        reason = reason.strip()
        if not reason:
            raise ValueError("reason must be non-empty")
        if cancel_event.status is not ExecutionStatus.CANCELED:
            raise ValueError("abandon requires a CANCELED execution event")
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, now)
            row = connection.execute(
                """
                SELECT a.approval_id, a.reservation_id,
                       o.state AS outbox_state, o.action AS outbox_action,
                       p.status AS projection_status,
                       p.cumulative_filled_quantity AS cumulative_filled_quantity,
                       r.state AS reservation_state,
                       bt.cell_key AS binding_cell_key,
                       bt.arming_state AS binding_arming_state
                FROM effect_approvals a
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                JOIN execution_projections p ON p.client_order_id = a.client_order_id
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                LEFT JOIN binding_telemetry_effects bte ON bte.approval_id = a.approval_id
                LEFT JOIN binding_telemetry bt ON bt.id = bte.telemetry_id
                WHERE a.client_order_id = ?
                """,
                (cancel_event.client_order_id,),
            ).fetchone()
            if row is None:
                raise ApprovalConflict("effect was not prepared")
            if EffectState(row["outbox_state"]) is not EffectState.CLAIMED:
                raise ApprovalConflict("abandon requires a live CLAIMED outbox")
            if row["outbox_action"] != OrderAction.ENTRY.value:
                raise ApprovalConflict("abandon requires an ENTRY effect")
            if (
                ExecutionStatus(row["projection_status"]) is not ExecutionStatus.NEW
                or float(row["cumulative_filled_quantity"]) != 0.0
            ):
                raise ApprovalConflict(
                    "abandon requires a zero-fill working entry — a partial settles its "
                    "residual instead"
                )
            updated = self._record_lifecycle_event_in_transaction(
                connection, cancel_event, protection=False
            )
            outbox_changed = connection.execute(
                """
                UPDATE effect_outbox
                SET state = ?, reason = ?
                WHERE approval_id = ? AND state = ?
                """,
                (
                    EffectState.DENIED.value,
                    reason,
                    row["approval_id"],
                    EffectState.CLAIMED.value,
                ),
            ).rowcount
            if outbox_changed != 1:
                raise ApprovalConflict("passive abandon outbox CAS lost")
            approval_changed = connection.execute(
                "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                (EffectState.DENIED.value, reason, row["approval_id"]),
            ).rowcount
            if approval_changed != 1:
                raise ApprovalConflict("passive abandon approval CAS lost")
            reservation_from = None
            reservation_changed = False
            if row["reservation_id"] is not None:
                current_reservation = connection.execute(
                    "SELECT state FROM risk_reservations WHERE reservation_id = ?",
                    (row["reservation_id"],),
                ).fetchone()
                reservation_from = (
                    None if current_reservation is None else current_reservation["state"]
                )
                reservation_changed = connection.execute(
                    """
                    UPDATE risk_reservations
                    SET state = ?
                    WHERE reservation_id = ? AND state IN (?, ?)
                    """,
                    (
                        ReservationState.RELEASED.value,
                        row["reservation_id"],
                        ReservationState.RESERVED.value,
                        ReservationState.RELEASE_PENDING.value,
                    ),
                ).rowcount == 1
            if row["binding_cell_key"] is not None:
                raw_key = json.loads(row["binding_cell_key"])
                self._append_binding_telemetry(
                    connection,
                    BindingTelemetryRecord(
                        cell_key=CellKey(
                            strategy_id=raw_key["strategy_id"],
                            regime=raw_key["regime"],
                            side=Side(raw_key["side"]),
                            style=raw_key["style"],
                        ),
                        decision="deny",
                        reasons=(reason,),
                        arming_state=row["binding_arming_state"],
                        observed_at=now,
                    ),
                )
            for entity_kind, entity_id in (
                ("approval", row["approval_id"]),
                ("effect", f"effect:{row['approval_id']}"),
            ):
                self._append_operational_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=cancel_event.client_order_id,
                    from_state=EffectState.CLAIMED.value,
                    to_state=EffectState.DENIED.value,
                    reason=reason,
                    available_at=now,
                )
            if reservation_changed and reservation_from is not None:
                self._append_operational_transition(
                    connection,
                    entity_kind="reservation",
                    entity_id=row["reservation_id"],
                    client_order_id=cancel_event.client_order_id,
                    from_state=reservation_from,
                    to_state=ReservationState.RELEASED.value,
                    reason=reason,
                    available_at=now,
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "abandon")
            return updated
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def settle_passive_residual(
        self, client_order_id: str, *, reason: str | None = None
    ) -> bool:
        """Terminal partial maker 의 잔여 cap과 claimed effect를 원자적으로 종결한다.

        체결분은 position(heat)이 계상하므로 reservation 을 PARTIALLY_CONSUMED→CONSUMED 로
        은퇴시키면 잔여 cap 이 정확히 풀린다(CONSUMED 는 모든 cap SUM 에서 제외). projection
        은 PARTIALLY_FILLED 로 남는다 — X6 단발 partial 과 동일한 "부분 포지션 개설" 종결
        형이다. Tape 관측 수명이 끝난 ``working=0`` 행만 정산하고, 같은
        transaction 에서 outbox도 TERMINAL로 닫아 intent reaper의 보존 근거와
        경제적 수명이 일치한다. ``reason``은 kill epoch 전진처럼 verified recovery
        tape와 경제 원장을 의도적으로 분리한 terminal disposition을 durable 기록해 crash
        sweeper가 회계 유실과 구분하게 한다. 멱등: 이미 CONSUMED 면 False."""
        if reason is not None:
            reason = reason.strip()
            if not reason:
                raise ValueError("reason must be non-empty when provided")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            identity = connection.execute(
                "SELECT a.reservation_id, a.approval_id FROM effect_approvals a "
                "JOIN passive_order_projections pp ON pp.client_order_id = a.client_order_id "
                "WHERE a.client_order_id = ? AND pp.working = 0",
                (client_order_id.strip(),),
            ).fetchone()
            updated = connection.execute(
                """
                UPDATE risk_reservations
                SET state = ?,
                    residual_risk_cash = NULL,
                    residual_notional = NULL,
                    residual_initial_margin = NULL
                WHERE reservation_id = (
                    SELECT a.reservation_id
                    FROM effect_approvals a
                    JOIN passive_order_projections pp
                      ON pp.client_order_id = a.client_order_id
                    WHERE a.client_order_id = ? AND pp.working = 0
                )
                  AND state = ?
                """,
                (
                    ReservationState.CONSUMED.value,
                    client_order_id.strip(),
                    ReservationState.PARTIALLY_CONSUMED.value,
                ),
            ).rowcount
            if updated == 1:
                terminalized = connection.execute(
                    """
                    UPDATE effect_outbox
                    SET state = ?, reason = ?
                    WHERE client_order_id = ? AND state = ?
                    """,
                    (
                        EffectState.TERMINAL.value,
                        reason or "passive_residual_settled",
                        client_order_id.strip(),
                        EffectState.CLAIMED.value,
                    ),
                ).rowcount
                if terminalized != 1:
                    raise RuntimeError(
                        "passive residual settlement did not terminalize one claimed effect"
                    )
                if identity is None or identity["reservation_id"] is None:
                    raise ApprovalConflict("passive residual settlement identity is missing")
                changed_at = self._source_write_clock(connection)
                self._append_operational_transition(
                    connection,
                    entity_kind="reservation",
                    entity_id=identity["reservation_id"],
                    client_order_id=client_order_id.strip(),
                    from_state=ReservationState.PARTIALLY_CONSUMED.value,
                    to_state=ReservationState.CONSUMED.value,
                    reason=reason or "passive_residual_settled",
                    available_at=changed_at,
                )
                self._append_operational_transition(
                    connection,
                    entity_kind="effect",
                    entity_id=f"effect:{identity['approval_id']}",
                    client_order_id=client_order_id.strip(),
                    from_state=EffectState.CLAIMED.value,
                    to_state=EffectState.TERMINAL.value,
                    reason=reason or "passive_residual_settled",
                    available_at=changed_at,
                )
            else:
                converged = connection.execute(
                    """
                    SELECT r.state AS reservation_state, o.state AS outbox_state,
                           o.reason AS outbox_reason
                    FROM effect_approvals a
                    JOIN effect_outbox o ON o.approval_id = a.approval_id
                    LEFT JOIN risk_reservations r
                      ON r.reservation_id = a.reservation_id
                    WHERE a.client_order_id = ?
                    """,
                    (client_order_id.strip(),),
                ).fetchone()
                if (
                    converged is None
                    or converged["reservation_state"]
                    != ReservationState.CONSUMED.value
                    or converged["outbox_state"] != EffectState.TERMINAL.value
                    or (
                        reason is not None
                        and converged["outbox_reason"] != reason
                    )
                ):
                    raise ApprovalConflict(
                        "passive residual disposition did not economically converge"
                    )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "settle_passive_residual")
        return updated == 1

    def abandon_stale_management_exit(
        self,
        client_order_id: str,
        now: datetime,
        lease: OwnerLease,
        *,
        reason: str,
        campaign_cancel_decision_id: str | None = None,
    ) -> bool:
        """Seal an orphaned, never-settled REDUCE effect (M10 stale-exit recovery sweep).

        The measured S0-1 duplicate-exit defect (``test_a_second_frames_partial_reduce_duplicates
        _the_exit``): a crash between a partial reduce's claim and its fill leaves a durable
        CLAIMED+PREPARED effect. The manage gate suppresses new partials only while that effect is
        provably FRESH — beyond the protection window it deliberately fails OPEN ("no REDUCE
        recovery sweep today"), and if the same decision identity ever re-fires (a FROZEN frame
        across a restart re-elects the same idempotency key), the orphan resume-fills on top of the
        replacement partial and the position over-closes off two half-intents.

        THIS is that recovery sweep. Scope is deliberately the two never-settled dispositions only:

          * outbox READY|CLAIMED  x  projection PREPARED  x  cumulative fill == 0.0

        Nothing economic has happened there, so DENIED is a pure seal — the resume path
        (``_market_reduce``: ``outbox is DENIED -> "denied"``) can never fill it afterwards.
        NEW / UNKNOWN / UNKNOWN_RECONCILE rows are NOT touched (boot reconcile owns unproven
        acks — blind-sealing one could orphan a real resting effect), and any recorded fill
        refuses the seal (never rewrite an economic effect to DENIED).

        Returns True when the seal committed, False when the row was not in a sealable state
        (already terminal / already filled / unknown — the caller logs and leaves it to its
        owner). Fenced by the effect-outbox lease like every mutation on this aggregate.

        AGE-BLIND BY CONTRACT (grok REFUTE, 2026-08-05): this primitive does not judge
        staleness — a freshly-claimed row passed in IS sealed. The freshness predicate
        (``_exit_pending_fresh``, protection-window bound) is owned by the manage sweep, the
        original production caller; never call this against an effect you have not first proven
        orphaned. A supplied campaign_cancel_decision_id instead requires an exact sealed newer
        target cancelling an earlier ordinary campaign partial, verified in this transaction.
        FULL-FLATTEN EXEMPTION: ``close_position`` rows are NOT sealable (returns
        False) — a duplicate flatten is harmless (the second closes nothing), so sealing one
        buys no dup protection and could only DELAY a kill/full exit while a frozen frame
        keeps re-firing the same idempotency key.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        reason = reason.strip()
        if not reason:
            raise ValueError("reason must be non-empty")
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
                (lease.aggregate_key,),
            ).fetchone()
            if (
                owner is None
                or owner["owner_id"] != lease.owner_id
                or int(owner["fencing_token"]) != lease.fencing_token
                or datetime.fromisoformat(owner["expires_at"]) < now
            ):
                raise OwnershipConflict("stale fencing token")
            row = connection.execute(
                """
                SELECT o.approval_id, o.state AS outbox_state, o.action AS outbox_action,
                       p.status AS projection_status,
                       p.close_position AS close_position,
                       p.cumulative_filled_quantity AS cumulative_filled_quantity
                FROM effect_outbox o
                JOIN execution_projections p ON p.client_order_id = o.client_order_id
                WHERE o.client_order_id = ?
                """,
                (client_order_id,),
            ).fetchone()
            if row is None:
                connection.execute("COMMIT")
                return False
            if row["outbox_action"] != OrderAction.REDUCE.value:
                raise ApprovalConflict(
                    "abandon_stale_management_exit requires a REDUCE effect"
                )
            if campaign_cancel_decision_id is not None:
                from auto_trade.storage.trade_campaign_ledger import validate_campaign_reduce_cancellation
                validate_campaign_reduce_cancellation(connection, client_order_id=client_order_id,
                    decision_id=campaign_cancel_decision_id, request_id=reason, now=now)
            sealable = (
                EffectState(row["outbox_state"])
                in (EffectState.READY, EffectState.CLAIMED)
                and ExecutionStatus(row["projection_status"]) is ExecutionStatus.PREPARED
                and float(row["cumulative_filled_quantity"]) == 0.0
                # full-flatten exemption — docstring 참조 (중복 flatten 무해·kill 지연만 유발)
                and not bool(row["close_position"])
            )
            if not sealable:
                connection.execute("COMMIT")
                return False
            updated = connection.execute(
                """
                UPDATE effect_outbox
                SET state = ?, reason = ?
                WHERE client_order_id = ? AND state IN (?, ?)
                """,
                (
                    EffectState.DENIED.value,
                    reason,
                    client_order_id,
                    EffectState.READY.value,
                    EffectState.CLAIMED.value,
                ),
            ).rowcount
            if updated != 1:
                # claim CAS 와 동일 대칭 (grok REFUTE S3): SELECT 와 UPDATE 사이가 같은
                # IMMEDIATE 트랜잭션이라 현실적으로 불가하지만, 침묵 성공 반환은 금지.
                raise RuntimeError("stale-exit seal CAS did not update exactly one row")
            connection.execute(
                "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                (EffectState.DENIED.value, reason, row["approval_id"]),
            )
            for entity_kind, entity_id in (
                ("approval", row["approval_id"]),
                ("effect", f"effect:{row['approval_id']}"),
            ):
                self._append_operational_transition(
                    connection,
                    entity_kind=entity_kind,
                    entity_id=entity_id,
                    client_order_id=client_order_id,
                    from_state=row["outbox_state"],
                    to_state=EffectState.DENIED.value,
                    reason=reason,
                    available_at=now,
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "abandon_stale_management_exit")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def count_entry_claims_since(self, cutoff: datetime) -> int:
        """Claims that opened a NEW position since ``cutoff`` (the ``entry_rate:`` kill axis)."""
        return self._count_claims_since(cutoff, OrderAction.ENTRY)

    def count_add_claims_since(self, cutoff: datetime) -> int:
        """Claims that INCREMENTED an open position since ``cutoff`` (the ``add_rate:`` kill axis).

        KILL-1 (2026-07-27): ADD used to be summed into the single entry-rate counter, so planned
        pyramiding onto a winner spent the churn budget meant for NEW positions and killed the
        bot's own entries. The two axes are counted and thresholded independently now — see
        ``infra/kill.py``. REDUCE/PROTECT are excluded from BOTH (a risk-reducing or protective
        claim is never rate-limited: 구조확정 2).
        """
        return self._count_claims_since(cutoff, OrderAction.ADD)

    def _count_claims_since(self, cutoff: datetime, action: OrderAction) -> int:
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("cutoff must be timezone-aware")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*)
                FROM effect_outbox
                WHERE claimed_at IS NOT NULL
                  AND action = ?
                  AND (
                    julianday(claimed_at) >= julianday(?)
                    OR julianday(claimed_at) IS NULL
                  )
                """,
                (
                    action.value,
                    cutoff.isoformat(),
                ),
            ).fetchone()
        return int(row[0])

    def counts(self) -> dict[str, int]:
        with self._connect() as connection:
            return {
                "reservations": connection.execute(
                    "SELECT COUNT(*) FROM risk_reservations"
                ).fetchone()[0],
                "approvals": connection.execute(
                    "SELECT COUNT(*) FROM effect_approvals"
                ).fetchone()[0],
                "outbox": connection.execute(
                    "SELECT COUNT(*) FROM effect_outbox"
                ).fetchone()[0],
            }

    def _append_effect_transition(
        self,
        connection: sqlite3.Connection,
        *,
        entity_kind: str,
        entity_id: str,
        client_order_id: str,
        from_state: Optional[str],
        to_state: str,
        source_event_id: str,
        source_digest: str,
        event_observed_at: datetime,
        available_at: datetime,
    ) -> str:
        """Append one durable state-transition row.

        ``written_at`` COMES FROM THE INJECTED CLOCK (2026-08-10). It used to be a raw
        ``datetime.now(timezone.utc)`` on a ``@staticmethod``, which could not reach
        ``self._knowledge_clock`` — so this store had one column on the wall clock while every other
        stamp it produces (``visible_at``, and the revision writer's own ``now``) followed the injected
        clock. That asymmetry is not cosmetic: ``read_effect_transitions`` filters on
        ``written_at <= as_of``, so under a VirtualClock replay (dataset time in the past, wall clock
        now) EVERY transition row failed the filter and ``read_execution_traces`` silently degraded to
        ``legacy_unverified`` — the replay audit could never prove a decision's state clocks.

        This does NOT weaken the no-lookahead guarantee. ``written_at`` is still floored at
        ``available_at`` below, and ``visible_at = MAX(seal_clock, available_at, written_at)``, so no
        ``as_of`` reader can ever see a row before the underlying event was available. What changes is
        only which clock DOMAIN the physical-write stamp lives in — the same one the readers compare it
        against.
        """
        if available_at < event_observed_at:
            raise ValueError("effect transition available_at cannot precede event time")
        physical_written_at = self._knowledge_clock()
        written_at = physical_written_at
        if written_at.tzinfo is None or written_at.utcoffset() is None:
            raise ValueError("knowledge_clock must return a timezone-aware datetime")
        if written_at < available_at:
            written_at = available_at
        semantic = {
            "schema_version": 1,
            "entity_kind": entity_kind,
            "entity_id": entity_id,
            "client_order_id": client_order_id,
            "from_state": from_state,
            "to_state": to_state,
            "source_event_id": source_event_id,
            "source_digest": source_digest,
            "event_observed_at": event_observed_at.astimezone(timezone.utc).isoformat(),
            "available_at": available_at.astimezone(timezone.utc).isoformat(),
        }
        transition_id = hashlib.sha256(
            json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        existing = connection.execute(
            "SELECT source_digest FROM effect_transitions_v1 WHERE transition_id = ?",
            (transition_id,),
        ).fetchone()
        if existing is not None:
            if existing["source_digest"] != source_digest:
                raise ApprovalConflict("effect transition payload conflict")
            return transition_id
        attest_visibility_clock(connection, "effect_store", physical_written_at.timestamp())
        ordinal = int(
            connection.execute(
                "SELECT COALESCE(MAX(transition_ordinal), 0) AS last_ordinal "
                "FROM effect_transitions_v1 WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()["last_ordinal"]
        ) + 1
        connection.execute(
            """
            INSERT INTO effect_transitions_v1 (
                transition_id, entity_kind, entity_id, client_order_id, from_state, to_state,
                source_event_id, source_digest, event_observed_at, available_at, written_at,
                transition_ordinal, schema_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2)
            """,
            (
                transition_id,
                entity_kind,
                entity_id,
                client_order_id,
                from_state,
                to_state,
                source_event_id,
                source_digest,
                event_observed_at.timestamp(),
                available_at.timestamp(),
                written_at.timestamp(),
                ordinal,
            ),
        )
        return transition_id

    def _append_operational_transition(
        self,
        connection: sqlite3.Connection,
        *,
        entity_kind: str,
        entity_id: str,
        client_order_id: str,
        from_state: Optional[str],
        to_state: str,
        reason: str,
        available_at: datetime,
    ) -> str:
        """Journal one non-market state CAS in the same transaction as the mutation.

        Operational sweeps (expiry, abandonment and reconciliation) do not own an
        ``ExecutionEvent``.  They still need a stable, typed source identity so the PIT
        fold cannot silently stop at READY/CLAIMED after the current-state row moved on.
        """
        if available_at.tzinfo is None or available_at.utcoffset() is None:
            raise ValueError("operational transition clock must be timezone-aware")
        payload = {
            "entity_kind": entity_kind,
            "entity_id": entity_id,
            "client_order_id": client_order_id,
            "from_state": from_state,
            "to_state": to_state,
            "reason": reason,
            "available_at": available_at.astimezone(timezone.utc).isoformat(),
        }
        source_digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        source_event_id = (
            f"operational:{entity_kind}:{entity_id}:{from_state}:{to_state}:"
            f"{source_digest[:16]}"
        )
        return self._append_effect_transition(
            connection,
            entity_kind=entity_kind,
            entity_id=entity_id,
            client_order_id=client_order_id,
            from_state=from_state,
            to_state=to_state,
            source_event_id=source_event_id,
            source_digest=source_digest,
            event_observed_at=available_at,
            available_at=available_at,
        )

    def read_effect_transitions(self, *, as_of: datetime) -> tuple[EffectTransitionV1, ...]:
        """Return only transitions both known and physically written by the requested PIT cut."""
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        with self._connect() as connection:
            self._seal_effect_transition_visibility(connection)
            rows = connection.execute(
                """
                SELECT * FROM effect_transitions_v1
                WHERE available_at <= ? AND written_at <= ?
                  AND visible_at IS NOT NULL AND visible_at <= ?
                ORDER BY client_order_id,
                         CASE WHEN transition_ordinal IS NULL THEN 1 ELSE 0 END,
                         transition_ordinal, written_at, transition_id
                """,
                (as_of.timestamp(), as_of.timestamp(), as_of.timestamp()),
            ).fetchall()
        return tuple(
            EffectTransitionV1(
                transition_id=row["transition_id"],
                entity_kind=row["entity_kind"],
                entity_id=row["entity_id"],
                client_order_id=row["client_order_id"],
                from_state=row["from_state"],
                to_state=row["to_state"],
                source_event_id=row["source_event_id"],
                source_digest=row["source_digest"],
                event_observed_at=datetime.fromtimestamp(
                    float(row["event_observed_at"]), tz=timezone.utc
                ),
                available_at=datetime.fromtimestamp(float(row["available_at"]), tz=timezone.utc),
                written_at=datetime.fromtimestamp(float(row["written_at"]), tz=timezone.utc),
                visible_at=(
                    None
                    if row["visible_at"] is None
                    else datetime.fromtimestamp(float(row["visible_at"]), tz=timezone.utc)
                ),
                transition_ordinal=(
                    None
                    if row["transition_ordinal"] is None
                    else int(row["transition_ordinal"])
                ),
                schema_version=int(row["schema_version"]),
            )
            for row in rows
        )

    def _seal_after_commit(self, connection: sqlite3.Connection, context: str) -> None:
        """Seal this write's evidence rows immediately after ITS OWN commit (2026-08-10).

        WHY EVERY WRITE PATH MUST DO THIS. ``visible_at`` proves COMMIT visibility, and the reader
        filters on ``visible_at <= as_of``. If only the READ path seals, the seal clock is by
        construction later than the caller's ``as_of`` (the caller reads its clock, then the read seals
        with a clock read afterwards), so a reader can never see the rows it just sealed — one clock
        tick between the two reads is enough to blank the result. That is not a test artifact: the
        manage/exit/calibration ticks and the scan lane all derive ``as_of`` from the same
        ``exchange_clock`` this store gets as its ``knowledge_clock``, so they were paying a one-tick
        visibility lag on every read, and the scan lane's ``recent_protective_loss_close`` reads with an
        ``as_of`` that is strictly in the past (``snapshot.captured_at``).

        Sealing at write time makes the read-path seal what its docstring always claimed it was — a
        CRASH fallback for rows whose process died before sealing — instead of the normal path. This
        mirrors the sibling stores, which have always sealed at write:
        ``learn/capture_completeness`` (expect/reconcile/fail), ``learn/calibration`` (fold),
        ``learn/exit_review`` (record).

        Fail-soft but never silent: the source rows are already durable, so a sealing failure must not
        turn into a false write failure — but it IS logged, because a silent ``except: pass`` here would
        hide a store fault that quietly degrades every downstream PIT read (§3-O②).
        """
        try:
            self._seal_effect_transition_visibility(connection)
        except Exception:
            logger.warning(
                "evidence visibility seal failed after commit (%s); the committed rows stay durable "
                "and the next writable reader seals them at a later, defensible clock",
                context,
                exc_info=True,
            )

    def _source_write_clock(self, connection: sqlite3.Connection) -> datetime:
        """Attest the actual physical write observation before applying event floors."""
        observed = self._knowledge_clock()
        if observed.tzinfo is None or observed.utcoffset() is None:
            raise ValueError("knowledge_clock must return a timezone-aware datetime")
        attest_visibility_clock(connection, "effect_store", observed.timestamp())
        return observed

    def _seal_effect_transition_visibility(self, connection: sqlite3.Connection) -> None:
        """Seal committed transitions at a later, defensible knowledge instant.

        ``written_at`` is assigned inside the source transaction, so by itself it cannot prove
        COMMIT visibility.  A crash leaves ``visible_at`` NULL; the next writable read seals it at
        that later clock.  Read-only consumers never fabricate a legacy visibility time.
        """
        if self._read_only:
            return
        # Acquire the write fence BEFORE reading the clock. A sealer that timestamps before
        # waiting for another writer can otherwise backdate that writer's later COMMIT.
        if connection.in_transaction:
            raise RuntimeError("visibility sealing requires a committed source transaction")
        connection.execute("BEGIN IMMEDIATE")
        try:
            visible_at = self._knowledge_clock()
            if visible_at.tzinfo is None or visible_at.utcoffset() is None:
                raise ValueError("knowledge_clock must return a timezone-aware datetime")
            changes_before = connection.total_changes
            seal_campaign_visibility(connection, visible_at)
            connection.execute(
                "UPDATE effect_transitions_v1 "
                "SET visible_at = MAX(?, available_at, written_at) WHERE visible_at IS NULL",
                (visible_at.timestamp(),),
            )
            connection.execute(
                "UPDATE passive_measurement_enrollments_v1 "
                "SET visible_at = MAX(?, available_at, written_at) WHERE visible_at IS NULL",
                (visible_at.timestamp(),),
            )
            fill_rows = connection.execute(
                "SELECT event_id, available_at FROM shadow_account_fills WHERE visible_at IS NULL"
            ).fetchall()
            for row in fill_rows:
                source_available = (
                    visible_at
                    if row["available_at"] is None
                    else datetime.fromisoformat(row["available_at"])
                )
                connection.execute(
                    "UPDATE shadow_account_fills SET visible_at = ? WHERE event_id = ?",
                    (max(visible_at, source_available).timestamp(), row["event_id"]),
                )
            revision_rows = connection.execute(
                "SELECT revision_id, available_at, written_at "
                "FROM shadow_fill_economics_revisions_v1 WHERE visible_at IS NULL"
            ).fetchall()
            for row in revision_rows:
                source_available = datetime.fromisoformat(row["available_at"])
                source_written = datetime.fromisoformat(row["written_at"])
                connection.execute(
                    "UPDATE shadow_fill_economics_revisions_v1 SET visible_at = ? "
                    "WHERE revision_id = ?",
                    (
                        max(visible_at, source_available, source_written).timestamp(),
                        row["revision_id"],
                    ),
                )
            # Cash-path raw funding needs the same physical fence as its derived fill revision.
            # Coverage is a mutable projection: every producer UPDATE clears its old seal.
            funding_rows = connection.execute(
                "SELECT position_id, settlement_grid, available_at, written_at "
                "FROM shadow_funding_settlements WHERE visible_at IS NULL "
                "AND source_digest IS NOT NULL AND available_at IS NOT NULL AND written_at IS NOT NULL"
            ).fetchall()
            for row in funding_rows:
                connection.execute(
                    "UPDATE shadow_funding_settlements SET visible_at = ? "
                    "WHERE position_id = ? AND settlement_grid = ?",
                    (max(visible_at, datetime.fromisoformat(row["available_at"]),
                         datetime.fromisoformat(row["written_at"])).timestamp(),
                     row["position_id"], row["settlement_grid"]),
                )
            coverage_rows = connection.execute(
                "SELECT position_id, schedule_available_at, updated_at "
                "FROM shadow_funding_coverage_v1 WHERE visible_at IS NULL"
            ).fetchall()
            for row in coverage_rows:
                connection.execute(
                    "UPDATE shadow_funding_coverage_v1 SET visible_at = ? WHERE position_id = ?",
                    (max(visible_at, datetime.fromisoformat(row["schedule_available_at"]),
                         datetime.fromisoformat(row["updated_at"])).timestamp(), row["position_id"]),
                )
            # A terminal tape watermark is an event boundary, not proof that its state was
            # visible before the source transaction committed. Match the existing fill/transition
            # post-commit seal; legacy rows without a recorded knowledge time stay unknown.
            terminal_rows = connection.execute(
                "SELECT client_order_id, terminal_available_at, coverage_as_of "
                "FROM passive_order_projections WHERE working = 0 AND coverage_state = 'ok' "
                "AND terminal_available_at IS NOT NULL AND terminal_visible_at IS NULL"
            ).fetchall()
            for row in terminal_rows:
                connection.execute(
                    "UPDATE passive_order_projections SET terminal_visible_at = ? "
                    "WHERE client_order_id = ? AND terminal_visible_at IS NULL",
                    (
                        max(visible_at, datetime.fromisoformat(row["terminal_available_at"]),
                            datetime.fromisoformat(row["coverage_as_of"])).timestamp(),
                        row["client_order_id"],
                    ),
                )
            # A read or exact retry with nothing to seal is a durable no-op. The
            # clock fence belongs to newly visible facts, not to polling. Check
            # before COMMIT so regression rolls every tentative seal back.
            if connection.total_changes != changes_before:
                attest_visibility_clock(connection, "effect_store", visible_at.timestamp())
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise

    @property
    def capture_source_path(self) -> str:
        return self._path

    @property
    def capture_source_store(self) -> str:
        return Path(self._path).name

    def _record_execution_capture_receipts(
        self,
        connection: sqlite3.Connection,
        events: tuple[ExecutionEvent, ...],
        expectations: tuple[CaptureReceiptIntent, ...],
        *,
        written: bool,
    ) -> None:
        if not expectations:
            return
        events_by_id = {event.event_id: event for event in events}
        for expectation in expectations:
            event = events_by_id[expectation.scope_key]
            durable_event = connection.execute(
                "SELECT event_digest FROM execution_events WHERE event_id = ?",
                (event.event_id,),
            ).fetchone()
            if durable_event is None:
                raise ValueError("execution capture receipt requires the durable event row")
            transition = connection.execute(
                "SELECT source_digest, available_at FROM effect_transitions_v1 "
                "WHERE source_event_id = ? AND entity_kind = 'execution_projection' "
                "ORDER BY written_at ASC LIMIT 1",
                (event.event_id,),
            ).fetchone()
            if expectation.plane is CapturePlane.EFFECT:
                source_digest = str(durable_event["event_digest"])
                source_available_at = (
                    None
                    if transition is None
                    else datetime.fromtimestamp(
                        float(transition["available_at"]), tz=timezone.utc
                    )
                )
            else:
                fill = connection.execute(
                    "SELECT economics_digest, available_at FROM shadow_account_fills "
                    "WHERE event_id = ?",
                    (event.event_id,),
                ).fetchone()
                if fill is None or not fill["economics_digest"]:
                    raise ValueError("fill capture expectation requires a positive durable fill")
                source_digest = fill["economics_digest"]
                source_available_at = datetime.fromisoformat(fill["available_at"])
            committed_at = self._knowledge_clock()
            if source_available_at is None:
                # A pre-transition legacy event has no defensible first-known clock.  The
                # recapture instant is honest; backdating it to the incoming replay payload is not.
                source_available_at = committed_at
            if committed_at < source_available_at:
                committed_at = source_available_at
            record_capture_receipt(
                connection,
                CaptureReceipt(
                    attempt_id=expectation.attempt_id,
                    plane=expectation.plane,
                    source_store=expectation.source_store,
                    source_key=event.event_id,
                    source_digest=source_digest,
                    expectation_digest=expectation.expectation_digest,
                    written=int(written),
                    duplicate=int(not written),
                    conflict=0,
                    error=0,
                    committed_at=committed_at,
                    source_available_at=source_available_at,
                ),
            )

    def record_execution(
        self,
        event: ExecutionEvent,
        lease: OwnerLease,
        *,
        position_markers: tuple["PositionMarker", ...] = (),
        passive_cancel_cutoff_at: datetime | None = None,
        capture_expectations: tuple[CaptureReceiptIntent, ...] = (),
        funding_schedule: FundingScheduleFact | None = None,
        funding_schedule_checked: bool = False,
    ) -> ExecutionProjection:
        """Record ONE execution event (+ any durable position markers) in one transaction."""
        return self.record_execution_batch(
            (event,),
            lease,
            position_markers=position_markers,
            passive_cancel_cutoff_at=passive_cancel_cutoff_at,
            capture_expectations=capture_expectations,
            funding_schedule=funding_schedule,
            funding_schedule_checked=funding_schedule_checked,
        )[0]

    def record_execution_batch(
        self,
        events: tuple[ExecutionEvent, ...],
        lease: OwnerLease,
        *,
        position_markers: tuple["PositionMarker", ...] = (),
        passive_cancel_cutoff_at: datetime | None = None,
        capture_expectations: tuple[CaptureReceiptIntent, ...] = (),
        funding_schedule: FundingScheduleFact | None = None,
        funding_schedule_checked: bool = False,
    ) -> tuple[ExecutionProjection, ...]:
        normalized = tuple(events)
        if not normalized:
            raise ValueError("execution batch must be non-empty")
        if any(not isinstance(event, ExecutionEvent) for event in normalized):
            raise ValueError("execution batch accepts ExecutionEvent values only")
        if len({event.client_order_id for event in normalized}) != len(normalized):
            raise ValueError("execution batch requires one event per client order id")
        expectations = tuple(capture_expectations)
        if any(
            item.plane not in (CapturePlane.EFFECT, CapturePlane.FILL)
            or item.expected != 1
            or item.scope_key not in {event.event_id for event in normalized}
            for item in expectations
        ):
            raise ValueError("execution capture expectations must bind one event and effect/fill plane")
        if len({item.attempt_id for item in expectations}) != len(expectations):
            raise ValueError("execution capture expectation attempt ids must be unique")
        if funding_schedule is not None and not isinstance(funding_schedule, FundingScheduleFact):
            raise TypeError("funding_schedule must be FundingScheduleFact")
        if not isinstance(funding_schedule_checked, bool):
            raise TypeError("funding_schedule_checked must be a boolean")
        markers = tuple(position_markers)
        if any(not isinstance(marker, PositionMarker) for marker in markers):
            raise ValueError("position_markers accepts PositionMarker values only")
        # Raw fill facts staged inside the transaction, emitted AFTER it (outside the try) — empty
        # on the replay/no-fill paths. Never mutated on a rolled-back batch (a raise skips the emit).
        notify_sink: list = []
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            for event in normalized:
                self._assert_effect_fence(connection, lease, event.observed_at)
            replayed: list[ExecutionProjection] = []
            existing_count = 0
            for event in normalized:
                existing = connection.execute(
                    "SELECT * FROM execution_events WHERE event_id = ?",
                    (event.event_id,),
                ).fetchone()
                if existing is None:
                    continue
                existing_count += 1
                if (
                    existing["client_order_id"] != event.client_order_id
                    or existing["event_digest"] not in {event.digest, event.legacy_digest}
                    or existing["event_kind"] != "execution"
                ):
                    raise ApprovalConflict("execution event id payload conflict")
                projection_row = connection.execute(
                    "SELECT * FROM execution_projections WHERE client_order_id = ?",
                    (event.client_order_id,),
                ).fetchone()
                if projection_row is None:
                    raise ApprovalConflict("execution projection was not prepared")
                replayed.append(self._projection_from_row(projection_row))
            if existing_count:
                if existing_count != len(normalized):
                    raise ApprovalConflict("execution batch cannot partially replay")
                self._record_execution_capture_receipts(
                    connection, normalized, expectations, written=False
                )
                connection.execute("COMMIT")
                self._seal_after_commit(connection, "record_execution_batch:replay")
                return tuple(replayed)
            self._assert_protective_batch_completeness(connection, normalized)
            for event in normalized:
                before = connection.execute("SELECT cumulative_filled_quantity FROM execution_projections WHERE client_order_id=?",
                                            (event.client_order_id,)).fetchone()
                accepted_maker = event.liquidity_role == "maker" and connection.execute(
                    "SELECT 1 FROM passive_order_projections WHERE client_order_id=?", (event.client_order_id,)).fetchone() is not None
                if (before is not None and before[0] == 0 and event.cumulative_filled_quantity > 0
                        and not accepted_maker):
                    reason = self._campaign_dispatch_denial(connection, event.client_order_id)
                    if reason is not None:
                        raise ApprovalConflict(reason)
                self._assert_entry_setup_not_terminal(connection, event)
            updated = tuple(
                self._record_lifecycle_event_in_transaction(
                    connection,
                    event,
                    protection=False,
                    notify_sink=notify_sink,
                    passive_cancel_cutoff_at=passive_cancel_cutoff_at,
                    funding_schedule=funding_schedule,
                    funding_schedule_checked=funding_schedule_checked,
                )
                for event in normalized
            )
            # Stamp the position markers in THIS transaction (atomic with the fills that caused
            # them). A crash-resume replays via the early-return replay path above, where the
            # fills already exist AND their markers already committed atomically here — so markers
            # are never re-applied out of band.
            for marker in markers:
                self._apply_position_marker(connection, marker)
            self._record_execution_capture_receipts(
                connection, normalized, expectations, written=True
            )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "record_execution_batch")
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        # Post-commit AND outside the transaction try: a rolled-back batch raises above and never
        # reaches here (no phantom alert); the replay path early-returns with the sink empty. The
        # observation seam thus sits entirely off the durable-write abort path (fully fail-soft).
        self._emit_recorded_fills(notify_sink)
        return updated

    def record_protection(
        self,
        event: ProtectionEvent,
        lease: OwnerLease,
    ) -> ExecutionProjection:
        return self._record_lifecycle_event(event, lease, protection=True)

    def read_projection(self, client_order_id: str) -> ExecutionProjection:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM execution_projections WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"unknown client_order_id: {client_order_id}")
        return self._projection_from_row(row)

    def intent_ids_with_protection_debt(self) -> frozenset[str]:
        """Intent ids of still-OPEN entries owing stop protection (open == a live position row).

        A read-only guard input for the durable-outbox intent reaper: a fill that landed
        but whose protective stop has not yet been credited (a crash in the fill->protection
        window) MUST keep its intent so a later tick can re-drive ``_place_protection`` — the
        intent + projection are the only recovery material. Pruning it at TTL (the reaper's
        default) would strand an unprotected shadow position forever. Once protection is
        credited the debt is zero (excluded here) and the intent consumes/reaps normally.

        "Open" is the LIVE position row in ``shadow_account_positions``, NOT the entry
        projection status: a closed position (its row deleted by the settling reduce/close)
        keeps a FILLED entry projection forever, and its ``cumulative_filled_quantity >
        protected_quantity`` debt term can still read true, so gating on projection status
        alone would REVIVE a closed position's debt and pin its intent unreapable. Joining the
        live position row drops a closed position out of the preserve-set so its intent reaps
        normally (the exit-lane close already retired the position).

        The link is ``risk_reservations.intent_id`` (== the durable outbox intent id,
        risk/engine.py:339,360) -> ``effect_approvals`` -> ``execution_projections`` /
        ``execution_order_facts`` -> ``shadow_account_positions`` (the position identity).
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.intent_id
                FROM risk_reservations r
                JOIN effect_approvals a ON a.reservation_id = r.reservation_id
                JOIN execution_projections p ON p.client_order_id = a.client_order_id
                JOIN execution_order_facts f ON f.client_order_id = a.client_order_id
                JOIN shadow_account_positions sp
                  ON sp.position_id =
                     f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':'
                     || f.position_side
                WHERE p.cumulative_filled_quantity > p.protected_quantity
                """
            ).fetchall()
        return frozenset(row["intent_id"] for row in rows)

    def intent_ids_with_unsettled_passive(self) -> frozenset[str]:
        """경제적으로 미정산인 passive 진입의 intent id — reaper 보존집합.

        fill 0 인 resting maker 는 protection debt 가 없어 기존 보존집합에 안 걸리는데,
        intent 는 drive 의 유일한 복구 재료(밴드·무효화·payoff 좌표)다 — TTL(15분) reap 이
        working 주문뿐 아니라 collector가 먼저 terminal로 닫은 주문의 잔여 정산·폴백을
        고아로 만들 수 있다. 정상 수명은 reservation의 RESERVED/PARTIALLY_CONSUMED가
        SSOT지만, coverage conflict working 행은 reaper가 reservation을 먼저 RELEASED로
        바꿔도 operator resolution이 intent 없이 고아가 되면 안 되므로 별도로 보존한다.
        Full fill의 outbox는 기존 효과 수명 규약상 CLAIMED에 남을 수 있으므로 보존 근거로
        쓰지 않는다."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.intent_id
                FROM risk_reservations r
                JOIN effect_approvals a ON a.reservation_id = r.reservation_id
                JOIN passive_order_projections pp ON pp.client_order_id = a.client_order_id
                WHERE r.state IN (?, ?)
                   OR pp.coverage_state LIKE 'conflict:%'
                   OR pp.coverage_state LIKE 'recovering:%'
                """,
                (
                    ReservationState.RESERVED.value,
                    ReservationState.PARTIALLY_CONSUMED.value,
                ),
            ).fetchall()
        return frozenset(row["intent_id"] for row in rows)

    def intent_ids_with_unfinished_denial(self) -> "frozenset[str]":
        """Intent ids whose effect was DENIED with a reason the scenario leg never received.

        READ-ONLY reaper input (astra A7d S1). ``abandon_working_passive_entry`` /
        ``resume_entry_or_abandon`` deny the outbox and record WHY in one transaction, and the
        scenario resolve is a SECOND transaction — a crash in between leaves the durable cause
        here and the leg still READY. If TTL passes before the next tick, the reaper takes that
        intent and the leg is journalled EXPIRED with no reason, converting a premise
        cancellation into an expiry. Preserving these ids for exactly one tick lets the ordinary
        drive path record the durable disposition first; it retires in that same tick.

        The reservation is the id carrier (same join as
        :meth:`intent_ids_with_unsettled_passive`) and it is RELEASED by the denial, which is
        precisely why the existing keep-sets miss these rows.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.intent_id
                FROM risk_reservations r
                JOIN effect_approvals a ON a.reservation_id = r.reservation_id
                JOIN effect_outbox o ON o.approval_id = a.approval_id
                WHERE o.state = ? AND o.reason IS NOT NULL AND o.reason <> ''
                """,
                (EffectState.DENIED.value,),
            ).fetchall()
        return frozenset(row["intent_id"] for row in rows)

    def read_open_protective_positions(self) -> tuple[OpenProtectedPosition, ...]:
        """Open (FILLED/PARTIALLY) entries with their live CONTRACT_PRICE protective bracket.

        The exit tick's reconstruction material: for every open position still carrying a
        live protective leg (STOP and/or TP, NEW/PARTIALLY_FILLED) this returns the parent
        entry projection, the position identity, and each active protective leg's facts +
        projection. The app-layer adapter rebuilds the ApprovedOrder bracket (via
        ``build_protective_order``) and the ProtectivePositionSnapshot from this material, so
        the store returns durable facts only. "Open" is the LIVE position row in
        ``shadow_account_positions`` (joined below), not the leg/projection status alone: a
        closed position's legs are usually terminal (FILLED/CANCELED) and the NEW/PARTIALLY
        filter excludes it, but a leg left NEW after the position closed some other way (e.g. a
        crash between the fill and the second bracket leg, during which the first leg's stop
        fired) would otherwise be simulated against a phantom position — the live-position join
        drops it, so the exit tick never fabricates a close against a nonexistent position.
        """
        with self._connect() as connection:
            leg_rows = connection.execute(
                """
                SELECT f.client_order_id, f.parent_client_order_id, f.order_kind,
                       f.stop_price, f.take_profit_price, f.working_type,
                       f.scenario_id, f.leg_id, f.symbol, f.position_side,
                       sp.quantity AS open_quantity,
                       sp.average_entry_price AS average_entry_price,
                       sp.position_version AS position_version,
                       sp.peak_favorable_price AS peak_favorable_price,
                       sp.tp1_consumed_at AS tp1_consumed_at,
                       sp.tp1_residual_floor AS tp1_residual_floor,
                       sp.charter_json AS charter_json,
                       sp.charter_digest AS charter_digest
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p ON p.client_order_id = f.client_order_id
                JOIN shadow_account_positions sp
                  ON sp.position_id =
                     f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':'
                     || f.position_side
                WHERE o.action = ?
                  AND f.working_type = ?
                  AND p.status IN (?, ?)
                ORDER BY f.parent_client_order_id, f.client_order_id
                """,
                (
                    OrderAction.PROTECT.value,
                    WorkingType.CONTRACT_PRICE.value,
                    ExecutionStatus.NEW.value,
                    ExecutionStatus.PARTIALLY_FILLED.value,
                ),
            ).fetchall()
            # Group protective legs by POSITION identity, NOT by parent order. After an 08 ADD a
            # single position carries protective legs under TWO parents — the ENTRY order AND each
            # ADD order (the ENTRY+ADD protection-credit model ``current_open_protection_debt_quantity``
            # already sums, :280-291). Folding them into one row makes the manage / exit tick process
            # the blended position ONCE (a per-parent grouping would double-process a post-ADD
            # position). For an ENTRY-only position (one parent) this is byte-identical to the prior
            # per-parent grouping (the first-occurrence order of the position id follows the same
            # ORDER BY, and its sole parent IS its entry order).
            by_position: dict[str, list[sqlite3.Row]] = {}
            for row in leg_rows:
                if row["parent_client_order_id"] is None:
                    raise ApprovalConflict("active protective leg has no parent order")
                position_id = (
                    f"{row['scenario_id']}:{row['leg_id']}:{row['symbol']}:"
                    f"{row['position_side']}"
                )
                by_position.setdefault(position_id, []).append(row)

            positions: list[OpenProtectedPosition] = []
            for _position_id, rows in by_position.items():
                first = rows[0]
                built = self._build_open_position(
                    connection,
                    scenario_id=first["scenario_id"],
                    leg_id=first["leg_id"],
                    symbol=first["symbol"],
                    position_side=first["position_side"],
                    open_quantity=float(first["open_quantity"]),
                    average_entry_price=float(first["average_entry_price"]),
                    position_version=int(first["position_version"]),
                    peak_favorable_price=first["peak_favorable_price"],
                    tp1_consumed_at=first["tp1_consumed_at"],
                    tp1_residual_floor=first["tp1_residual_floor"],
                    charter_json=first["charter_json"],
                    charter_digest=first["charter_digest"],
                    protective_leg_rows=rows,
                )
                if built is not None:
                    positions.append(built)
        return tuple(positions)

    def read_open_positions_without_protection(
        self,
    ) -> tuple[OpenProtectedPosition, ...]:
        """Open (FILLED/PARTIALLY) entries carrying NO active protective leg — fully orphaned.

        The boot-reconcile complement to :meth:`read_open_protective_positions`. A position whose
        every protective leg is terminal or absent (a crash in the fill->protection window that left
        neither a NEW/PARTIALLY STOP nor TP) is INVISIBLE to that reader's INNER JOIN on protective
        legs, so the boot re-arm sweep could never reach it and the runtime stuck DEGRADED
        (protective-only) forever. This returns exactly those orphans (``protective_legs=()``; the
        shared builder computes a 0 protection credit) so the boot reconcile can reconstruct a stop
        from 06's own approved geometry (``read_approved_stop_price`` over the position's funded
        parents — NOT the thesis invalidation, 2026-08-10) and re-arm. Only positions with an open ENTRY order
        are surfaced; a position with ANY active protective leg is excluded (it is the protective
        reader's domain).
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT sp.position_id AS position_id,
                       sp.quantity AS open_quantity,
                       sp.average_entry_price AS average_entry_price,
                       sp.position_version AS position_version,
                       sp.peak_favorable_price AS peak_favorable_price,
                       sp.tp1_consumed_at AS tp1_consumed_at,
                       sp.tp1_residual_floor AS tp1_residual_floor,
                       sp.charter_json AS charter_json,
                       sp.charter_digest AS charter_digest,
                       f.scenario_id AS scenario_id,
                       f.leg_id AS leg_id,
                       f.symbol AS symbol,
                       f.position_side AS position_side
                FROM shadow_account_positions sp
                JOIN execution_order_facts f
                  ON f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':'
                     || f.position_side = sp.position_id
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                WHERE o.action = ?
                  AND NOT EXISTS (
                      SELECT 1
                      FROM execution_order_facts pf
                      JOIN effect_outbox po ON po.client_order_id = pf.client_order_id
                      JOIN execution_projections pp
                        ON pp.client_order_id = pf.client_order_id
                      WHERE po.action = ?
                        AND pf.working_type = ?
                        AND pp.status IN (?, ?)
                        AND pf.scenario_id = f.scenario_id
                        AND pf.leg_id = f.leg_id
                        AND pf.symbol = f.symbol
                        AND pf.position_side = f.position_side
                  )
                ORDER BY sp.position_id
                """,
                (
                    OrderAction.ENTRY.value,
                    OrderAction.PROTECT.value,
                    WorkingType.CONTRACT_PRICE.value,
                    ExecutionStatus.NEW.value,
                    ExecutionStatus.PARTIALLY_FILLED.value,
                ),
            ).fetchall()
            positions: list[OpenProtectedPosition] = []
            for row in rows:
                built = self._build_open_position(
                    connection,
                    scenario_id=row["scenario_id"],
                    leg_id=row["leg_id"],
                    symbol=row["symbol"],
                    position_side=row["position_side"],
                    open_quantity=float(row["open_quantity"]),
                    average_entry_price=float(row["average_entry_price"]),
                    position_version=int(row["position_version"]),
                    peak_favorable_price=row["peak_favorable_price"],
                    tp1_consumed_at=row["tp1_consumed_at"],
                    tp1_residual_floor=row["tp1_residual_floor"],
                    charter_json=row["charter_json"],
                    charter_digest=row["charter_digest"],
                    protective_leg_rows=(),
                )
                if built is not None:
                    positions.append(built)
        return tuple(positions)

    def _build_open_position(
        self,
        connection: sqlite3.Connection,
        *,
        scenario_id: str,
        leg_id: str,
        symbol: str,
        position_side: str,
        open_quantity: float,
        average_entry_price: float,
        position_version: int,
        peak_favorable_price,
        tp1_consumed_at,
        tp1_residual_floor,
        charter_json=None,
        charter_digest=None,
        protective_leg_rows: Sequence[sqlite3.Row],
    ) -> Optional[OpenProtectedPosition]:
        """Resolve one open position's durable facts into an OpenProtectedPosition (shared builder).

        ONE SSOT for the ENTRY-fact resolution (entry order, projection, leverage, risk, first-fill,
        aggregated ENTRY+ADD protection credit) used by BOTH readers: the protective reader passes the
        position's live protective legs, the orphan reader passes an EMPTY leg set. Returns ``None``
        when the anchoring ENTRY order is not open (a phantom position — never fabricated), mirroring
        the prior inline ``continue``.
        """
        projection_cache: dict[str, ExecutionProjection] = {}

        def _projection(client_order_id: str) -> ExecutionProjection:
            cached = projection_cache.get(client_order_id)
            if cached is not None:
                return cached
            proj_row = connection.execute(
                "SELECT * FROM execution_projections WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
            if proj_row is None:
                raise ApprovalConflict("protective leg projection is unavailable")
            projection = self._projection_from_row(proj_row)
            projection_cache[client_order_id] = projection
            return projection

        # The position's ENTRY order (the R/MFE + protection-debt anchor). A position has exactly one
        # ENTRY order; a protective leg's parent may be that ENTRY or an ADD, so the entry projection
        # is resolved from the ENTRY-action order, not a leg's parent.
        entry_fact = connection.execute(
            """
            SELECT f.client_order_id
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            WHERE o.action = ?
              AND f.scenario_id = ? AND f.leg_id = ?
              AND f.symbol = ? AND f.position_side = ?
            """,
            (
                OrderAction.ENTRY.value,
                scenario_id,
                leg_id,
                symbol,
                position_side,
            ),
        ).fetchone()
        if entry_fact is None:
            raise ApprovalConflict(
                "protected position has no entry order (corrupt bracket)"
            )
        entry_client_order_id = entry_fact["client_order_id"]
        entry_projection = _projection(entry_client_order_id)
        if entry_projection.status not in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            # The entry that anchors the position is not open — skip rather than fabricate a
            # close against a phantom position (parity with the prior per-parent guard).
            return None
        entry_facts = connection.execute(
            "SELECT leverage, initial_risk_cash, order_quantity, regime, strategy_id, style "
            "FROM execution_order_facts WHERE client_order_id = ?",
            (entry_client_order_id,),
        ).fetchone()
        if entry_facts is None:
            raise ApprovalConflict(
                "protected position parent order facts are unavailable"
            )
        entry_leverage = int(entry_facts["leverage"])
        # Birth regime bound at OPEN on the immutable entry order fact (CellKey.regime).
        # NULL on a legacy / pre-CellKey entry -> None -> REGIME_TRANSITION abstains.
        birth_regime = entry_facts["regime"]
        # HF-2 item 5b: the OTHER two birth attribution axes, from the SAME immutable entry order fact
        # (never from the live scenario row). The scenario row is reaper-eligible, so sourcing the
        # attribution cell there made a decision record's ``strategy_id``/``style`` vanish once the
        # scenario was reaped — the axes were dropped exactly for the closed positions attribution
        # cares about. This is the source ``learn/exit_review`` already uses (order facts), so the two
        # planes now name a position's owning cell identically. NULL on a legacy/pre-CellKey entry.
        birth_strategy_id = entry_facts["strategy_id"]
        birth_style = entry_facts["style"]
        # The favorable-R denominator (per-unit risk = initial_risk_cash / initial_quantity)
        # lives ONCE on the immutable entry order fact — no dual on the position row. A
        # legacy/pre-X4b entry left either 0/NULL, so expose None and let the favorable-R
        # computation abstain rather than dividing by a fabricated risk.
        risk_cash_raw = entry_facts["initial_risk_cash"]
        initial_risk_cash = (
            None
            if risk_cash_raw is None or float(risk_cash_raw) <= 0
            else float(risk_cash_raw)
        )
        quantity_raw = entry_facts["order_quantity"]
        initial_quantity = (
            None
            if quantity_raw is None or float(quantity_raw) <= 0
            else float(quantity_raw)
        )
        # The true position-open instant = the EARLIEST entry fill (a multi-fill entry's
        # projection ``last_observed_at`` is the LAST fill, which would push a time-budget
        # deadline later = fail-open). NULL only if no entry fill is journaled yet.
        first_fill_row = connection.execute(
            "SELECT MIN(observed_at) AS first_fill_at FROM shadow_account_fills "
            "WHERE client_order_id = ? AND action = ?",
            (entry_client_order_id, OrderAction.ENTRY.value),
        ).fetchone()
        first_fill_raw = first_fill_row["first_fill_at"]
        first_fill_at = (
            None if first_fill_raw is None else datetime.fromisoformat(first_fill_raw)
        )
        # Aggregated protection credit over the position's ENTRY + ADD projections (the SAME
        # credit ``current_open_protection_debt_quantity`` sums). ENTRY-only -> the entry
        # projection's own protected_quantity (byte-identical to the old frame value); post-ADD
        # -> entry_qty + add_qty so the blended position is not falsely PROTECTION_DEBT. A fully-
        # orphaned position (no arm ever credited) reads 0 credit = full debt (fail-closed).
        credit_row = connection.execute(
            """
            SELECT COALESCE(SUM(p.protected_quantity), 0) AS credited
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            JOIN execution_projections p ON p.client_order_id = f.client_order_id
            WHERE o.action IN (?, ?)
              AND f.scenario_id = ? AND f.leg_id = ?
              AND f.symbol = ? AND f.position_side = ?
            """,
            (
                OrderAction.ENTRY.value,
                OrderAction.ADD.value,
                scenario_id,
                leg_id,
                symbol,
                position_side,
            ),
        ).fetchone()
        protected_quantity = float(credit_row["credited"])
        legs: list[ProtectiveLegFacts] = []
        for row in protective_leg_rows:
            legs.append(
                ProtectiveLegFacts(
                    client_order_id=row["client_order_id"],
                    order_kind=OrderKind(row["order_kind"]),
                    stop_price=(
                        None
                        if row["stop_price"] is None
                        else float(row["stop_price"])
                    ),
                    take_profit_price=(
                        None
                        if row["take_profit_price"] is None
                        else float(row["take_profit_price"])
                    ),
                    working_type=WorkingType(row["working_type"]),
                    projection=_projection(row["client_order_id"]),
                    parent_projection=_projection(row["parent_client_order_id"]),
                )
            )
        return OpenProtectedPosition(
            entry_client_order_id=entry_client_order_id,
            entry_projection=entry_projection,
            scenario_id=scenario_id,
            leg_id=leg_id,
            symbol=symbol,
            position_side=Side(position_side),
            open_quantity=open_quantity,
            average_entry_price=average_entry_price,
            entry_leverage=entry_leverage,
            position_version=position_version,
            peak_favorable_price=(
                None if peak_favorable_price is None else float(peak_favorable_price)
            ),
            tp1_consumed=tp1_consumed_at is not None,
            initial_risk_cash=initial_risk_cash,
            initial_quantity=initial_quantity,
            first_fill_at=first_fill_at,
            protective_legs=tuple(legs),
            birth_regime=birth_regime,
            birth_strategy_id=birth_strategy_id,
            birth_style=birth_style,
            protected_quantity=protected_quantity,
            tp1_residual_floor=(
                None if tp1_residual_floor is None else float(tp1_residual_floor)
            ),
            charter_json=None if charter_json is None else str(charter_json),
            charter_digest=None if charter_digest is None else str(charter_digest),
        )

    def record_cash_observation(
        self, position_id: str, *, attempted_at: datetime, book: ShadowBook | None,
        sampling_interval_seconds: float, taker_fee_rate: float,
        latency_adverse_move_bps: float, unavailable_reason: str = "book_unavailable",
        capture_expectation: CaptureReceiptIntent | None = None,
    ) -> CaptureReceipt | None:
        """Freeze a book and its entire saved economic vintage after protective execution.

        No network, no execution, no repricing of a saved current quantity with an older book.
        Invalid/missing books are durable observations too. A source receipt commits atomically.
        """
        if self._read_only:
            raise RuntimeError("read-only effect store cannot record cash observations")
        if not position_id or attempted_at.tzinfo is None:
            raise ValueError("cash observation requires identity and an aware attempt clock")
        for name, value in (
            ("sampling_interval_seconds", sampling_interval_seconds),
            ("taker_fee_rate", taker_fee_rate),
            ("latency_adverse_move_bps", latency_adverse_move_bps),
        ):
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError(f"invalid {name}")
        if sampling_interval_seconds <= 0 or taker_fee_rate >= 1:
            raise ValueError("invalid cash sampling/cost contract")
        if book is not None and not isinstance(book, ShadowBook):
            raise ValueError("cash observation requires a typed ShadowBook")
        raw_book = None if book is None else {
            "bids": [[x.price, x.quantity] for x in book.bids],
            "asks": [[x.price, x.quantity] for x in book.asks],
            "as_of": book.as_of.isoformat(), "source_frame_id": book.source_frame_id,
            "digest": book.content_digest,
        }
        request = dict(
            position_id=position_id, attempted_at=attempted_at.isoformat(), book=raw_book,
            sampling_interval_seconds=sampling_interval_seconds,
            taker_fee_rate=taker_fee_rate, latency_adverse_move_bps=latency_adverse_move_bps,
            unavailable_reason=unavailable_reason,
        )
        request_digest = cash_path_digest(request)
        observation_id = cash_path_digest([position_id, attempted_at.isoformat()])
        expectation = capture_expectation
        if expectation is not None and (
            expectation.plane is not CapturePlane.CASH_PATH or expectation.expected != 1
            or expectation.source_store != self.capture_source_store
            or expectation.scope_key != observation_id
            or expectation.expectation_digest != observation_id
        ):
            raise ValueError("cash receipt expectation does not bind the observation")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                physical_observed_at = self._knowledge_clock()
                known_at = max(attempted_at, physical_observed_at)
                existing = connection.execute(
                    "SELECT payload_json, payload_digest FROM position_cash_observations_v1 "
                    "WHERE observation_id = ?", (observation_id,),
                ).fetchone()
                if existing is not None:
                    payload = json.loads(existing["payload_json"])
                    if payload["request_digest"] != request_digest:
                        raise ApprovalConflict("cash observation identity has different inputs")
                    digest = existing["payload_digest"]
                else:
                    attest_visibility_clock(connection, "effect_store", physical_observed_at.timestamp())
                    position = connection.execute(
                        "SELECT * FROM shadow_account_positions WHERE position_id = ?", (position_id,),
                    ).fetchone()
                    fills = connection.execute(
                        "SELECT * FROM shadow_account_fills WHERE position_id = ? "
                        "ORDER BY observed_at, event_id", (position_id,),
                    ).fetchall()
                    root = next((f for f in fills if f["action"] == OrderAction.ENTRY.value), None)
                    facts = None if root is None else connection.execute(
                        "SELECT scenario_id, leg_id, symbol, position_side FROM execution_order_facts "
                        "WHERE client_order_id = ?", (root["client_order_id"],),
                    ).fetchone()
                    effects = [] if facts is None else connection.execute(
                        "SELECT t.* FROM effect_transitions_v1 t JOIN execution_order_facts f "
                        "ON f.client_order_id = t.client_order_id "
                        "WHERE f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND "
                        "f.position_side = ?", tuple(facts),
                    ).fetchall()
                    last_effect = max(
                        [datetime.fromisoformat(f["observed_at"]) for f in fills]
                        + [datetime.fromtimestamp(e["event_observed_at"], timezone.utc) for e in effects],
                        default=attempted_at,
                    )
                    reason = None
                    if position is None or not fills:
                        reason = "position_not_open"
                    elif facts is None:
                        reason = "economic_vintage_unavailable"
                    elif book is None:
                        reason = unavailable_reason
                    elif book.as_of > attempted_at:
                        reason = "book_future"
                    elif book.as_of < last_effect:
                        reason = "book_cross_vintage"
                    elif any(
                        f["available_at"] is None or f["visible_at"] is None
                        or datetime.fromisoformat(f["available_at"]) > known_at
                        or float(f["visible_at"]) > known_at.timestamp() for f in fills
                    ) or any(
                        e["visible_at"] is None or max(
                            e["available_at"], e["written_at"], e["visible_at"],
                        ) > known_at.timestamp() for e in effects
                    ):
                        reason = "economic_vintage_unavailable"
                    payload = dict(
                        **request, schema_version=1, observation_id=observation_id,
                        request_digest=request_digest, status="recorded" if reason is None else "unavailable",
                        reason=reason, knowledge_as_of=known_at.isoformat(),
                        last_effect_at=last_effect.isoformat(),
                        open_quantity=None if position is None else float(position["quantity"]),
                        position_side=None if position is None else position["side"],
                        symbol=None if facts is None else facts["symbol"],
                        quote_asset=None if facts is None else next(
                            (asset for asset in ("USDT", "USDC") if facts["symbol"].endswith(asset)), None),
                        position_version=None if position is None else position["position_version"],
                        fill_refs=[[f["event_id"], f["action"], float(f["quantity"]), float(f["price"]),
                                    float(f["fee_quote"]), f["observed_at"]] for f in fills],
                        effect_refs=[[e["transition_id"], e["source_digest"]] for e in effects],
                    )
                    digest = cash_path_digest(payload)
                    connection.execute(
                        "INSERT INTO position_cash_observations_v1 VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                        (observation_id, position_id, attempted_at.timestamp(), known_at.timestamp(),
                         known_at.timestamp(), json.dumps(payload, sort_keys=True, allow_nan=False), digest),
                    )
                receipt = None
                if expectation is not None:
                    prior_receipt = read_capture_receipt_in_transaction(connection, expectation.attempt_id)
                    if prior_receipt is None:
                        attest_visibility_clock(connection, "effect_store", physical_observed_at.timestamp())
                    receipt = prior_receipt or CaptureReceipt(
                        attempt_id=expectation.attempt_id, plane=CapturePlane.CASH_PATH,
                        source_store=self.capture_source_store, source_key=observation_id,
                        source_digest=digest, expectation_digest=expectation.expectation_digest,
                        written=int(existing is None), duplicate=int(existing is not None),
                        conflict=0, error=0, committed_at=known_at, source_available_at=known_at,
                    )
                    if (receipt.source_key != observation_id or receipt.source_digest != digest
                            or receipt.expectation_digest != expectation.expectation_digest
                            or receipt.plane is not CapturePlane.CASH_PATH):
                        raise ApprovalConflict("cash receipt belongs to different source evidence")
                    record_capture_receipt(connection, receipt)
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            # Post-commit fence; crash leaves NULL, never a fabricated historical visibility.
            connection.execute("BEGIN IMMEDIATE")
            try:
                visible_at = self._knowledge_clock().timestamp()
                updated = connection.execute(
                    "UPDATE position_cash_observations_v1 SET visible_at = "
                    "MAX(?, available_at, written_at) WHERE visible_at IS NULL", (visible_at,),
                ).rowcount
                if updated:
                    attest_visibility_clock(connection, "effect_store", visible_at)
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return receipt

    def read_cash_path(self, position_id: str, *, as_of: datetime) -> CashPathRead:
        """One read transaction; no sealing, initialization, or writes in this reader.

        Raw funding needs physical visibility just like fill economics. If the current mutable
        coverage revision is newer than the cut, omit it; do not reconstruct an older schedule.
        """
        if as_of.tzinfo is None:
            raise ValueError("cash path cutoff must be aware")
        with self._connect() as connection:
            connection.execute("BEGIN")
            try:
                rows = connection.execute(
                    "SELECT * FROM position_cash_observations_v1 WHERE position_id = ? "
                    "AND available_at <= ? AND written_at <= ? AND visible_at <= ? "
                    "ORDER BY attempted_at, observation_id",
                    (position_id, as_of.timestamp(), as_of.timestamp(), as_of.timestamp()),
                ).fetchall()
                settlements = connection.execute(
                    "SELECT * FROM shadow_funding_settlements WHERE position_id = ? "
                    "ORDER BY settlement_grid", (position_id,),
                ).fetchall()
                schedule = connection.execute(
                    "SELECT * FROM shadow_funding_coverage_v1 WHERE position_id = ?", (position_id,),
                ).fetchone()
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        observations = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            if cash_path_digest(payload) != row["payload_digest"]:
                raise ApprovalConflict("cash observation payload digest mismatch")
            observations.append(dict(payload, payload_digest=row["payload_digest"],
                                     visible_at=row["visible_at"]))
        eligible = tuple(dict(s) for s in settlements if s["source_digest"]
                         and s["available_at"] and s["written_at"]
                         and "visible_at" in s.keys() and s["visible_at"] is not None
                         and s["visible_at"] <= as_of.timestamp()
                         and datetime.fromisoformat(s["available_at"]) <= as_of
                         and datetime.fromisoformat(s["written_at"]) <= as_of)
        schedule_payload = None
        if (schedule is not None and "visible_at" in schedule.keys() and schedule["visible_at"] is not None
                and schedule["visible_at"] <= as_of.timestamp()
                and datetime.fromisoformat(schedule["schedule_available_at"]) <= as_of
                and datetime.fromisoformat(schedule["updated_at"]) <= as_of):
            schedule_payload = dict(schedule)
        return CashPathRead(tuple(observations), eligible, schedule_payload)

    def note_position_mark(self, position_id: str, mark_price: float) -> None:
        """Fold a coherent mark into ONE position's favorable high-water mark (by position_id).

        42i-a MFE tracking seam: a monotonic UPDATE (LONG max / SHORT min, read from the row's own
        ``side``) — an adverse mark never rewinds the peak, so it is idempotent and crash-safe. It
        is scoped to the single ``position_id`` (NOT the symbol) so co-existing same-symbol
        positions never cross-contaminate each other's peak. An append-only OBSERVATION record kept
        distinct from the fill ledger (no fill economics, no lease/CAS): the manage tick calls it
        each tick with the coherent mark so a peak reached this tick survives a later lower mark. A
        NULL peak seeds directly from the mark.
        """
        if not math.isfinite(mark_price) or mark_price <= 0:
            raise ValueError("mark_price must be finite and positive")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE shadow_account_positions
                SET peak_favorable_price = CASE
                    WHEN peak_favorable_price IS NULL THEN ?
                    WHEN side = ? THEN max(peak_favorable_price, ?)
                    ELSE min(peak_favorable_price, ?)
                END
                WHERE position_id = ?
                """,
                (mark_price, Side.LONG.value, mark_price, mark_price, position_id),
            )
            connection.execute("COMMIT")
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def note_conformance_trough(self, position_id: str, conformance: float) -> None:
        """Fold one tick's outlook conformance into the position's monotone trough (S9 §6.3).

        The ``peak_favorable_price`` twin, on the WORST-conformance axis: a monotone MIN update, so
        it is idempotent and crash-safe, and a recovered picture never erases the fact that it broke
        once. NULL seeds on first fold. Never read on any decision path until S10 (add-ladder
        conservatization) — an observation column, no lease/CAS.

        Sample-density note (검수 S2 — 문서 lock): the app folds every COMPOSED tick, while the
        decision journal early-returns some ticks (no-effect stop, exit-in-flight) — so the trough
        may sit DEEPER than any journalled ``outlook_conformance`` row. A cohort reader must treat
        the trough as the extremum SSOT and the journal as the sampled lineage, not equals.
        """
        if not isinstance(conformance, (int, float)) or isinstance(conformance, bool):
            raise ValueError("conformance must be a float")
        if not math.isfinite(conformance) or not -1.0 <= float(conformance) <= 1.0:
            raise ValueError("conformance must be finite in [-1, 1]")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE shadow_account_positions
                SET conformance_trough = CASE
                    WHEN conformance_trough IS NULL THEN ?
                    ELSE min(conformance_trough, ?)
                END
                WHERE position_id = ?
                """,
                (conformance, conformance, position_id),
            )
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def accrue_exact_position_funding(
        self,
        position_id: str,
        *,
        settlements: Sequence[FundingSettlementFact],
        now: datetime,
        capture_expectations: tuple[CaptureReceiptIntent, ...] = (),
    ) -> float:
        """Accrue only venue-published funding charges with exact rate/mark/time provenance.

        No missing boundary is synthesized from the current premium-index value.  Facts not
        physically available by ``now`` are ignored; a later tick can apply them exactly once.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        normalized = tuple(settlements)
        if any(not isinstance(item, FundingSettlementFact) for item in normalized):
            raise TypeError("settlements must contain FundingSettlementFact values")
        eligible = tuple(
            item
            for item in normalized
            if item.settlement_at <= now and item.available_at <= now
        )
        if not eligible:
            return 0.0
        if len({item.digest for item in eligible}) != len(eligible):
            raise ValueError("funding settlements must be unique")
        expectations = tuple(capture_expectations)
        expected_by_scope = {item.scope_key: item for item in expectations}
        if len(expected_by_scope) != len(expectations) or any(
            item.plane is not CapturePlane.FUNDING_SETTLEMENT
            or item.expected != 1
            or item.source_store != self.capture_source_store
            for item in expectations
        ):
            raise ValueError("funding capture expectations must bind exact settlement facts")

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            position = connection.execute(
                "SELECT side FROM shadow_account_positions WHERE position_id = ?",
                (position_id,),
            ).fetchone()
            if position is None:
                connection.execute("COMMIT")
                return 0.0
            entry_row = connection.execute(
                "SELECT MIN(observed_at) AS opened_at FROM shadow_account_fills "
                "WHERE position_id = ? AND action = ?",
                (position_id, OrderAction.ENTRY.value),
            ).fetchone()
            if entry_row is None or entry_row["opened_at"] is None:
                connection.execute("COMMIT")
                return 0.0
            opened_at = datetime.fromisoformat(entry_row["opened_at"])
            fills = connection.execute(
                "SELECT action, quantity, observed_at FROM shadow_account_fills "
                "WHERE position_id = ? AND action IN (?, ?, ?)",
                (
                    position_id,
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    OrderAction.REDUCE.value,
                ),
            ).fetchall()
            fill_deltas = tuple(
                (
                    datetime.fromisoformat(row["observed_at"]),
                    -float(row["quantity"])
                    if row["action"] == OrderAction.REDUCE.value
                    else float(row["quantity"]),
                )
                for row in fills
            )
            side = Side(position["side"])
            accrued = 0.0
            physical_written_at = self._knowledge_clock()
            written_at = physical_written_at
            if written_at < now:
                written_at = now
            for fact in sorted(eligible, key=lambda item: item.settlement_at):
                if fact.settlement_at < opened_at:
                    continue
                quantity = sum(
                    delta
                    for observed_at, delta in fill_deltas
                    if observed_at <= fact.settlement_at
                )
                if quantity <= 0:
                    continue
                signed_quantity = quantity if side is Side.LONG else -quantity
                amount = -signed_quantity * fact.mark_price * fact.funding_rate
                if not math.isfinite(amount):
                    raise ValueError("funding settlement amount must be finite")
                settlement_grid = int(fact.settlement_at.timestamp())
                existing_settlement = connection.execute(
                    "SELECT source_digest FROM shadow_funding_settlements "
                    "WHERE position_id = ? AND settlement_grid = ?",
                    (position_id, settlement_grid),
                ).fetchone()
                if existing_settlement is not None:
                    if existing_settlement["source_digest"] != fact.digest:
                        raise ApprovalConflict(
                            "funding settlement grid carries a different exact source digest"
                        )
                    inserted = False
                else:
                    connection.execute(
                        """
                        INSERT INTO shadow_funding_settlements (
                            position_id, settlement_grid, funding_amount, mark, funding_rate,
                            observed_at, settlement_at, available_at, written_at, source_digest
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            position_id,
                            settlement_grid,
                            amount,
                            fact.mark_price,
                            fact.funding_rate,
                            fact.settlement_at.isoformat(),
                            fact.settlement_at.isoformat(),
                            fact.available_at.isoformat(),
                            written_at.isoformat(),
                            fact.digest,
                        ),
                    )
                    inserted = True
                if inserted:
                    attest_visibility_clock(connection, "effect_store", physical_written_at.timestamp())
                    record_campaign_funding(connection, position_id=position_id,
                        settlement_grid=settlement_grid, written_at=written_at)
                    connection.execute(
                        "UPDATE shadow_account_state SET funding_pnl = funding_pnl + ? "
                        "WHERE singleton_id = 1",
                        (amount,),
                    )
                    accrued += amount
                scope_key = f"{position_id}:{fact.digest}"
                expectation = expected_by_scope.get(scope_key)
                if expectation is not None:
                    record_capture_receipt(
                        connection,
                        CaptureReceipt(
                            attempt_id=expectation.attempt_id,
                            plane=CapturePlane.FUNDING_SETTLEMENT,
                            source_store=expectation.source_store,
                            source_key=scope_key,
                            source_digest=fact.digest,
                            expectation_digest=expectation.expectation_digest,
                            written=int(inserted),
                            duplicate=int(not inserted),
                            conflict=0,
                            error=0,
                            committed_at=written_at,
                            source_available_at=fact.available_at,
                        ),
                    )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "accrue_exact_funding")
            return accrued
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def accrue_position_funding(
        self,
        position_id: str,
        *,
        mark: float,
        funding_rate: float,
        now: datetime,
    ) -> float:
        """Settle any 8h funding boundary this open position has crossed since it was last observed.

        Paper-shadow perpetual funding (Slice-5): a real exchange debits/credits funding on the
        position size held AT each 8h settlement instant (00:00/08:00/16:00 UTC). There is no live
        account here, so this SIMULATES that settlement — ``signed_funding = -signed_qty * mark *
        funding_rate`` (LONG pays a positive rate, SHORT receives it; the sign is fixed by the
        position side and pinned by tests). The manage tick calls it each tick per open position with
        the coherent ``mark`` and the current VALID ``funding_rate``; ``now`` is the decision clock.

        No-lookahead: a boundary ``g`` is accrued only once ``now`` has passed it (``g <= floor(now /
        8h)``), using data observed at ``now`` — never a future rate/mark. The FIRST observation of a
        position only establishes its baseline grid (accrues nothing), so a position opened mid-window
        (or a hold that predates this feature / a fresh store) is never back-billed for a settlement it
        did not demonstrably hold through. Idempotent: ``shadow_funding_settlements`` PRIMARY
        KEY(position_id, settlement_grid) makes a re-observed boundary an INSERT-OR-IGNORE no-op, and
        ``funding_pnl`` only advances on a genuinely new row — crash/replay safe. Returns the signed
        funding accrued on THIS call (0.0 when nothing new settled).

        A missing/non-finite ``funding_rate`` or ``mark`` defers accrual to a later tick (no fabricated
        settlement). No order path, no network — a pure durable accounting write.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not math.isfinite(mark) or mark <= 0:
            return 0.0
        if funding_rate is None or not math.isfinite(funding_rate):
            # Missing/non-finite rate: defer accrual (no fabricated settlement). Any boundary the
            # position crossed this tick stays un-settled until a later tick prices it — an HONEST
            # under-count, made observable here rather than silent (S1 note; docstring limitation).
            logger.debug(
                "funding accrual deferred (no valid rate) position=%s", position_id
            )
            return 0.0
        grid_now = int(now.timestamp() // _FUNDING_SETTLEMENT_GRID_SECONDS)
        # Cheap read-first (no write lock on the manage tick's critical path): the common case is a
        # tick inside the same settlement window as the last accrual — return before taking BEGIN
        # IMMEDIATE. WAL makes this SELECT lock-free against concurrent writers.
        with self._connect() as reader:
            baseline_row = reader.execute(
                "SELECT baseline_grid FROM shadow_funding_accrual WHERE position_id = ?",
                (position_id,),
            ).fetchone()
            if baseline_row is not None:
                last_settled = reader.execute(
                    """
                    SELECT COALESCE(MAX(settlement_grid), ?) AS last_grid
                    FROM shadow_funding_settlements WHERE position_id = ?
                    """,
                    (int(baseline_row["baseline_grid"]), position_id),
                ).fetchone()["last_grid"]
                if grid_now <= int(last_settled):
                    return 0.0
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            position = connection.execute(
                "SELECT side, quantity FROM shadow_account_positions WHERE position_id = ?",
                (position_id,),
            ).fetchone()
            if position is None:
                # Position already fully closed/retired — nothing to fund.
                connection.execute("COMMIT")
                return 0.0
            baseline_row = connection.execute(
                "SELECT baseline_grid FROM shadow_funding_accrual WHERE position_id = ?",
                (position_id,),
            ).fetchone()
            if baseline_row is None:
                # S1 first observation: anchor the baseline to the ENTRY FILL's settlement grid, NOT the
                # first-observation grid — otherwise a boundary crossed between entry and the first
                # observation is silently lost (the baseline would be pinned past it). Back-bill BEFORE
                # entry stays forbidden: the accrual loop below starts at ``baseline_grid + 1``, so no
                # boundary at/under the entry grid is ever charged. Then FALL THROUGH (no early return)
                # so a boundary already crossed by this first observation settles now (the catch-up
                # reuses the current qty/mark/rate — documented simplification; no per-boundary historical
                # rate store exists).
                entry_fill_row = connection.execute(
                    "SELECT MIN(observed_at) AS entry_fill_at FROM shadow_account_fills "
                    "WHERE position_id = ? AND action = ?",
                    (position_id, OrderAction.ENTRY.value),
                ).fetchone()
                entry_fill_raw = (
                    entry_fill_row["entry_fill_at"] if entry_fill_row is not None else None
                )
                if entry_fill_raw is not None:
                    baseline_grid = int(
                        datetime.fromisoformat(entry_fill_raw).timestamp()
                        // _FUNDING_SETTLEMENT_GRID_SECONDS
                    )
                else:
                    # No entry fill journaled (defensive) — fall back to the observation grid (no
                    # back-bill; byte-identical to the pre-S1 baseline in that degenerate case).
                    baseline_grid = grid_now
                connection.execute(
                    """
                    INSERT OR IGNORE INTO shadow_funding_accrual (
                        position_id, baseline_grid, established_at
                    ) VALUES (?, ?, ?)
                    """,
                    (position_id, baseline_grid, now.isoformat()),
                )
                last_settled = baseline_grid
            else:
                baseline_grid = int(baseline_row["baseline_grid"])
                last_settled = int(
                    connection.execute(
                        """
                        SELECT COALESCE(MAX(settlement_grid), ?) AS last_grid
                        FROM shadow_funding_settlements WHERE position_id = ?
                        """,
                        (baseline_grid, position_id),
                    ).fetchone()["last_grid"]
                )
            side = Side(position["side"])
            # S1: settle each boundary on the exposure the position held AT THAT boundary, reconstructed
            # from the fills' ``observed_at`` (entry/add increase exposure, reduce decreases it), NOT the
            # live current quantity. A mid-hold ADD or partial reduce makes the current qty differ from
            # what was exposed to an EARLIER boundary this catch-up is now settling, so charging the
            # current qty over/under-bills that boundary. (mark/rate stay the current tick's values — no
            # per-boundary historical mark/rate store exists; documented simplification.) With no
            # ADD/reduce the reconstruction equals the current qty (byte-identical to the prior path).
            fills = connection.execute(
                "SELECT action, quantity, observed_at FROM shadow_account_fills "
                "WHERE position_id = ? AND action IN (?, ?, ?)",
                (
                    position_id,
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    OrderAction.REDUCE.value,
                ),
            ).fetchall()
            fill_deltas = tuple(
                (
                    datetime.fromisoformat(fill["observed_at"]).timestamp(),
                    (
                        -float(fill["quantity"])
                        if fill["action"] == OrderAction.REDUCE.value
                        else float(fill["quantity"])
                    ),
                )
                for fill in fills
            )
            accrued = 0.0
            for grid in range(last_settled + 1, grid_now + 1):
                boundary_ts = grid * _FUNDING_SETTLEMENT_GRID_SECONDS
                qty_at_boundary = sum(
                    delta for fill_ts, delta in fill_deltas if fill_ts <= boundary_ts
                )
                if qty_at_boundary <= 0.0:
                    # No demonstrable exposure held into this boundary (no fill journalled at/before it,
                    # or a degenerate reconstruction) — settle nothing rather than fabricate a charge.
                    continue
                signed_qty = qty_at_boundary if side is Side.LONG else -qty_at_boundary
                amount = -signed_qty * mark * funding_rate
                if not math.isfinite(amount):
                    continue
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO shadow_funding_settlements (
                        position_id, settlement_grid, funding_amount, mark,
                        funding_rate, observed_at, settlement_at, available_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        position_id,
                        grid,
                        amount,
                        mark,
                        funding_rate,
                        now.isoformat(),
                        datetime.fromtimestamp(boundary_ts, tz=timezone.utc).isoformat(),
                        now.isoformat(),
                    ),
                )
                if cursor.rowcount > 0:
                    record_campaign_funding(connection, position_id=position_id,
                        settlement_grid=grid, written_at=max(now, self._source_write_clock(connection)))
                    connection.execute(
                        "UPDATE shadow_account_state "
                        "SET funding_pnl = funding_pnl + ? WHERE singleton_id = 1",
                        (amount,),
                    )
                    accrued += amount
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "legacy_funding_cash")
            return accrued
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_protective_eval_watermark(
        self, position_id: str
    ) -> Optional[tuple[str, datetime]]:
        """The position's ``(timeframe, evaluated_through)`` exit-evaluation resume point, or None.

        ``evaluated_through`` is the close_time of the last CLOSED bar this position's protective
        bracket was simulated against with NO trigger. ``None`` = never evaluated (a fresh position,
        or a store that predates this table) — the exit lane then falls back to the bracket
        activation instant. A row whose instant is unparseable/naive degrades through ``_aware_utc``
        (unknown = treated as absent) rather than escaping as a naive datetime.
        """
        key = position_id.strip()
        if not key:
            raise ValueError("position_id must be non-empty")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT timeframe, evaluated_through FROM protective_eval_watermarks "
                "WHERE position_id = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        evaluated_through = _aware_utc(row["evaluated_through"])
        if evaluated_through is None:
            return None
        return str(row["timeframe"]), evaluated_through

    def advance_protective_eval_watermark(
        self, position_id: str, timeframe: str, evaluated_through: datetime
    ) -> None:
        """Move the position's exit-evaluation resume point forward (MONOTONE — never backwards).

        Monotonicity is the safety property: the watermark is the only durable proof that a closed
        bar was already judged, so regressing it would re-simulate bars (harmless) while ADVANCING
        it past an unevaluated bar would silently skip a stop crossing (the defect this table
        fixes). A value at/before the stored one under the SAME timeframe is a no-op write; a
        timeframe change re-anchors the row (the old point does not describe the new cadence).
        No order path, no network — a pure durable bookkeeping write.
        """
        key = position_id.strip()
        if not key:
            raise ValueError("position_id must be non-empty")
        cadence = timeframe.strip()
        if not cadence:
            raise ValueError("timeframe must be non-empty")
        if evaluated_through.tzinfo is None or evaluated_through.utcoffset() is None:
            raise ValueError("evaluated_through must be timezone-aware")
        connection = self._connect()
        try:
            # No-op pre-check OUTSIDE any write transaction: the steady state (no new closed bar
            # since the last tick) calls this every ~5s per position, and taking BEGIN IMMEDIATE's
            # RESERVED lock just to SELECT-and-return is the 2026-07-25 shared-writer lock-churn
            # class. Monotonicity still holds — the check is repeated INSIDE the write txn below.
            row = connection.execute(
                "SELECT timeframe, evaluated_through FROM protective_eval_watermarks "
                "WHERE position_id = ?",
                (key,),
            ).fetchone()
            if row is not None and str(row["timeframe"]) == cadence:
                stored = _aware_utc(row["evaluated_through"])
                if stored is not None and stored >= evaluated_through:
                    return
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT timeframe, evaluated_through FROM protective_eval_watermarks "
                "WHERE position_id = ?",
                (key,),
            ).fetchone()
            if row is not None and str(row["timeframe"]) == cadence:
                stored = _aware_utc(row["evaluated_through"])
                if stored is not None and stored >= evaluated_through:
                    connection.execute("COMMIT")
                    return
            connection.execute(
                """
                INSERT OR REPLACE INTO protective_eval_watermarks (
                    position_id, timeframe, evaluated_through
                ) VALUES (?, ?, ?)
                """,
                (key, cadence, evaluated_through.isoformat()),
            )
            connection.execute("COMMIT")
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _apply_position_marker(
        connection: sqlite3.Connection, marker: "PositionMarker"
    ) -> None:
        """Stamp one durable position marker inside the caller's transaction (COALESCE idempotent).

        ``kind`` maps to a fixed column (no injection — the column comes from a constant table), and
        COALESCE keeps the FIRST value so a re-run never moves it (first-write-wins for both the
        timestamp and the numeric floor).
        """
        column = _POSITION_MARKER_COLUMNS[marker.kind]
        if marker.kind in _NUMERIC_MARKER_KINDS:
            stored = marker.value
        elif marker.kind in _TEXT_MARKER_KINDS:
            stored = marker.text
        else:
            stored = marker.at.isoformat()
        connection.execute(
            f"UPDATE shadow_account_positions "
            f"SET {column} = COALESCE({column}, ?) WHERE position_id = ?",
            (stored, marker.position_id),
        )

    def open_position_scenario_ids(self) -> frozenset[str]:
        """Scenario ids of every open (FILLED/PARTIALLY) entry position.

        The scenario reaper's protect-set: a scenario with a live shadow position must not be
        TTL-reaped while the position is open (08 manage reads the live scenario's SL/TP/
        invalidation spec for that position). Broader than ``read_open_protective_positions``
        — it covers an open position regardless of its protection state.

        "Open" is the LIVE position row in ``shadow_account_positions``, not the entry
        projection status: a closed position keeps a FILLED entry projection, so gating on
        status alone would OVER-PRESERVE its scenario forever (blocking the TTL reaper). The
        live-position join lets a closed position's scenario resume normal reaping the instant
        the exit lane settles the close.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT f.scenario_id
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN shadow_account_positions sp
                  ON sp.position_id =
                     f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':'
                     || f.position_side
                WHERE o.action IN (?, ?)
                """,
                (
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                ),
            ).fetchall()
        return frozenset(row["scenario_id"] for row in rows)

    def count_unknown_orders_for_position(
        self, scenario_id: str, leg_id: str, symbol: str, side: Side
    ) -> int:
        """Orders for one position still in the UNKNOWN_RECONCILE effect state (42i-f).

        The durable per-position "unknown order" count Goal §4.3-4 requires an ADD to see as 0 (any
        > 0 blocks a risk increase) and the manage lifecycle reducer keys UNKNOWN_RECONCILE on. Joins
        the ``effect_outbox`` state to ``execution_order_facts`` by the position identity
        (``scenario_id:leg_id:symbol:side`` — every order that grows this position shares its parent
        leg, so this counts the position's own orders). No producer sets ``UNKNOWN_RECONCILE`` in the
        deterministic shadow venue today, so this returns 0 — a REAL durable read of the named state
        (never a literal 0), that lights up automatically once a reconcile producer marks the state.
        """
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS n
                FROM effect_outbox o
                JOIN execution_order_facts f ON o.client_order_id = f.client_order_id
                WHERE f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ?
                  AND f.position_side = ? AND o.state = ?
                """,
                (
                    scenario_id,
                    leg_id,
                    symbol,
                    side.value,
                    EffectState.UNKNOWN_RECONCILE.value,
                ),
            ).fetchone()
        return int(row["n"]) if row is not None and row["n"] is not None else 0

    def read_pending_exit_effect(
        self, scenario_id: str, leg_id: str, symbol: str, side: Side
    ) -> "PendingExitEffect | None":
        """The position's not-yet-settled risk-reducing REDUCE effect, or ``None`` (M10 / I10a).

        This is the durable producer for the manage lifecycle's ``exit_pending`` input (before M10 a
        literal ``False``, so a crash between the reduce claim and its fill was forgotten on restart).
        Joins ``effect_outbox`` to ``execution_order_facts`` on the position identity
        (``scenario_id:leg_id:symbol:side`` — every order that mutates this position shares its parent
        leg) and to the order's own ``execution_projections`` row, then classifies the pair through
        the DECLARED :data:`_PENDING_EXIT_SCHEMA`.

        Selection when several unsettled REDUCE rows exist: in-flight first, then the EARLIEST
        ``since`` (the longest-pending effect is the one a restart must resolve first; a row with no
        durable instant sorts last among equals), then the client_order_id — fully deterministic, so
        two workers reading the same durable state resume identically. Read-only (no state
        transition, no write path).
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT o.client_order_id AS client_order_id,
                       o.state AS effect_state,
                       o.action AS action,
                       o.claimed_at AS claimed_at,
                       p.status AS projection_status,
                       p.last_observed_at AS last_observed_at,
                       p.cumulative_filled_quantity AS filled_quantity
                FROM effect_outbox o
                JOIN execution_order_facts f ON o.client_order_id = f.client_order_id
                JOIN execution_projections p ON p.client_order_id = o.client_order_id
                WHERE f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ?
                  AND f.position_side = ? AND o.action = ?
                """,
                (scenario_id, leg_id, symbol, side.value, OrderAction.REDUCE.value),
            ).fetchall()
        candidates: list[PendingExitEffect] = []
        for row in rows:
            key = (
                EffectState(row["effect_state"]),
                ExecutionStatus(row["projection_status"]),
            )
            entry = _PENDING_EXIT_SCHEMA.get(key)
            if entry is None:
                if not (key[0] in _SETTLED_EXIT_STATES or key[1] in _TERMINAL):
                    # Schema drift (a new EffectState/ExecutionStatus this table never declared).
                    # Not pending (never invent an in-flight exit) but never silent either.
                    logger.warning(
                        "pending-exit schema gap: undeclared cell state=%s status=%s "
                        "client_order_id=%s (treated as NOT pending)",
                        key[0].value,
                        key[1].value,
                        row["client_order_id"],
                    )
                continue  # declared-settled (denied / terminalized / terminal projection), or drift
            disposition, in_flight = entry
            # Last durable observation of this pending effect; ``claimed_at`` is the fallback (see
            # PendingExitEffect.since).
            since_raw = row["last_observed_at"] or row["claimed_at"]
            candidates.append(
                PendingExitEffect(
                    client_order_id=str(row["client_order_id"]),
                    action=OrderAction.REDUCE.value,
                    effect_state=key[0],
                    projection_status=key[1],
                    disposition=disposition,
                    in_flight=in_flight,
                    filled_quantity=float(row["filled_quantity"]),
                    since=_aware_utc(since_raw),
                )
            )
        if not candidates:
            return None
        # Selection order (HF-2 item 2 — this is a CONSUMER-driven choice, not cosmetics):
        #   1. in-flight before settled-partial;
        #   2. the FRESHEST ``since`` first (newest durable instant), unknown-``since`` last.
        # The consumer question is "is an exit working RIGHT NOW" (the duplicate-exit gate). Returning
        # the OLDEST in-flight row — the previous order — let a STALE orphan MASK a genuinely fresh
        # claim (measured: stale −31s + fresh −1s returned the stale one, the gate read
        # ``exit_pending_fresh=False`` and a third partial was admitted). The freshest in-flight claim is
        # also the one whose id/action/instant describe the attempt currently in progress, so provenance
        # and the gate agree on one row. An orphan is still visible as ``exit_pending`` (the label) —
        # it just no longer hides the live exit.
        return sorted(
            candidates,
            key=lambda item: (
                not item.in_flight,
                item.since is None,
                _newest_first_key(item.since),
                item.client_order_id,
            ),
        )[0]

    def terminalize_unknown_orders(self) -> int:
        """Terminalize every order stuck in UNKNOWN_RECONCILE from its OWN durable projection (I5 §1).

        The startup order-reconcile step (10-infra I5 "open/unknown orders same-key reconcile"): an
        order left in ``UNKNOWN_RECONCILE`` by a crash at the submit boundary is resolved from the
        DURABLE effect store itself — the shadow venue has no exchange to re-query, so the projection
        IS the truth (fills are recorded atomically at ``record_execution``):

          * a projection in a TERMINAL status (FILLED/CANCELED/REJECTED/EXPIRED — the SAME set the
            lifecycle's ``ExecutionProjection.terminal`` keys on, imported here so the terminal-status
            definition is NOT dualized) proves the order resolved, so its outbox row is driven to
            ``TERMINAL`` (a state-only completion — the projection/reservation already settled);
          * a NON-terminal (still in-flight) projection — or a missing one — cannot be safely
            terminalized without an exchange re-query, so it is LEFT untouched and counted as
            UNRESOLVED (fail-closed: the boot reconcile then stays not-ready).

        Returns the count that could NOT be terminalized. In the deterministic shadow venue NO
        producer marks ``UNKNOWN_RECONCILE`` (there is no submit boundary — see
        ``count_unknown_orders_for_position``), so this sweep finds zero rows and returns 0; it is a
        dormant durable self-consistency guard that lights up the instant a reconcile producer exists.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT o.client_order_id AS client_order_id, o.approval_id AS approval_id,
                       p.status AS status
                FROM effect_outbox o
                LEFT JOIN execution_projections p
                  ON p.client_order_id = o.client_order_id
                WHERE o.state = ?
                """,
                (EffectState.UNKNOWN_RECONCILE.value,),
            ).fetchall()
            unresolved = 0
            for row in rows:
                status = row["status"]
                resolved = status is not None and ExecutionStatus(status) in _TERMINAL
                if resolved:
                    changed_at = self._source_write_clock(connection)
                    updated = connection.execute(
                        "UPDATE effect_outbox SET state = ? WHERE client_order_id = ? "
                        "AND state = ?",
                        (
                            EffectState.TERMINAL.value,
                            row["client_order_id"],
                            EffectState.UNKNOWN_RECONCILE.value,
                        ),
                    ).rowcount
                    if updated != 1:
                        raise ApprovalConflict("unknown-order terminalization CAS lost")
                    self._append_operational_transition(
                        connection,
                        entity_kind="effect",
                        entity_id=f"effect:{row['approval_id']}",
                        client_order_id=row["client_order_id"],
                        from_state=EffectState.UNKNOWN_RECONCILE.value,
                        to_state=EffectState.TERMINAL.value,
                        reason="unknown_projection_terminal",
                        available_at=changed_at,
                    )
                else:
                    unresolved += 1
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "terminalize_unknown_orders")
            return unresolved
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_approved_stop_price(self, client_order_id: str) -> Optional[float]:
        """The stop the RISK ENGINE approved for an order, from its own durable fact row.

        The protective arming SSOT (2026-07-21). The entry lane must arm the stop the engine SIZED
        against — since the sizing direction was inverted, that is the policy stop
        (``risk_fraction / target_notional_fraction``), NOT the thesis invalidation the intent
        carries. Reading it from ``execution_order_facts`` (written atomically with the approval)
        keeps ONE source: the intent-derived shortcut the entry lane used before is now wrong by
        construction, and a duplicated re-derivation would fork the geometry. Durable, so it is also
        crash-resume safe — which is exactly why the entry lane may not hold the in-memory order.

        Returns ``None`` when the order has no recorded stop, so the caller can fail closed.
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT stop_price FROM execution_order_facts WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        if row is None or row["stop_price"] is None:
            return None
        value = float(row["stop_price"])
        return value if math.isfinite(value) and value > 0 else None

    def read_approved_leverage(self, client_order_id: str) -> Optional[float]:
        """06 이 승인한 isolated 레버리지 — durable fact row 에서 (S03).

        체결 시 배분 적합성 재평가(``app/entry_execution._fill_allocation_reason``)가 읽는다:
        실현 체결가·체결 수량으로 청산 버퍼를 다시 풀려면 "이 포지션이 실제로 건 레버리지"가
        있어야 하고, 그 사실은 승인과 원자적으로 쓰인 이 행에만 있다(in-memory 승인 객체는
        crash-resume 후 재구성 불가 — ``read_approved_stop_price`` 와 같은 제약).

        행/값이 없거나 1 미만이면 ``None`` 을 돌려 호출자가 fail closed 하게 한다.
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT leverage FROM execution_order_facts WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        if row is None or row["leverage"] is None:
            return None
        value = float(row["leverage"])
        return value if math.isfinite(value) and value >= 1 else None

    def read_allocation_binding(self, client_order_id: str) -> Optional[tuple]:
        """``(allocation_version, distribution_digest)`` an order was approved under, or ``None``.

        S07 (R4 §2-c). ``None`` means NO BINDING WAS RECORDED — a management / risk-reducing order,
        an approval made outside an allocation context, or a row written before this column existed.
        The fill-time re-check treats that as "nothing to compare", which is honest: it is neither
        a match nor a mismatch, and inventing either would be a silent verdict on unseen evidence.
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT allocation_version, distribution_digest FROM execution_order_facts "
                "WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        if row is None:
            return None
        version = row["allocation_version"]
        digest = row["distribution_digest"]
        if not version or not digest:
            return None
        return (str(version), str(digest))

    def read_approved_order_kind(self, client_order_id: str) -> Optional[str]:
        """06 이 승인한 주문 종류(``OrderKind.value``) — durable fact row 에서 (maker E).

        crash-resume 의 경로 분기 SSOT: CLAIMED+PREPARED 재개가 X6 taker 재시뮬인지, passive
        claim 의 accept-소실 창인지(→ fail-closed 포기)는 이 durable 사실만으로 판정한다 —
        in-memory plan 은 재구성 불가(승인 시각 시계)라 여기 말고는 근거가 없다."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT order_kind FROM execution_order_facts WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        return None if row is None else row["order_kind"]

    def read_approved_unit_risk(self, client_order_id: str) -> Optional[float]:
        """The PER-UNIT risk 06 approved for an order (``initial_risk_cash / order_quantity``).

        The charter's R denominator (S1). It is read from ``execution_order_facts`` — the row written
        atomically with the approval — rather than recomputed from the stop, because this is the exact
        quantity the manage lane divides by to get ``favorable_r``: taking the fill-price-to-stop
        distance instead would fork the R unit by the fill slippage, and the charter's ``kappa`` /
        ``phi`` / ``floor_r`` are only meaningful in the SAME R the thresholds they normalize live in
        (R-UNIT-1: one denominator, ``initial_risk_cash``, is not up for renegotiation).

        Durable, so it is crash-resume safe — the entry lane may not hold the in-memory order (same
        constraint as :meth:`read_approved_stop_price`). ``None`` when the row/values are missing or
        unusable, so the caller fails closed (no charter) instead of dividing by a fabricated risk.
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT initial_risk_cash, order_quantity FROM execution_order_facts "
                "WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        if row is None:
            return None
        risk_cash = row["initial_risk_cash"]
        quantity = row["order_quantity"]
        if risk_cash is None or quantity is None:
            return None
        risk_cash = float(risk_cash)
        quantity = float(quantity)
        if not math.isfinite(risk_cash) or not math.isfinite(quantity):
            return None
        if risk_cash <= 0 or quantity <= 0:
            return None
        unit_risk = risk_cash / quantity
        return unit_risk if math.isfinite(unit_risk) and unit_risk > 0 else None

    def terminalize_settled_orders(self) -> int:
        """Terminalize every READY outbox row whose OWN projection already proves the order resolved.

        THE LEAK THIS CLOSES (2026-07-21 live audit): a protective order is prepared into the outbox as
        ``READY`` and then rests. When it later resolves — CANCELED (superseded by the manage lane's
        next trailing stop) or FILLED (triggered into a close) — nothing ever moves its outbox row off
        ``READY``. ``terminalize_unknown_orders`` does not cover it: that sweep keys on
        ``UNKNOWN_RECONCILE``, a state NO producer sets in the deterministic shadow venue (its own
        docstring calls it dormant), so resolved protective rows accumulate forever (live: 258 READY
        rows — 242 canceled + 14 filled — against 2 genuinely-live stops).

        The rule is the SAME durable-truth rule the UNKNOWN sweep uses (not dualized): the projection
        IS the truth in a venue with no exchange to re-query, so a projection in a TERMINAL status
        (FILLED/CANCELED/REJECTED/EXPIRED — the ``ExecutionProjection.terminal`` set) proves the order
        resolved and its outbox row is driven to ``TERMINAL``. This is a STATE-ONLY completion: it
        writes nothing to positions, fills, reservations, or equity — a resolved order's economics
        were already recorded atomically at fill time. A row whose projection is still in-flight
        (NEW/PARTIALLY_FILLED — a live resting stop) or missing is LEFT untouched, so this can never
        retire protection that is still working.

        ``CLAIMED`` rows are deliberately NOT swept: that state has its own resume/abandon machine
        (``abandon_unfilled_claim``) and must not be short-circuited here.

        SCOPED TO ``PROTECT`` ON PURPOSE (§3-J latent-coupling lock). ``reap_expired_reservations``
        releases a RESERVED reservation by joining its outbox row on ``state IN (READY, CLAIMED)``,
        so terminalizing a READY row that still owns a live reservation would strand that reserved
        cap. Risk-INCREASING orders (ENTRY/ADD) are exactly the ones carrying reservations, and they
        already have their own terminal path (claim -> fill -> CONSUMED), so they are excluded here
        rather than relied upon to be unreachable. A PROTECT order is risk-REDUCING: it is prepared
        through the management-approval path and owns no reservation, so terminalizing it cannot
        strand a cap. This is the whole observed leak (every live READY row was PROTECT).

        Idempotent (a second run finds nothing) and safe to call on every boot and on a cadence.
        Returns the number of rows terminalized.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT o.client_order_id AS client_order_id, o.approval_id AS approval_id,
                       p.status AS status
                FROM effect_outbox o
                JOIN execution_projections p
                  ON p.client_order_id = o.client_order_id
                WHERE o.state = ?
                  AND o.action = ?
                """,
                (EffectState.READY.value, OrderAction.PROTECT.value),
            ).fetchall()
            terminalized = 0
            for row in rows:
                status = row["status"]
                if status is None or ExecutionStatus(status) not in _TERMINAL:
                    continue  # still in-flight (a live resting stop) — never touched
                changed_at = self._source_write_clock(connection)
                updated = connection.execute(
                    "UPDATE effect_outbox SET state = ? WHERE client_order_id = ? AND state = ?",
                    (
                        EffectState.TERMINAL.value,
                        row["client_order_id"],
                        EffectState.READY.value,
                    ),
                ).rowcount
                if updated != 1:
                    raise ApprovalConflict("settled-order terminalization CAS lost")
                self._append_operational_transition(
                    connection,
                    entity_kind="effect",
                    entity_id=f"effect:{row['approval_id']}",
                    client_order_id=row["client_order_id"],
                    from_state=EffectState.READY.value,
                    to_state=EffectState.TERMINAL.value,
                    reason=f"projection_{status.lower()}",
                    available_at=changed_at,
                )
                terminalized += 1
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "terminalize_settled_orders")
            return terminalized
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def terminalize_orphaned_management_exits(self) -> int:
        """Seal zero-fill REDUCE effects whose referenced position no longer exists.

        A crash can leave ``READY|CLAIMED + PREPARED`` after another protective/full-close path
        has already removed the position. Per-position manage recovery can no longer see that row,
        so without this global reconciliation it remains resumable forever. The shared projection
        proves zero economic fill and the missing live position proves there is no reduction target;
        atomically DENYing outbox+approval is therefore a state-only terminal disposition.

        Both partial and ``close_position`` REDUCE rows are covered. The latter's duplicate-fill
        exemption only applies while a position still exists; with no position, preserving a
        resumable flatten has no safety value. Live positions, any filled projection, and every
        non-REDUCE action are untouched. Idempotent and safe at boot/cadence.
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT o.client_order_id, o.approval_id, o.state AS outbox_state
                FROM effect_outbox o
                JOIN execution_projections p
                  ON p.client_order_id = o.client_order_id
                JOIN execution_order_facts f
                  ON f.client_order_id = o.client_order_id
                LEFT JOIN shadow_account_positions sp
                  ON sp.position_id =
                     f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':'
                     || f.position_side
                WHERE o.action = ?
                  AND o.state IN (?, ?)
                  AND p.status = ?
                  AND p.cumulative_filled_quantity = 0.0
                  AND sp.position_id IS NULL
                """,
                (
                    OrderAction.REDUCE.value,
                    EffectState.READY.value,
                    EffectState.CLAIMED.value,
                    ExecutionStatus.PREPARED.value,
                ),
            ).fetchall()
            for row in rows:
                changed_at = self._source_write_clock(connection)
                updated = connection.execute(
                    "UPDATE effect_outbox SET state = ?, reason = ? "
                    "WHERE client_order_id = ? AND state IN (?, ?)",
                    (
                        EffectState.DENIED.value,
                        "position_absent_orphan_reconciled",
                        row["client_order_id"],
                        EffectState.READY.value,
                        EffectState.CLAIMED.value,
                    ),
                ).rowcount
                if updated != 1:
                    raise RuntimeError(
                        "orphan management-exit reconcile did not update exactly one outbox row"
                    )
                approval_updated = connection.execute(
                    "UPDATE effect_approvals SET state = ?, reason = ? WHERE approval_id = ?",
                    (
                        EffectState.DENIED.value,
                        "position_absent_orphan_reconciled",
                        row["approval_id"],
                    ),
                ).rowcount
                if approval_updated != 1:
                    raise RuntimeError(
                        "orphan management-exit reconcile did not update exactly one approval row"
                    )
                for entity_kind, entity_id in (
                    ("approval", row["approval_id"]),
                    ("effect", f"effect:{row['approval_id']}"),
                ):
                    self._append_operational_transition(
                        connection,
                        entity_kind=entity_kind,
                        entity_id=entity_id,
                        client_order_id=row["client_order_id"],
                        from_state=row["outbox_state"],
                        to_state=EffectState.DENIED.value,
                        reason="position_absent_orphan_reconciled",
                        available_at=changed_at,
                    )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "terminalize_orphaned_management_exits")
            return len(rows)
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def filled_add_rung_ids(
        self, scenario_id: str, leg_id: str, symbol: str, side: Side
    ) -> frozenset[str]:
        """Planned add-leg ids DURABLY consumed by a (partly) filled 08 ADD order (batch-2 S1-2).

        The rung-consumption SSOT: an ADD order whose durable projection carries any fill has
        consumed its ``planned_add_leg_id`` — atomically with the fill, so this survives a crash in
        the (non-atomic) scenario-store leg mark. ``_planned_add_leg`` and ``consumed_leg_ids`` read
        this instead of the mark, closing the arm->mark crash-window double-add: after a fill the rung
        is durably consumed and can never re-fire under a fresh (version-bumped) add_coid. A
        ZERO-FILL terminal ADD order is NOT here (its rung stays re-available = the clean-cancel
        re-open, batch-2), so only genuinely-filled rungs are consumed.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT f.planned_add_leg_id
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p ON p.client_order_id = f.client_order_id
                WHERE o.action = ?
                  AND f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND f.position_side = ?
                  AND f.planned_add_leg_id IS NOT NULL
                  AND p.cumulative_filled_quantity > 0
                """,
                (OrderAction.ADD.value, scenario_id, leg_id, symbol, side.value),
            ).fetchall()
        return frozenset(row["planned_add_leg_id"] for row in rows)

    def filled_add_quantity(
        self, scenario_id: str, leg_id: str, symbol: str, side: Side
    ) -> float:
        """Total quantity DURABLY filled by 08 ADD orders on this position (S5-b).

        The signal-exit ratchet's base grows by exactly this much: a PLANNED unit's fill is an
        expected event, so the ratchet re-bases to ``initial + this`` instead of abstaining forever
        (the pre-S5-b cliff — one secondary ADD permanently disabled SIGNAL_DECAY). Same join and
        fill predicate as :meth:`filled_add_rung_ids` (one consumption SSOT, summed instead of
        keyed); a zero-fill terminal ADD contributes nothing.
        """
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(SUM(p.cumulative_filled_quantity), 0.0) AS filled
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p ON p.client_order_id = f.client_order_id
                WHERE o.action = ?
                  AND f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND f.position_side = ?
                  AND f.planned_add_leg_id IS NOT NULL
                  AND p.cumulative_filled_quantity > 0
                """,
                (OrderAction.ADD.value, scenario_id, leg_id, symbol, side.value),
            ).fetchone()
        return float(row["filled"] if row is not None else 0.0)

    def read_last_armed_protective_stop(
        self,
        scenario_id: str,
        leg_id: str,
        symbol: str,
        side: Side,
        *,
        not_before: Optional[datetime] = None,
    ) -> Optional[float]:
        """The stop price of the LAST protective STOP this position actually armed — terminal included.

        The boot reconstruction source of record (2026-08-10). ``execution_order_facts`` is append-only
        (no ``DELETE`` path exists for it), so every stop this position ever armed — including the ones a
        later tighten superseded and CANCELED — is still on disk; only the live-leg readers hide them
        behind ``p.status IN (NEW, PARTIALLY_FILLED)``. A fully-orphaned position has no live leg BY
        DEFINITION, so without this reader its last armed geometry looks lost and boot has to re-derive
        one — which is how the invalidation-boundary re-derivation got in.

        ONLY STATES THAT PROVE THE ORDER REACHED THE VENUE COUNT. The filter is an allowlist
        (NEW / PARTIALLY_FILLED / FILLED / CANCELED), not "anything but PREPARED": ``PREPARED`` may
        transition straight to ``UNKNOWN`` / ``REJECTED`` / ``EXPIRED``, and every one of those means the
        stop never protected anything while the row still carries its ``stop_price``. Since the scan
        takes the NEWEST row, a failed arm attempt would otherwise BEAT the older row that really was
        armed — resurrecting a stop the position never had.

        ``not_before`` (the caller passes ``first_fill_at``) bounds the scan to THIS position's lifetime
        — ``execution_order_facts`` has no DELETE path, so an identity (scenario/leg/symbol/side) reused
        by a later position would otherwise inherit the previous generation's stop ladder, the same
        hazard ``protective_eval_watermarks`` deletion guards against. The caller refuses to arm at all
        when it cannot supply a lifetime.

        Ordered by ``prepared_at`` (approval-time), newest first: every 08 stop move is monotone
        tightening, so the newest armed row IS the most protective one the position actually held, and
        taking "newest" rather than "tightest price" refuses to resurrect a stale generation's coordinate.
        ``None`` when this position never armed a contract-price STOP.
        """
        armed_states = (
            ExecutionStatus.NEW.value,
            ExecutionStatus.PARTIALLY_FILLED.value,
            ExecutionStatus.FILLED.value,
            ExecutionStatus.CANCELED.value,
        )
        parameters: list[object] = [
            scenario_id,
            leg_id,
            symbol,
            side.value,
            OrderAction.PROTECT.value,
            WorkingType.CONTRACT_PRICE.value,
            *armed_states,
        ]
        lifetime_clause = ""
        if not_before is not None:
            lifetime_clause = " AND f.prepared_at >= ?"
            parameters.append(not_before.isoformat())
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT f.stop_price AS stop_price
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p ON p.client_order_id = f.client_order_id
                WHERE f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND f.position_side = ?
                  AND o.action = ?
                  AND f.working_type = ?
                  AND p.status IN (?, ?, ?, ?)
                  AND f.stop_price IS NOT NULL
                  {lifetime_clause}
                ORDER BY f.prepared_at DESC, f.client_order_id DESC
                LIMIT 1
                """,
                tuple(parameters),
            ).fetchone()
        if row is None or row["stop_price"] is None:
            return None
        value = float(row["stop_price"])
        return value if math.isfinite(value) and value > 0 else None

    def read_position_funded_orders(
        self, scenario_id: str, leg_id: str, symbol: str, side: Side
    ) -> tuple[ExecutionProjection, ...]:
        """Every FILLED ENTRY + ADD order projection funding one position (batch-2 S1-1).

        The full set of fill-holding parents the manage re-arm must protect — INCLUDING an ADD whose
        protective stop was orphaned by a fill->arm crash (that ADD projection is NOT among the
        position's active protective legs, so a parents-from-active-legs read would miss it and the
        blended protection debt would stick forever). The REARM path derives the funded parents from
        THIS, so it can arm the orphan ADD's residual credit and actually drive the debt to 0.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT p.*
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                JOIN execution_projections p ON p.client_order_id = f.client_order_id
                WHERE o.action IN (?, ?)
                  AND f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND f.position_side = ?
                  AND p.cumulative_filled_quantity > 0
                ORDER BY f.client_order_id
                """,
                (
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    scenario_id,
                    leg_id,
                    symbol,
                    side.value,
                ),
            ).fetchall()
        return tuple(self._projection_from_row(row) for row in rows)

    def has_open_shadow_position(self, entry_client_order_id: str) -> bool:
        """Whether the position this ENTRY/ADD order opened still has a LIVE position row.

        The single "is this position still open" predicate the entry lane needs on a
        crash-resume before re-arming protection: if the exit lane already closed the position
        during downtime (its ``shadow_account_positions`` row deleted) the entry projection is
        still FILLED, so a resume that keyed only off projection status would re-arm a bracket
        against a nonexistent position — a phantom TP + a NEW leg recorded over a terminal
        projection (an error that strands the intent unconsumed = a permanent retry loop). Reads the
        live position row keyed by the order's own identity so the caller can skip the re-arm
        and consume the intent cleanly.
        """
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM execution_order_facts f
                JOIN shadow_account_positions sp
                  ON sp.position_id =
                     f.scenario_id || ':' || f.leg_id || ':' || f.symbol || ':'
                     || f.position_side
                WHERE f.client_order_id = ?
                LIMIT 1
                """,
                (entry_client_order_id,),
            ).fetchone()
        return row is not None

    def outbox_state(self, client_order_id: str) -> "EffectState | None":
        """Return the current effect-outbox state for an order (None if never prepared).

        A read-only resume signal for the order-lane orchestrator: after a crash it lets
        the tick tell an unclaimed effect (READY -> still needs claim) from an already
        claimed one (CLAIMED -> resume at the fill) without re-invoking ``claim`` — whose
        strict payload-digest check would reject a rebuilt order whose ``approved_at`` clock
        advanced across ticks. Pairs with ``read_projection`` (the fill/terminal signal).
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT state FROM effect_outbox WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        return None if row is None else EffectState(row["state"])

    def read_outbox_reason(self, client_order_id: str) -> "str | None":
        """The durable reason an effect outbox row carries (None if never prepared/denied).

        READ-ONLY companion to :meth:`outbox_state`, added for the entry lane's crash recovery
        (astra A7c S1). ``abandon_working_passive_entry`` already writes the refusal into
        ``effect_outbox.reason`` in the same transaction that denies the effect, so after a
        crash between that commit and the scenario resolve the CAUSE is durable — the passive
        row's own terminal reason is the VENUE's (``expired``), not the lane's. Without this
        accessor the recovery had to fall back on the venue reason and recorded a
        premise-cancelled entry as a plain expiry.
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT reason FROM effect_outbox WHERE client_order_id = ?",
                (client_order_id,),
            ).fetchone()
        return None if row is None else row["reason"]

    def resolve_add_attempt_client_order_id(
        self,
        logical_client_order_id: str,
        now: datetime,
    ) -> str:
        """Return the crash-stable physical attempt id for one logical ADD rung.

        ``logical_client_order_id`` is stable for the rung. A live READY/CLAIMED attempt or an
        already-filled projection is resumed with the same id. A durably DENIED, unfilled attempt
        (or an unclaimed READY attempt whose expired reservation is atomically released here)
        returns the deterministic next ``:attempt-N`` id, which the following ``prepare`` persists.
        This separates retry identity from rung consumption: only a positive fill consumes
        ``planned_add_leg_id``.
        """
        logical_client_order_id = logical_client_order_id.strip()
        if not logical_client_order_id:
            raise ValueError("logical_client_order_id must be non-empty")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        attempt_prefix = f"{logical_client_order_id}:attempt-"
        connection = self._connect()
        try:
            # A READY expiry transition and the returned retry identity are one serialized decision.
            # Without BEGIN IMMEDIATE, manage can expose ``:attempt-N`` while the predecessor remains
            # RESERVED in read_active_reservations/prepare cap sums until the independent entry-loop
            # reaper happens to run. That stale cap can starve or under-size the retry.
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT o.client_order_id, o.state AS outbox_state,
                       p.status AS projection_status,
                       p.cumulative_filled_quantity,
                       r.reservation_id,
                       r.state AS reservation_state,
                       r.expires_at AS reservation_expires_at
                FROM effect_outbox o
                JOIN effect_approvals a ON a.approval_id = o.approval_id
                JOIN execution_projections p ON p.client_order_id = o.client_order_id
                LEFT JOIN risk_reservations r ON r.reservation_id = a.reservation_id
                WHERE o.action = ?
                  AND (o.client_order_id = ? OR o.client_order_id GLOB ?)
                """,
                (
                    OrderAction.ADD.value,
                    logical_client_order_id,
                    f"{attempt_prefix}[0-9]*",
                ),
            ).fetchall()
            attempts = []
            for row in rows:
                client_order_id = row["client_order_id"]
                if client_order_id == logical_client_order_id:
                    attempt_number = 0
                elif client_order_id.startswith(attempt_prefix):
                    suffix = client_order_id[len(attempt_prefix) :]
                    if not suffix.isdigit():
                        continue
                    attempt_number = int(suffix)
                    if attempt_number <= 0:
                        continue
                else:
                    continue
                attempts.append((attempt_number, row))
            if not attempts:
                result = logical_client_order_id
            else:
                attempt_number, latest = max(attempts, key=lambda item: item[0])
                projection_unfilled = (
                    ExecutionStatus(latest["projection_status"])
                    is ExecutionStatus.PREPARED
                    and float(latest["cumulative_filled_quantity"]) == 0.0
                )
                outbox_state = EffectState(latest["outbox_state"])
                advance = projection_unfilled and outbox_state is EffectState.DENIED
                if projection_unfilled and outbox_state is EffectState.READY:
                    reservation_state = latest["reservation_state"]
                    reservation_expires_at = (
                        None
                        if latest["reservation_expires_at"] is None
                        else datetime.fromisoformat(latest["reservation_expires_at"])
                    )
                    advance = reservation_state != ReservationState.RESERVED.value
                    if (
                        reservation_state == ReservationState.RESERVED.value
                        and reservation_expires_at is not None
                        and reservation_expires_at < now
                    ):
                        released = connection.execute(
                            "UPDATE risk_reservations SET state = ? "
                            "WHERE reservation_id = ? AND state = ?",
                            (
                                ReservationState.RELEASED.value,
                                latest["reservation_id"],
                                ReservationState.RESERVED.value,
                            ),
                        ).rowcount
                        if released != 1:
                            raise RuntimeError(
                                "expired READY ADD reservation release lost serialization"
                            )
                        self._append_operational_transition(
                            connection,
                            entity_kind="reservation",
                            entity_id=latest["reservation_id"],
                            client_order_id=latest["client_order_id"],
                            from_state=ReservationState.RESERVED.value,
                            to_state=ReservationState.RELEASED.value,
                            reason="add_attempt_expired",
                            available_at=now,
                        )
                        advance = True
                    # Missing durable expiry is corrupt legacy evidence. Keep the same fail-closed
                    # attempt; never mint a retry while an unbounded RESERVED row still consumes cap.
                result = (
                    f"{attempt_prefix}{attempt_number + 1}"
                    if advance
                    else latest["client_order_id"]
                )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "resolve_add_attempt_client_order_id")
            return result
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @property
    def shadow_fee_rate(self) -> float:
        """Read-only view of the configured shadow fallback fee rate (fee-SSOT audit).

        Exposes the constructor's ``shadow_fee_rate`` so the fee dualization audit
        (``tests/auto_trade/app/test_fees.py``) can lock this sink's value equal to the
        entry-execution taker rate resolved from the same config (``app/fees.py``).
        """
        return self._shadow_fee_rate

    def read_active_reservations(self) -> tuple[RiskReservation, ...]:
        """Return active (non-terminal) reservations bound to the current portfolio version.

        Read-only fold for the portfolio reducer's ``ReservationSnapshotReader``
        (``risk/portfolio_reducer.py:37-38,105-107``). Reads the ``risk_reservations`` rows in
        the active states (RESERVED / PARTIALLY_CONSUMED / RELEASE_PENDING / UNKNOWN_RECONCILE
        — the same set heat/dedup count, ``risk/heat.py:14-19`` / ``risk/engine.py:61-66``,
        i.e. every state except RELEASED/CONSUMED) together with the authority
        ``portfolio_version`` in ONE transaction, so the stamped version is coherent with the
        reservations read.

        Two RiskReservation fields the write path does not persist are reconstructed here;
        neither is consumed by any reservation consumer, they exist only to satisfy the
        RiskReservation invariants:
          * ``portfolio_version`` — stamped with the CURRENT authority portfolio_version, which
            is exactly what the reducer folds the snapshot under (``PortfolioRiskSnapshot``
            requires every reservation to carry ``snapshot.version``, ``risk/models.py:305``).
            A concurrent ``publish_versions`` between this read and the reducer's own authority
            read is fail-closed (the fold raises version mismatch and the tick retries) — safe
            under the single-consumer checkpoint contract.
          * ``created_at`` — reconstructed as ``expires_at - 5s`` (see
            ``_RECONSTRUCTED_RESERVATION_LIFETIME``).
        ``allocation_frac`` defaults to 1.0 (also unpersisted and unconsumed).
        """
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            portfolio_version = AuthorityVersionStore.read_from_connection(
                connection
            ).portfolio_version
            rows = connection.execute(
                """
                SELECT * FROM risk_reservations
                WHERE state NOT IN (?, ?)
                ORDER BY reservation_id
                """,
                self._active_reservation_filter(),
            ).fetchall()
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        return tuple(
            self._reservation_from_row(row, portfolio_version) for row in rows
        )

    @staticmethod
    def _reservation_from_row(
        row: sqlite3.Row, portfolio_version: int
    ) -> RiskReservation:
        expires_at_raw = row["expires_at"]
        if expires_at_raw is None:
            # A legacy row with no durable expiry evidence cannot be reconstructed into a
            # RiskReservation (expires_at is required and the reaper only handles non-NULL
            # rows). Fail closed rather than fabricate an expiry — the V3 write path always
            # stores expires_at, so this only guards pre-migration legacy rows.
            raise ValueError("active reservation is missing durable expiry evidence")
        expires_at = datetime.fromisoformat(expires_at_raw)
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise ValueError("stored reservation expiry must be timezone-aware")
        return RiskReservation(
            reservation_id=row["reservation_id"],
            group_id=row["group_id"],
            intent_id=row["intent_id"],
            intent_payload_digest=row["intent_payload_digest"],
            portfolio_version=portfolio_version,
            version=int(row["version"]),
            symbol=row["symbol"],
            side=Side(row["side"]),
            correlation_cluster=row["correlation_cluster"],
            # maker E (C2): PARTIALLY_CONSUMED 행은 잔여 금액이 회계 진실이다 — 체결분은
            # position(heat)이 이미 계상하므로 전액을 그대로 내보내면 이중계상. NULL(비-
            # partial)은 전액 = 기존 거동 byte-identical.
            risk_cash=float(
                row["risk_cash"]
                if row["residual_risk_cash"] is None
                else row["residual_risk_cash"]
            ),
            notional=float(
                row["notional"]
                if row["residual_notional"] is None
                else row["residual_notional"]
            ),
            initial_margin=float(
                row["initial_margin"]
                if row["residual_initial_margin"] is None
                else row["residual_initial_margin"]
            ),
            state=ReservationState(row["state"]),
            created_at=expires_at - _RECONSTRUCTED_RESERVATION_LIFETIME,
            expires_at=expires_at,
            group_risk_cap_cash=float(row["group_risk_cap_cash"]),
            portfolio_risk_cap_cash=float(row["portfolio_risk_cap_cash"]),
            cluster_risk_cap_cash=float(row["cluster_risk_cap_cash"]),
            portfolio_margin_cap_cash=float(row["portfolio_margin_cap_cash"]),
        )

    def read_shadow_account(self) -> ShadowAccountState:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()
            positions = connection.execute(
                "SELECT * FROM shadow_account_positions ORDER BY position_id"
            ).fetchall()
        if row is None:
            raise RuntimeError("shadow account state is unavailable")
        return ShadowAccountState(
            seed_equity=float(row["seed_equity"]),
            cash_balance=float(row["cash_balance"]),
            realized_pnl=float(row["realized_pnl"]),
            fees_paid=float(row["fees_paid"]),
            funding_pnl=float(row["funding_pnl"]),
            equity_peak=float(row["equity_peak"]),
            peak_sanity_max=float(row["peak_sanity_max"]),
            peak_guard_reason=row["peak_guard_reason"],
            utc_day=row["utc_day"],
            daily_start_equity=(
                None
                if row["daily_start_equity"] is None
                else float(row["daily_start_equity"])
            ),
            open_positions=tuple(
                ShadowOpenPosition(
                    position_id=item["position_id"],
                    symbol=item["symbol"],
                    side=Side(item["side"]),
                    quantity=float(item["quantity"]),
                    average_entry_price=float(item["average_entry_price"]),
                )
                for item in positions
            ),
        )

    def recent_protective_loss_close(
        self,
        symbol: str,
        side: str,
        *,
        since: datetime,
        as_of: datetime,
    ) -> bool:
        """Did a PROTECTIVE-STOP LOSS close land for (symbol, side) in [since, as_of]? (B7)

        The "1차 실패" judge for the second-entry read (Al Brooks: a same-direction signal within
        a short window after a stopped-out first attempt): reason lineage ``protective_stop`` +
        ``net_r < 0`` + the fill's position identity carrying this symbol/side. PIT: bounded by
        ``as_of`` (the scan's own clock) — a later fill can never mark an earlier frame.

        CENSUS CONTRACT (안전 U1 — S0 lookahead 방지 문서 lock): the LIVE tag written at scan time
        is the ONLY truth for the second-entry cohort. Recomputing tags offline over this table
        would see exit-lane rows whose ``observed_at`` is BACKDATED to candle time and over-tag
        frames that could not have known them = lookahead. 재계산 금지 — 라이브 태그가 진실.
        """
        if since.tzinfo is None or as_of.tzinfo is None:
            raise ValueError("since/as_of must be timezone-aware")
        suffix = f":{symbol.upper()}:{side.lower()}"
        return any(
            fill.close_reason == "protective_stop"
            and fill.net_r is not None
            and fill.net_r < 0
            and fill.position_id.endswith(suffix)
            and since <= fill.observed_at <= as_of
            for fill in self.read_shadow_fills(as_of=as_of)
        )

    def read_campaign_risk_capacity(self, *, scenario_id: str, symbol: str, side: Side,
                                   as_of: datetime, portfolio_version: int, rates,
                                   exclude_client_order_id: str | None = None):
        """Coherent current cash/position/reservation input to existing 06 sizing."""
        with self._connect() as connection:
            connection.execute("SAVEPOINT campaign_risk_read")
            try:
                capacity = read_campaign_capacity(connection, scenario_id=scenario_id, symbol=symbol,
                    side=side, as_of=as_of, portfolio_version=portfolio_version, rates=rates,
                    exclude_client_order_id=exclude_client_order_id)
                if capacity is None:
                    return None
                from auto_trade.storage.exposure_targets import _assert_runtime_visible
                try:
                    _assert_runtime_visible(connection, as_of)
                    if AuthorityVersionStore.read_from_connection(connection).portfolio_version != portfolio_version:
                        raise ApprovalConflict("campaign portfolio snapshot changed")
                except ApprovalConflict:
                    return replace(capacity, availability="unavailable", loss_high_water_cash=None,
                        active_stop_risk_cash=None, pending_risk_cash=None, remaining_cost_tail_cash=None)
                return capacity
            finally:
                connection.execute("RELEASE campaign_risk_read")

    def read_trade_campaigns(self, *, as_of: datetime) -> tuple[dict, ...]:
        """Read-only relation/cash projection; never seals or migrates on a GET."""
        with self._connect() as connection:
            connection.execute("SAVEPOINT campaign_read")
            try:
                return campaign_projection(connection, as_of=as_of)
            finally:
                connection.execute("RELEASE campaign_read")

    def read_shadow_fills(
        self, *, as_of: datetime
    ) -> tuple[ShadowFillRecord, ...]:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        with self._connect() as connection:
            self._seal_effect_transition_visibility(connection)
            rows = connection.execute(
                """
                SELECT s.*, f.strategy_id, f.regime, f.position_side, f.style,
                       f.correlation_cluster
                FROM shadow_account_fills s
                LEFT JOIN execution_order_facts f
                  ON f.client_order_id = s.client_order_id
                ORDER BY s.observed_at, s.event_id
                """
            ).fetchall()
            revision_rows = connection.execute(
                "SELECT * FROM shadow_fill_economics_revisions_v1"
            ).fetchall()
        rows = tuple(
            row
            for row in rows
            if row["available_at"] is not None
            and datetime.fromisoformat(row["observed_at"]) <= as_of
            and datetime.fromisoformat(row["available_at"]) <= as_of
            and row["visible_at"] is not None
            and datetime.fromtimestamp(float(row["visible_at"]), tz=timezone.utc) <= as_of
        )
        latest_revision: dict[str, sqlite3.Row] = {}
        latest_revision_key: dict[str, tuple[datetime, datetime, str]] = {}
        for revision in revision_rows:
            available = datetime.fromisoformat(revision["available_at"])
            written = datetime.fromisoformat(revision["written_at"])
            visible = (
                None
                if revision["visible_at"] is None
                else datetime.fromtimestamp(
                    float(revision["visible_at"]), tz=timezone.utc
                )
            )
            if available > as_of or written > as_of or visible is None or visible > as_of:
                continue
            key = (available, written, str(revision["revision_id"]))
            event_id = str(revision["event_id"])
            if event_id not in latest_revision_key or key > latest_revision_key[event_id]:
                latest_revision[event_id] = revision
                latest_revision_key[event_id] = key

        def economic_value(row: sqlite3.Row, name: str):
            revision = latest_revision.get(str(row["event_id"]))
            if revision is not None:
                return revision[name]
            return row[f"base_{name}"]

        return tuple(
            ShadowFillRecord(
                event_id=row["event_id"],
                client_order_id=row["client_order_id"],
                position_id=row["position_id"],
                action=OrderAction(row["action"]),
                side=Side(row["side"]),
                strategy_id=row["strategy_id"],
                regime=row["regime"],
                position_side=(
                    None if row["position_side"] is None else Side(row["position_side"])
                ),
                style=row["style"],
                correlation_cluster=row["correlation_cluster"],
                quantity=float(row["quantity"]),
                price=float(row["price"]),
                realized_pnl=float(row["realized_pnl"]),
                fee_quote=float(row["fee_quote"]),
                initial_risk_cash=float(row["initial_risk_cash"]),
                allocated_entry_fee_quote=float(row["allocated_entry_fee_quote"]),
                net_pnl=(
                    None
                    if economic_value(row, "net_pnl") is None
                    else float(economic_value(row, "net_pnl"))
                ),
                net_r=(
                    None
                    if economic_value(row, "net_r") is None
                    else float(economic_value(row, "net_r"))
                ),
                observed_at=datetime.fromisoformat(row["observed_at"]),
                available_at=(
                    None
                    if row["available_at"] is None
                    else datetime.fromisoformat(row["available_at"])
                ),
                liquidity_role=row["liquidity_role"],
                simulated_fee_quote=(
                    None
                    if row["simulated_fee_quote"] is None
                    else float(row["simulated_fee_quote"])
                ),
                allocated_funding_quote=float(
                    economic_value(row, "allocated_funding_quote")
                ),
                fill_risk_drift=(
                    None
                    if row["fill_risk_drift"] is None
                    else float(row["fill_risk_drift"])
                ),
                slippage_bps=(
                    None
                    if row["slippage_bps"] is None
                    else float(row["slippage_bps"])
                ),
                source_frame_id=row["source_frame_id"],
                book_observed_at=(
                    None
                    if row["book_observed_at"] is None
                    else datetime.fromisoformat(row["book_observed_at"])
                ),
                book_available_at=(
                    None
                    if row["book_available_at"] is None
                    else datetime.fromisoformat(row["book_available_at"])
                ),
                benchmark_price=(
                    None
                    if row["benchmark_price"] is None
                    else float(row["benchmark_price"])
                ),
                book_digest=row["book_digest"],
                economics_digest=economic_value(row, "economics_digest"),
                funding_complete=bool(economic_value(row, "funding_complete")),
                close_reason=row["close_reason"],
            )
            for row in rows
        )

    @staticmethod
    def _append_binding_telemetry(
        connection: sqlite3.Connection,
        record: BindingTelemetryRecord,
    ) -> None:
        if not isinstance(record, BindingTelemetryRecord):
            raise TypeError("record must be BindingTelemetryRecord")
        encoded_key = json.dumps(
            {
                "strategy_id": record.cell_key.strategy_id,
                "regime": record.cell_key.regime,
                "side": record.cell_key.side.value,
                "style": record.cell_key.style,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        connection.execute(
            """
            INSERT INTO binding_telemetry (
                cell_key, decision, reasons, arming_state, observed_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                encoded_key,
                record.decision,
                json.dumps(record.reasons, separators=(",", ":")),
                record.arming_state,
                record.observed_at.isoformat(),
            ),
        )

    @classmethod
    def _append_effect_binding_telemetry(
        cls,
        connection: sqlite3.Connection,
        *,
        approval_id: str,
        record: BindingTelemetryRecord,
    ) -> None:
        existing = connection.execute(
            "SELECT telemetry_id FROM binding_telemetry_effects WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()
        if existing is not None:
            return
        cls._append_binding_telemetry(connection, record)
        telemetry_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
        connection.execute(
            """
            INSERT INTO binding_telemetry_effects (approval_id, telemetry_id)
            VALUES (?, ?)
            """,
            (approval_id, telemetry_id),
        )

    def append_binding_telemetry(self, record: BindingTelemetryRecord) -> None:
        with self._connect() as connection:
            self._append_binding_telemetry(connection, record)

    def read_binding_telemetry(self) -> tuple[BindingTelemetryRecord, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM binding_telemetry ORDER BY id"
            ).fetchall()
        records = []
        for row in rows:
            raw_key = json.loads(row["cell_key"])
            records.append(
                BindingTelemetryRecord(
                    cell_key=CellKey(
                        strategy_id=raw_key["strategy_id"],
                        regime=raw_key["regime"],
                        side=Side(raw_key["side"]),
                        style=raw_key["style"],
                    ),
                    decision=row["decision"],
                    reasons=tuple(json.loads(row["reasons"])),
                    arming_state=row["arming_state"],
                    observed_at=datetime.fromisoformat(row["observed_at"]),
                )
            )
        return tuple(records)

    def total_protection_debt_quantity(self) -> float:
        with self._connect() as connection:
            connection.execute("BEGIN")
            return current_open_protection_debt_quantity(connection)

    def _record_lifecycle_event(
        self,
        event: ExecutionEvent | ProtectionEvent,
        lease: OwnerLease,
        *,
        protection: bool,
    ) -> ExecutionProjection:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_effect_fence(connection, lease, event.observed_at)
            updated = self._record_lifecycle_event_in_transaction(
                connection,
                event,
                protection=protection,
            )
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "record_lifecycle_event")
            return updated
        except Exception:
            # Only roll back a transaction that actually began — if BEGIN IMMEDIATE itself failed
            # (SQLITE_BUSY), no transaction is active and an unconditional ROLLBACK would raise
            # "cannot rollback - no transaction is active", masking the real "database is locked".
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _record_lifecycle_event_in_transaction(
        self,
        connection: sqlite3.Connection,
        event: ExecutionEvent | ProtectionEvent,
        *,
        protection: bool,
        notify_sink: "Optional[list]" = None,  # raw fill facts staged for post-commit emit
        passive_cancel_cutoff_at: datetime | None = None,
        funding_schedule: FundingScheduleFact | None = None,
        funding_schedule_checked: bool = False,
    ) -> ExecutionProjection:
        row = connection.execute(
            "SELECT * FROM execution_projections WHERE client_order_id = ?",
            (event.client_order_id,),
        ).fetchone()
        if row is None:
            raise ApprovalConflict("execution projection was not prepared")
        projection = self._projection_from_row(row)
        existing = connection.execute(
            "SELECT * FROM execution_events WHERE event_id = ?",
            (event.event_id,),
        ).fetchone()
        if existing is not None:
            if (
                existing["client_order_id"] != event.client_order_id
                or (
                    isinstance(event, ExecutionEvent)
                    and existing["event_digest"] not in {event.digest, event.legacy_digest}
                )
                or (
                    not isinstance(event, ExecutionEvent)
                    and existing["event_digest"] != event.digest
                )
            ):
                raise ApprovalConflict("execution event id payload conflict")
            return projection
        if protection and isinstance(event, ProtectionEvent):
            self._assert_protection_event_binding(connection, event)
        elif isinstance(event, ExecutionEvent):
            self._assert_execution_event_binding(connection, projection, event)
            if passive_cancel_cutoff_at is None:
                self._assert_entry_authority_unchanged(connection, event)
            else:
                self._assert_historical_passive_fill_cutoff(
                    connection, event, passive_cancel_cutoff_at
                )
        updated = (
            apply_protection_event(projection, event)
            if protection
            else apply_execution_event(projection, event)
        )

        event_available_at = (
            getattr(event, "available_at", None) or event.observed_at
        )
        self._append_effect_transition(
            connection,
            entity_kind="execution_projection",
            entity_id=event.client_order_id,
            client_order_id=event.client_order_id,
            from_state=projection.status.value,
            to_state=updated.status.value,
            source_event_id=event.event_id,
            source_digest=event.digest,
            event_observed_at=event.observed_at,
            available_at=event_available_at,
        )
        if not protection:
            self._assert_fill_reservation_not_released(
                connection,
                before=projection,
                after=updated,
            )
            self._record_shadow_fill(
                connection,
                event,
                before=projection,
                after=updated,
                notify_sink=notify_sink,
                funding_schedule=funding_schedule,
                funding_schedule_checked=funding_schedule_checked,
            )
        automatic_retirement = None
        if not protection and isinstance(event, ExecutionEvent):
            automatic_retirement = self._automatic_protection_retirement(
                connection,
                event,
                updated,
            )
        connection.execute(
            "INSERT INTO execution_events VALUES (?, ?, ?, ?)",
            (
                event.event_id,
                event.client_order_id,
                event.digest,
                "protection" if protection else "execution",
            ),
        )
        self._write_projection(connection, updated)
        if not protection:
            self._transition_reservation_for_projection(connection, updated, event=event)
        if automatic_retirement is not None:
            retirement_event, parent_updated = automatic_retirement
            existing_retirement = connection.execute(
                "SELECT * FROM execution_events WHERE event_id = ?",
                (retirement_event.event_id,),
            ).fetchone()
            if existing_retirement is not None:
                raise ApprovalConflict("automatic protection retirement id conflict")
            connection.execute(
                "INSERT INTO execution_events VALUES (?, ?, ?, ?)",
                (
                    retirement_event.event_id,
                    retirement_event.client_order_id,
                    retirement_event.digest,
                    "protection",
                ),
            )
            self._write_projection(connection, parent_updated)
        return updated

    def has_shadow_fill_event(self, event_id: str) -> bool:
        """Return whether the durable source WAL already contains this exact fill event."""
        key = str(event_id).strip()
        if not key:
            raise ValueError("event_id must be non-empty")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM shadow_account_fills WHERE event_id = ? LIMIT 1", (key,)
            ).fetchone()
        return row is not None

    @staticmethod
    def _assert_fill_reservation_not_released(
        connection: sqlite3.Connection,
        *,
        before: ExecutionProjection,
        after: ExecutionProjection,
    ) -> None:
        """Fail closed when a fill lands on a released (reaped) reservation."""

        delta = after.cumulative_filled_quantity - before.cumulative_filled_quantity
        if delta <= 0:
            return
        row = connection.execute(
            """
            SELECT r.state
            FROM effect_approvals a
            JOIN risk_reservations r ON r.reservation_id = a.reservation_id
            WHERE a.client_order_id = ?
            """,
            (after.client_order_id,),
        ).fetchone()
        if row is not None and row["state"] == ReservationState.RELEASED.value:
            raise ReleasedReservationConflict(
                "fill recorded against a released reservation cap"
            )

    def _transition_reservation_for_projection(
        self,
        connection: sqlite3.Connection,
        projection: ExecutionProjection,
        *,
        event: ExecutionEvent,
    ) -> None:
        # A PARTIALLY_FILLED entry is a single-shot X6 market fill that opened a real
        # (partial) shadow position — the reservation converted to that position, exactly
        # like a full FILL, so it retires to CONSUMED. Leaving it RESERVED/PARTIALLY_CONSUMED
        # (an active cap) would double-count risk (position + reservation) against the caps.
        #
        # maker E (C2 — 설계 §③ 부분체결과 reservation): X7 잔여 반복이 배선되어 위 계약에
        # 두 번째 팔이 생겼다. **working passive row 가 남아 있는 PARTIALLY_FILLED** 는
        # 단발 X6 잔여-포기가 아니라 계속 체결될 resting maker 다 — CONSUMED 로 전액
        # 은퇴시키면 잔여 수량의 cap 이 풀려 같은 심볼에 이중 리스크가 승인된다. 그래서
        # PARTIALLY_CONSUMED + 잔여 3축(risk/notional/margin = 전액 × 미체결 비율) 을
        # 기록한다: 체결분은 position(heat)이, 잔여분은 residual 이 cap 을 문다. passive
        # row가 존재하면 collector가 terminal을 먼저 커밋했더라도 entry lane의 정산 전까지
        # 같은 logical plan의 residual이다. row 자체가 없는 X6 단발 partial만 CONSUMED.
        residual_fraction: float | None = None
        if projection.status in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            next_state = ReservationState.CONSUMED
            if projection.status is ExecutionStatus.PARTIALLY_FILLED:
                passive_plan = connection.execute(
                    "SELECT 1 FROM passive_order_projections "
                    "WHERE client_order_id = ?",
                    (projection.client_order_id,),
                ).fetchone()
                if passive_plan is not None:
                    next_state = ReservationState.PARTIALLY_CONSUMED
                    residual_fraction = 1.0 - (
                        projection.cumulative_filled_quantity
                        / projection.requested_quantity
                    )
            previous_states = (
                ReservationState.RESERVED,
                ReservationState.PARTIALLY_CONSUMED,
                ReservationState.RELEASE_PENDING,
            )
        elif projection.terminal and projection.cumulative_filled_quantity == 0.0:
            next_state = ReservationState.RELEASE_PENDING
            previous_states = (ReservationState.RESERVED,)
        else:
            return
        placeholders = ", ".join("?" for _ in previous_states)
        reservation_row = connection.execute(
            """
            SELECT r.reservation_id, r.state FROM risk_reservations r
            JOIN effect_approvals a ON a.reservation_id = r.reservation_id
            WHERE a.client_order_id = ?
            """,
            (projection.client_order_id,),
        ).fetchone()
        if residual_fraction is not None:
            updated_rows = connection.execute(
                f"""
                UPDATE risk_reservations
                SET state = ?,
                    residual_risk_cash = risk_cash * ?,
                    residual_notional = notional * ?,
                    residual_initial_margin = initial_margin * ?
                WHERE reservation_id = (
                    SELECT reservation_id
                    FROM effect_approvals
                    WHERE client_order_id = ?
                )
                  AND state IN ({placeholders})
                """,
                (
                    next_state.value,
                    residual_fraction,
                    residual_fraction,
                    residual_fraction,
                    projection.client_order_id,
                    *(state.value for state in previous_states),
                ),
            ).rowcount
        else:
            updated_rows = connection.execute(
                f"""
                UPDATE risk_reservations
                SET state = ?,
                    residual_risk_cash = NULL,
                    residual_notional = NULL,
                    residual_initial_margin = NULL
                WHERE reservation_id = (
                    SELECT reservation_id
                    FROM effect_approvals
                    WHERE client_order_id = ?
                )
                  AND state IN ({placeholders})
                """,
                (
                    next_state.value,
                    projection.client_order_id,
                    *(state.value for state in previous_states),
                ),
            ).rowcount
        if updated_rows and reservation_row is not None:
            self._append_effect_transition(
                connection,
                entity_kind="reservation",
                entity_id=reservation_row["reservation_id"],
                client_order_id=projection.client_order_id,
                from_state=reservation_row["state"],
                to_state=next_state.value,
                source_event_id=event.event_id,
                source_digest=event.digest,
                event_observed_at=event.observed_at,
                available_at=event.available_at or event.observed_at,
            )

    @staticmethod
    def _assert_protective_batch_completeness(
        connection: sqlite3.Connection,
        events: tuple[ExecutionEvent, ...],
    ) -> None:
        facts_by_client_id: dict[str, sqlite3.Row] = {}
        filled_protective = []
        for event in events:
            facts = connection.execute(
                """
                SELECT f.*, o.action
                FROM execution_order_facts f
                JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                WHERE f.client_order_id = ?
                """,
                (event.client_order_id,),
            ).fetchone()
            if facts is not None:
                facts_by_client_id[event.client_order_id] = facts
            if (
                event.status is ExecutionStatus.FILLED
                and facts is not None
                and facts["action"] == OrderAction.PROTECT.value
                and facts["working_type"] == WorkingType.CONTRACT_PRICE.value
            ):
                filled_protective.append((event, facts))
        if not filled_protective:
            return
        if len(filled_protective) != 1:
            raise ApprovalConflict("protective bracket requires exactly one filled leg")
        filled_event, filled_facts = filled_protective[0]
        # POSITION identity (not the single parent order): a blended position's protective legs span
        # the ENTRY order AND each ADD order, but ALL protect ONE position, so the complete active
        # bracket is grouped by the position identity (scenario:leg:symbol:side) — the same grouping
        # read_open_protective_positions uses. A close_position fill on any leg closes the whole
        # position, so its OCO siblings across BOTH parents must be canceled in this same batch. For a
        # single-parent (ENTRY-only) position this is byte-identical to the prior per-parent grouping.
        position_key = (
            filled_facts["scenario_id"],
            filled_facts["leg_id"],
            filled_facts["symbol"],
            filled_facts["position_side"],
        )
        if any(part is None for part in position_key):
            raise ApprovalConflict("protective bracket position identity is unavailable")
        active_rows = connection.execute(
            """
            SELECT f.client_order_id
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            JOIN execution_projections p ON p.client_order_id = f.client_order_id
            WHERE f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND f.position_side = ?
              AND o.action = ?
              AND f.working_type = ?
              AND p.status IN (?, ?)
            """,
            (
                *position_key,
                OrderAction.PROTECT.value,
                WorkingType.CONTRACT_PRICE.value,
                ExecutionStatus.NEW.value,
                ExecutionStatus.PARTIALLY_FILLED.value,
            ),
        ).fetchall()
        active_ids = {row["client_order_id"] for row in active_rows}
        unresolved_mark_rows = connection.execute(
            """
            SELECT f.client_order_id
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            JOIN execution_projections p ON p.client_order_id = f.client_order_id
            WHERE f.scenario_id = ? AND f.leg_id = ? AND f.symbol = ? AND f.position_side = ?
              AND o.action = ?
              AND f.working_type = ?
              AND p.status IN (?, ?, ?)
            """,
            (
                *position_key,
                OrderAction.PROTECT.value,
                WorkingType.MARK_PRICE.value,
                ExecutionStatus.PREPARED.value,
                ExecutionStatus.NEW.value,
                ExecutionStatus.PARTIALLY_FILLED.value,
            ),
        ).fetchall()
        unresolved_mark_ids = {
            row["client_order_id"] for row in unresolved_mark_rows
        }
        contract_events = []
        mark_rejection_ids = set()
        for event in events:
            facts = facts_by_client_id.get(event.client_order_id)
            event_position = (
                None
                if facts is None
                else (
                    facts["scenario_id"],
                    facts["leg_id"],
                    facts["symbol"],
                    facts["position_side"],
                )
            )
            if (
                facts is not None
                and facts["action"] == OrderAction.PROTECT.value
                and facts["working_type"] == WorkingType.CONTRACT_PRICE.value
            ):
                if event_position != position_key:
                    raise ApprovalConflict(
                        "protective batch cannot span multiple positions"
                    )
                contract_events.append(event)
                continue
            if not (
                facts is not None
                and facts["action"] == OrderAction.PROTECT.value
                and facts["working_type"] == WorkingType.MARK_PRICE.value
                and event_position == position_key
                and event.status is ExecutionStatus.REJECTED
                and event.cumulative_filled_quantity == 0.0
            ):
                raise ApprovalConflict(
                    "protective batch extras must be same-position MARK_PRICE rejections"
                )
            mark_rejection_ids.add(event.client_order_id)
        contract_ids = {event.client_order_id for event in contract_events}
        if contract_ids != active_ids:
            raise ApprovalConflict(
                "protective fill requires the complete active bracket batch"
            )
        if mark_rejection_ids != unresolved_mark_ids:
            raise ApprovalConflict(
                "protective fill requires every unresolved MARK_PRICE leg rejection"
            )
        if any(
            event.status
            is not (
                ExecutionStatus.FILLED
                if event.client_order_id == filled_event.client_order_id
                else ExecutionStatus.CANCELED
            )
            for event in contract_events
        ):
            raise ApprovalConflict("protective bracket siblings must be canceled")
        # The FILLED leg carries THE market fact (the crossing bar's instant). An OCO sibling
        # CANCEL (or MARK_PRICE rejection) may be stamped LATER: a re-armed leg's clock postdates
        # a backdated bar, and shadow._execution_event clamps the cancel to that leg's own
        # ``last_observed_at`` so applying it never regresses the projection. What stays forbidden
        # is an event stamped BEFORE the fill — that would fabricate a market observation
        # predating the fact that closed the position.
        if any(event.observed_at < filled_event.observed_at for event in events):
            raise ApprovalConflict(
                "protective bracket events cannot predate the filled market fact"
            )

    @staticmethod
    def _assert_historical_passive_fill_cutoff(
        connection: sqlite3.Connection,
        event: ExecutionEvent,
        cutoff_at: datetime,
    ) -> None:
        """Narrow kill-epoch exception for tape-proven fills before a latched cancel.

        This is not a general authority bypass: the durable passive row must carry the exact
        cutoff, its collector coverage must have reached that instant, and the tape cumulative
        fill must cover the economic event. Post-cutoff aggregates cannot increase that tape
        quantity because the collector reducer uses the same cutoff as its effective deadline.
        """
        if cutoff_at.tzinfo is None or cutoff_at.utcoffset() is None:
            raise ValueError("passive cancel cutoff must be timezone-aware")
        if event.status not in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            raise ApprovalConflict("historical passive cutoff accepts fill events only")
        row = connection.execute(
            "SELECT cancel_requested_at, coverage_as_of, cumulative_filled_quantity "
            "FROM passive_order_projections WHERE client_order_id = ?",
            (event.client_order_id,),
        ).fetchone()
        if row is None or row["cancel_requested_at"] is None:
            raise ApprovalConflict("historical passive fill lacks a durable cancel latch")
        durable_cutoff = datetime.fromisoformat(row["cancel_requested_at"])
        coverage_as_of = datetime.fromisoformat(row["coverage_as_of"])
        if durable_cutoff != cutoff_at or coverage_as_of < cutoff_at:
            raise ApprovalConflict("historical passive fill cutoff is not fully covered")
        if event.observed_at > cutoff_at:
            raise ApprovalConflict("historical passive fill is stamped after cancel cutoff")
        if (
            event.cumulative_filled_quantity
            > float(row["cumulative_filled_quantity"]) + 1e-9
        ):
            raise ApprovalConflict("historical passive fill exceeds cutoff-bounded tape")

    @staticmethod
    def _assert_entry_authority_unchanged(
        connection: sqlite3.Connection,
        event: ExecutionEvent,
    ) -> None:
        """Fail closed when a kill tripped in the claim->fill window (kill TOCTOU).

        Only an opening entry fill (ENTRY/ADD reaching FILLED or PARTIALLY_FILLED) is
        gated — protection/exit fills are the 구조확정2 risk-reduction carve-out. The
        authority is re-read INSIDE this fill transaction, so there is no window between
        the check and the commit (atomic): the fill and the epoch verdict succeed or
        roll back together. The stored ``kill_epoch`` is the epoch the claim CAS verified
        equal; the live epoch is monotonic, so any difference means a trip (or a trip then
        clear) landed after the claim — both forbid the entry (정책3, no exception).
        """
        if event.status not in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            return
        row = connection.execute(
            "SELECT action, kill_epoch FROM effect_outbox WHERE client_order_id = ?",
            (event.client_order_id,),
        ).fetchone()
        if row is None or row["action"] not in (
            OrderAction.ENTRY.value,
            OrderAction.ADD.value,
        ):
            return
        approved_kill_epoch = row["kill_epoch"]
        if approved_kill_epoch is None:
            # An ENTRY/ADD reaching a fill with no claim-time kill epoch never passed the
            # claim gate (the production fill path always claims first, writing
            # order.kill_epoch). On the V3 greenfield schema kill_epoch exists from table
            # creation, so no pre-migration CLAIMED row can carry a NULL epoch — a NULL here
            # is a direct prepare->record bypass of the durable kill CAS. Fail closed (정책3,
            # no exception) rather than silently skip the claim->fill TOCTOU guard.
            raise KillReTripConflict(
                "entry fill carries no claim-time kill epoch (claim gate bypassed)"
            )
        authority = AuthorityVersionStore.read_from_connection(connection)
        if authority.kill_entries or authority.kill_epoch != approved_kill_epoch:
            raise KillReTripConflict(
                "entry authority kill epoch advanced between claim and fill"
            )

    @staticmethod
    def _entry_setup_terminal_reason(
        connection: sqlite3.Connection,
        scenario_id: str,
        leg_id: str,
        *,
        decision_as_of: datetime | None = None,
    ) -> str | None:
        """Return a durable zero-exposure setup reason inside the caller's transaction.

        A missing lifecycle row is allowed for legacy/out-of-band test fixtures; when a row
        exists its serialized runtime is the authority, not a duplicated state column.
        """
        if decision_as_of is not None:
            from auto_trade.storage.scenario_store import entry_declaration_denial

            reason = entry_declaration_denial(
                connection, scenario_id, decision_as_of=decision_as_of
            )
            if reason is not None:
                return reason
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scenario_legs'"
        ).fetchone()
        if table is None:
            # EffectStore remains a valid standalone component for legacy/offline consumers.
            # Production's shared runtime DB has the table; absence means there is no lifecycle
            # authority to consult, not that an arbitrary SQL failure should be swallowed.
            return None
        row = connection.execute(
            "SELECT runtime_json FROM scenario_legs WHERE scenario_id = ? AND leg_id = ?",
            (scenario_id, leg_id),
        ).fetchone()
        if row is None:
            return None
        from auto_trade.storage.scenario_store import deserialize_runtime

        state = deserialize_runtime(row["runtime_json"]).state.value
        return {
            "invalidated": "intent_invalidated",
            "expired": "intent_expired",
            "risk_denied": "intent_risk_denied",
            "rejected": "intent_rejected",
            "cancelled": "intent_cancelled",
        }.get(state)

    @classmethod
    def _entry_setup_terminal_reason_for_client_order(
        cls,
        connection: sqlite3.Connection,
        client_order_id: str,
        *,
        decision_as_of: datetime | None = None,
    ) -> str | None:
        row = connection.execute(
            "SELECT f.scenario_id, f.leg_id, o.action "
            "FROM execution_order_facts f "
            "JOIN effect_outbox o ON o.client_order_id = f.client_order_id "
            "WHERE f.client_order_id = ?",
            (client_order_id,),
        ).fetchone()
        if row is None or row["action"] != OrderAction.ENTRY.value:
            return None
        return cls._entry_setup_terminal_reason(
            connection, row["scenario_id"], row["leg_id"], decision_as_of=decision_as_of
        )

    @classmethod
    def _assert_entry_setup_not_terminal(
        cls,
        connection: sqlite3.Connection,
        event: ExecutionEvent,
    ) -> None:
        """Close claim->taker-fill TOCTOU without censoring accepted maker facts.

        Once a passive acceptance row exists, subsequent tape fills are economic facts and
        remain recordable through the existing cancel-cutoff contract.  Before acceptance,
        and for taker fills, a terminal setup aborts the transaction atomically.
        """
        if event.status not in (
            ExecutionStatus.FILLED,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            return
        passive = connection.execute(
            "SELECT 1 FROM passive_order_projections WHERE client_order_id = ?",
            (event.client_order_id,),
        ).fetchone()
        if passive is not None and event.liquidity_role == "maker":
            return
        # A kill that tripped inside the claim->fill window is owned by the CLASSIFIED TOCTOU
        # guard (``_assert_entry_authority_unchanged`` -> ``KillReTripConflict``), which the
        # entry lane recovers from (resume_entry_or_abandon -> CLAIM_DENIED). The campaign /
        # exposure recheck below reads that same authority row as part of its shared-version
        # book, so evaluating it first would re-label a kill as an unclassified "external
        # source book changed" ApprovalConflict and strip the lane of that recovery. Both
        # verdicts abort this transaction; only the order of diagnosis changes. Read-only and
        # idempotent — the lifecycle write below runs the same guard again.
        cls._assert_entry_authority_unchanged(connection, event)
        authority = AuthorityVersionStore.read_from_connection(connection)
        campaign_reason = order_target_denial(connection, client_order_id=event.client_order_id,
            decision_at=event.available_at if event.available_at is not None else event.observed_at) or campaign_order_budget_denial(connection,
            client_order_id=event.client_order_id,
            as_of=event.available_at if event.available_at is not None else event.observed_at,
            portfolio_version=authority.portfolio_version)
        if campaign_reason is not None:
            raise ApprovalConflict(campaign_reason)
        reason = cls._entry_setup_terminal_reason_for_client_order(
            connection, event.client_order_id,
            decision_as_of=event.available_at if event.available_at is not None else event.observed_at,
        )
        if reason is not None:
            raise EntrySetupTerminalConflict(reason)

    @staticmethod
    def _assert_execution_event_binding(
        connection: sqlite3.Connection,
        projection: ExecutionProjection,
        event: ExecutionEvent,
    ) -> None:
        facts = connection.execute(
            """
            SELECT f.*, o.action, o.state AS outbox_state
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            WHERE f.client_order_id = ?
            """,
            (event.client_order_id,),
        ).fetchone()
        if facts is None:
            raise ApprovalConflict("execution order facts are unavailable")
        # SEALED-EFFECT HARD STOP (grok REFUTE S2, 2026-08-05): a DENIED outbox must be a
        # STORE-level fill invariant, not only the app resume gate's early return — the sweep
        # (``abandon_stale_management_exit``) seals an orphan precisely so it can never settle,
        # and a direct ``record_execution`` on it used to commit anyway (probed). Economic
        # events only: a terminal CANCELED/REJECTED on a sealed row stays recordable (it moves
        # the projection to a terminal state, which is the seal's own direction).
        if (
            facts["action"] == OrderAction.REDUCE.value
            and facts["outbox_state"] == EffectState.DENIED.value
            and event.status
            in (ExecutionStatus.FILLED, ExecutionStatus.PARTIALLY_FILLED)
        ):
            raise ApprovalConflict("sealed (DENIED) reduce effect cannot fill")
        if facts["action"] not in (
            OrderAction.PROTECT.value,
            OrderAction.REDUCE.value,
        ):
            return
        parent_id = facts["parent_client_order_id"]
        parent = (
            None
            if parent_id is None
            else connection.execute(
                "SELECT * FROM execution_order_facts WHERE client_order_id = ?",
                (parent_id,),
            ).fetchone()
        )
        if parent is None:
            raise ApprovalConflict("management execution parent binding mismatch")
        identity_columns = ("scenario_id", "leg_id", "symbol", "position_side")
        if any(facts[name] != parent[name] for name in identity_columns):
            raise ApprovalConflict("management execution position identity mismatch")
        if facts["action"] == OrderAction.REDUCE.value:
            return
        if facts["working_type"] == WorkingType.MARK_PRICE.value:
            if (
                event.status is not ExecutionStatus.REJECTED
                or event.cumulative_filled_quantity != 0
            ):
                raise ApprovalConflict(
                    "MARK_PRICE protection accepts only fail-closed REJECTED events"
                )
            return
        if event.status is ExecutionStatus.NEW and event.exchange_order_id is None:
            raise ApprovalConflict("protective NEW event requires an exchange order id")
        if event.status in (
            ExecutionStatus.FILLED,
            ExecutionStatus.CANCELED,
            ExecutionStatus.EXPIRED,
        ) and projection.status not in (
            ExecutionStatus.NEW,
            ExecutionStatus.PARTIALLY_FILLED,
        ):
            raise ApprovalConflict("protective terminal event requires an active order")

    @staticmethod
    def _assert_protection_event_binding(
        connection: sqlite3.Connection,
        event: ProtectionEvent,
    ) -> None:
        protective_id = event.protective_client_order_id
        if protective_id is None or protective_id.startswith("legacy:"):
            raise ApprovalConflict("protection event requires a durable stop identity")
        protective = connection.execute(
            """
            SELECT f.*, o.action,
                   p.status AS protective_status,
                   p.exchange_order_id AS protective_exchange_order_id,
                   p.cumulative_filled_quantity AS protective_filled_quantity
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            JOIN execution_projections p ON p.client_order_id = f.client_order_id
            WHERE f.client_order_id = ?
            """,
            (protective_id,),
        ).fetchone()
        parent = connection.execute(
            "SELECT * FROM execution_order_facts WHERE client_order_id = ?",
            (event.client_order_id,),
        ).fetchone()
        if (
            protective is None
            or parent is None
            or protective["action"] != OrderAction.PROTECT.value
            or protective["parent_client_order_id"] != event.client_order_id
        ):
            raise ApprovalConflict("protection event order binding mismatch")
        identity_columns = ("scenario_id", "leg_id", "symbol", "position_side")
        if any(protective[name] != parent[name] for name in identity_columns):
            raise ApprovalConflict("protection event position identity mismatch")
        if (
            protective["order_kind"] != OrderKind.STOP_MARKET.value
            or protective["stop_price"] is None
        ):
            raise ApprovalConflict("protection credit requires a stop-side order")
        if protective["working_type"] != WorkingType.CONTRACT_PRICE.value:
            raise ApprovalConflict("protection credit requires CONTRACT_PRICE support")
        if event.kind not in (
            ProtectionEventKind.ACKNOWLEDGED,
            ProtectionEventKind.LOST,
            ProtectionEventKind.CONSUMED,
        ):
            raise ApprovalConflict("unsupported protection event kind")
        if event.kind is ProtectionEventKind.ACKNOWLEDGED and (
            protective["protective_status"] != ExecutionStatus.NEW.value
            or protective["protective_exchange_order_id"] is None
            or float(protective["protective_filled_quantity"]) != 0.0
        ):
            raise ApprovalConflict("protection ACK requires an active NEW stop")
        if event.kind is ProtectionEventKind.LOST and (
            protective["protective_status"] != ExecutionStatus.CANCELED.value
            or float(protective["protective_filled_quantity"]) != 0.0
        ):
            raise ApprovalConflict("protection LOST requires a canceled zero-fill stop")
        if event.kind is ProtectionEventKind.CONSUMED and (
            protective["protective_status"] != ExecutionStatus.FILLED.value
            or float(protective["protective_filled_quantity"]) <= 0.0
        ):
            raise ApprovalConflict("protection CONSUMED requires a filled stop")
        if float(protective["order_quantity"]) != event.protected_quantity:
            raise ApprovalConflict("protection event quantity mismatch")

    @staticmethod
    def _automatic_protection_retirement(
        connection: sqlite3.Connection,
        event: ExecutionEvent,
        protective_projection: ExecutionProjection,
    ) -> tuple[ProtectionEvent, ExecutionProjection] | None:
        canceled_without_fill = (
            event.status is ExecutionStatus.CANCELED
            and protective_projection.cumulative_filled_quantity == 0
        )
        filled = (
            event.status is ExecutionStatus.FILLED
            and protective_projection.cumulative_filled_quantity > 0
        )
        if not canceled_without_fill and not filled:
            return None
        facts = connection.execute(
            """
            SELECT f.*, o.action
            FROM execution_order_facts f
            JOIN effect_outbox o ON o.client_order_id = f.client_order_id
            WHERE f.client_order_id = ?
            """,
            (event.client_order_id,),
        ).fetchone()
        if (
            facts is None
            or facts["action"] != OrderAction.PROTECT.value
            or facts["stop_price"] is None
            or facts["parent_client_order_id"] is None
        ):
            return None
        parent_row = connection.execute(
            "SELECT * FROM execution_projections WHERE client_order_id = ?",
            (facts["parent_client_order_id"],),
        ).fetchone()
        if parent_row is None:
            raise ApprovalConflict("protective order parent projection is unavailable")
        parent = SqliteEffectStore._projection_from_row(parent_row)
        if event.client_order_id not in dict(parent.active_protection_quantities):
            return None
        retirement = (
            protection_lost_from_cancellation(parent, protective_projection, event)
            if canceled_without_fill
            else protection_consumed_from_fill(parent, protective_projection, event)
        )
        return retirement, apply_protection_event(parent, retirement)

    @staticmethod
    def _monotonic_peak(
        existing: float | None, price: float, side: Side
    ) -> float:
        """Fold ``price`` into the favorable high-water mark (LONG max / SHORT min).

        Monotonic and idempotent: an adverse move (a lower LONG price / higher SHORT price)
        never rewinds the recorded peak, so re-applying any fill or mark converges. A ``None``
        existing peak seeds directly from ``price``.
        """
        if existing is None:
            return price
        return max(existing, price) if side is Side.LONG else min(existing, price)

    def _record_shadow_fill(
        self,
        connection: sqlite3.Connection,
        event: ExecutionEvent | ProtectionEvent,
        *,
        before: ExecutionProjection,
        after: ExecutionProjection,
        notify_sink: "Optional[list]" = None,  # raw fill facts staged for post-commit emit
        funding_schedule: FundingScheduleFact | None = None,
        funding_schedule_checked: bool = False,
    ) -> None:
        # LIVE-PAPER ONLY: this operational accounting journal is not a
        # replay/learning input. Reuse requires observed_at <= watermark filtering.
        if not isinstance(event, ExecutionEvent):
            return
        delta_quantity = (
            after.cumulative_filled_quantity - before.cumulative_filled_quantity
        )
        if delta_quantity <= 0:
            return
        if after.average_fill_price is None:
            raise RuntimeError("filled projection is missing average price")
        before_notional = (
            0.0
            if before.average_fill_price is None
            else before.cumulative_filled_quantity * before.average_fill_price
        )
        after_notional = after.cumulative_filled_quantity * after.average_fill_price
        delta_notional = after_notional - before_notional
        if not math.isfinite(delta_notional) or delta_notional <= 0:
            raise ValueError("incremental fill notional must be finite and positive")
        fill_price = delta_notional / delta_quantity
        # Prefer the fill model's own maker/taker fee (X6 taker / X7 maker); the
        # single blended-rate recompute is only a fallback for events with no
        # simulated economics (legacy replays — protective triggers carry their own
        # taker economics since 2026-07-27 B4 S2-1). This heals
        # the fee dualization where a persisted maker fill would be re-priced at a
        # blended rate. ExecutionEvent enforces fee_quote/liquidity_role together.
        simulated_fee_quote = event.fee_quote
        liquidity_role = event.liquidity_role
        if simulated_fee_quote is not None:
            fee_quote = simulated_fee_quote
        else:
            fee_quote = delta_notional * self._shadow_fee_rate
        order = connection.execute(
            """
            SELECT o.action, f.*
            FROM effect_outbox o
            JOIN execution_order_facts f
              ON f.client_order_id = o.client_order_id
            WHERE o.client_order_id = ?
            """,
            (event.client_order_id,),
        ).fetchone()
        if order is None or order["action"] is None:
            raise RuntimeError("execution order facts are unavailable")
        action = OrderAction(order["action"])
        position_id = self._position_id_from_row(order)
        position = connection.execute(
            "SELECT * FROM shadow_account_positions WHERE position_id = ?",
            (position_id,),
        ).fetchone()
        realized_pnl = 0.0
        initial_risk_cash = 0.0
        allocated_entry_fee_quote = 0.0
        allocated_funding_quote = 0.0
        net_pnl = None
        net_r = None
        is_full_close = False
        # Open-side rows do not require settlement coverage.  Every close-side row starts
        # incomplete and is released only by the explicit, exact funding-schedule proof below.
        funding_complete = action in (OrderAction.ENTRY, OrderAction.ADD)
        drift = None
        if action in (OrderAction.ENTRY, OrderAction.ADD):
            order_quantity = order["order_quantity"]
            order_risk_cash = order["initial_risk_cash"]
            if order_quantity is None or order_risk_cash is None:
                raise RuntimeError("initial strategy risk facts are unavailable")
            order_quantity = float(order_quantity)
            order_risk_cash = float(order_risk_cash)
            if order_quantity <= 0 or order_risk_cash <= 0:
                raise ValueError("initial strategy risk facts must be positive")
            initial_risk_cash = order_risk_cash * delta_quantity / order_quantity
            # 진입 리스크-드리프트 계측 (2026-07-28). Realized per-unit entry risk (this fill's price to
            # the APPROVED stop) over the budgeted one 06 sized against — the same ratio the two fill
            # lanes gate on (``risk.units.fill_risk_drift``, one definition for gate and record), from
            # the same durable approval row, committed in the fill's OWN transaction. RECORD-ONLY
            # here: the store never refuses a fill on it (the gate lives upstream, where a refusal can
            # still be a clean abandon). NULL when the approval carries no usable stop — an honest
            # "not measurable", never a fabricated 1.0. Every input is pre-validated with the SAME
            # predicate ``read_approved_unit_risk`` uses, so a degenerate row records NULL instead of
            # raising: a metric may never abort the durable fill it is only describing.
            approved_stop = order["stop_price"]
            budgeted_risk_per_unit = order_risk_cash / order_quantity
            if (
                approved_stop is not None
                and math.isfinite(float(approved_stop))
                and float(approved_stop) > 0
                and math.isfinite(budgeted_risk_per_unit)
                and budgeted_risk_per_unit > 0
                and math.isfinite(fill_price)
                and fill_price > 0
            ):
                drift = fill_risk_drift(
                    fill_price=fill_price,
                    stop_price=float(approved_stop),
                    budgeted_risk_per_unit=budgeted_risk_per_unit,
                )
            if position is None:
                # First fill opens the row at version 1 (the entry fill IS the first mutation) and
                # seeds the favorable peak from the fill price (42i-a R/MFE ledger).
                connection.execute(
                    """
                    INSERT INTO shadow_account_positions (
                        position_id, symbol, side, quantity, average_entry_price,
                        position_version, peak_favorable_price
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        position_id,
                        order["symbol"],
                        order["position_side"],
                        delta_quantity,
                        fill_price,
                        1,
                        fill_price,
                    ),
                )
            else:
                current_quantity = float(position["quantity"])
                next_quantity = current_quantity + delta_quantity
                weighted_entry = (
                    float(position["average_entry_price"]) * current_quantity
                    + fill_price * delta_quantity
                ) / next_quantity
                # An ADD advances the mutation counter (a manage decision computed before it is
                # stale) and folds the fill price into the monotonic favorable peak.
                next_peak = self._monotonic_peak(
                    position["peak_favorable_price"], fill_price, Side(position["side"])
                )
                connection.execute(
                    """
                    UPDATE shadow_account_positions
                    SET quantity = ?, average_entry_price = ?,
                        position_version = position_version + 1,
                        peak_favorable_price = ?
                    WHERE position_id = ?
                    """,
                    (next_quantity, weighted_entry, next_peak, position_id),
                )
        else:
            if position is None:
                raise ValueError("risk-reducing fill has no open shadow position")
            current_quantity = float(position["quantity"])
            if action is OrderAction.PROTECT and not math.isclose(
                delta_quantity,
                current_quantity,
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                raise ValueError(
                    "close-position protective fill must equal the full current position"
                )
            if delta_quantity > current_quantity + 1e-12:
                raise ValueError("risk-reducing fill exceeds the open shadow position")
            entry_price = float(position["average_entry_price"])
            position_side = Side(position["side"])
            realized_pnl = (
                (fill_price - entry_price) * delta_quantity
                if position_side is Side.LONG
                else (entry_price - fill_price) * delta_quantity
            )
            if funding_schedule_checked:
                fill_available_at = event.available_at or event.observed_at
                if (
                    funding_schedule is None
                    or funding_schedule.available_at > fill_available_at
                ):
                    funding_complete = False
                else:
                    entry_clock_row = connection.execute(
                        "SELECT MIN(observed_at) AS opened_at FROM shadow_account_fills "
                        "WHERE position_id = ? AND action IN (?, ?)",
                        (position_id, OrderAction.ENTRY.value, OrderAction.ADD.value),
                    ).fetchone()
                    opened_raw = None if entry_clock_row is None else entry_clock_row["opened_at"]
                    if opened_raw is None:
                        funding_complete = False
                    else:
                        opened_at = datetime.fromisoformat(opened_raw)
                        try:
                            expected = funding_schedule.expected_between(
                                opened_at, event.observed_at
                            )
                        except ValueError:
                            # Missing historical schedule coverage may delay learning, but it must
                            # never block a protective/risk-reducing fill from being recorded.
                            expected = ()
                            schedule_covered = False
                        else:
                            schedule_covered = True
                        expected_grids = tuple(int(item.timestamp()) for item in expected)
                        present_grids = {
                            int(row["settlement_grid"])
                            for row in connection.execute(
                                "SELECT settlement_grid FROM shadow_funding_settlements "
                                "WHERE position_id = ? AND source_digest IS NOT NULL",
                                (position_id,),
                            ).fetchall()
                        }
                        funding_complete = schedule_covered and set(expected_grids) <= present_grids
                        coverage_written_at = event.available_at or event.observed_at
                        connection.execute(
                            """
                            INSERT INTO shadow_funding_coverage_v1 (
                                position_id, symbol, interval_hours, anchor_settlement_at,
                                schedule_digest, schedule_available_at, opened_at, checked_through,
                                expected_grids_json, complete, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(position_id) DO UPDATE SET
                                symbol=excluded.symbol,
                                interval_hours=excluded.interval_hours,
                                anchor_settlement_at=excluded.anchor_settlement_at,
                                schedule_digest=excluded.schedule_digest,
                                schedule_available_at=excluded.schedule_available_at,
                                opened_at=excluded.opened_at,
                                checked_through=excluded.checked_through,
                                expected_grids_json=excluded.expected_grids_json,
                                complete=excluded.complete,
                                updated_at=excluded.updated_at,
                                visible_at=NULL
                            """,
                            (
                                position_id,
                                order["symbol"],
                                funding_schedule.interval_hours,
                                funding_schedule.anchor_settlement_at.isoformat(),
                                funding_schedule.digest,
                                funding_schedule.available_at.isoformat(),
                                opened_at.isoformat(),
                                event.observed_at.isoformat(),
                                json.dumps(expected_grids, separators=(",", ":")),
                                int(funding_complete),
                                coverage_written_at.isoformat(),
                            ),
                        )
            # Learning-side BLENDED net-R unit (42i-f note, lead judgment 1): net-R divides realized
            # P&L by the SUM of every ENTRY+ADD leg's immutable ``initial_risk_cash`` (blended,
            # quantity-weighted attribution). This is DELIBERATELY a different unit from the 08
            # manage ``favorable_r`` denominator (app/manage_execution.py::_favorable_r), which stays
            # the ORIGINAL entry's per-unit risk even after an ADD (payoff/lifecycle R unit). 09
            # attributes realized P&L across all funded legs here; 08 shapes live payoff decisions in
            # the entry R unit there — neither is a bug relative to the other.
            allocations = connection.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN action IN (?, ?) THEN initial_risk_cash ELSE 0 END), 0)
                        AS total_initial_risk,
                    COALESCE(SUM(CASE WHEN action IN (?, ?) THEN fee_quote ELSE 0 END), 0)
                        AS total_entry_fee,
                    COALESCE(SUM(CASE WHEN action IN (?, ?) THEN initial_risk_cash ELSE 0 END), 0)
                        AS allocated_initial_risk,
                    COALESCE(SUM(CASE WHEN action IN (?, ?) THEN allocated_entry_fee_quote ELSE 0 END), 0)
                        AS allocated_entry_fee,
                    COALESCE(SUM(CASE WHEN action IN (?, ?) AND initial_risk_cash <= 0 THEN 1 ELSE 0 END), 0)
                        AS incomplete_initial_risk_count
                FROM shadow_account_fills
                WHERE position_id = ?
                """,
                (
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    OrderAction.REDUCE.value,
                    OrderAction.PROTECT.value,
                    OrderAction.REDUCE.value,
                    OrderAction.PROTECT.value,
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    position_id,
                ),
            ).fetchone()
            remaining_initial_risk = float(allocations["total_initial_risk"]) - float(
                allocations["allocated_initial_risk"]
            )
            remaining_entry_fee = float(allocations["total_entry_fee"]) - float(
                allocations["allocated_entry_fee"]
            )
            allocation_fraction = min(1.0, delta_quantity / current_quantity)
            allocated_entry_fee_quote = remaining_entry_fee * allocation_fraction
            # Slice-5 funding: fold the SIGNED perpetual funding this position accrued (SUM over its
            # 8h settlement ledger) into net-R, allocated to this closing fill by the SAME
            # quantity-weighted remainder rule as the entry fee (so partial closes each carry their
            # share and a full close carries whatever is left). net = realized - fees + funding. When
            # nothing settled (no cross-boundary hold), total funding is 0 and this leaves net_pnl
            # byte-identical to the fee-only path. Equity already reflects the same funding via the
            # ``shadow_account_state.funding_pnl`` running total (portfolio_reducer) — no double count:
            # that bucket is the equity ledger, net_pnl here is the per-fill LEARNING attribution, two
            # disjoint readers of one signed settlement source.
            # S0 no-lookahead: a close backdated to a past protective bar (exit_execution replays an
            # unprocessed M3 close_time) must NOT absorb funding that settled AFTER that instant. Bound
            # the folded funding to settlements with ``observed_at <= this closing fill's observed_at``;
            # partition the ledger in one pass (compared as datetimes — observed_at is ISO text, mirroring
            # the watermark filter at :2865). ``future_funding_after_close`` is the equity-side correction
            # applied on a full close below.
            close_observed_at = event.observed_at
            total_position_funding = 0.0
            future_funding_after_close = 0.0
            reversed_funding_sources = []
            for settlement in connection.execute(
                "SELECT settlement_grid, source_digest, funding_amount, observed_at FROM shadow_funding_settlements "
                "WHERE position_id = ?",
                (position_id,),
            ).fetchall():
                settled_amount = float(settlement["funding_amount"])
                if datetime.fromisoformat(settlement["observed_at"]) <= close_observed_at:
                    total_position_funding += settled_amount
                else:
                    future_funding_after_close += settled_amount
                    reversed_funding_sources.append((settlement["settlement_grid"], settlement["source_digest"], settled_amount))
            allocated_funding_prior = float(
                connection.execute(
                    """
                    SELECT COALESCE(SUM(allocated_funding_quote), 0) AS allocated_funding
                    FROM shadow_account_fills
                    WHERE position_id = ? AND action IN (?, ?)
                    """,
                    (position_id, OrderAction.REDUCE.value, OrderAction.PROTECT.value),
                ).fetchone()["allocated_funding"]
            )
            remaining_funding = total_position_funding - allocated_funding_prior
            allocated_funding_quote = remaining_funding * allocation_fraction
            net_pnl = (
                realized_pnl
                - allocated_entry_fee_quote
                - fee_quote
                + allocated_funding_quote
            )
            if int(allocations["incomplete_initial_risk_count"]) > 0:
                # Pre-X4b fills do not contain enough immutable approval detail to
                # reconstruct strategy R without fabrication. Risk reduction must
                # still complete; publish NULL net-R until a rehydrated episode.
                initial_risk_cash = 0.0
                net_r = None
            else:
                initial_risk_cash = remaining_initial_risk * allocation_fraction
                if not math.isfinite(initial_risk_cash) or initial_risk_cash <= 0:
                    raise ValueError("closing fill requires positive immutable initial risk")
                net_r = net_pnl / initial_risk_cash
            remaining = current_quantity - delta_quantity
            if remaining <= 1e-12:
                # Full close: the row is retired, so no version/peak survives (a decision that
                # targeted this position is moot once it is gone).
                is_full_close = True
                connection.execute(
                    "DELETE FROM shadow_account_positions WHERE position_id = ?",
                    (position_id,),
                )
                # S0 equity correction: the position is retroactively flat as of ``close_observed_at``,
                # so any funding that settled AFTER that instant never really accrued to it — reverse it
                # out of the running equity ledger (``funding_pnl`` was advanced at accrual time, :2453)
                # so equity matches the settlements the position actually held through. net_pnl already
                # excluded it (bounded sum above); the two ledgers stay disjoint (no double book).
                if (
                    math.isfinite(future_funding_after_close)
                    and future_funding_after_close != 0.0
                ):
                    connection.execute(
                        "UPDATE shadow_account_state "
                        "SET funding_pnl = funding_pnl - ? WHERE singleton_id = 1",
                        (future_funding_after_close,),
                    )
                    record_campaign_cash_event(connection, position_id=position_id,
                        event_key="funding-close-correction:" + event.event_id,
                        realized_pnl_cash=0.0, paid_fee_cash=0.0,
                        signed_funding_cash=-future_funding_after_close,
                        source_digest=hashlib.sha256(json.dumps(sorted(reversed_funding_sources),
                            separators=(",", ":")).encode()).hexdigest(),
                        available_at=event.available_at or event.observed_at,
                        written_at=self._source_write_clock(connection))
                # Preserve per-grid settlements as immutable economic provenance.  The mutable
                # accrual cursor is retired, but deleting the source rows would make the closing
                # fill's allocated funding impossible to audit or replay.
                connection.execute(
                    "DELETE FROM shadow_funding_accrual WHERE position_id = ?",
                    (position_id,),
                )
                # S7 (§8.3-5): the position's signal-arrival plane dies WITH the position, in this
                # same transaction — the state-based half of the reaper. Nothing re-derives those rows
                # after a close: their aggregate was already journalled onto every decision the
                # position took (``manage/journal.py`` signal census), which is the durable trace that
                # OUTLIVES the position. Keeping them would make the table grow with history instead of
                # with the open-position set (the accumulation class of 2026-07-25).
                connection.execute(
                    "DELETE FROM position_signal_arrivals WHERE position_id = ?",
                    (position_id,),
                )
                # The exit lane's evaluation watermark dies WITH the position, in this same
                # transaction (the funding-ledger precedent above): a retired position is never
                # re-simulated, so keeping the row would make the table grow with history and would
                # leave a stale resume point for a future position that reused the identity.
                connection.execute(
                    "DELETE FROM protective_eval_watermarks WHERE position_id = ?",
                    (position_id,),
                )
            else:
                # A partial reduce advances the mutation counter (the residual is a new position
                # state a stale manage decision must not act on) and folds the exit price into the
                # monotonic favorable peak (a reduce at a favorable price is a real excursion).
                next_peak = self._monotonic_peak(
                    position["peak_favorable_price"], fill_price, position_side
                )
                connection.execute(
                    """
                    UPDATE shadow_account_positions
                    SET quantity = ?,
                        position_version = position_version + 1,
                        peak_favorable_price = ?
                    WHERE position_id = ?
                    """,
                    (remaining, next_peak, position_id),
                )
        birth_economics_digest = hashlib.sha256(
            json.dumps(
                {
                    "event_id": event.event_id,
                    "position_id": position_id,
                    "action": action.value,
                    "position_side": order["position_side"],
                    "quantity": delta_quantity,
                    "price": fill_price,
                    "realized_pnl": realized_pnl,
                    "fee_quote": fee_quote,
                    "initial_risk_cash": initial_risk_cash,
                    "allocated_entry_fee_quote": allocated_entry_fee_quote,
                    "simulated_fee_quote": simulated_fee_quote,
                    "liquidity_role": liquidity_role,
                    "allocated_funding_quote": allocated_funding_quote,
                    "net_pnl": net_pnl,
                    "net_r": net_r,
                    "fill_risk_drift": drift,
                    "slippage_bps": event.slippage_bps,
                    "source_frame_id": event.source_frame_id,
                    "book_observed_at": None
                    if event.book_observed_at is None
                    else event.book_observed_at.isoformat(),
                    "book_available_at": None
                    if event.book_available_at is None
                    else event.book_available_at.isoformat(),
                    "benchmark_price": event.benchmark_price,
                    "book_digest": event.book_digest,
                    "funding_complete": bool(funding_complete),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        connection.execute(
            """
            INSERT INTO shadow_account_fills (
                event_id, client_order_id, position_id, action, side, quantity,
                price, realized_pnl, fee_quote, initial_risk_cash,
                allocated_entry_fee_quote, net_pnl, net_r, observed_at,
                available_at, liquidity_role, simulated_fee_quote, allocated_funding_quote,
                close_reason, fill_risk_drift, slippage_bps, source_frame_id,
                book_observed_at, book_available_at, benchmark_price, book_digest,
                book_best_bid, book_best_ask,
                economics_digest, funding_complete, base_allocated_funding_quote,
                base_net_pnl, base_net_r, base_economics_digest, base_funding_complete
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.client_order_id,
                position_id,
                action.value,
                order["position_side"],
                delta_quantity,
                fill_price,
                realized_pnl,
                fee_quote,
                initial_risk_cash,
                allocated_entry_fee_quote,
                net_pnl,
                net_r,
                event.observed_at.isoformat(),
                (event.available_at or event.observed_at).isoformat(),
                liquidity_role,
                simulated_fee_quote,
                allocated_funding_quote,
                order["close_reason"],
                drift,
                event.slippage_bps,
                event.source_frame_id,
                None
                if event.book_observed_at is None
                else event.book_observed_at.isoformat(),
                None
                if event.book_available_at is None
                else event.book_available_at.isoformat(),
                event.benchmark_price,
                event.book_digest,
                event.book_best_bid,
                event.book_best_ask,
                birth_economics_digest,
                int(funding_complete),
                allocated_funding_quote,
                net_pnl,
                net_r,
                birth_economics_digest,
                int(funding_complete),
            ),
        )
        record_layer_fill(connection, event_id=event.event_id, client_order_id=event.client_order_id,
            position_id=position_id, action=action, quantity=delta_quantity,
            economics_digest=birth_economics_digest,
            written_at=max(self._source_write_clock(connection), event.available_at or event.observed_at))
        connection.execute(
            """
            UPDATE shadow_account_state
            SET cash_balance = cash_balance + ? - ?,
                realized_pnl = realized_pnl + ?,
                fees_paid = fees_paid + ?
            WHERE singleton_id = 1
            """,
            (realized_pnl, fee_quote, realized_pnl, fee_quote),
        )
        # Stage the just-recorded fill's RAW facts for the post-commit observation seam (built
        # into a RecordedFill by the caller AFTER COMMIT, off the write path). Raw strings only —
        # no ``Side``/``OrderKind`` parse here, so a notification concern can never abort this
        # durable write. None sink -> skip (byte-identical for the protection/replay paths).
        if notify_sink is not None:
            is_close_fill = action in (OrderAction.REDUCE, OrderAction.PROTECT)
            # Decision-context facts for the observer. Read INSIDE the same transaction (the facts
            # are already loaded above, plus one bounded MIN() lookup) but guarded so that no
            # notification concern can abort this durable write: any fault degrades to None and the
            # consumer omits that line. ``position`` on the close path is the PRE-mutation row, so
            # ``average_entry_price`` is the entry average this close is measured against.
            context: dict = {
                "stop_price": None,
                "take_profit_price": None,
                "leverage": None,
                "initial_risk_cash": None,
                "average_entry_price": None,
                "opened_at": None,
            }
            try:
                context["stop_price"] = self._optional_float(order["stop_price"])
                context["take_profit_price"] = self._optional_float(
                    order["take_profit_price"]
                )
                leverage = order["leverage"]
                context["leverage"] = None if leverage is None else int(leverage)
                if not is_close_fill and initial_risk_cash > 0:
                    context["initial_risk_cash"] = float(initial_risk_cash)
                if is_close_fill and position is not None:
                    context["average_entry_price"] = self._optional_float(
                        position["average_entry_price"]
                    )
                    opened_row = connection.execute(
                        "SELECT MIN(observed_at) AS opened_at FROM shadow_account_fills "
                        "WHERE position_id = ?",
                        (position_id,),
                    ).fetchone()
                    raw_opened = None if opened_row is None else opened_row["opened_at"]
                    if raw_opened:
                        context["opened_at"] = datetime.fromisoformat(str(raw_opened))
            except Exception:  # noqa: BLE001 — context is decoration; never abort the write
                logger.debug("fill notify context degraded", exc_info=True)
            notify_sink.append(
                {
                    "event_id": event.event_id,
                    "client_order_id": event.client_order_id,
                    "position_id": position_id,
                    "symbol": order["symbol"],
                    "action": action,
                    "position_side": order["position_side"],
                    "order_kind": order["order_kind"],
                    "quantity": delta_quantity,
                    "price": fill_price,
                    "realized_pnl": realized_pnl,
                    "net_pnl": net_pnl,
                    "net_r": net_r,
                    "is_close": is_close_fill,
                    "is_full_close": is_full_close,
                    "scenario_id": order["scenario_id"],
                    "strategy_id": order["strategy_id"],
                    "observed_at": event.observed_at,
                    **context,
                }
            )

    @staticmethod
    def _optional_float(value: object) -> float | None:
        """Coerce a nullable numeric column to a FINITE float, else None (never NaN/inf)."""
        if value is None:
            return None
        try:
            number = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _assert_effect_fence(
        connection: sqlite3.Connection,
        lease: OwnerLease,
        now: datetime,
    ) -> None:
        if lease.aggregate_key != "effect-outbox":
            raise OwnershipConflict("effect-outbox lease is required")
        row = connection.execute(
            "SELECT * FROM ownership_leases WHERE aggregate_key = ?",
            (lease.aggregate_key,),
        ).fetchone()
        if (
            row is None
            or row["owner_id"] != lease.owner_id
            or int(row["fencing_token"]) != lease.fencing_token
            or datetime.fromisoformat(row["expires_at"]) < now
        ):
            raise OwnershipConflict("stale fencing token")

    @staticmethod
    def _projection_values(projection: ExecutionProjection) -> tuple[object, ...]:
        return (
            projection.client_order_id,
            projection.requested_quantity,
            projection.exchange_order_id,
            projection.status.value,
            projection.cumulative_filled_quantity,
            projection.average_fill_price,
            projection.protected_quantity,
            projection.last_source_sequence,
            json.dumps(projection.execution_event_digests, separators=(",", ":")),
            json.dumps(projection.protection_event_digests, separators=(",", ":")),
            json.dumps(projection.active_protection_quantities, separators=(",", ":")),
            json.dumps(projection.retired_protection_ids, separators=(",", ":")),
            int(projection.close_position),
            (
                None
                if projection.last_observed_at is None
                else projection.last_observed_at.isoformat()
            ),
        )

    @classmethod
    def _write_projection(
        cls,
        connection: sqlite3.Connection,
        projection: ExecutionProjection,
    ) -> None:
        connection.execute(
            """
            UPDATE execution_projections SET
                requested_quantity = ?, exchange_order_id = ?, status = ?,
                cumulative_filled_quantity = ?, average_fill_price = ?,
                protected_quantity = ?, last_source_sequence = ?,
                execution_event_digests = ?, protection_event_digests = ?,
                active_protection_quantities = ?, retired_protection_ids = ?,
                close_position = ?, last_observed_at = ?
            WHERE client_order_id = ?
            """,
            cls._projection_values(projection)[1:] + (projection.client_order_id,),
        )

    @staticmethod
    def _projection_from_row(row: sqlite3.Row) -> ExecutionProjection:
        return ExecutionProjection(
            client_order_id=row["client_order_id"],
            requested_quantity=float(row["requested_quantity"]),
            exchange_order_id=row["exchange_order_id"],
            status=ExecutionStatus(row["status"]),
            cumulative_filled_quantity=float(row["cumulative_filled_quantity"]),
            average_fill_price=(
                None
                if row["average_fill_price"] is None
                else float(row["average_fill_price"])
            ),
            protected_quantity=float(row["protected_quantity"]),
            last_source_sequence=int(row["last_source_sequence"]),
            execution_event_digests=tuple(
                tuple(item) for item in json.loads(row["execution_event_digests"])
            ),
            protection_event_digests=tuple(
                tuple(item) for item in json.loads(row["protection_event_digests"])
            ),
            active_protection_quantities=tuple(
                (str(item[0]), float(item[1]))
                for item in json.loads(row["active_protection_quantities"])
            ),
            retired_protection_ids=tuple(
                str(item) for item in json.loads(row["retired_protection_ids"])
            ),
            close_position=bool(row["close_position"]),
            last_observed_at=(
                None
                if row["last_observed_at"] is None
                else datetime.fromisoformat(row["last_observed_at"])
            ),
        )

    @staticmethod
    def _durable_denial_reason(
        order: ApprovedOrder,
        now: datetime,
        row: sqlite3.Row,
        authority: AuthorityVersionSnapshot,
    ) -> str | None:
        if now > order.expires_at:
            return "approval_expired"
        if order.action in (OrderAction.PROTECT, OrderAction.REDUCE):
            return None
        if authority.kill_entries:
            return "kill_entries"
        if authority.kill_epoch != order.kill_epoch:
            return "kill_epoch_changed"
        if authority.portfolio_version != order.portfolio_version:
            return "portfolio_version_changed"
        if int(row["durable_reservation_version"]) != order.reservation_version:
            return "reservation_version_changed"
        if row["durable_reservation_state"] != ReservationState.RESERVED.value:
            return "reservation_not_active"
        if authority.bracket_version != order.bracket_version:
            return "bracket_version_changed"
        if authority.health_version != order.health_version:
            return "health_version_changed"
        return None

    @classmethod
    def _reduce_residual_denial(
        cls,
        connection: sqlite3.Connection,
        order: ApprovedOrder,
    ) -> str | None:
        """Claim-time residual bound for a management REDUCE (설계패스 장치 ②, slice 42h).

        A REDUCE order (partial reduce or full-flatten ``close_position``) reduces an
        already-open isolated position, so it may never claim more quantity than the
        position currently has open. The current open quantity is re-read INSIDE the claim
        transaction — not the sized snapshot the directive was built from — so a snapshot
        drift is rejected here (fail-closed) rather than recording a fill that exceeds the
        real position. This closes the manage/exit double-close race: if the exit lane
        settled the position first (deleting its ``shadow_account_positions`` row) the
        manage reduce claim denies ``position_not_open``; a stale reduce quantity above the
        fresh open denies ``reduce_exceeds_open``. Returns a typed deny reason or ``None``.

        PROTECT is unaffected — its close-position fill is bound by the full-equality guard
        in ``_record_shadow_fill``; only REDUCE is checked here (kill-skip stays: a REDUCE
        is the 구조확정2 risk-reduction carve-out, never blocked by the entry kill).
        """
        position = connection.execute(
            "SELECT quantity FROM shadow_account_positions WHERE position_id = ?",
            (cls._position_id(order),),
        ).fetchone()
        if position is None:
            return "position_not_open"
        open_quantity = float(position["quantity"])
        if not math.isfinite(open_quantity) or open_quantity <= 0:
            return "position_not_open"
        if order.quantity > open_quantity + 1e-12:
            return "reduce_exceeds_open"
        return None

    @staticmethod
    def _validate_binding(order: ApprovedOrder, reservation: RiskReservation) -> None:
        if reservation.state is not ReservationState.RESERVED:
            raise ValueError("new effect requires a reserved risk reservation")
        expected = (
            order.reservation_id == reservation.reservation_id
            and order.reservation_version == reservation.version
            and order.intent_id == reservation.intent_id
            and order.intent_payload_digest == reservation.intent_payload_digest
            and order.symbol == reservation.symbol
            and order.side is reservation.side
            and order.notional <= reservation.notional
            and order.risk_cash <= reservation.risk_cash
        )
        if not expected:
            raise ValueError("order and reservation binding mismatch")

    @staticmethod
    def _position_side(order: ApprovedOrder) -> Side:
        if order.action in (OrderAction.ENTRY, OrderAction.ADD):
            return order.side
        return Side.SHORT if order.side is Side.LONG else Side.LONG

    @classmethod
    def _position_id(cls, order: ApprovedOrder) -> str:
        return position_identity(
            order.scenario_id,
            order.leg_id,
            order.symbol,
            cls._position_side(order).value,
        )

    @staticmethod
    def _position_id_from_row(row: sqlite3.Row) -> str:
        return position_identity(
            row["scenario_id"], row["leg_id"], row["symbol"], row["position_side"]
        )

    def record_post_risk_disposition(
        self, order: ApprovedOrder, *, reason: str, available_at: datetime
    ) -> bool:
        """Record a typed prepare refusal without rewriting the 06 ALLOWED verdict."""
        if order.action not in (OrderAction.ENTRY, OrderAction.ADD):
            raise ValueError("post-risk disposition belongs to ENTRY/ADD only")
        if available_at.tzinfo is None or available_at.utcoffset() is None:
            raise ValueError("available_at must be timezone-aware")
        record = PostRiskDispositionV1(
            decision_id=order.decision_id,
            intent_id=order.intent_id,
            intent_digest=order.intent_payload_digest,
            approval_id=order.approval_id,
            reservation_id=order.reservation_id,
            action=order.action,
            reason=str(reason).strip(),
            available_at=available_at,
        )
        if not record.reason:
            raise ValueError("post-risk disposition reason is required")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            written = connection.execute(
                """INSERT OR IGNORE INTO post_risk_dispositions(
                       semantic_digest, decision_id, intent_id, intent_digest,
                       approval_id, reservation_id, action, reason, available_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record.semantic_digest,
                    record.decision_id,
                    record.intent_id,
                    record.intent_digest,
                    record.approval_id,
                    record.reservation_id,
                    record.action.value,
                    record.reason,
                    record.available_at.isoformat(),
                ),
            ).rowcount > 0
            connection.execute("COMMIT")
            return written
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def reconcile_exact_funding_for_symbol(
        self,
        symbol: str,
        *,
        settlements: Sequence[FundingSettlementFact],
        schedule: FundingScheduleFact | None,
        now: datetime,
        capture_expectations: tuple[CaptureReceiptIntent, ...] = (),
    ) -> int:
        """Repair funding-incomplete exits from later venue-published exact facts.

        Risk reduction never waits for a market-data endpoint.  If a close races the exchange's
        publication of the boundary row, the fill is written with ``funding_complete=0``.  This
        method revisits only those rows, inserts exact settlement provenance, writes an append-only
        economics revision, and advances the compatibility fill projection.  No rate/mark is ever
        synthesized from the current premium index.
        """
        key = symbol.strip().upper()
        if not key:
            raise ValueError("symbol must be non-empty")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if schedule is None:
            return 0
        if schedule.available_at > now:
            return 0
        normalized = tuple(
            item
            for item in settlements
            if item.available_at <= now and item.settlement_at <= now
        )
        if len({item.digest for item in normalized}) != len(normalized):
            raise ValueError("funding settlements must be unique")
        by_grid = {int(item.settlement_at.timestamp()): item for item in normalized}
        expectations = tuple(capture_expectations)
        expected_by_scope = {item.scope_key: item for item in expectations}
        if len(expected_by_scope) != len(expectations) or any(
            item.plane is not CapturePlane.FUNDING_SETTLEMENT
            or item.expected != 1
            or item.source_store != self.capture_source_store
            for item in expectations
        ):
            raise ValueError("funding capture expectations must bind exact settlement facts")
        connection = self._connect()
        completed = 0
        try:
            connection.execute("BEGIN IMMEDIATE")
            position_rows = connection.execute(
                """
                SELECT DISTINCT s.position_id
                FROM shadow_account_fills s
                JOIN execution_order_facts f ON f.client_order_id = s.client_order_id
                WHERE f.symbol = ? AND s.action IN (?, ?) AND s.funding_complete = 0
                """,
                (key, OrderAction.REDUCE.value, OrderAction.PROTECT.value),
            ).fetchall()
            for position_row in position_rows:
                position_id = str(position_row["position_id"])
                fills = connection.execute(
                    "SELECT * FROM shadow_account_fills WHERE position_id = ? "
                    "ORDER BY observed_at, event_id",
                    (position_id,),
                ).fetchall()
                entries = [
                    row for row in fills
                    if row["action"] in (OrderAction.ENTRY.value, OrderAction.ADD.value)
                ]
                exits = [
                    row for row in fills
                    if row["action"] in (OrderAction.REDUCE.value, OrderAction.PROTECT.value)
                ]
                if not entries or not exits:
                    continue
                opened_at = min(datetime.fromisoformat(row["observed_at"]) for row in entries)
                checked_through = max(
                    datetime.fromisoformat(row["observed_at"]) for row in exits
                )
                expected = schedule.expected_between(opened_at, checked_through)
                expected_grids = tuple(int(item.timestamp()) for item in expected)
                side = Side(entries[0]["side"])
                deltas = tuple(
                    (
                        datetime.fromisoformat(row["observed_at"]),
                        -float(row["quantity"])
                        if row["action"] in (
                            OrderAction.REDUCE.value,
                            OrderAction.PROTECT.value,
                        )
                        else float(row["quantity"]),
                    )
                    for row in fills
                )
                for grid in expected_grids:
                    fact = by_grid.get(grid)
                    if fact is None:
                        continue
                    existing = connection.execute(
                        "SELECT source_digest FROM shadow_funding_settlements "
                        "WHERE position_id = ? AND settlement_grid = ?",
                        (position_id, grid),
                    ).fetchone()
                    if existing is not None:
                        if existing["source_digest"] != fact.digest:
                            raise ApprovalConflict(
                                "funding settlement grid carries a different exact source digest"
                            )
                        inserted = False
                    else:
                        quantity = sum(
                            delta for observed_at, delta in deltas
                            if observed_at <= fact.settlement_at
                        )
                        if quantity <= 0:
                            continue
                        signed_quantity = quantity if side is Side.LONG else -quantity
                        amount = -signed_quantity * fact.mark_price * fact.funding_rate
                        written_at = max(now, fact.available_at)
                        connection.execute(
                            """
                            INSERT INTO shadow_funding_settlements (
                                position_id, settlement_grid, funding_amount, mark, funding_rate,
                                observed_at, settlement_at, available_at, written_at, source_digest
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                position_id,
                                grid,
                                amount,
                                fact.mark_price,
                                fact.funding_rate,
                                fact.settlement_at.isoformat(),
                                fact.settlement_at.isoformat(),
                                fact.available_at.isoformat(),
                                written_at.isoformat(),
                                fact.digest,
                            ),
                        )
                        record_campaign_funding(connection, position_id=position_id,
                            settlement_grid=grid, written_at=max(written_at, self._source_write_clock(connection)))
                        connection.execute(
                            "UPDATE shadow_account_state SET funding_pnl = funding_pnl + ? "
                            "WHERE singleton_id = 1",
                            (amount,),
                        )
                        inserted = True
                    scope_key = f"{position_id}:{fact.digest}"
                    expectation = expected_by_scope.get(scope_key)
                    if expectation is not None:
                        record_capture_receipt(
                            connection,
                            CaptureReceipt(
                                attempt_id=expectation.attempt_id,
                                plane=CapturePlane.FUNDING_SETTLEMENT,
                                source_store=expectation.source_store,
                                source_key=scope_key,
                                source_digest=fact.digest,
                                expectation_digest=expectation.expectation_digest,
                                written=int(inserted),
                                duplicate=int(not inserted),
                                conflict=0,
                                error=0,
                                committed_at=max(now, fact.available_at),
                                source_available_at=fact.available_at,
                            ),
                        )
                present = {
                    int(row["settlement_grid"]): row
                    for row in connection.execute(
                        "SELECT settlement_grid, funding_amount, source_digest "
                        "FROM shadow_funding_settlements WHERE position_id = ? "
                        "AND source_digest IS NOT NULL",
                        (position_id,),
                    ).fetchall()
                }
                is_complete = set(expected_grids) <= set(present)
                connection.execute(
                    """
                    INSERT INTO shadow_funding_coverage_v1 (
                        position_id, symbol, interval_hours, anchor_settlement_at,
                        schedule_digest, schedule_available_at, opened_at, checked_through,
                        expected_grids_json, complete, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(position_id) DO UPDATE SET
                        symbol=excluded.symbol,
                        interval_hours=excluded.interval_hours,
                        anchor_settlement_at=excluded.anchor_settlement_at,
                        schedule_digest=excluded.schedule_digest,
                        schedule_available_at=excluded.schedule_available_at,
                        opened_at=excluded.opened_at,
                        checked_through=excluded.checked_through,
                        expected_grids_json=excluded.expected_grids_json,
                        complete=excluded.complete,
                        updated_at=excluded.updated_at,
                        visible_at=NULL
                    """,
                    (
                        position_id,
                        key,
                        schedule.interval_hours,
                        schedule.anchor_settlement_at.isoformat(),
                        schedule.digest,
                        schedule.available_at.isoformat(),
                        opened_at.isoformat(),
                        checked_through.isoformat(),
                        json.dumps(expected_grids, separators=(",", ":")),
                        int(is_complete),
                        now.isoformat(),
                    ),
                )
                if not is_complete:
                    continue

                allocated_prior = 0.0
                reduced_prior = 0.0
                source_digest = hashlib.sha256(
                    json.dumps(
                        [present[grid]["source_digest"] for grid in expected_grids],
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest()
                for row in exits:
                    exit_at = datetime.fromisoformat(row["observed_at"])
                    opened_before_exit = sum(
                        float(entry["quantity"])
                        for entry in entries
                        if datetime.fromisoformat(entry["observed_at"]) <= exit_at
                    )
                    current_quantity = opened_before_exit - reduced_prior
                    if current_quantity <= 0:
                        raise ApprovalConflict("funding reconciliation found over-closed position")
                    allocation_fraction = min(1.0, float(row["quantity"]) / current_quantity)
                    eligible_total = sum(
                        float(present[grid]["funding_amount"])
                        for grid in expected_grids
                        if datetime.fromtimestamp(grid, tz=timezone.utc) <= exit_at
                    )
                    new_funding = (eligible_total - allocated_prior) * allocation_fraction
                    old_funding = float(row["allocated_funding_quote"])
                    old_net_pnl = None if row["net_pnl"] is None else float(row["net_pnl"])
                    new_net_pnl = (
                        None
                        if old_net_pnl is None
                        else old_net_pnl - old_funding + new_funding
                    )
                    initial_risk = float(row["initial_risk_cash"])
                    new_net_r = (
                        None
                        if new_net_pnl is None or initial_risk <= 0
                        else new_net_pnl / initial_risk
                    )
                    economics_digest = hashlib.sha256(
                        json.dumps(
                            {
                                "event_id": row["event_id"],
                                "prior_economics_digest": row["economics_digest"],
                                "allocated_funding_quote": new_funding,
                                "net_pnl": new_net_pnl,
                                "net_r": new_net_r,
                                "funding_complete": True,
                                "source_settlement_digest": source_digest,
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                            allow_nan=False,
                        ).encode("utf-8")
                    ).hexdigest()
                    revision_id = hashlib.sha256(
                        f"{row['event_id']}|{economics_digest}".encode("utf-8")
                    ).hexdigest()
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO shadow_fill_economics_revisions_v1 (
                            revision_id, event_id, position_id, prior_economics_digest,
                            economics_digest, allocated_funding_quote, net_pnl, net_r,
                            funding_complete, source_settlement_digest, available_at, written_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            revision_id,
                            row["event_id"],
                            position_id,
                            row["economics_digest"],
                            economics_digest,
                            new_funding,
                            new_net_pnl,
                            new_net_r,
                            source_digest,
                            now.isoformat(),
                            now.isoformat(),
                        ),
                    )
                    connection.execute(
                        "UPDATE shadow_account_fills SET allocated_funding_quote = ?, "
                        "net_pnl = ?, net_r = ?, economics_digest = ?, funding_complete = 1 "
                        "WHERE event_id = ?",
                        (new_funding, new_net_pnl, new_net_r, economics_digest, row["event_id"]),
                    )
                    allocated_prior += new_funding
                    reduced_prior += float(row["quantity"])
                completed += 1
            connection.execute("COMMIT")
            self._seal_after_commit(connection, "reconcile_exact_funding")
            return completed
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def read_incomplete_funding_windows(
        self, symbol: str
    ) -> tuple[tuple[str, datetime, datetime], ...]:
        """Return incomplete ``(position_id, opened_at, checked_through)`` windows."""
        key = symbol.strip().upper()
        if not key:
            raise ValueError("symbol must be non-empty")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT s.position_id,
                       MIN(CASE WHEN s.action IN (?, ?) THEN s.observed_at END) AS opened_at,
                       MAX(CASE WHEN s.action IN (?, ?) THEN s.observed_at END) AS checked_through
                FROM shadow_account_fills s
                JOIN execution_order_facts f ON f.client_order_id = s.client_order_id
                WHERE f.symbol = ?
                GROUP BY s.position_id
                HAVING SUM(CASE WHEN s.action IN (?, ?) AND s.funding_complete = 0
                                THEN 1 ELSE 0 END) > 0
                """,
                (
                    OrderAction.ENTRY.value,
                    OrderAction.ADD.value,
                    OrderAction.REDUCE.value,
                    OrderAction.PROTECT.value,
                    key,
                    OrderAction.REDUCE.value,
                    OrderAction.PROTECT.value,
                ),
            ).fetchall()
        return tuple(
            (
                str(row["position_id"]),
                datetime.fromisoformat(row["opened_at"]),
                datetime.fromisoformat(row["checked_through"]),
            )
            for row in rows
            if row["opened_at"] is not None and row["checked_through"] is not None
        )

    def read_post_risk_dispositions(
        self, *, as_of: datetime
    ) -> tuple[PostRiskDispositionV1, ...]:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM post_risk_dispositions ORDER BY rowid"
            ).fetchall()
        finally:
            connection.close()
        results = []
        for row in rows:
            available_at = datetime.fromisoformat(row["available_at"])
            if available_at > as_of:
                continue
            record = PostRiskDispositionV1(
                decision_id=row["decision_id"],
                intent_id=row["intent_id"],
                intent_digest=row["intent_digest"],
                approval_id=row["approval_id"],
                reservation_id=row["reservation_id"],
                action=OrderAction(row["action"]),
                reason=row["reason"],
                available_at=available_at,
            )
            if record.semantic_digest != row["semantic_digest"]:
                raise ApprovalConflict("post-risk disposition digest mismatch")
            results.append(record)
        return tuple(results)

    def read_management_exposure_basis(self, *, as_of: datetime):
        """Read physical Q/I and original desired sources in one read transaction.

        Source writers, allocation and seals retain their existing owners. This
        reader never turns missing/expired desired evidence into a zero target.
        """
        from auto_trade.storage.exposure_targets import read_exposure_owners, read_exposure_demand_sources
        with self._connect() as connection:
            connection.execute("BEGIN")
            return (read_exposure_owners(connection, decision_at=as_of),
                    read_exposure_demand_sources(connection, decision_at=as_of))

    def parent_has_campaign_layers(self, position_id: str) -> bool:
        """True when the parent position owns at least one campaign inventory layer row.

        A parent opened before the campaign ledger existed (pre-DX04 boot) has none: it is a
        legacy, uncampaigned position — protectable and closable, but not a campaign plan target.
        Cheap indexed probe (``inventory_layers_v1.parent_position_id``), no projection.
        """
        with self._connect() as connection:
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inventory_layers_v1'"
            ).fetchone() is None:
                return False
            return connection.execute(
                "SELECT 1 FROM inventory_layers_v1 WHERE parent_position_id=? LIMIT 1", (position_id,)
            ).fetchone() is not None

    def read_execution_order_identity(
        self, client_order_id: str, *, as_of: datetime,
    ) -> tuple[str, OrderAction] | None:
        """Read one immutable physical owner/action, without materializing fill history.

        The current-state visibility fence is the same one used to capture its
        exposure target. Reading identity never seals or mutates source evidence.
        """
        from auto_trade.storage.exposure_targets import _assert_runtime_visible
        if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        client_order_id = client_order_id.strip()
        if not client_order_id:
            raise ValueError("client_order_id must be non-empty")
        with self._connect() as connection:
            connection.execute("BEGIN")
            _assert_runtime_visible(connection, as_of)
            row = connection.execute(
                "SELECT f.scenario_id,f.leg_id,f.symbol,f.position_side,o.action,f.prepared_at "
                "FROM execution_order_facts f JOIN effect_outbox o USING(client_order_id) "
                "WHERE f.client_order_id=?", (client_order_id,),
            ).fetchone()
            if row is None:
                return None
            if row["prepared_at"] is None or datetime.fromisoformat(row["prepared_at"]) > as_of:
                raise ApprovalConflict("execution identity has no available prepare receipt")
            return (position_identity(row["scenario_id"], row["leg_id"], row["symbol"], row["position_side"]),
                    OrderAction(row["action"]))

    def read_execution_traces(self, *, as_of: datetime) -> tuple[ExecutionTraceV1, ...]:
        """Read execution provenance and current projection in one SQLite snapshot.

        Immutable provenance and fill membership are point-in-time bounded. Mutable approval /
        outbox / projection states still lack complete transition clocks, so their quality remains
        explicit and historical consumers must not call them PIT-complete.
        """
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise ValueError("as_of must be timezone-aware")
        connection = self._connect()
        try:
            self._seal_effect_transition_visibility(connection)
            connection.execute("BEGIN")
            rows = connection.execute(
                """
                SELECT f.*, a.approval_id AS actual_approval_id,
                       a.reservation_id AS actual_reservation_id,
                       a.state AS approval_state, o.effect_id, o.state AS effect_state,
                       o.action AS effect_action, p.status AS projection_status,
                       p.requested_quantity AS projection_requested_quantity,
                       p.cumulative_filled_quantity AS projection_filled_quantity,
                       p.active_protection_quantities AS projection_active_protections
                FROM execution_order_facts f
                LEFT JOIN effect_approvals a ON a.client_order_id = f.client_order_id
                LEFT JOIN effect_outbox o ON o.client_order_id = f.client_order_id
                LEFT JOIN execution_projections p ON p.client_order_id = f.client_order_id
                ORDER BY f.client_order_id
                """
            ).fetchall()
            fill_rows = connection.execute(
                """
                SELECT client_order_id, event_id, position_id, action, quantity,
                       observed_at, available_at, visible_at,
                       base_economics_digest, base_funding_complete
                FROM shadow_account_fills
                ORDER BY client_order_id, observed_at, event_id
                """
            ).fetchall()
            revision_rows = connection.execute(
                """
                SELECT * FROM shadow_fill_economics_revisions_v1
                WHERE available_at <= ? AND written_at <= ?
                  AND visible_at IS NOT NULL AND visible_at <= ?
                ORDER BY event_id, available_at, written_at, revision_id
                """,
                (as_of.isoformat(), as_of.isoformat(), as_of.timestamp()),
            ).fetchall()
            transition_rows = connection.execute(
                """
                SELECT * FROM effect_transitions_v1
                WHERE available_at <= ? AND written_at <= ?
                  AND visible_at IS NOT NULL AND visible_at <= ?
                ORDER BY client_order_id,
                         CASE WHEN transition_ordinal IS NULL THEN 1 ELSE 0 END,
                         transition_ordinal, written_at, transition_id
                """,
                (as_of.timestamp(), as_of.timestamp(), as_of.timestamp()),
            ).fetchall()
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        fills_by_order: dict[str, list[str]] = {}
        fill_economics_by_order: dict[str, list[tuple[str, str, bool]]] = {}
        filled_quantity_by_order: dict[str, float] = {}
        position_quantities: dict[str, float] = {}
        latest_revision_by_event: dict[str, sqlite3.Row] = {}
        for revision in revision_rows:
            latest_revision_by_event[str(revision["event_id"])] = revision
        for row in fill_rows:
            observed_at = datetime.fromisoformat(str(row["observed_at"]))
            available_at = (
                None
                if row["available_at"] is None
                else datetime.fromisoformat(str(row["available_at"]))
            )
            visible_at = (
                None
                if row["visible_at"] is None
                else datetime.fromtimestamp(float(row["visible_at"]), tz=timezone.utc)
            )
            if observed_at.tzinfo is None or observed_at.utcoffset() is None:
                continue
            if (
                available_at is not None
                and available_at.tzinfo is not None
                and available_at.utcoffset() is not None
                and visible_at is not None
                and observed_at <= as_of
                and available_at <= as_of
                and visible_at <= as_of
            ):
                fills_by_order.setdefault(row["client_order_id"], []).append(row["event_id"])
                revision = latest_revision_by_event.get(str(row["event_id"]))
                economics_digest = (
                    row["base_economics_digest"]
                    if revision is None
                    else revision["economics_digest"]
                )
                funding_complete = (
                    row["base_funding_complete"]
                    if revision is None
                    else revision["funding_complete"]
                )
                if economics_digest is not None and funding_complete is not None:
                    fill_economics_by_order.setdefault(
                        row["client_order_id"], []
                    ).append(
                        (
                            str(row["event_id"]),
                            str(economics_digest),
                            bool(funding_complete),
                        )
                    )
                filled_quantity_by_order[row["client_order_id"]] = (
                    filled_quantity_by_order.get(row["client_order_id"], 0.0)
                    + float(row["quantity"])
                )
                signed = (
                    float(row["quantity"])
                    if row["action"] in (OrderAction.ENTRY.value, OrderAction.ADD.value)
                    else -float(row["quantity"])
                )
                position_quantities[row["position_id"]] = (
                    position_quantities.get(row["position_id"], 0.0) + signed
                )
        transition_states, invalid_transition_clients = _fold_effect_transition_states(transition_rows)
        traces = []
        for row in rows:
            approved_at = (
                None if row["approved_at"] is None else datetime.fromisoformat(row["approved_at"])
            )
            prepared_at = (
                None if row["prepared_at"] is None else datetime.fromisoformat(row["prepared_at"])
            )
            # ``approved_at`` is a decision/event clock and can predate the durable prepare by
            # minutes or an entire restart.  Only the first-write clock may admit a row to a PIT cut.
            # Legacy NULL stays excluded: inventing a present-day backfill would itself be lookahead.
            if prepared_at is None or prepared_at > as_of:
                continue
            position_id = self._position_id_from_row(row)
            action_value = row["effect_action"]
            if action_value is None:
                action_value = (
                    OrderAction.ENTRY.value
                    if row["parent_client_order_id"] is None
                    else OrderAction.PROTECT.value
                )
            approval_state = transition_states.get((row["client_order_id"], "approval"))
            effect_state = transition_states.get((row["client_order_id"], "effect"))
            projection_status = transition_states.get(
                (row["client_order_id"], "execution_projection")
            )
            required_transition_kinds = ["approval", "effect", "execution_projection"]
            if row["actual_reservation_id"] is not None:
                required_transition_kinds.append("reservation")
            pit_complete = row["client_order_id"] not in invalid_transition_clients and all(
                value is not None
                for value in (
                    transition_states.get((row["client_order_id"], kind))
                    for kind in required_transition_kinds
                )
            )
            traces.append(
                ExecutionTraceV1(
                    client_order_id=row["client_order_id"],
                    campaign_dispatch_ref=(decode_campaign_dispatch_ref(row["campaign_dispatch_ref_json"])
                        if pit_complete and "campaign_dispatch_ref_json" in row.keys() else None),
                    source_decision_id=row["source_decision_id"],
                    source_intent_id=row["source_intent_id"],
                    source_intent_digest=row["source_intent_digest"],
                    source_approval_id=row["source_approval_id"],
                    source_reservation_id=row["source_reservation_id"],
                    actual_approval_id=row["actual_approval_id"],
                    actual_reservation_id=row["actual_reservation_id"],
                    parent_client_order_id=row["parent_client_order_id"],
                    action=OrderAction(action_value),
                    order_kind=OrderKind(row["order_kind"]),
                    approval_state=approval_state,
                    effect_id=row["effect_id"],
                    effect_state=effect_state,
                    projection_status=projection_status,
                    position_id=position_id,
                    position_open=position_quantities.get(position_id, 0.0) > 1e-12,
                    fill_event_ids=tuple(fills_by_order.get(row["client_order_id"], ())),
                    fill_economics_refs=tuple(
                        fill_economics_by_order.get(row["client_order_id"], ())
                    ),
                    approved_at=approved_at,
                    prepared_at=prepared_at,
                    reference_price=(
                        None if row["reference_price"] is None else float(row["reference_price"])
                    ),
                    feasibility_digest=row["feasibility_digest"],
                    requested_quantity=(
                        0.0 if row["order_quantity"] is None else float(row["order_quantity"])
                    ),
                    cumulative_filled_quantity=filled_quantity_by_order.get(
                        row["client_order_id"], 0.0
                    ),
                    active_protection_quantities=(),
                    state_clock_quality=(
                        "pit_complete" if pit_complete else "legacy_unverified"
                    ),
                )
            )
        # Reconstruct protection topology from child order facts + their PIT transition fold.  The
        # mutable parent projection is deliberately not consulted: future ACK/rearm/retirement must
        # not rewrite an earlier ``as_of`` closure.
        active_by_parent: dict[str, list[tuple[str, float]]] = {}
        for trace in traces:
            if (
                trace.action is OrderAction.PROTECT
                and trace.order_kind is OrderKind.STOP_MARKET
                and trace.parent_client_order_id is not None
                and trace.projection_status
                in {ExecutionStatus.NEW.value, ExecutionStatus.PARTIALLY_FILLED.value}
                and trace.requested_quantity > 0
            ):
                active_by_parent.setdefault(trace.parent_client_order_id, []).append(
                    (trace.client_order_id, trace.requested_quantity)
                )
        return tuple(
            replace(
                trace,
                active_protection_quantities=tuple(
                    sorted(active_by_parent.get(trace.client_order_id, ()))
                ),
            )
            for trace in traces
        )

    def _ensure_order_facts(
        self,
        connection: sqlite3.Connection,
        order: ApprovedOrder,
        *,
        correlation_cluster: str | None,
        planned_add_leg_id: str | None = None,
    ) -> None:
        strategy_id: str | None = None
        regime: str | None = None
        style: str | None = None
        if order.cell_key is not None:
            strategy_id = order.cell_key.strategy_id
            regime = order.cell_key.regime
            style = order.cell_key.style
        elif order.parent_client_order_id is not None:
            parent = connection.execute(
                "SELECT scenario_id, leg_id, symbol, position_side, "
                "strategy_id, regime, style, correlation_cluster "
                "FROM execution_order_facts WHERE client_order_id = ?",
                (order.parent_client_order_id,),
            ).fetchone()
            if parent is None:
                raise ApprovalConflict("management parent order facts are unavailable")
            expected_identity = (
                order.scenario_id,
                order.leg_id,
                order.symbol,
                self._position_side(order).value,
            )
            actual_identity = tuple(
                parent[name]
                for name in ("scenario_id", "leg_id", "symbol", "position_side")
            )
            if actual_identity != expected_identity:
                raise ApprovalConflict("management parent position identity mismatch")
            strategy_id = parent["strategy_id"]
            regime = parent["regime"]
            style = parent["style"]
            if correlation_cluster is None:
                correlation_cluster = parent["correlation_cluster"]
        values = (
            order.client_order_id,
            order.scenario_id,
            order.leg_id,
            order.symbol,
            self._position_side(order).value,
            strategy_id,
            regime,
            style,
            order.leverage,
            order.order_kind.value,
            order.stop_price,
            order.take_profit_price,
            correlation_cluster,
            order.working_type.value,
            order.quantity,
            order.risk_cash,
            order.parent_client_order_id,
            order.close_reason,
        )

        provenance_values = (
            order.source_decision_id
            or (
                order.decision_id
                if order.action in (OrderAction.ENTRY, OrderAction.ADD)
                else None
            ),
            order.intent_id,
            order.intent_payload_digest,
            order.approval_id,
            order.reservation_id,
            order.approved_at.isoformat(),
            order.reference_price,
            order.feasibility_digest,
        )
        allocation_values = (
            order.allocation_version or None,
            order.distribution_digest or None,
            # S12 census: 05 총비용 비교의 항별 근거(빈 문자열 = 비교가 없었던 주문 -> NULL).
            order.execution_cost_basis or None,
        )
        existing = connection.execute(
            "SELECT * FROM execution_order_facts WHERE client_order_id = ?",
            (order.client_order_id,),
        ).fetchone()
        if existing is None:
            # ``planned_add_leg_id`` is append-only durable metadata (42i-g batch-2, S1-2 per-rung
            # consumption key) — written on the FRESH insert but DELIBERATELY excluded from the
            # replay-consistency comparison below (it is not one of the causal identity fields, and an
            # ADD's prepare always supplies the SAME rung id, so a replay's COALESCE-preserve is moot).
            connection.execute(
                """
                INSERT INTO execution_order_facts (
                    client_order_id, scenario_id, leg_id, symbol, position_side,
                    strategy_id, regime, style, leverage, order_kind,
                    stop_price, take_profit_price,
                    correlation_cluster, working_type, order_quantity,
                    initial_risk_cash, parent_client_order_id, close_reason,
                    planned_add_leg_id, source_decision_id, source_intent_id,
                    source_intent_digest, source_approval_id, source_reservation_id,
                    approved_at, prepared_at, reference_price, feasibility_digest,
                    allocation_version, distribution_digest, execution_cost_basis
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values
                + (planned_add_leg_id,)
                + provenance_values[:6]
                # The fact row is written AFTER the approval by causality, and downstream readers rely
                # on that (``prepare`` feeds this stamp in as the transition's ``available_at``, which
                # may not precede the approval's ``event_observed_at``). The injected clock can sit
                # before ``approved_at`` — a virtual/exchange-corrected clock is not the wall clock —
                # so floor it, exactly as ``_append_effect_transition`` floors ``written_at`` at
                # ``available_at``. Live behaviour is unchanged: the default clock is the wall clock,
                # which is already past the approval.
                + (max(self._source_write_clock(connection), order.approved_at).isoformat(),)
                + provenance_values[6:]
                + allocation_values,
            )
            return
        actual = tuple(
            existing[key]
            for key in (
                "client_order_id",
                "scenario_id",
                "leg_id",
                "symbol",
                "position_side",
                "strategy_id",
                "regime",
                "style",
                "leverage",
                "order_kind",
                "stop_price",
                "take_profit_price",
                "correlation_cluster",
                "working_type",
                "order_quantity",
                "initial_risk_cash",
                "parent_client_order_id",
                "close_reason",
            )
        )
        # B7+B3-①: the lineage column joins the replay-identity tuple. The legacy-backfill window
        # below keys on the THREE pre-existing nullable columns (indices shifted by the append —
        # they are now [-4:-1]); a legacy row's NULL close_reason COALESCE-fills like the others so
        # a pre-slice prepared order replayed by a post-slice binary is not a false conflict.
        if (
            actual[-4] is None
            or actual[-3] is None
            or (actual[-2] is None and order.parent_client_order_id is not None)
            or (actual[-1] is None and order.close_reason is not None)
        ):
            connection.execute(
                """
                UPDATE execution_order_facts
                SET order_quantity = COALESCE(order_quantity, ?),
                    initial_risk_cash = COALESCE(initial_risk_cash, ?),
                    parent_client_order_id = COALESCE(parent_client_order_id, ?),
                    close_reason = COALESCE(close_reason, ?)
                WHERE client_order_id = ?
                """,
                (
                    order.quantity,
                    order.risk_cash,
                    order.parent_client_order_id,
                    order.close_reason,
                    order.client_order_id,
                ),
            )
            # 안전 F3: mirror the SQL COALESCE — the STORED value wins where present, so a
            # legacy-row divergence surfaces as the conflict it is instead of being papered over
            # by unconditionally substituting the order's values (pre-existing 3-column defect,
            # fixed while extending to 4).
            actual = actual[:-4] + (
                actual[-4] if actual[-4] is not None else order.quantity,
                actual[-3] if actual[-3] is not None else order.risk_cash,
                actual[-2] if actual[-2] is not None else order.parent_client_order_id,
                actual[-1] if actual[-1] is not None else order.close_reason,
            )
        comparison_values = values
        if actual[5:8] == (None, None, None):
            # A migrated legacy row has no causal CellKey. Preserve unknown
            # instead of backfilling it from a present-day replay payload.
            comparison_values = values[:5] + (None, None, None) + values[8:]
        if actual != comparison_values:
            raise ApprovalConflict("execution order facts conflict")
        provenance_columns = (
            "source_decision_id",
            "source_intent_id",
            "source_intent_digest",
            "source_approval_id",
            "source_reservation_id",
            "approved_at",
            "reference_price",
            "feasibility_digest",
        )
        stored_provenance = tuple(existing[name] for name in provenance_columns)
        for stored, proposed, name in zip(
            stored_provenance, provenance_values, provenance_columns
        ):
            if (
                name == "source_intent_digest"
                and existing["source_decision_id"] is None
                and order.source_decision_id is not None
                and stored == pre_source_management_intent_digest(order)
            ):
                continue
            if stored is not None and proposed is not None and stored != proposed:
                raise ApprovalConflict(f"execution order provenance conflict: {name}")
        # Provenance is first-write truth.  Replaying a legacy/existing order may validate a value
        # that was already present, but must never backfill a formerly-NULL lineage under the old
        # prepare clock: that would make information learned later visible at an earlier PIT cut.

    @staticmethod
    def _positive_config(value: float, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be numeric")
        normalized = float(value)
        if not math.isfinite(normalized) or normalized <= 0:
            raise ValueError(f"{name} must be finite and positive")
        return normalized

    @staticmethod
    def _fraction_config(value: float, name: str, *, allow_zero: bool) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be numeric")
        normalized = float(value)
        lower_ok = normalized >= 0 if allow_zero else normalized > 0
        if not math.isfinite(normalized) or not lower_ok or normalized >= 1:
            boundary = "[0, 1)" if allow_zero else "(0, 1)"
            raise ValueError(f"{name} must be in {boundary}")
        return normalized

    @staticmethod
    def _inject_failure(statement: int, fail_after_statement: int | None) -> None:
        if fail_after_statement is not None and statement == fail_after_statement:
            raise RuntimeError("injected crash")
